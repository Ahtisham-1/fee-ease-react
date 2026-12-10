from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlmodel import Session, col, delete, func, select

from app.database import engine
from app.models.rate_limit import RateLimitEvent

REQUEST_LIMIT = 5
LOGIN_IP_LIMIT = 60
LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_IP_LIMIT = 15
VERIFY_IP_LIMIT = 30
VERIFY_FAIL_IP_LIMIT = 10

WINDOW_SECONDS = 600


def check_rate_limit(
    key: str,
    limit: int = REQUEST_LIMIT,
    window_seconds: int = WINDOW_SECONDS,
    record: bool = True,
) -> bool:
    """Return True when key has reached limit within window_seconds; optionally record a hit."""
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(seconds=window_seconds)

    with Session(engine) as session:
        session.exec(
            delete(RateLimitEvent).where(
                col(RateLimitEvent.created_at) <= window_start
            )
        )
        recent_count = session.exec(
            select(func.count())
            .select_from(RateLimitEvent)
            .where(
                RateLimitEvent.ip_address == key,
                col(RateLimitEvent.created_at) > window_start,
            )
        ).one()

        if recent_count >= limit:
            session.commit()
            return True

        if record:
            session.add(RateLimitEvent(ip_address=key, created_at=now))
        session.commit()
        return False


def is_rate_limited(ip_address: str) -> bool:
    return check_rate_limit(ip_address)


def get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"
