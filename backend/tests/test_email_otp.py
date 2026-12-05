from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

from app.database import engine
from app.main import app
from app.models.email_otp import OTP
from app.models.pending_registration import PendingRegistration
from app.models.user import User
from app.routes import auth
from fastapi.testclient import TestClient
from sqlmodel import Session, select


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
