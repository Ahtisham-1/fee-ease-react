from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from app.database import engine
from app.main import app
from app.models.email_otp import OTP
from app.models.pending_registration import PendingRegistration
from app.models.rate_limit import RateLimitEvent
from app.models.revoked_token import RevokedToken
from app.models.user import User
from app.routes import auth
from fastapi.testclient import TestClient
from sqlmodel import Session, col, delete, select


@pytest.fixture(autouse=True)
def _reset_testclient_email_verify_rate_limits():
    keys = ["verify-email-ip:testclient", "verify-email-fail-ip:testclient"]
    with Session(engine) as session:
        session.exec(
            delete(RateLimitEvent).where(col(RateLimitEvent.ip_address).in_(keys))
        )
        session.commit()
    yield
    with Session(engine) as session:
        session.exec(
            delete(RateLimitEvent).where(col(RateLimitEvent.ip_address).in_(keys))
        )
        session.commit()


def _cleanup_email_records(email: str) -> None:
    with Session(engine) as session:
        for otp in session.exec(select(OTP).where(OTP.email == email)).all():
            session.delete(otp)
        for pending in session.exec(
            select(PendingRegistration).where(PendingRegistration.email == email)
        ).all():
            session.delete(pending)
        for user in session.exec(select(User).where(User.email == email)).all():
            session.delete(user)
        session.commit()


def test_email_otp_expires_after_five_minutes(monkeypatch):
    email = f"expiry-{uuid4().hex}@example.com"
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(auth, "send_otp_email", lambda recipient_email, otp: None)

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert response.status_code == 200

        with Session(engine) as session:
            otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
            pending_row = session.exec(
                select(PendingRegistration).where(PendingRegistration.email == email)
            ).first()
            assert otp_row is not None
            assert pending_row is not None
            otp_lifetime = otp_row.expires_at - otp_row.created_at
            pending_lifetime = pending_row.expires_at - pending_row.created_at
            assert timedelta(minutes=4, seconds=50) <= otp_lifetime <= timedelta(
                minutes=5, seconds=10
            )
            assert timedelta(minutes=14, seconds=50) <= pending_lifetime <= timedelta(
                minutes=15, seconds=10
            )
    finally:
        _cleanup_email_records(email)


def test_email_otp_cooldown_blocks_immediate_retry(monkeypatch):
    email = f"cooldown-{uuid4().hex}@example.com"
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(auth, "send_otp_email", lambda recipient_email, otp: None)

    try:
        with TestClient(app) as client:
            first = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            second = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert first.status_code == 200
            assert second.status_code == 429
    finally:
        _cleanup_email_records(email)


def test_wrong_email_otp_increments_attempts_and_locks_after_three_tries(monkeypatch):
    email = f"lockout-{uuid4().hex}@example.com"
    sent_codes: list[str] = []
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(
        auth, "send_otp_email", lambda recipient_email, otp: sent_codes.append(otp)
    )

    try:
        with TestClient(app) as client:
            assert (
                client.post(
                    "/api/auth/register",
                    json={"email": email, "password": "password123"},
                ).status_code
                == 200
            )
            assert len(sent_codes) == 1
            real_code = sent_codes[0]
            wrong_code = "000000" if real_code != "000000" else "999999"

            for _ in range(3):
                bad = client.post(
                    "/api/auth/verify_otp",
                    json={"email": email, "otp_code": wrong_code},
                )
                assert bad.status_code == 400

            locked = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": real_code},
            )
            assert locked.status_code == 429

        with Session(engine) as session:
            otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
            created_user = session.exec(select(User).where(User.email == email)).first()
            assert otp_row is not None
            assert otp_row.attempts == 3
            assert otp_row.is_used is False
            assert created_user is None
    finally:
        _cleanup_email_records(email)


def test_expired_email_otp_is_rejected_and_user_not_created(monkeypatch):
    email = f"expired-{uuid4().hex}@example.com"
    sent_codes: list[str] = []
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(
        auth, "send_otp_email", lambda recipient_email, otp: sent_codes.append(otp)
    )

    try:
        with TestClient(app) as client:
            assert (
                client.post(
                    "/api/auth/register",
                    json={"email": email, "password": "password123"},
                ).status_code
                == 200
            )
            assert len(sent_codes) == 1

            with Session(engine) as session:
                otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
                assert otp_row is not None
                otp_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
                session.add(otp_row)
                session.commit()

            verify_response = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": sent_codes[0]},
            )
            assert verify_response.status_code == 400

        with Session(engine) as session:
            assert session.exec(select(User).where(User.email == email)).first() is None
    finally:
        _cleanup_email_records(email)


