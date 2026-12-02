from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlmodel import Session, delete

from app.database import create_db_and_tables, engine
from app.main import app
from app.models.rate_limit import RateLimitEvent
from app.models.school import School
from app.models.user import User
from app.security import (
    ALGORITHM,
    SECRET_KEY,
    create_access_token,
    decode_access_token,
    hash_password,
    validate_password_strength,
)


def test_validate_password_strength_rules():
    assert validate_password_strength("StrongPass1") == "StrongPass1"

    for weak_password in ("abc123", "onlyletters", "12345678"):
        with pytest.raises(ValueError):
            validate_password_strength(weak_password)


def test_register_and_admin_creation_reject_weak_passwords():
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
        with TestClient(app) as client:
            for weak_password in ("short1", "allletters", "12345678"):
                reg_res = client.post(
                    "/api/auth/register",
                    headers={"X-Forwarded-For": test_ip},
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

    invalid_tokens = [
        jwt.encode({"sub": admin_email, "jti": "id-1", "token_type": "access"}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "token_type": "access"}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": admin_email, "exp": future, "jti": "id-2", "token_type": "refresh"}, SECRET_KEY, algorithm=ALGORITHM),
        jwt.encode({"sub": "", "exp": future, "jti": "id-3", "token_type": "access"}, SECRET_KEY, algorithm=ALGORITHM),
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
