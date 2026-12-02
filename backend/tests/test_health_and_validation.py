from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlmodel import Session, select

from app.database import create_db_and_tables, engine, get_session
from app.main import app
from app.models.email_otp import OTP
from app.models.fee import AssignFeesPayload, FeeCreate, FeeUpdate
from app.models.pending_registration import PendingRegistration
from app.models.phone_otp import PhoneOTP
from app.models.school import School
from app.models.user import User
from app.security import create_access_token, hash_password
from scripts.cleanup_expired_otps import cleanup_expired_records


def test_health_check_reports_database_ready():
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["service"] == "FeeEase API"
    assert "checked_at" in body


def test_health_check_returns_503_when_database_fails():
    class FailingSession:
        def execute(self, _statement):
            raise RuntimeError("DB down")

    def override_session():
        yield FailingSession()

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            response = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_session, None)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "error"
    assert body["database"] == "unavailable"


def test_fee_payloads_reject_zero_or_negative_amounts():
    with pytest.raises(ValidationError):
        FeeCreate(
            student_id=1,
            fee_amount=0,
            month="April",
            academic_year=2026,
            fee_type="tuition",
        )

    with pytest.raises(ValidationError):
        FeeCreate(
            student_id=1,
            fee_amount=-500,
            month="April",
            academic_year=2026,
            fee_type="tuition",
        )

    with pytest.raises(ValidationError):
        FeeUpdate(fee_amount=0)

    optional_update = FeeUpdate(fee_amount=None, fee_status="paid")
    assert optional_update.fee_amount is None

    with pytest.raises(ValidationError):
        AssignFeesPayload(
            target_class="5A",
            target_month="April",
            assign_fees=0,
            academic_year=2026,
        )

    create_db_and_tables()
    with Session(engine) as session:
        existing_admin = session.exec(
            select(User).where(User.email == "fee-validation-admin@example.com")
        ).first()
        if existing_admin is not None:
            existing_school_id = existing_admin.school_id
            session.delete(existing_admin)
            session.flush()
            if existing_school_id is not None:
                existing_school = session.get(School, existing_school_id)
                if existing_school is not None:
                    session.delete(existing_school)
            session.commit()

        school = School(name="Validation Test School")
        session.add(school)
        session.commit()
        session.refresh(school)

        admin = User(
            email="fee-validation-admin@example.com",
            hashed_password=hash_password("password123"),
            role="admin",
            school_id=school.id,
        )
        session.add(admin)
        session.commit()
        session.refresh(admin)

        admin_id = admin.id
        school_id = school.id
        token = create_access_token({"sub": admin.email, "role": admin.role})
        try:
            with TestClient(app) as client:
                headers = {"Authorization": f"Bearer {token}"}
                create_res = client.post(
                    "/api/fees/",
                    json={
                        "student_id": 1,
                        "fee_amount": 0,
                        "month": "April",
                        "academic_year": 2026,
                        "fee_type": "tuition",
                    },
                    headers=headers,
                )
                patch_res = client.patch(
                    "/api/fees/1",
                    json={"fee_amount": -10},
                    headers=headers,
                )
                assign_res = client.post(
                    "/api/fees/assign",
                    json={
                        "target_class": "5A",
                        "target_month": "April",
                        "assign_fees": -1,
                        "academic_year": 2026,
                    },
                    headers=headers,
                )

            assert create_res.status_code == 422
            assert patch_res.status_code == 422
            assert assign_res.status_code == 422
        finally:
            saved_admin = session.get(User, admin_id)
            if saved_admin is not None:
                session.delete(saved_admin)
                session.flush()
            saved_school = session.get(School, school_id)
            if saved_school is not None:
                session.delete(saved_school)
            session.commit()


def test_cleanup_expired_otps_deletes_used_and_unused_expired_records():
    create_db_and_tables()
    now = datetime.now(timezone.utc)
    expired_at = now - timedelta(minutes=10)
    active_at = now + timedelta(minutes=10)

    with Session(engine) as session:
        user = User(
            email="cleanup-test-user@example.com",
            hashed_password=hash_password("password123"),
            role="parent",
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        assert user.id is not None

        expired_used_email = OTP(
            email="cleanup-used@example.com",
            otp_hash="hash-1",
            expires_at=expired_at,
            is_used=True,
            created_at=expired_at - timedelta(minutes=5),
        )
        expired_unused_email = OTP(
            email="cleanup-unused@example.com",
            otp_hash="hash-2",
            expires_at=expired_at,
            is_used=False,
            created_at=expired_at - timedelta(minutes=5),
        )
        active_email = OTP(
            email="cleanup-active@example.com",
            otp_hash="hash-3",
            expires_at=active_at,
            is_used=False,
            created_at=now,
        )

        expired_used_phone = PhoneOTP(
            user_id=user.id,
            phone="+923001112201",
            otp_hash="hash-4",
            expires_at=expired_at,
            is_used=True,
        )
        expired_unused_phone = PhoneOTP(
            user_id=user.id,
            phone="+923001112202",
            otp_hash="hash-5",
            expires_at=expired_at,
            is_used=False,
        )
        active_phone = PhoneOTP(
            user_id=user.id,
            phone="+923001112203",
            otp_hash="hash-6",
            expires_at=active_at,
            is_used=False,
        )

        expired_pending = PendingRegistration(
            email="cleanup-expired-pending@example.com",
            hashed_password=hash_password("password123"),
            expires_at=expired_at,
        )
        active_pending = PendingRegistration(
            email="cleanup-active-pending@example.com",
            hashed_password=hash_password("password123"),
            expires_at=active_at,
        )

        session.add_all(
            [
                expired_used_email,
                expired_unused_email,
                active_email,
                expired_used_phone,
                expired_unused_phone,
                active_phone,
                expired_pending,
                active_pending,
            ]
        )
        session.commit()
        for row in (
            expired_used_email,
            expired_unused_email,
            active_email,
            expired_used_phone,
            expired_unused_phone,
            active_phone,
            expired_pending,
            active_pending,
        ):
            session.refresh(row)

        expired_used_email_id = expired_used_email.id
        expired_unused_email_id = expired_unused_email.id
        active_email_id = active_email.id
        expired_used_phone_id = expired_used_phone.id
        expired_unused_phone_id = expired_unused_phone.id
        active_phone_id = active_phone.id
        expired_pending_id = expired_pending.id
        active_pending_id = active_pending.id
        test_user_id = user.id

        try:
            counts = cleanup_expired_records(session, now=now)
            session.expire_all()
            assert counts["email_otp"] >= 2
            assert counts["phone_otp"] >= 2
            assert counts["pending_registration"] >= 1

            assert session.get(OTP, expired_used_email_id) is None
            assert session.get(OTP, expired_unused_email_id) is None
            assert session.get(OTP, active_email_id) is not None

            assert session.get(PhoneOTP, expired_used_phone_id) is None
            assert session.get(PhoneOTP, expired_unused_phone_id) is None
            assert session.get(PhoneOTP, active_phone_id) is not None

            assert session.get(PendingRegistration, expired_pending_id) is None
            assert session.get(PendingRegistration, active_pending_id) is not None
        finally:
            for model, row_id in (
                (OTP, active_email_id),
                (PhoneOTP, active_phone_id),
                (PendingRegistration, active_pending_id),
            ):
                existing = session.get(model, row_id)
                if existing is not None:
                    session.delete(existing)
            existing_user = session.get(User, test_user_id)
            if existing_user is not None:
                session.delete(existing_user)
            session.commit()