def test_two_concurrent_verify_otp_requests_create_only_one_user(monkeypatch):
    email = f"race-{uuid4().hex}@example.com"
    sent_codes: list[str] = []
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(
        auth, "send_otp_email", lambda recipient_email, otp: sent_codes.append(otp)
    )

    try:
        with TestClient(app) as client:
            assert (
                client.post(
                    "/api/auth/register",
                    json={"email": email, "password": "password123"},
                ).status_code
                == 200
            )
            assert len(sent_codes) == 1
            body = {"email": email, "otp_code": sent_codes[0]}

            barrier = Barrier(2)

            def verify_call():
                barrier.wait(timeout=5)
                return client.post("/api/auth/verify_otp", json=body)

            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(verify_call)
                second = workers.submit(verify_call)
                responses = [first.result(), second.result()]

        assert sorted(r.status_code for r in responses) == [200, 400]
        assert any(
            r.status_code == 400
            and r.json().get("detail") == "OTP has been already used request a new one"
            for r in responses
        )

        with Session(engine) as session:
            users = session.exec(select(User).where(User.email == email)).all()
            otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
            assert len(users) == 1
            assert otp_row is not None
            assert otp_row.is_used is True
    finally:
        _cleanup_email_records(email)


def test_email_otp_resend_after_cooldown_invalidates_previous_otp(monkeypatch):
    email = f"resend-{uuid4().hex}@example.com"
    sent_codes: list[str] = []
    codes = iter(["111111", "222222"])
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(auth, "generate_otp", lambda: next(codes))
    monkeypatch.setattr(
        auth, "send_otp_email", lambda recipient_email, otp: sent_codes.append(otp)
    )

    try:
        with TestClient(app) as client:
            first_res = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert first_res.status_code == 200
            assert sent_codes == ["111111"]

            with Session(engine) as session:
                otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
                assert otp_row is not None
                otp_row.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
                session.add(otp_row)
                session.commit()

            resend_res = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert resend_res.status_code == 200
            assert sent_codes == ["111111", "222222"]

            with Session(engine) as session:
                otps = session.exec(
                    select(OTP).where(OTP.email == email).order_by(col(OTP.id))
                ).all()
                pending_rows = session.exec(
                    select(PendingRegistration).where(
                        PendingRegistration.email == email
                    )
                ).all()
                assert len(otps) == 2
                assert otps[0].is_used is True
                assert otps[1].is_used is False
                assert len(pending_rows) == 1

            old_verify = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": sent_codes[0]},
            )
            assert old_verify.status_code == 400

            trimmed_verify = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": f"  {sent_codes[1]}  "},
            )
            assert trimmed_verify.status_code == 200

        with Session(engine) as session:
            assert session.exec(select(User).where(User.email == email)).first() is not None
            assert (
                session.exec(
                    select(PendingRegistration).where(
                        PendingRegistration.email == email
                    )
                ).first()
                is None
            )
    finally:
        _cleanup_email_records(email)


def test_email_delivery_failure_on_resend_preserves_pending_registration(monkeypatch):
    email = f"fail-resend-{uuid4().hex}@example.com"
    codes = iter(["123456", "654321"])
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(auth, "generate_otp", lambda: next(codes))
    monkeypatch.setattr(auth, "send_otp_email", lambda recipient_email, otp: None)

    def _fail_email(recipient_email: str, otp: str) -> None:
        raise RuntimeError("SMTP delivery unavailable")

    try:
        with TestClient(app) as client:
            first_res = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert first_res.status_code == 200

            with Session(engine) as session:
                otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
                assert otp_row is not None
                otp_row.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
                session.add(otp_row)
                session.commit()

            monkeypatch.setattr(auth, "send_otp_email", _fail_email)
            failed_resend = client.post(
                "/api/auth/register",
                json={"email": email, "password": "password123"},
            )
            assert failed_resend.status_code == 502

            with Session(engine) as session:
                otps = session.exec(select(OTP).where(OTP.email == email)).all()
                pending = session.exec(
                    select(PendingRegistration).where(
                        PendingRegistration.email == email
                    )
                ).first()
                assert len(otps) == 1
                assert otps[0].is_used is False
                assert pending is not None

            verify_original = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": "123456"},
            )
            assert verify_original.status_code == 200

        with Session(engine) as session:
            assert session.exec(select(User).where(User.email == email)).first() is not None
    finally:
        _cleanup_email_records(email)


