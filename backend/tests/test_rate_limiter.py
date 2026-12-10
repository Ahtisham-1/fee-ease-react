from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from sqlmodel import Session, select
from starlette.datastructures import Headers

from app.database import engine
from app.models.rate_limit import RateLimitEvent
from app.rate_limiter import REQUEST_LIMIT, WINDOW_SECONDS, get_client_ip, is_rate_limited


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


def _fake_request(
    peer_host: str, x_forwarded_for: str | list[str] | None = None
):
    raw_headers: list[tuple[bytes, bytes]] = []
    if isinstance(x_forwarded_for, list):
        raw_headers = [
            (b"x-forwarded-for", value.encode("latin-1"))
            for value in x_forwarded_for
        ]
    elif x_forwarded_for is not None:
        raw_headers = [(b"x-forwarded-for", x_forwarded_for.encode("latin-1"))]
    return SimpleNamespace(
        client=SimpleNamespace(host=peer_host),
        headers=Headers(raw=raw_headers),
    )


def test_get_client_ip_ignores_untrusted_x_forwarded_for(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,10.0.0.0/8")
    req = _fake_request("198.51.100.42", "203.0.113.9, 10.0.0.5")
    assert get_client_ip(req) == "198.51.100.42"


def test_get_client_ip_parses_trusted_proxy_right_to_left(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1,10.0.0.0/8")
    req = _fake_request("127.0.0.1", "1.2.3.4, 203.0.113.50, 10.0.0.5")
    assert get_client_ip(req) == "203.0.113.50"


def test_get_client_ip_handles_multiple_x_forwarded_for_headers(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")
    req = _fake_request("127.0.0.1", ["9.9.9.9", "203.0.113.50"])
    assert get_client_ip(req) == "203.0.113.50"


def test_get_client_ip_falls_back_when_forwarded_for_is_malformed(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1")
    req = _fake_request("127.0.0.1", "203.0.113.50, not-an-ip")
    assert get_client_ip(req) == "127.0.0.1"
