from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlmodel import Session, col, delete

from app.database import create_db_and_tables, engine
from app.main import app
from app.models.rate_limit import RateLimitEvent
from app.models.revoked_token import RevokedToken
from app.models.school import School
from app.models.user import User
from app.rate_limiter import LOGIN_FAIL_LIMIT, VERIFY_FAIL_IP_LIMIT
from app.routes import auth as auth_routes
from app.security import (
    ALGORITHM,
    JWT_AUDIENCE,
    JWT_ISSUER,
    SECRET_KEY,
    create_access_token,
    decode_access_token,
    hash_password,
    validate_password_strength,
)


def test_validate_password_strength_rules():
    assert validate_password_strength("StrongPass1") == "StrongPass1"

    for weak_password in ("abc123", "onlyletters", "12345678", "a1" * 37):
        with pytest.raises(ValueError):
            validate_password_strength(weak_password)


def test_register_and_admin_creation_reject_weak_passwords(monkeypatch):
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    school_id: int | None = None
    user_ids: list[int] = []

    with Session(engine) as session:
        school = School(name=f"Password Policy School {suffix}")
        session.add(school)
        session.commit()
        session.refresh(school)
        assert school.id is not None
        school_id = school.id

        admin = User(
            email=f"policy-admin-{suffix}@example.com",
            hashed_password=hash_password("StrongPass1"),
            role="admin",
            school_id=school_id,
        )
        session.add(admin)
        session.commit()
        session.refresh(admin)
        assert admin.id is not None
        user_ids.append(admin.id)

        admin_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': admin.email, 'role': 'admin'})}"
        }

    try:
        test_ip = f"198.51.100.{int(suffix[:2], 16) % 200 + 10}"
        monkeypatch.setattr(auth_routes, "get_client_ip", lambda _req: test_ip)
        with TestClient(app) as client:
            for weak_password in ("short1", "allletters", "12345678"):
                reg_res = client.post(
                    "/api/auth/register",
                    json={
                        "email": f"weak-{suffix}@example.com",
                        "password": weak_password,
                    },
                )
                assert reg_res.status_code == 400

                admin_res = client.post(
                    "/api/auth/admins",
                    headers=admin_headers,
                    json={
                        "email": f"weak-admin-{suffix}@example.com",
                        "password": weak_password,
                    },
                )
                assert admin_res.status_code == 400

            valid_admin_email = f"valid-admin-{suffix}@example.com"
            ok_admin_res = client.post(
                "/api/auth/admins",
                headers=admin_headers,
                json={"email": valid_admin_email, "password": "ValidPass1"},
            )
            assert ok_admin_res.status_code == 200
            created_id = ok_admin_res.json()["id"]
            user_ids.append(created_id)
    finally:
        with Session(engine) as session:
            session.exec(
                delete(RateLimitEvent).where(RateLimitEvent.ip_address == test_ip)
            )
            for uid in user_ids:
                user = session.get(User, uid)
                if user is not None:
                    session.delete(user)
            session.flush()
            if school_id is not None:
                school = session.get(School, school_id)
                if school is not None:
                    session.delete(school)
            session.commit()


