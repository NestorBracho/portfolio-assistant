"""The fixed `Calendar` every evaluation runs against (AD-22, FR57, NFR17; story 12.2).

No run reads Nestor's calendar: both tiers answer slot questions from the same free periods, every weekday from
10:00 to 12:00 and from 15:00 to 17:00 in the query's zone, and send the visitor to a booking page on a reserved
example domain. Pure Python: no Django, no network.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from assistant.core.ports import FreePeriod, FreeTimeQuery

FIXED_BOOKING_URL = 'https://booking.example.com/nestor'
FREE_HOURS = ((time(10), time(12)), (time(15), time(17)))


class FixedCalendar:
    """Free every weekday at `FREE_HOURS` in the query's zone; it records the queries it was asked."""

    def __init__(self):
        self.queries: list[FreeTimeQuery] = []

    def free_periods(self, query: FreeTimeQuery) -> tuple[FreePeriod, ...]:
        self.queries.append(query)
        zone = ZoneInfo(query.zone)
        day = query.start.astimezone(zone).date()
        last = query.end.astimezone(zone).date()
        periods = []
        while day <= last:
            if day.weekday() < 5:
                for opens, closes in FREE_HOURS:
                    start, end = datetime.combine(day, opens, zone), datetime.combine(day, closes, zone)
                    if query.start <= start and end <= query.end:
                        periods.append(FreePeriod(start=start, end=end))
            day += timedelta(days=1)
        return tuple(periods[: query.limit])


def calendar_adapters() -> dict:
    """What every evaluation passes to `compose` for the calendar: a fresh fixed calendar and the example page."""
    return {'calendar': FixedCalendar(), 'booking_url': FIXED_BOOKING_URL}
