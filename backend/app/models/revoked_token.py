from datetime import datetime, timezone

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel


class RevokedToken(SQLModel, table=True):
    """Stores revoked JWT IDs until their natural expiration time."""

    id: int | None = Field(default=None, primary_key=True)
    jti: str = Field(index=True, unique=True)
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True)
    )
    revoked_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
