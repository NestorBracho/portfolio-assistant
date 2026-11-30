from datetime import UTC, datetime, timedelta

from assistant.adapters.system_clock import SystemClock
from assistant.core.ports import Clock


def test_the_system_clock_is_a_clock_in_utc():
    clock = SystemClock()
    now = clock.now()
    assert isinstance(clock, Clock)
    assert now.utcoffset() == timedelta(0)
    assert now.tzinfo is UTC
    assert abs(datetime.now(UTC) - now) < timedelta(seconds=5)
