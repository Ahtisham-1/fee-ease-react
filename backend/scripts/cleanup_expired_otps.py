from sqlmodel import Session

from app.cleanup import cleanup_expired_records
from app.database import engine

__all__ = ["cleanup_expired_records", "main"]


def main() -> None:
    with Session(engine) as session:
        counts = cleanup_expired_records(session)
        print(f"Deleted {counts['phone_otp']} PhoneOTP records")
        print(f"Deleted {counts['email_otp']} OTP records")
        print(f"Deleted {counts['pending_registration']} PendingRegistration records")
        print(f"Deleted {counts['revoked_token']} RevokedToken records")
        print(f"Deleted {counts['rate_limit']} RateLimitEvent records")


if __name__ == "__main__":
    main()
