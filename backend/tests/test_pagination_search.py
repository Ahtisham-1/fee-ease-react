from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.database import create_db_and_tables, engine
from app.main import app
from app.models.fee import FeeObligation
from app.models.parent import ParentBlueprint
from app.models.payment import Payment
from app.models.school import School
from app.models.student import StudentBlueprint
from app.models.user import User
from app.security import create_access_token, hash_password


def _unique_phone(seed: int) -> str:
    return f"+92301{seed % 10_000_000:07d}"


def test_pagination_search_and_filters_respect_school_and_parent_scope():
    create_db_and_tables()
    suffix = uuid4().hex[:8]
    base_seed = int(suffix, 16)

    school_a_id: int | None = None
    school_b_id: int | None = None
    user_ids: list[int] = []
    parent_ids: list[int] = []
    student_ids: list[int] = []
    fee_ids: list[int] = []
    payment_ids: list[int] = []

    with Session(engine) as session:
        school_a = School(name=f"Pagination School A {suffix}")
        school_b = School(name=f"Pagination School B {suffix}")
        session.add_all([school_a, school_b])
        session.commit()
        session.refresh(school_a)
        session.refresh(school_b)
        assert school_a.id is not None and school_b.id is not None
        school_a_id = school_a.id
        school_b_id = school_b.id

        parent_a1 = ParentBlueprint(
            name=f"Amina Khan {suffix}",
            phone=_unique_phone(base_seed + 1),
            school_id=school_a_id,
        )
        parent_a2 = ParentBlueprint(
            name=f"Bilal Ahmed {suffix}",
            phone=_unique_phone(base_seed + 2),
            school_id=school_a_id,
        )
        parent_a3 = ParentBlueprint(
            name=f"Zara Raza {suffix}",
            phone=_unique_phone(base_seed + 3),
            school_id=school_a_id,
        )
        parent_b = ParentBlueprint(
            name=f"Amina Other School {suffix}",
            phone=_unique_phone(base_seed + 4),
            school_id=school_b_id,
        )
        session.add_all([parent_a1, parent_a2, parent_a3, parent_b])
        session.commit()
        for parent in (parent_a1, parent_a2, parent_a3, parent_b):
            session.refresh(parent)
            assert parent.id is not None
            parent_ids.append(parent.id)

        student_a1 = StudentBlueprint(
            parent_id=parent_a1.id,
            student_name=f"Ali One {suffix}",
            phone=parent_a1.phone,
            grade="4",
            tuition_fee=2000,
            school_id=school_a_id,
        )
        student_a2 = StudentBlueprint(
            parent_id=parent_a1.id,
            student_name=f"Sara Two {suffix}",
            phone=parent_a1.phone,
            grade="6",
            tuition_fee=2200,
            school_id=school_a_id,
        )
        student_a3 = StudentBlueprint(
            parent_id=parent_a2.id,
            student_name=f"Ali Three {suffix}",
            phone=parent_a2.phone,
            grade="5",
            tuition_fee=2500,
            school_id=school_a_id,
        )
        student_b = StudentBlueprint(
            parent_id=parent_b.id,
            student_name=f"Ali Outside {suffix}",
            phone=parent_b.phone,
            grade="5",
            tuition_fee=3000,
            school_id=school_b_id,
        )
        session.add_all([student_a1, student_a2, student_a3, student_b])
        session.commit()
        for student in (student_a1, student_a2, student_a3, student_b):
            session.refresh(student)
            assert student.id is not None
            student_ids.append(student.id)

        fee_a1_paid = FeeObligation(
            student_id=student_a1.id,
            school_id=school_a_id,
            fee_amount=2000,
            month="April",
            academic_year=2026,
            fee_type="tuition",
            fee_status="paid",
        )
        fee_a2_pending = FeeObligation(
            student_id=student_a2.id,
            school_id=school_a_id,
            fee_amount=2200,
            month="April",
            academic_year=2026,
            fee_type="tuition",
            fee_status="pending",
        )
        fee_a3_pending_may = FeeObligation(
            student_id=student_a3.id,
            school_id=school_a_id,
            fee_amount=2500,
            month="May",
            academic_year=2026,
            fee_type="tuition",
            fee_status="pending",
        )
        fee_b_paid = FeeObligation(
            student_id=student_b.id,
            school_id=school_b_id,
            fee_amount=3000,
            month="April",
            academic_year=2026,
            fee_type="tuition",
            fee_status="paid",
        )
        session.add_all([fee_a1_paid, fee_a2_pending, fee_a3_pending_may, fee_b_paid])
        session.commit()
        for fee in (fee_a1_paid, fee_a2_pending, fee_a3_pending_may, fee_b_paid):
            session.refresh(fee)
            assert fee.id is not None
            fee_ids.append(fee.id)

        pay_a1_success = Payment(
            amount=2000,
            date_time=datetime(2026, 4, 5, tzinfo=timezone.utc),
            fee_id=fee_a1_paid.id,
            student_id=student_a1.id,
            school_id=school_a_id,
            status="SUCCESS",
        )
        pay_a2_pending = Payment(
            amount=500,
            date_time=datetime(2026, 4, 6, tzinfo=timezone.utc),
            fee_id=fee_a2_pending.id,
            student_id=student_a2.id,
            school_id=school_a_id,
            status="PENDING",
        )
        pay_a3_failed = Payment(
            amount=1000,
            date_time=datetime(2026, 5, 1, tzinfo=timezone.utc),
            fee_id=fee_a3_pending_may.id,
            student_id=student_a3.id,
            school_id=school_a_id,
            status="FAILED",
        )
        pay_b_success = Payment(
            amount=3000,
            date_time=datetime(2026, 4, 7, tzinfo=timezone.utc),
            fee_id=fee_b_paid.id,
            student_id=student_b.id,
            school_id=school_b_id,
            status="SUCCESS",
        )
        session.add_all([pay_a1_success, pay_a2_pending, pay_a3_failed, pay_b_success])
        session.commit()
        for pay in (pay_a1_success, pay_a2_pending, pay_a3_failed, pay_b_success):
            session.refresh(pay)
            assert pay.id is not None
            payment_ids.append(pay.id)

        admin_a = User(
            email=f"page-admin-{suffix}@example.com",
            hashed_password=hash_password("password123"),
            role="admin",
            school_id=school_a_id,
        )
        parent_user_a1 = User(
            email=f"page-parent-{suffix}@example.com",
            hashed_password=hash_password("password123"),
            role="parent",
            parent_id=parent_a1.id,
            school_id=school_a_id,
        )
        session.add_all([admin_a, parent_user_a1])
        session.commit()
        for user in (admin_a, parent_user_a1):
            session.refresh(user)
            assert user.id is not None
            user_ids.append(user.id)

        admin_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': admin_a.email, 'role': 'admin'})}"
        }
        parent_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': parent_user_a1.email, 'role': 'parent'})}"
        }

    try:
        with TestClient(app) as client:
            # 1. Parent list pagination metadata & slices (3 parents in School A)
            page1 = client.get("/api/parents/?page=1&limit=2", headers=admin_headers)
            assert page1.status_code == 200
            body1 = page1.json()
            assert body1["total"] == 3
            assert body1["page"] == 1
            assert body1["limit"] == 2
            assert len(body1["data"]) == 2

            page2 = client.get("/api/parents/?page=2&limit=2", headers=admin_headers)
            assert page2.status_code == 200
            body2 = page2.json()
            assert body2["total"] == 3
            assert body2["page"] == 2
            assert len(body2["data"]) == 1
            assert body1["data"][0]["id"] != body2["data"][0]["id"]

            page3 = client.get("/api/parents/?page=3&limit=2", headers=admin_headers)
            assert page3.status_code == 200
            assert page3.json()["total"] == 3
            assert page3.json()["data"] == []

            # 2. Search parents by name (case-insensitive) and phone
            search_name = client.get(
                "/api/parents/?search=amina", headers=admin_headers
            )
            assert search_name.status_code == 200
            assert search_name.json()["total"] == 1
            assert search_name.json()["data"][0]["school_id"] == school_a_id

            search_phone = client.get(
                f"/api/parents/?search={_unique_phone(base_seed + 3)[-5:]}",
                headers=admin_headers,
            )
            assert search_phone.status_code == 200
            assert search_phone.json()["total"] == 1
            assert "Zara Raza" in search_phone.json()["data"][0]["name"]

            # 3. Student search & parent-scoped pagination
            admin_students = client.get(
                "/api/students/?search=ali&page=1&limit=1", headers=admin_headers
            )
            assert admin_students.status_code == 200
            assert admin_students.json()["total"] == 2
            assert len(admin_students.json()["data"]) == 1

            parent_students = client.get(
                "/api/students/?search=ali", headers=parent_headers
            )
            assert parent_students.status_code == 200
            assert parent_students.json()["total"] == 1
            assert parent_students.json()["data"][0]["student_name"].startswith("Ali One")

            # 4. Fees pagination + month / fee_status filters
            april_pending = client.get(
                "/api/fees/?month=april&fee_status=pending", headers=admin_headers
            )
            assert april_pending.status_code == 200
            assert april_pending.json()["total"] == 1
            assert april_pending.json()["data"][0]["month"] == "April"
            assert april_pending.json()["data"][0]["fee_status"] == "pending"

            parent_fees = client.get(
                "/api/fees/?page=1&limit=1", headers=parent_headers
            )
            assert parent_fees.status_code == 200
            assert parent_fees.json()["total"] == 2
            assert len(parent_fees.json()["data"]) == 1

            invalid_status = client.get(
                "/api/fees/?fee_status=unknown", headers=admin_headers
            )
            assert invalid_status.status_code == 422

            # 5. Payments pagination + status filter
            success_payments = client.get(
                "/api/payments/?status=success", headers=admin_headers
            )
            assert success_payments.status_code == 200
            assert success_payments.json()["total"] == 1
            assert success_payments.json()["data"][0]["school_id"] == school_a_id

            parent_payments = client.get("/api/payments/", headers=parent_headers)
            assert parent_payments.status_code == 200
            assert parent_payments.json()["total"] == 2

            # 6. Validation on query params
            assert client.get("/api/parents/?page=0", headers=admin_headers).status_code == 422
            assert client.get("/api/students/?limit=101", headers=admin_headers).status_code == 422
    finally:
        with Session(engine) as session:
            for model, ids in (
                (Payment, payment_ids),
                (FeeObligation, fee_ids),
                (User, user_ids),
                (StudentBlueprint, student_ids),
                (ParentBlueprint, parent_ids),
            ):
                for row_id in ids:
                    row = session.get(model, row_id)
                    if row is not None:
                        session.delete(row)
                session.flush()
            for sid in (school_a_id, school_b_id):
                if sid is not None:
                    school = session.get(School, sid)
                    if school is not None:
                        session.delete(school)
            session.commit()
