from datetime import datetime, timedelta, timezone

from app.database import engine
from app.models.email_otp import OTP
from app.models.pending_registration import PendingRegistration
from app.models.phone_otp import PhoneOTP
from app.models.rate_limit import RateLimitEvent
from app.models.revoked_token import RevokedToken
from app.rate_limiter import WINDOW_SECONDS
from sqlmodel import Session, col, delete


def cleanup_expired_records(
    session: Session, now: datetime | None = None
) -> dict[str, int]:
    """Delete expired OTP, registration, revoked token, and rate-limit records."""
    cutoff = now or datetime.now(timezone.utc)
    rate_limit_cutoff = cutoff - timedelta(seconds=WINDOW_SECONDS)

    statements = {
        "phone_otp": delete(PhoneOTP).where(col(PhoneOTP.expires_at) < cutoff),
        "email_otp": delete(OTP).where(col(OTP.expires_at) < cutoff),
        "pending_registration": delete(PendingRegistration).where(
            col(PendingRegistration.expires_at) < cutoff
        ),
        "revoked_token": delete(RevokedToken).where(
            col(RevokedToken.expires_at) < cutoff
        ),
        "rate_limit": delete(RateLimitEvent).where(
            col(RateLimitEvent.created_at) <= rate_limit_cutoff
        ),
    }

    counts = {
        key: int(session.exec(stmt).rowcount or 0)
        for key, stmt in statements.items()
    }
    session.commit()
    return counts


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
