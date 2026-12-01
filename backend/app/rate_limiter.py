from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlmodel import Session, col, delete, func, select

from app.database import engine
from app.models.rate_limit import RateLimitEvent

REQUEST_LIMIT = 5

WINDOW_SECONDS = 600


def is_rate_limited(ip_address: str) -> bool:
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(seconds=WINDOW_SECONDS)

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
                RateLimitEvent.ip_address == ip_address,
                col(RateLimitEvent.created_at) > window_start,
            )
        ).one()

        if recent_count >= REQUEST_LIMIT:
            session.commit()
            return True

        session.add(RateLimitEvent(ip_address=ip_address, created_at=now))
        session.commit()
        return False


def get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"
