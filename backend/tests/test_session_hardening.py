from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, delete

from app.database import create_db_and_tables, engine
from app.main import app
from app.models.rate_limit import RateLimitEvent
from app.models.school import School
from app.models.user import User
from app.security import (
    create_access_token,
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
