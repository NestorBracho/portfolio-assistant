"""Story 12.2: the core turns the calendar's free periods into a few slots, and `get_available_slots` returns them
with their zone and the booking page, or the booking page alone (FR43, AD-29, AD-32)."""

import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from assistant.core import slots, tools
from assistant.core.ports import FreePeriod, ToolUse
from assistant.core.slots import SlotPolicy, compute_slots
from assistant.core.tools import NO_BOOKING_MESSAGE, SLOTS_SPEC, InvalidArguments, Outcome
from assistant.core.turn import ToolCallRecord
from tests.fakes import FakeCalendar, FakeClock

MADRID = ZoneInfo('Europe/Madrid')
# Thursday 3 December 2026, 15:00 in Madrid: the window runs from Friday 4 for a week
NOW = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)
POLICY = SlotPolicy(zone='Europe/Madrid', day_start=time(9), day_end=time(18), slot_minutes=30, horizon_days=7, count=3)
BOOKING = 'https://booking.example.com/nestor'


def _at(day, hour, minute=0, zone=MADRID):
    return datetime(2026, 12, day, hour, minute, tzinfo=zone)


def _period(day, start, end, zone=MADRID):
    return FreePeriod(start=_at(day, *start, zone=zone), end=_at(day, *end, zone=zone))


def _starts(offered):
    return [(slot.start.day, slot.start.hour, slot.start.minute) for slot in offered]


# The window and the query


def test_the_window_starts_tomorrow_in_the_zone_and_lasts_the_horizon():
    start, end = slots.window(POLICY, NOW)
    assert (start, end) == (_at(4, 0), _at(11, 0))


def test_late_in_the_utc_day_tomorrow_is_the_zones_tomorrow():
    start, _ = slots.window(POLICY, datetime(2026, 12, 3, 23, 30, tzinfo=UTC))  # already Friday 00:30 in Madrid
    assert start == _at(5, 0)


def test_the_query_carries_the_policy():
    query = slots.query(POLICY, NOW)
    assert (query.zone, query.day_start, query.day_end, query.min_minutes) == ('Europe/Madrid', time(9), time(18), 30)
    assert (query.start, query.end, query.limit) == (_at(4, 0), _at(11, 0), slots.PERIODS_LIMIT)


@pytest.mark.parametrize(
    'changes',
    [
        {'zone': 'Mars/Olympus'},
        {'day_start': time(18), 'day_end': time(9)},
        {'slot_minutes': 0},
        {'horizon_days': 0},
        {'count': 0},
        {'slot_minutes': 600},
        {'day_start': time(9, 0, tzinfo=UTC)},
        {'day_end': time(18, 0, 30)},
        {'weekdays': frozenset()},
        {'weekdays': frozenset({0, 5})},
    ],
)
def test_a_policy_that_cannot_work_is_refused_when_built(changes):
    values = {**POLICY.__dict__, **changes}
    with pytest.raises((ValueError, KeyError)):
        SlotPolicy(**values)


# Cutting slots


def test_slots_run_back_to_back_from_the_start_of_a_free_period_inside_the_working_hours():
    # Friday 4: free 08:00-10:20 → the working day opens at 09:00, and only 09:00 and 09:30 fit before 10:20
    offered = compute_slots([_period(4, (8, 0), (10, 20))], POLICY, NOW)
    assert _starts(offered) == [(4, 9, 0), (4, 9, 30)]
    assert all(slot.end - slot.start == timedelta(minutes=30) for slot in offered)


def test_a_slot_starts_on_a_quarter_hour_and_never_straddles_the_end_of_a_period_or_of_the_day():
    periods = [_period(4, (9, 10), (9, 50)), _period(4, (10, 5), (10, 40)), _period(7, (17, 30), (20, 0))]
    assert _starts(compute_slots(periods, POLICY, NOW)) == [(4, 9, 15), (7, 17, 30)]


def test_free_periods_exactly_a_slot_long_each_give_one_slot_even_off_the_working_days_grid():
    # As if the server cut its free time into slots of the asked length, starting at 09:45
    policy = SlotPolicy('Europe/Madrid', time(9), time(18), 30, 7, 5)
    periods = [_period(4, (9, 45), (10, 15)), _period(4, (10, 15), (10, 45)), _period(4, (10, 30), (11, 0))]
    assert _starts(compute_slots(periods, policy, NOW)) == [(4, 9, 45), (4, 10, 15)]


def test_weekends_today_and_days_past_the_horizon_get_no_slot():
    periods = [
        _period(3, (16, 0), (18, 0)),  # today
        _period(5, (9, 0), (18, 0)),  # Saturday
        _period(6, (9, 0), (18, 0)),  # Sunday
        _period(11, (9, 0), (18, 0)),  # past the horizon
    ]
    assert compute_slots(periods, POLICY, NOW) == ()