def test_app_lifespan_prunes_stale_expired_records():
    uid = uuid4().hex
    stale_email = f"stale-{uid}@example.com"
    fresh_email = f"fresh-{uid}@example.com"
    stale_jti = f"stale-jti-{uid}"
    fresh_jti = f"fresh-jti-{uid}"
    now = datetime.now(timezone.utc)

    try:
        with Session(engine) as session:
            session.add(
                OTP(
                    email=stale_email,
                    otp_hash="stale-hash",
                    created_at=now - timedelta(hours=3),
                    expires_at=now - timedelta(hours=2),
                )
            )
            session.add(
                PendingRegistration(
                    email=stale_email,
                    hashed_password="hashed-password",
                    role="parent",
                    created_at=now - timedelta(hours=3),
                    expires_at=now - timedelta(hours=2),
                )
            )
            session.add(
                RevokedToken(
                    jti=stale_jti,
                    expires_at=now - timedelta(hours=2),
                )
            )
            session.add(
                OTP(
                    email=fresh_email,
                    otp_hash="fresh-hash",
                    created_at=now - timedelta(minutes=6),
                    expires_at=now - timedelta(seconds=10),
                )
            )
            session.add(
                RevokedToken(
                    jti=fresh_jti,
                    expires_at=now - timedelta(seconds=10),
                )
            )
            session.commit()

        with TestClient(app):
            pass

        with Session(engine) as session:
            assert session.exec(select(OTP).where(OTP.email == stale_email)).first() is None
            assert (
                session.exec(
                    select(PendingRegistration).where(
                        PendingRegistration.email == stale_email
                    )
                ).first()
                is None
            )
            assert (
                session.exec(
                    select(RevokedToken).where(RevokedToken.jti == stale_jti)
                ).first()
                is None
            )
            assert (
                session.exec(select(OTP).where(OTP.email == fresh_email)).first()
                is not None
            )
            assert (
                session.exec(
                    select(RevokedToken).where(RevokedToken.jti == fresh_jti)
                ).first()
                is not None
            )
    finally:
        _cleanup_email_records(stale_email)
        _cleanup_email_records(fresh_email)
        with Session(engine) as session:
            for token in session.exec(
                select(RevokedToken).where(col(RevokedToken.jti).in_([stale_jti, fresh_jti]))
            ).all():
                session.delete(token)
            session.commit()


def test_active_pending_registration_rejects_different_password_overwrite(monkeypatch):
    from app.models.rate_limit import RateLimitEvent
    from sqlmodel import delete

    suffix = uuid4().hex[:8]
    email = f"pending-hijack-{suffix}@example.com"
    test_ip = f"198.51.100.{int(suffix[:2], 16) % 200 + 10}"
    sent_codes: list[str] = []
    codes = iter(["111111", "222222"])
    monkeypatch.setattr(auth, "is_rate_limited", lambda _ip: False)
    monkeypatch.setattr(auth, "get_client_ip", lambda _req: test_ip)
    monkeypatch.setattr(auth, "generate_otp", lambda: next(codes))
    monkeypatch.setattr(
        auth, "send_otp_email", lambda recipient_email, otp: sent_codes.append(otp)
    )

    try:
        with TestClient(app) as client:
            first_res = client.post(
                "/api/auth/register",
                json={"email": email, "password": "OwnerPass1"},
            )
            assert first_res.status_code == 200
            assert sent_codes == ["111111"]

            with Session(engine) as session:
                otp_row = session.exec(select(OTP).where(OTP.email == email)).first()
                assert otp_row is not None
                otp_row.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
                session.add(otp_row)
                session.commit()

            hijack_res = client.post(
                "/api/auth/register",
                json={"email": email, "password": "AttackerPass9"},
            )
            assert hijack_res.status_code == 409
            assert sent_codes == ["111111"]

            owner_resend = client.post(
                "/api/auth/register",
                json={"email": email, "password": "OwnerPass1"},
            )
            assert owner_resend.status_code == 200
            assert sent_codes == ["111111", "222222"]

            verify_res = client.post(
                "/api/auth/verify_otp",
                json={"email": email, "otp_code": "222222"},
            )
            assert verify_res.status_code == 200

            attacker_login = client.post(
                "/api/auth/login",
                data={"username": email, "password": "AttackerPass9"},
            )
            assert attacker_login.status_code == 401

            owner_login = client.post(
                "/api/auth/login",
                data={"username": email, "password": "OwnerPass1"},
            )
            assert owner_login.status_code == 200
    finally:
        _cleanup_email_records(email)
        with Session(engine) as session:
            session.exec(
                delete(RateLimitEvent).where(
                    col(RateLimitEvent.ip_address).in_(
                        [
                            f"login-ip:{test_ip}",
                            f"login-fail:{test_ip}:{email}",
                            f"login-fail-ip:{test_ip}",
                            f"verify-email-ip:{test_ip}",
                            f"verify-email-fail-ip:{test_ip}",
                        ]
                    )
                )
            )
            session.commit()
