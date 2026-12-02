from datetime import datetime, timezone

from app.database import engine
from app.models.email_otp import OTP
from app.models.pending_registration import PendingRegistration
from app.models.phone_otp import PhoneOTP
from sqlmodel import Session, SQLModel, delete


def cleanup_expired_records(
    session: Session, now: datetime | None = None
) -> dict[str, int]:
    """Delete expired OTP and pending registration records."""
    cutoff = now or datetime.now(timezone.utc)

    # Get actual SQLAlchemy Table objects (Pylance understands these)
    phone_otp_table = SQLModel.metadata.tables["phoneotp"]
    otp_table = SQLModel.metadata.tables["otp"]
    pending_table = SQLModel.metadata.tables["pendingregistration"]

    phone_otp_result = session.exec(
        delete(PhoneOTP).where(phone_otp_table.c.expires_at < cutoff)
    )
    email_otp_result = session.exec(
        delete(OTP).where(otp_table.c.expires_at < cutoff)
    )
    pending_result = session.exec(
        delete(PendingRegistration).where(pending_table.c.expires_at < cutoff)
    )
    session.commit()

    return {
        "phone_otp": int(phone_otp_result.rowcount or 0),
        "email_otp": int(email_otp_result.rowcount or 0),
        "pending_registration": int(pending_result.rowcount or 0),
    }


def main() -> None:
    with Session(engine) as session:
        counts = cleanup_expired_records(session)
        print(f"Deleted {counts['phone_otp']} PhoneOTP records")
        print(f"Deleted {counts['email_otp']} OTP records")
        print(f"Deleted {counts['pending_registration']} PendingRegistration records")


if __name__ == "__main__":
    main()
