"""Forgotten password: `signal reset-password` sets a new one and clears a lockout."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.auth import verify_password
from signal_core.cli import reset_password
from signal_core.db.models import User


async def test_reset_password_sets_hash_and_unlocks(seeded: AsyncSession) -> None:
    u = (await seeded.execute(select(User))).scalar_one()
    u.failed_logins, u.locked_until = 5, datetime.now(UTC) + timedelta(minutes=15)
    await seeded.commit()
    assert await reset_password(None, "a brand new long password") == u.email
    await seeded.refresh(u)
    assert verify_password(u.password_hash, "a brand new long password")
    assert u.failed_logins == 0 and u.locked_until is None