def test_only_the_policys_weekdays_get_slots():
    # Monday to Thursday, as on a booking page closed on Fridays: Friday 4 gets nothing, Monday 7 does
    policy = SlotPolicy(**{**POLICY.__dict__, 'weekdays': frozenset({0, 1, 2, 3})})
    periods = [_period(4, (9, 0), (18, 0)), _period(7, (9, 0), (10, 0))]
    assert _starts(compute_slots(periods, policy, NOW)) == [(7, 9, 0), (7, 9, 30)]


def test_slots_are_spread_over_days_earliest_first_then_sorted():
    periods = [_period(4, (9, 0), (12, 0)), _period(7, (14, 0), (15, 0)), _period(8, (10, 0), (11, 0))]
    assert _starts(compute_slots(periods, POLICY, NOW)) == [(4, 9, 0), (7, 14, 0), (8, 10, 0)]


def test_a_single_free_day_fills_the_count_from_that_day():
    assert _starts(compute_slots([_period(4, (9, 0), (18, 0))], POLICY, NOW)) == [(4, 9, 0), (4, 9, 30), (4, 10, 0)]


def test_periods_in_another_zone_are_compared_as_instants():
    # 08:00-09:00 UTC is 09:00-10:00 in Madrid
    offered = compute_slots([_period(4, (8, 0), (9, 0), zone=UTC)], POLICY, NOW)
    assert [slot.start for slot in offered] == [_at(4, 9, 0), _at(4, 9, 30)]
    assert offered[0].start.tzinfo == MADRID


def test_naive_or_backwards_periods_are_ignored():
    periods = [
        FreePeriod(start=datetime(2026, 12, 4, 9), end=datetime(2026, 12, 4, 12)),
        FreePeriod(start=_at(4, 12), end=_at(4, 10)),
    ]
    assert compute_slots(periods, POLICY, NOW) == ()


# The tool


def _tool(calendar, booking_url=BOOKING):
    return tools.get_available_slots(calendar, FakeClock(NOW), POLICY, booking_url)


def _run(calendar, booking_url=BOOKING):
    return tools.execute(
        {tools.GET_AVAILABLE_SLOTS: _tool(calendar, booking_url)}, ToolUse('t1', 'get_available_slots', {})
    )


def test_the_schema_admits_no_argument():
    assert SLOTS_SPEC.input_schema == {
        'type': 'object',
        'properties': {},
        'required': [],
        'additionalProperties': False,
    }
    assert SLOTS_SPEC.validate({}) == {}
    assert SLOTS_SPEC.recorded == ()


@pytest.mark.parametrize('arguments', [{'day': 'monday'}, ['x'], 'today'])
def test_any_argument_is_refused_readably(arguments):
    with pytest.raises(InvalidArguments, match='no arguments'):
        SLOTS_SPEC.validate(arguments)


def test_a_call_with_an_argument_is_invalid_and_the_calendar_is_never_read():
    calendar = FakeCalendar([_period(4, (9, 0), (10, 0))])
    executed = tools.execute(
        {tools.GET_AVAILABLE_SLOTS: _tool(calendar)}, ToolUse('t1', 'get_available_slots', {'day': 'x'})
    )
    assert executed.record == ToolCallRecord(name='get_available_slots', outcome=Outcome.INVALID)
    assert calendar.queries == []


def test_slots_come_back_with_their_zone_and_the_booking_page_and_the_record_keeps_name_and_outcome():
    calendar = FakeCalendar([_period(4, (9, 0), (10, 0))])
    executed = _run(calendar)

    assert executed.record == ToolCallRecord(name='get_available_slots', outcome=Outcome.OK)
    assert executed.sections == ()
    content = executed.output.content
    assert 'Europe/Madrid' in content
    assert '- Friday 2026-12-04 09:00-09:30 (UTC+01:00)' in content
    assert '- Friday 2026-12-04 09:30-10:00 (UTC+01:00)' in content
    assert content.endswith(BOOKING)
    [query] = calendar.queries
    assert query == slots.query(POLICY, NOW)


def test_no_free_period_gives_the_booking_page_alone():
    executed = _run(FakeCalendar())
    assert executed.record.outcome is Outcome.OK
    assert executed.output.is_error is False
    assert 'No free slots' in executed.output.content
    assert executed.output.content.endswith(BOOKING)
    assert '- ' not in executed.output.content


def test_a_calendar_that_raises_still_gives_the_booking_page_and_logs_the_kind_only(caplog):
    class CalendarDownError(Exception):
        pass

    with caplog.at_level(logging.WARNING, logger='assistant.core.tools'):
        executed = _run(FakeCalendar(error=CalendarDownError('token=secret-value')))

    assert executed.record.outcome is Outcome.OK
    assert executed.output.content.endswith(BOOKING)
    [record] = caplog.records
    assert (record.event, record.error_kind) == ('calendar_failed', 'CalendarDownError')
    assert 'secret-value' not in caplog.text


def test_without_a_booking_page_the_calendar_is_not_read_and_the_contact_form_is_named():
    calendar = FakeCalendar([_period(4, (9, 0), (10, 0))])
    executed = _run(calendar, booking_url='')
    assert executed.output.content == NO_BOOKING_MESSAGE
    assert 'contact form' in NO_BOOKING_MESSAGE
    assert calendar.queries == []
