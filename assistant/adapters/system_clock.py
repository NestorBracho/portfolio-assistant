"""The `Clock` port on the system's clock (FR4, AD-2)."""

from datetime import UTC, datetime


class SystemClock:
    def now(self) -> datetime:
        """The current time, timezone-aware in UTC."""
        return datetime.now(UTC)
