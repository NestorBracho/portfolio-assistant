"""Story 4.1: the baseline computations, on plain rows, with no database."""

import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from assistant.core.turn import Reason
from assistant.persistence import baseline
from assistant.persistence.baseline import Section, percentile, render, report

ROOT = Path(__file__).resolve().parents[1]
CONVERSATIONS = [uuid.uuid4() for _ in range(3)]


def row(
    conversation,
    reason='answered',
    latency_ms=100,
    cost_eur=Decimal('0.001000'),
    cut_off=False,
    input_tokens=None,
    output_tokens=None,
    visitor_type='unlabelled',
    bad_answer=False,
):
    return {
        'conversation_id': conversation,
        'reason': reason,
        'latency_ms': latency_ms,
        'cost_eur': cost_eur,
        'cut_off': cut_off,
        'input_tokens': input_tokens,
        'output_tokens': output_tokens,
        'conversation__visitor_type': visitor_type,
        'bad_answer': bad_answer,
    }


def known_set():
    """20 answered (latency 100..2000 step 100, 2 cut off) and 1 disabled, over 3 conversations."""
    rows = [
        row(CONVERSATIONS[i % 3], latency_ms=100 * (i + 1), cost_eur=Decimal('0.001500'), cut_off=i in (4, 17))
        for i in range(20)
    ]
    rows.append(row(CONVERSATIONS[0], reason='disabled', latency_ms=3, cost_eur=None))
    # Unsorted, as the database may return them
    return rows[::-1]


def lines(sections):
    return {section.title: dict(section.lines) for section in sections}


@pytest.mark.parametrize(
    ('values', 'p', 'expected'),
    [
        ([700], 50, 700),
        ([700], 95, 700),
        ([300, 100], 50, 100),
        ([300, 100], 95, 300),
        (list(range(100, 2001, 100)), 50, 1000),
        (list(range(100, 2001, 100)), 95, 1900),
        (list(range(2000, 99, -100)), 95, 1900),
        ([5, 1, 4, 2, 3], 50, 3),
        ([5, 1, 4, 2, 3], 100, 5),
    ],
)
def test_percentile_is_the_nearest_rank(values, p, expected):
    assert percentile(values, p) == expected


@pytest.mark.parametrize(('values', 'p'), [([], 50), ([1], 0), ([1], 101)])
def test_percentile_rejects_what_has_no_rank(values, p):
    with pytest.raises(ValueError):
        percentile(values, p)


def test_the_known_set():
    numbers = lines(report(known_set()))
    volume = numbers['Volume']
    assert volume['conversations'] == '3'
    assert volume['messages'] == '21'
    assert [(label, value) for label, value in volume.items() if label.startswith('messages ')] == [
        ('messages answered', '20'),
        ('messages disabled', '1'),
        ('messages budget_reached', '0'),
        ('messages rate_limited', '0'),
        ('messages error', '0'),
    ]
    latency = numbers['Latency, answered messages only (nearest rank)']
    assert latency == {'sample size': '20', 'p50': '1000 ms', 'p95': '1900 ms'}
    cost = numbers['Cost, all reasons']
    assert cost['total'] == '0.030000 EUR'
    assert cost['average per conversation'] == '0.010000 EUR'
    assert cost['unpriced messages'] == '0 (counted as 0)'
    assert numbers['Cut-off answers'] == {'cut off': '2', 'answered': '20', 'share': '10.0 %'}


def test_the_average_counts_every_conversation_and_rounds_to_the_stored_precision():
    rows = [
        row(CONVERSATIONS[0], cost_eur=Decimal('0.000001')),
        row(CONVERSATIONS[1], reason='budget_reached', cost_eur=None),
        row(CONVERSATIONS[2], reason='disabled', cost_eur=Decimal('0')),
    ]
    cost = lines(report(rows))['Cost, all reasons']
    assert cost == {
        'total': '0.000001 EUR',
        'average per conversation': '0.000000 EUR',
        'unpriced messages': '0 (counted as 0)',
    }


def test_euros_round_half_up_at_a_tie():
    rows = [row(CONVERSATIONS[0], cost_eur=Decimal('0.000001')), row(CONVERSATIONS[1], cost_eur=None)]
    # 0.0000005 per conversation: half-even would give 0.000000
    assert lines(report(rows))['Cost, all reasons']['average per conversation'] == '0.000001 EUR'


