from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlmodel import Session, select

from app.database import engine
from app.models.rate_limit import RateLimitEvent
from app.rate_limiter import REQUEST_LIMIT, WINDOW_SECONDS, is_rate_limited


def test_rate_limiter_persists_in_database_and_expires_old_windows():
    test_ip = f"198.51.100.{uuid4().int % 250 + 1}"

    try:
        for _ in range(REQUEST_LIMIT):
            assert is_rate_limited(test_ip) is False

        assert is_rate_limited(test_ip) is True

        with Session(engine) as session:
            saved_events = session.exec(
                select(RateLimitEvent).where(RateLimitEvent.ip_address == test_ip)
            ).all()
            assert len(saved_events) == REQUEST_LIMIT

            expired_time = datetime.now(timezone.utc) - timedelta(
                seconds=WINDOW_SECONDS + 5
            )
            for event in saved_events:
                event.created_at = expired_time
                session.add(event)
            session.commit()

        assert is_rate_limited(test_ip) is False
    finally:
        with Session(engine) as session:
            for event in session.exec(
                select(RateLimitEvent).where(RateLimitEvent.ip_address == test_ip)
            ).all():
                session.delete(event)
            session.commit()
