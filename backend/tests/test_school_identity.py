from datetime import timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.database import engine
from app.main import app
from app.models.school import School
from app.models.user import User
from app.security import create_access_token, hash_password


def test_new_school_is_active_by_default():
    assert School.model_fields["is_active"].default is True


def test_new_school_creation_time_is_timezone_aware_utc():
    created_at_factory = School.model_fields["created_at"].default_factory
    assert created_at_factory is not None
    created_at = created_at_factory()

    assert created_at.tzinfo is not None
    assert created_at.utcoffset() == timezone.utc.utcoffset(None)


def test_school_identity_fields_are_required_and_timezone_aware():
    columns = School.__table__.columns

    assert columns["is_active"].nullable is False
    assert columns["created_at"].nullable is False
    assert columns["created_at"].type.timezone is True


def test_inactive_school_blocks_login_and_authenticated_requests():
    suffix = uuid4().hex
    admin_email = f"inactive-admin-{suffix}@example.com"
    unlinked_email = f"unlinked-{suffix}@example.com"
    school_id = None
    admin_id = None
    unlinked_id = None

    with Session(engine) as session:
        school = School(name=f"Inactive School {suffix}", is_active=False)
        session.add(school)
        session.commit()
        session.refresh(school)
        assert school.id is not None
        school_id = school.id

        admin = User(
            email=admin_email,
            hashed_password=hash_password("Password123"),
            role="admin",
            school_id=school_id,
        )
        unlinked = User(
            email=unlinked_email,
            hashed_password=hash_password("Password123"),
            role="parent",
            school_id=None,
        )
        session.add_all([admin, unlinked])
        session.commit()
        session.refresh(admin)
        session.refresh(unlinked)
        admin_id = admin.id
        unlinked_id = unlinked.id

    admin_token = create_access_token({"sub": admin_email, "role": "admin"})
    unlinked_token = create_access_token({"sub": unlinked_email, "role": "parent"})

    try:
        with TestClient(app) as client:
            login_resp = client.post(
                "/api/auth/login",
                data={"username": admin_email, "password": "Password123"},
            )
            assert login_resp.status_code == 403

            students_resp = client.get(
                "/api/students/",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert students_resp.status_code == 403

            unlinked_login = client.post(
                "/api/auth/login",
                data={"username": unlinked_email, "password": "Password123"},
            )
            assert unlinked_login.status_code == 200

            unlinked_students = client.get(
                "/api/students/",
                headers={"Authorization": f"Bearer {unlinked_token}"},
            )
            assert unlinked_students.status_code == 200
            assert unlinked_students.json()["total"] == 0
            assert unlinked_students.json()["data"] == []
    finally:
        with Session(engine) as session:
            for uid in (admin_id, unlinked_id):
                if uid is not None:
                    u = session.get(User, uid)
                    if u is not None:
                        session.delete(u)
            session.flush()
            if school_id is not None:
                s = session.get(School, school_id)
                if s is not None:
                    session.delete(s)
            session.commit()