def test_messages_with_tokens_but_no_cost_are_counted_as_unpriced():
    rows = [
        row(CONVERSATIONS[0], cost_eur=None, input_tokens=1200, output_tokens=300),
        row(CONVERSATIONS[0], cost_eur=None, input_tokens=900),
        row(CONVERSATIONS[1], cost_eur=None, output_tokens=0),
        # A static reply: no tokens, no cost, nothing missing
        row(CONVERSATIONS[1], reason='disabled', cost_eur=None),
        row(CONVERSATIONS[2], cost_eur=Decimal('0.002000'), input_tokens=500, output_tokens=100),
    ]
    cost = lines(report(rows))['Cost, all reasons']
    assert cost['unpriced messages'] == '3 (counted as 0)'
    assert cost['total'] == '0.002000 EUR'


def test_no_answered_message_gives_n_a_for_latency_and_cut_off():
    rows = [row(CONVERSATIONS[0], reason='disabled', cost_eur=None), row(CONVERSATIONS[1], reason='budget_reached')]
    numbers = lines(report(rows))
    assert numbers['Latency, answered messages only (nearest rank)'] == {
        'sample size': '0',
        'p50': 'n/a',
        'p95': 'n/a',
    }
    assert numbers['Cut-off answers']['share'] == 'n/a'
    assert numbers['Cost, all reasons']['average per conversation'] == '0.000500 EUR'


def test_the_share_has_one_decimal():
    rows = [row(CONVERSATIONS[0], cut_off=i == 0) for i in range(3)]
    assert lines(report(rows))['Cut-off answers']['share'] == '33.3 %'


def test_the_share_rounds_half_up_at_a_tie():
    # 1 of 16 is 6.25 %: half-even would give 6.2
    rows = [row(CONVERSATIONS[0], cut_off=i == 0) for i in range(16)]
    assert lines(report(rows))['Cut-off answers']['share'] == '6.3 %'


def test_every_reason_is_listed_in_the_enum_order():
    labels = [label for label, _ in baseline.volume([]).lines if label.startswith('messages ')]
    assert labels == [f'messages {reason.value}' for reason in Reason]


def test_a_new_section_prints_after_the_existing_ones(monkeypatch):
    def flagged(rows):
        return Section('Flagged', (('flagged answers', str(sum(1 for r in rows if r.get('bad_answer')))),))

    monkeypatch.setattr(baseline, 'SECTIONS', (*baseline.SECTIONS, flagged))
    text = render(report([{**row(CONVERSATIONS[0]), 'bad_answer': True}]))
    assert text.rstrip().endswith('Flagged\n  flagged answers: 1')
    assert text.index('Cut-off answers') < text.index('Flagged')


def test_labels_share_conversations_by_visitor_type_and_count_flagged_answers():
    first, second, third, fourth = (uuid.uuid4() for _ in range(4))
    rows = [
        # A conversation counts once, however many messages it has
        row(first, visitor_type='recruiter', bad_answer=True),
        row(first, visitor_type='recruiter', bad_answer=True),
        row(second, visitor_type='recruiter'),
        row(third, visitor_type='client', reason='disabled', cost_eur=None),
        row(fourth, bad_answer=True),
    ]
    assert lines(report(rows))['Labels, set by hand in the admin'] == {
        'conversations recruiter': '2 (50.0 %)',
        'conversations client': '1 (25.0 %)',
        'conversations curious': '0 (0.0 %)',
        'conversations other': '0 (0.0 %)',
        'conversations unlabelled': '1 (25.0 %)',
        'flagged answers': '3',
    }


def test_labels_with_no_rows_print_n_a():
    assert dict(baseline.labels([]).lines) == {
        **{f'conversations {kind}': '0 (n/a)' for kind in baseline.VISITOR_TYPES},
        'flagged answers': '0',
    }


def test_labels_print_last():
    assert report([row(CONVERSATIONS[0])])[-1].title == 'Labels, set by hand in the admin'


def test_render_is_plain_aligned_text():
    text = render([Section('Title', (('a', '1'), ('longer', '2')))])
    assert text == 'Title\n  a:      1\n  longer: 2'


def test_the_fields_hold_no_text():
    # Exact: adding a field is a deliberate change to this test
    assert baseline.METRIC_FIELDS == (
        'conversation_id',
        'reason',
        'latency_ms',
        'cost_eur',
        'cut_off',
        'input_tokens',
        'output_tokens',
        'conversation__visitor_type',
        'bad_answer',
    )
    for text_field in ('question', 'answer', 'error_kind', 'bad_answer_note', 'source_ids'):
        assert text_field not in baseline.METRIC_FIELDS


def test_the_module_imports_no_django():
    code = 'import sys, assistant.persistence.baseline; print(any(m.split(".")[0] == "django" for m in sys.modules))'
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True, cwd=ROOT)
    assert result.stdout.strip() == 'False'
