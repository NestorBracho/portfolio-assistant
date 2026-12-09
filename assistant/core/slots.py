"""Free slots from the booking calendar's free periods (FR43, AD-32).

The calendar adapter returns free periods, start and end only. The core decides everything a visitor sees: the
window (from the start of tomorrow, in Nestor's zone, for `horizon_days` days), the working hours and weekdays, the
slot length, where slots start (back to back from the start of each free period, rounded up to a quarter hour, so
both a long free period and one exactly a slot long give slots), and how many to offer, spread over days: the
earliest slot of each day first, then the second of each day, and so on. Standard library only
(AD-1).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from assistant.core.ports import FreePeriod, FreeTimeQuery

# The weekdays slots are offered on by default: Monday to Friday (0 is Monday). A policy may keep fewer of them, never
# a weekend day, since the calendar is asked to leave weekends out
WORKING_WEEKDAYS = frozenset(range(5))
# How many free periods the calendar is asked for, at most: enough for a few slots on each day of a short horizon
PERIODS_LIMIT = 50
# Slots start on a quarter hour
QUARTER = 15


@dataclass(frozen=True)
class SlotPolicy:
    """The settings slots are cut by (AD-32): the IANA zone, the daily working hours in it, the slot length, how many
    days ahead to look, how many slots to offer, and the weekdays they are offered on (0 is Monday)."""

    zone: str
    day_start: time
    day_end: time
    slot_minutes: int
    horizon_days: int
    count: int
    weekdays: frozenset[int] = WORKING_WEEKDAYS

    def __post_init__(self):
        ZoneInfo(self.zone)  # An unknown zone raises here, at wiring time, not on a visitor's turn
        if any(moment.tzinfo is not None or moment.second or moment.microsecond for moment in self.hours):
            raise ValueError('the working hours must be hours and minutes, without an offset')
        if self.day_start >= self.day_end:
            raise ValueError('the working day must start before it ends')
        if min(self.slot_minutes, self.horizon_days, self.count) < 1:
            raise ValueError('the slot length, the horizon and the count must be positive')
        day = datetime.combine(date.min, self.day_end) - datetime.combine(date.min, self.day_start)
        if timedelta(minutes=self.slot_minutes) > day:
            raise ValueError('a slot must fit in the working day')
        if not self.weekdays or not self.weekdays <= WORKING_WEEKDAYS:
            raise ValueError('the weekdays must be one or more of Monday to Friday')

    @property
    def hours(self) -> tuple[time, time]:
        return self.day_start, self.day_end


@dataclass(frozen=True)
class Slot:
    """One slot offered to a visitor, timezone-aware in the policy's zone."""

    start: datetime
    end: datetime


def window(policy: SlotPolicy, now: datetime) -> tuple[datetime, datetime]:
    """From the start of tomorrow in the policy's zone, for `horizon_days` days: no slot is offered for today."""
    zone = ZoneInfo(policy.zone)
    tomorrow = now.astimezone(zone).date() + timedelta(days=1)
    start = datetime.combine(tomorrow, time(0), zone)
    end = datetime.combine(tomorrow + timedelta(days=policy.horizon_days), time(0), zone)
    return start, end


def query(policy: SlotPolicy, now: datetime) -> FreeTimeQuery:
    """What the calendar is asked for this policy, now."""
    start, end = window(policy, now)
    return FreeTimeQuery(
        start=start,
        end=end,
        zone=policy.zone,
        day_start=policy.day_start,
        day_end=policy.day_end,
        min_minutes=policy.slot_minutes,
        limit=PERIODS_LIMIT,
    )


def _days(start: datetime, end: datetime, zone: ZoneInfo) -> Iterable[date]:
    day = start.astimezone(zone).date()
    last = end.astimezone(zone).date()
    while day <= last:
        yield day
        day += timedelta(days=1)


def _round_up(moment: datetime) -> datetime:
    """`moment` rounded up to the next quarter hour, on the wall clock of its zone."""
    excess = timedelta(minutes=moment.minute % QUARTER, seconds=moment.second, microseconds=moment.microsecond)
    return moment if not excess else moment - excess + timedelta(minutes=QUARTER)


def _day_slots(day: date, periods: tuple[FreePeriod, ...], policy: SlotPolicy, zone: ZoneInfo) -> list[Slot]:
    """The day's slots: back to back inside each free period clipped to the working hours, from the period's start
    rounded up to a quarter hour, none overlapping another."""
    length = timedelta(minutes=policy.slot_minutes)
    opens = datetime.combine(day, policy.day_start, zone)
    closes = datetime.combine(day, policy.day_end, zone)
    slots: list[Slot] = []
    for period in sorted(periods, key=lambda period: period.start):
        start = _round_up(max(opens, period.start.astimezone(zone)))
        end = min(closes, period.end.astimezone(zone))
        if slots and start < slots[-1].end:
            start = slots[-1].end
        while start + length <= end:
            slots.append(Slot(start, start + length))
            start += length
    return slots


def compute_slots(periods: Iterable[FreePeriod], policy: SlotPolicy, now: datetime) -> tuple[Slot, ...]:
    """At most `policy.count` slots inside the window, the working hours and the free periods, spread over days.

    A period that is not timezone-aware, or ends before it starts, is ignored: the calendar is outside the core.
    """
    zone = ZoneInfo(policy.zone)
    start, end = window(policy, now)
    usable = tuple(
        period
        for period in periods
        if period.start.tzinfo is not None and period.end.tzinfo is not None and period.start < period.end
    )
    per_day = [
        slots
        for day in _days(start, end, zone)
        if day.weekday() in policy.weekdays
        for slots in [[slot for slot in _day_slots(day, usable, policy, zone) if start <= slot.start < end]]
        if slots
    ]
    chosen: list[Slot] = []
    rank = 0
    while len(chosen) < policy.count and any(rank < len(slots) for slots in per_day):
        for slots in per_day:
            if rank < len(slots) and len(chosen) < policy.count:
                chosen.append(slots[rank])
        rank += 1
    return tuple(sorted(chosen, key=lambda slot: slot.start))