def test_jwt_validation_requires_access_claims_and_jti():
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    school_id: int | None = None
    admin_id: int | None = None
    admin_email = f"jwt-admin-{suffix}@example.com"

    with Session(engine) as session:
        school = School(name=f"JWT Hardening School {suffix}")
        session.add(school)
        session.commit()
        session.refresh(school)
        assert school.id is not None
        school_id = school.id

        admin = User(
            email=admin_email,
            hashed_password=hash_password("StrongPass1"),
            role="admin",
            school_id=school_id,
        )
        session.add(admin)
        session.commit()
        session.refresh(admin)
        assert admin.id is not None
        admin_id = admin.id

    now = datetime.now(timezone.utc)
    future = now + timedelta(minutes=30)
    past = now - timedelta(minutes=5)

    invalid_tokens = [
        jwt.encode({"sub": admin_email, "jti": "id-1", "token_type": "access", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "token_type": "access", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-2", "token_type": "refresh", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": "", "exp": future, "jti": "id-3", "token_type": "access", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": past, "jti": "id-4", "token_type": "access", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-5", "token_type": "access", "iss": JWT_ISSUER, "aud": JWT_AUDIENCE}, "wrong-secret-key-for-tampered-jwt-check", algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-6", "token_type": "access"}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-7", "token_type": "access", "iss": "wrong-issuer", "aud": JWT_AUDIENCE}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-8", "token_type": "access", "iss": JWT_ISSUER, "aud": "wrong-audience"}, SECRET_KEY, algorithm=ALGORITHM),
        "not.a.valid.jwt",
    ]

    try:
        with TestClient(app) as client:
            for bad_token in invalid_tokens:
                res = client.get(
                    "/api/students/",
                    headers={"Authorization": f"Bearer {bad_token}"},
                )
                assert res.status_code == 401

            login_res = client.post(
                "/api/auth/login",
                data={"username": admin_email, "password": "StrongPass1"},
            )
            assert login_res.status_code == 200
            token = login_res.json()["access_token"]
            claims = decode_access_token(token)
            assert claims["sub"] == admin_email
            assert claims["role"] == "admin"
            assert claims["user_id"] == admin_id
            assert claims["token_type"] == "access"
            assert claims["iss"] == JWT_ISSUER
            assert claims["aud"] == JWT_AUDIENCE
            assert isinstance(claims["jti"], str) and len(claims["jti"]) > 0
            assert "iat" in claims and "exp" in claims

            ok_res = client.get(
                "/api/students/",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert ok_res.status_code == 200
    finally:
        with Session(engine) as session:
            if admin_id is not None:
                user = session.get(User, admin_id)
                if user is not None:
                    session.delete(user)
                session.flush()
            if school_id is not None:
                school = session.get(School, school_id)
                if school is not None:
                    session.delete(school)
            session.commit()


def test_me_and_logout_revoke_token_and_block_deleted_user():
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    school_id: int | None = None
    admin_id: int | None = None
    admin_email = f"logout-admin-{suffix}@example.com"
    revoked_jtis: list[str] = []

    with Session(engine) as session:
        school = School(name=f"Session Logout School {suffix}")
        session.add(school)
        session.commit()
        session.refresh(school)
        assert school.id is not None
        school_id = school.id

        admin = User(
            email=admin_email,
            hashed_password=hash_password("StrongPass1"),
            role="admin",
            school_id=school_id,
        )
        session.add(admin)
        session.commit()
        session.refresh(admin)
        assert admin.id is not None
        admin_id = admin.id

    try:
        with TestClient(app) as client:
            login1 = client.post(
                "/api/auth/login",
                data={"username": admin_email, "password": "StrongPass1"},
            )
            assert login1.status_code == 200
            token1 = login1.json()["access_token"]
            jti1 = decode_access_token(token1)["jti"]
            revoked_jtis.append(jti1)
            headers1 = {"Authorization": f"Bearer {token1}"}

            me_res = client.get("/api/auth/me", headers=headers1)
            assert me_res.status_code == 200
            me_body = me_res.json()
            assert me_body["id"] == admin_id
            assert me_body["email"] == admin_email
            assert me_body["role"] == "admin"
            assert me_body["school_id"] == school_id
            assert "hashed_password" not in me_body

            logout_res = client.post("/api/auth/logout", headers=headers1)
            assert logout_res.status_code == 200

            assert client.get("/api/auth/me", headers=headers1).status_code == 401
            assert client.get("/api/students/", headers=headers1).status_code == 401
            assert client.post("/api/auth/logout", headers=headers1).status_code == 401

            login2 = client.post(
                "/api/auth/login",
                data={"username": admin_email, "password": "StrongPass1"},
            )
            assert login2.status_code == 200
            token2 = login2.json()["access_token"]
            assert decode_access_token(token2)["jti"] != jti1
            headers2 = {"Authorization": f"Bearer {token2}"}
            assert client.get("/api/auth/me", headers=headers2).status_code == 200

            with Session(engine) as session:
                saved_admin = session.get(User, admin_id)
                if saved_admin is not None:
                    session.delete(saved_admin)
                    session.commit()
                admin_id = None

            assert client.get("/api/auth/me", headers=headers2).status_code == 401
    finally:
        with Session(engine) as session:
            if revoked_jtis:
                session.exec(
                    delete(RevokedToken).where(col(RevokedToken.jti).in_(revoked_jtis))
                )
            if admin_id is not None:
                user = session.get(User, admin_id)
                if user is not None:
                    session.delete(user)
                session.flush()
            if school_id is not None:
                school = session.get(School, school_id)
                if school is not None:
                    session.delete(school)
            session.commit()


def test_login_rate_limits_failed_attempts_and_runs_timing_guard(monkeypatch):
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    test_ip = f"198.51.100.{int(suffix[:2], 16) % 200 + 10}"
    email = f"ratelimit-login-{suffix}@example.com"
    monkeypatch.setattr(auth_routes, "get_client_ip", lambda _req: test_ip)

    school_id: int | None = None
    user_id: int | None = None
    verify_calls = {"count": 0}
    real_verify = auth_routes.verify_password

    def counted_verify(plain: str, hashed: str) -> bool:
        verify_calls["count"] += 1
        return real_verify(plain, hashed)

    monkeypatch.setattr(auth_routes, "verify_password", counted_verify)

    with Session(engine) as session:
        school = School(name=f"Login Rate Limit School {suffix}")
        session.add(school)
        session.flush()
        assert school.id is not None
        school_id = school.id

        user = User(
            email=email,
            hashed_password=hash_password("StrongPass1"),
            role="admin",
            school_id=school_id,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.id is not None
        user_id = user.id

    missing_email = f"missing-{suffix}@example.com"
    other_ip = f"198.51.100.{(int(suffix[:2], 16) + 50) % 200 + 10}"
    try:
        with TestClient(app) as client:
            unknown_res = client.post(
                "/api/auth/login",
                data={"username": missing_email, "password": "WrongPassword1"},
            )
            assert unknown_res.status_code == 401
            assert verify_calls["count"] == 1

            for _ in range(LOGIN_FAIL_LIMIT):
                fail_res = client.post(
                    "/api/auth/login",
                    data={"username": email, "password": "WrongPassword1"},
                )
                assert fail_res.status_code == 401

            locked_res = client.post(
                "/api/auth/login",
                data={"username": email, "password": "StrongPass1"},
            )
            assert locked_res.status_code == 429

            monkeypatch.setattr(auth_routes, "get_client_ip", lambda _req: other_ip)
            other_ip_res = client.post(
                "/api/auth/login",
                data={"username": email, "password": "StrongPass1"},
            )
            assert other_ip_res.status_code == 200

            oversized_login = client.post(
                "/api/auth/login",
                data={"username": email, "password": "LongPass1" + "a" * 70},
            )
            assert oversized_login.status_code == 401
    finally:
        with Session(engine) as session:
            session.exec(
                delete(RateLimitEvent).where(
                    col(RateLimitEvent.ip_address).in_(
                        [
                            f"login-ip:{test_ip}",
                            f"login-ip:{other_ip}",
                            f"login-fail:{test_ip}:{email}",
                            f"login-fail:{test_ip}:{missing_email}",
                            f"login-fail:{other_ip}:{email}",
                            f"login-fail-ip:{test_ip}",
                            f"login-fail-ip:{other_ip}",
                        ]
                    )
                )
            )
            if user_id is not None:
                saved_user = session.get(User, user_id)
                if saved_user is not None:
                    session.delete(saved_user)
                session.flush()
            if school_id is not None:
                saved_school = session.get(School, school_id)
                if saved_school is not None:
                    session.delete(saved_school)
            session.commit()


def test_verify_otp_and_phone_verify_otp_rate_limit_failures(monkeypatch):
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    test_ip = f"203.0.113.{int(suffix[:2], 16) % 200 + 10}"
    monkeypatch.setattr(auth_routes, "get_client_ip", lambda _req: test_ip)

    school_id: int | None = None
    user_id: int | None = None
    email = f"verify-limit-{suffix}@example.com"

    with Session(engine) as session:
        school = School(name=f"Verify Limit School {suffix}")
        session.add(school)
        session.flush()
        assert school.id is not None
        school_id = school.id

        user = User(
            email=email,
            hashed_password=hash_password("StrongPass1"),
            role="parent",
            school_id=school_id,
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.id is not None
        user_id = user.id

        parent_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': user.email, 'role': 'parent'})}"
        }

    try:
        with TestClient(app) as client:
            for i in range(VERIFY_FAIL_IP_LIMIT):
                res = client.post(
                    "/api/auth/verify_otp",
                    json={"email": f"nobody-{i}-{suffix}@example.com", "otp_code": "123456"},
                )
                assert res.status_code == 404

            blocked_email_verify = client.post(
                "/api/auth/verify_otp",
                json={"email": f"nobody-last-{suffix}@example.com", "otp_code": "123456"},
            )
            assert blocked_email_verify.status_code == 429

            for i in range(VERIFY_FAIL_IP_LIMIT):
                res = client.post(
                    "/api/auth/phone/verify-otp",
                    headers=parent_headers,
                    json={"phone": f"+9198{int(suffix[:6], 16) % 1000000:06d}{i:02d}", "otp_code": "123456"},
                )
                assert res.status_code == 404

            blocked_phone_verify = client.post(
                "/api/auth/phone/verify-otp",
                headers=parent_headers,
                json={"phone": "+919876543299", "otp_code": "123456"},
            )
            assert blocked_phone_verify.status_code == 429
    finally:
        with Session(engine) as session:
            session.exec(
                delete(RateLimitEvent).where(
                    col(RateLimitEvent.ip_address).in_(
                        [
                            f"verify-email-ip:{test_ip}",
                            f"verify-email-fail-ip:{test_ip}",
                            f"verify-phone-ip:{test_ip}",
                            f"verify-phone-fail-ip:{test_ip}",
                        ]
                    )
                )
            )
            if user_id is not None:
                saved_user = session.get(User, user_id)
                if saved_user is not None:
                    session.delete(saved_user)
                session.flush()
            if school_id is not None:
                saved_school = session.get(School, school_id)
                if saved_school is not None:
                    session.delete(saved_school)
            session.commit()
