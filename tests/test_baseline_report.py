"""Story 4.1: `baseline_report` prints the baseline for a range of UTC days, reading no text and changing nothing."""

import io
import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from assistant.core.ports import Usage
from assistant.core.pricing import ceiling_cost_eur
from assistant.persistence import baseline
from assistant.persistence.models import Conversation, Lead, LeadStatus, LeadVisitorType, Message, VisitorType

pytestmark = pytest.mark.django_db

PRICES = settings.MODEL_PRICES

DAY = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
QUESTION = 'Is Nestor available? Write to visitor@example.com'
ANSWER = 'He is, from January.'
CITED_ID = 'experience-wms-logistics-3'
INDEX = '3f9a0c1d'


def message(
    conversation,
    created_at,
    reason='answered',
    latency_ms=100,
    cost_eur=Decimal('0.001500'),
    cut_off=False,
    input_tokens=None,
    output_tokens=None,
    prompt_version='clio-v2',
    index_version=None,
    knowledge_degraded=None,
    knowledge_degraded_kind=None,
    cited_source_ids=None,
):
    return Message.objects.create(
        conversation=conversation,
        created_at=created_at,
        question=QUESTION,
        answer=ANSWER,
        page_language='en',
        reason=reason,
        error_kind='SomeError' if reason == 'error' else None,
        model_id='claude-haiku-5-5' if reason == 'answered' else None,
        latency_ms=latency_ms,
        cost_eur=cost_eur,
        cut_off=cut_off,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        prompt_version=prompt_version,
        source_ids=[CITED_ID] if index_version else None,
        index_version=index_version,
        knowledge_degraded=knowledge_degraded,
        knowledge_degraded_kind=knowledge_degraded_kind,
        cited_source_ids=cited_source_ids,
    )


@pytest.fixture
def known_set():
    """20 answered (latency 100..2000 step 100, 2 cut off) and 1 disabled, over 3 conversations, in November."""
    conversations = [Conversation.objects.create() for _ in range(3)]
    for i in range(20):
        message(
            conversations[i % 3],
            DAY + timedelta(minutes=i),
            latency_ms=100 * (i + 1),
            cut_off=i in (4, 17),
        )
    message(conversations[0], DAY + timedelta(hours=1), reason='disabled', latency_ms=3, cost_eur=None)
    return conversations


def baseline_report(*args):
    out = io.StringIO()
    call_command('baseline_report', *args, stdout=out)
    return out.getvalue()


def value(output, label):
    for line in output.splitlines():
        if line.strip().startswith(f'{label}:'):
            return line.split(':', 1)[1].strip()
    raise AssertionError(f'{label} not in {output}')


def test_prints_the_known_set(known_set):
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert output.startswith(
        'Baseline report: 2026-11-01 to 2026-11-30 (UTC days, both inclusive)\n'
        'Messages are selected by their own created_at: a conversation that crosses an edge of the range is split,\n'
        'and only its messages inside the range count here.\n'
        '\n'
        'Volume\n'
    )
    assert value(output, 'conversations') == '3'
    assert value(output, 'messages') == '21'
    assert value(output, 'messages answered') == '20'
    assert value(output, 'messages disabled') == '1'
    assert value(output, 'messages budget_reached') == '0'
    assert value(output, 'messages rate_limited') == '0'
    assert value(output, 'messages error') == '0'
    assert value(output, 'sample size') == '20'
    assert value(output, 'p50') == '1000 ms'
    assert value(output, 'p95') == '1900 ms'
    assert value(output, 'total') == '0.030000 EUR'
    assert value(output, 'average per conversation') == '0.010000 EUR'
    assert value(output, 'unpriced messages') == '0 (counted at the ceiling)'
    assert value(output, 'share') == '10.0 %'


def test_messages_billed_without_a_cost_are_flagged_as_unpriced():
    conversation = Conversation.objects.create()
    message(conversation, DAY, cost_eur=Decimal('0.002000'), input_tokens=500, output_tokens=100)
    message(conversation, DAY, cost_eur=None, input_tokens=1200, output_tokens=300)
    message(conversation, DAY, reason='disabled', cost_eur=None)
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    # Story 19.1: the unpriced message counts at the ceiling of the configured prices, never as zero
    ceiling = ceiling_cost_eur(Usage(model_id='', input_tokens=1200, output_tokens=300, stop_reason=''), PRICES)
    assert ceiling > 0
    assert value(output, 'total') == f'{(Decimal("0.002") + ceiling).quantize(Decimal("0.000001"), ROUND_HALF_UP)} EUR'
    assert value(output, 'unpriced messages') == '1 (counted at the ceiling)'


def test_an_empty_range_says_so(known_set):
    assert baseline_report('--start', '2026-12-01', '--end', '2026-12-31') == (
        'No messages between 2026-12-01 and 2026-12-31 (UTC).\n'
    )


def test_no_answered_message_prints_n_a():
    conversation = Conversation.objects.create()
    message(conversation, DAY, reason='disabled', cost_eur=None)
    message(conversation, DAY, reason='budget_reached', cost_eur=None)
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert value(output, 'messages') == '2'
    assert value(output, 'messages disabled') == '1'
    assert value(output, 'messages budget_reached') == '1'
    assert value(output, 'average per conversation') == '0.000000 EUR'
    assert (value(output, 'p50'), value(output, 'p95'), value(output, 'share')) == ('n/a', 'n/a', 'n/a')


def test_both_edge_days_are_inclusive_and_the_next_day_is_not():
    conversation = Conversation.objects.create()
    message(conversation, datetime(2026, 11, 1, 0, 0, tzinfo=UTC), latency_ms=1)
    message(conversation, datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC), latency_ms=2)
    message(conversation, datetime(2026, 12, 1, 0, 0, tzinfo=UTC), latency_ms=3)
    message(conversation, datetime(2026, 10, 31, 23, 59, 59, tzinfo=UTC), latency_ms=4)
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'messages') == '2'
    assert value(output, 'p95') == '2 ms'


def test_a_conversation_across_the_edge_is_split():
    conversation = Conversation.objects.create()
    message(conversation, datetime(2026, 11, 30, 23, 0, tzinfo=UTC), cost_eur=Decimal('0.002000'))
    message(conversation, datetime(2026, 12, 1, 1, 0, tzinfo=UTC), cost_eur=Decimal('0.005000'))
    november = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    december = baseline_report('--start', '2026-12-01', '--end', '2026-12-31')
    assert (value(november, 'conversations'), value(november, 'total')) == ('1', '0.002000 EUR')
    assert (value(december, 'conversations'), value(december, 'total')) == ('1', '0.005000 EUR')


@pytest.mark.parametrize(
    ('args', 'error'),
    [
        (('--start', '2026-11-30', '--end', '2026-11-01'), '--end must not be before --start'),
        (('--start', 'yesterday', '--end', '2026-11-01'), '--start must be a date'),
        (('--start', '2026-11-01', '--end', '2026-13-01'), '--end must be a date'),
        (('--start', '2026-11-01T00:00:00Z', '--end', '2026-11-30'), '--start must be a date'),
        (('--start', '2026-11-01'), 'required: --end'),
        ((), 'required'),
    ],
)
def test_a_bad_range_raises_a_command_error(args, error):
    with pytest.raises(CommandError, match=error):
        baseline_report(*args)


def test_reads_no_text_prints_no_id_and_changes_no_row(known_set):
    message(known_set[1], DAY, reason='error', cost_eur=Decimal('0.000700'))
    before = list(Message.objects.order_by('id').values())
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'messages error') == '1'
    assert value(output, 'messages') == '22'
    assert queries.captured_queries
    for query in queries.captured_queries:
        sql = query['sql'].lower()
        assert sql.lstrip().startswith('select'), sql
        for column in ('"question"', '"answer"', '"error_kind"', '"bad_answer_note"', '"source_ids"'):
            assert column not in sql, sql
    assert list(Message.objects.order_by('id').values()) == before
    for text in (QUESTION, ANSWER, 'visitor@example.com', 'SomeError'):
        assert text not in output
    for row in before:
        assert str(row['id']) not in output
        assert str(row['conversation_id']) not in output


def test_the_report_and_the_model_list_the_same_visitor_types_in_the_same_order():
    assert baseline.VISITOR_TYPES == tuple(VisitorType.values)


def test_prints_visitor_type_shares_and_flagged_answers_but_never_a_note(known_set):
    NOTE = 'Invented a job at visitor@example.com'
    known_set[0].visitor_type = VisitorType.RECRUITER
    known_set[0].save(update_fields=['visitor_type'])
    known_set[1].visitor_type = VisitorType.CLIENT
    known_set[1].save(update_fields=['visitor_type'])
    flagged = Message.objects.filter(conversation=known_set[0]).order_by('created_at')[:2]
    Message.objects.filter(id__in=[m.id for m in flagged]).update(bad_answer=True, bad_answer_note=NOTE)
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'conversations recruiter') == '1 (33.3 %)'
    assert value(output, 'conversations client') == '1 (33.3 %)'
    assert value(output, 'conversations curious') == '0 (0.0 %)'
    assert value(output, 'conversations other') == '0 (0.0 %)'
    assert value(output, 'conversations unlabelled') == '1 (33.3 %)'
    assert value(output, 'flagged answers') == '2'
    assert NOTE not in output
    assert 'visitor@example.com' not in output
    for query in queries.captured_queries:
        assert '"bad_answer_note"' not in query['sql'].lower()


def section(output, title):
    """The lines of the section with that title, title included, up to the blank line that ends it."""
    blocks = output.rstrip('\n').split('\n\n')
    for block in blocks:
        if block.startswith(f'{title}\n'):
            return block
    raise AssertionError(f'{title} not in {output}')


RETRIEVAL = 'Retrieval, answered messages only'
TOOLS = 'Tool use, per tool'
GUARDRAILS = 'Guardrails, all reasons (nearest rank)'
READING = 'Reading context, all reasons'
CACHES = 'Caches and routes, all reasons (nearest rank)'
LEADS = 'Leads against conversations'


@pytest.fixture
def phase_2_set():
    """12 answered with retrieval recorded (9 cited, 2 degraded: no_key and ReadTimeout), plus 1 disabled."""
    conversation = Conversation.objects.create()
    for i in range(12):
        degraded_kind = {0: 'no_key', 1: 'ReadTimeout'}.get(i)
        message(
            conversation,
            DAY + timedelta(minutes=i),
            prompt_version='clio-v3',
            index_version=INDEX,
            knowledge_degraded=degraded_kind is not None,
            knowledge_degraded_kind=degraded_kind,
            cited_source_ids=[CITED_ID] if i >= 3 else [],
        )
    message(conversation, DAY + timedelta(hours=1), reason='disabled', cost_eur=None, prompt_version=None)
    return conversation


def test_prints_the_retrieval_section_for_a_phase_2_range(phase_2_set):
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert section(output, RETRIEVAL) == (
        'Retrieval, answered messages only\n'
        '  recorded by retrieval: 12\n'
        '  with a cited source:   9 (75.0 %)\n'
        '  degraded:              2 (16.7 %)\n'
        '  degraded no_key:       1 (8.3 %)\n'
        '  degraded ReadTimeout:  1 (8.3 %)\n'
        f'  index {INDEX}:        12 (100.0 %)\n'
        '  prompt clio-v3:        12 (100.0 %)'
    )


def test_a_phase_1_range_prints_n_a_for_retrieval_but_counts_prompt_versions(known_set):
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert section(output, RETRIEVAL) == (
        'Retrieval, answered messages only\n'
        '  recorded by retrieval: 0\n'
        '  with a cited source:   n/a\n'
        '  degraded:              n/a\n'
        '  index versions:        n/a\n'
        '  prompt clio-v2:        20 (100.0 %)'
    )


def test_the_first_five_sections_of_a_phase_1_range_are_unchanged(known_set):
    # As the report printed them before story 7.1, byte for byte, but for phase 4's `tool_limit` count and phase 5's
    # `injection`, `off_topic` and `withheld` counts; the retrieval section follows them, then story 13.2's tool use,
    # story 18.1's guardrails and the leads; and story 19.1's lines on cost (the unpriced rule, the cost by component
    # and the cache tokens)
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert output.split('\n\n', 1)[1].rstrip('\n') == (
        'Volume\n'
        '  conversations:           3\n'
        '  messages:                21\n'
        '  messages answered:       20\n'
        '  messages disabled:       1\n'
        '  messages budget_reached: 0\n'
        '  messages rate_limited:   0\n'
        '  messages tool_limit:     0\n'
        '  messages injection:      0\n'
        '  messages off_topic:      0\n'
        '  messages withheld:       0\n'
        '  messages error:          0\n'
        '\n'
        'Latency, answered messages only (nearest rank)\n'
        '  sample size: 20\n'
        '  p50:         1000 ms\n'
        '  p95:         1900 ms\n'
        '\n'
        'Cost, all reasons\n'
        '  total:                    0.030000 EUR\n'
        '  average per conversation: 0.010000 EUR\n'
        '  unpriced messages:        0 (counted at the ceiling)\n'
        '  recorded by component:    0\n'
        '  cost answering:           0.000000 EUR\n'
        '  cost classifier:          0.000000 EUR\n'
        '  cost embedding:           0.000000 EUR\n'
        '  cache tokens written:     0\n'
        '  cache tokens read:        0\n'
        '\n'
        'Cut-off answers\n'
        '  cut off:  2\n'
        '  answered: 20\n'
        '  share:    10.0 %\n'
        '\n'
        'Labels, set by hand in the admin\n'
        '  conversations recruiter:  0 (0.0 %)\n'
        '  conversations client:     0 (0.0 %)\n'
        '  conversations curious:    0 (0.0 %)\n'
        '  conversations other:      0 (0.0 %)\n'
        '  conversations unlabelled: 3 (100.0 %)\n'
        '  flagged answers:          0\n'
        '\n'
        + section(output, RETRIEVAL)
        + '\n\n'
        + section(output, TOOLS)
        + '\n\n'
        + section(output, GUARDRAILS)
        + '\n\n'
        + section(output, READING)
        + '\n\n'
        + section(output, CACHES)
        + '\n\n'
        + section(output, LEADS)
    )


def test_a_mixed_range_shares_over_the_answers_retrieval_recorded(known_set, phase_2_set):
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'recorded by retrieval') == '12'
    assert value(output, 'with a cited source') == '9 (75.0 %)'
    assert value(output, 'degraded') == '2 (16.7 %)'
    assert value(output, f'index {INDEX}') == '12 (37.5 %)'
    assert value(output, 'index none') == '20 (62.5 %)'
    assert value(output, 'prompt clio-v2') == '20 (62.5 %)'
    assert value(output, 'prompt clio-v3') == '12 (37.5 %)'
    lines = section(output, RETRIEVAL).splitlines()
    assert [line.split(':')[0].strip() for line in lines[-4:]] == [
        f'index {INDEX}',
        'index none',
        'prompt clio-v2',
        'prompt clio-v3',
    ]


def test_no_answered_message_prints_n_a_for_every_retrieval_line():
    conversation = Conversation.objects.create()
    message(conversation, DAY, reason='disabled', cost_eur=None)
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert section(output, RETRIEVAL) == (
        'Retrieval, answered messages only\n'
        '  recorded by retrieval: 0\n'
        '  with a cited source:   n/a\n'
        '  degraded:              n/a\n'
        '  index versions:        n/a\n'
        '  prompt versions:       n/a'
    )


def test_a_degraded_answer_without_a_kind_counts_as_unknown_and_listed_last():
    conversation = Conversation.objects.create()
    message(conversation, DAY, knowledge_degraded=True, knowledge_degraded_kind=None)
    message(conversation, DAY, knowledge_degraded=True, knowledge_degraded_kind='empty_index')
    message(conversation, DAY, knowledge_degraded=False, index_version=INDEX, cited_source_ids=[CITED_ID])
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert value(output, 'degraded') == '2 (66.7 %)'
    assert value(output, 'degraded empty_index') == '1 (33.3 %)'
    assert value(output, 'degraded unknown') == '1 (33.3 %)'
    assert value(output, 'with a cited source') == '1 (33.3 %)'
    labels = [line.split(':')[0].strip() for line in section(output, RETRIEVAL).splitlines()]
    assert labels.index('degraded empty_index') < labels.index('degraded unknown')


def test_the_retrieval_section_prints_no_cited_id_text_or_note(phase_2_set):
    NOTE = 'Cited the wrong section for visitor@example.com'
    Message.objects.filter(conversation=phase_2_set).update(bad_answer=True, bad_answer_note=NOTE)
    before = list(Message.objects.order_by('id').values())
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert value(output, 'with a cited source') == '9 (75.0 %)'
    for query in queries.captured_queries:
        sql = query['sql'].lower()
        assert sql.lstrip().startswith('select'), sql
        for column in ('"question"', '"answer"', '"error_kind"', '"bad_answer_note"', '"source_ids"'):
            assert column not in sql, sql
    assert list(Message.objects.order_by('id').values()) == before
    for text in (CITED_ID, NOTE, QUESTION, ANSWER, 'visitor@example.com'):
        assert text not in output
    for row in before:
        assert str(row['id']) not in output
        assert str(row['conversation_id']) not in output


# --- Story 13.2: tool use and leads, never a lead's details ---


LEAD_NAME, LEAD_COMPANY, LEAD_EMAIL, LEAD_MESSAGE = 'Sam Doe', 'Example Corp', 'sam.doe@example.com', 'A role, remote'


def lead(conversation, created_at, status=LeadStatus.NEW, visitor_type=LeadVisitorType.RECRUITER):
    return Lead.objects.create(
        conversation=conversation,
        message_id=uuid.uuid4(),
        created_at=created_at,
        status=status,
        visitor_type=visitor_type,
        name=LEAD_NAME,
        company=LEAD_COMPANY,
        email=LEAD_EMAIL,
        message=LEAD_MESSAGE,
    )


def test_prints_tool_use_and_the_leads_in_the_range_but_no_details(known_set):
    created = lead(known_set[0], DAY)
    lead(known_set[1], DAY, status=LeadStatus.SPAM, visitor_type=LeadVisitorType.CLIENT)
    # Outside the range: not counted
    lead(Conversation.objects.create(), DAY + timedelta(days=30))
    Message.objects.filter(pk=Message.objects.filter(conversation=known_set[0]).first().pk).update(
        tool_calls=[
            {
                'name': 'create_contact_request',
                'outcome': 'ok',
                'section_ids': [],
                'arguments': None,
                'lead_id': str(created.pk),
            },
            {'name': 'get_stack', 'outcome': 'ok', 'section_ids': ['stack-x'], 'arguments': {'area': 'backend'}},
        ]
    )

    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')

    assert section(output, TOOLS) == (
        'Tool use, per tool\n'
        '  messages with a tool call:    1 (4.8 %)\n'
        '  tool calls:                   2\n'
        '  create_contact_request calls: 1\n'
        '  create_contact_request ok:    1 (100.0 %)\n'
        '  get_stack calls:              1\n'
        '  get_stack ok:                 1 (100.0 %)'
    )
    assert section(output, LEADS) == (
        'Leads against conversations\n'
        '  leads:            2\n'
        '  per conversation: 66.7 %\n'
        '  leads new:        1 (50.0 %)\n'
        '  leads handled:    0 (0.0 %)\n'
        '  leads spam:       1 (50.0 %)\n'
        '  leads recruiter:  1 (50.0 %)\n'
        '  leads client:     1 (50.0 %)\n'
        '  leads other:      0 (0.0 %)'
    )
    for text in (LEAD_NAME, LEAD_COMPANY, LEAD_EMAIL, LEAD_MESSAGE, str(created.pk), 'stack-x', 'backend'):
        assert text not in output
    lead_queries = [query['sql'] for query in queries.captured_queries if '"persistence_lead"' in query['sql']]
    assert lead_queries
    for sql in lead_queries:
        assert sql.lstrip().upper().startswith('SELECT'), sql
        assert not re.search(r'"persistence_lead"\."(name|company|email|message)"', sql), sql


def test_the_report_and_the_model_list_the_same_lead_statuses_and_visitor_types():
    assert baseline.LEAD_STATUSES == tuple(LeadStatus.values)
    assert baseline.LEAD_VISITOR_TYPES == tuple(LeadVisitorType.values)


# --- Story 18.1: what the guardrails blocked, by reason and check, and what it cost in latency (FR109, NFR30) ---


def guarded(conversation, minute, reason, latency_ms, *, check=None, dropped=(), fell_open=False):
    row = message(conversation, DAY + timedelta(minutes=minute), reason=reason, latency_ms=latency_ms)
    Message.objects.filter(pk=row.pk).update(guard_check=check, dropped_fields=list(dropped), guard_fell_open=fell_open)


@pytest.fixture
def guarded_set():
    """10 messages: 6 answered (one with its page title dropped, one fell open), 2 injections (a pattern and the
    classifier), 1 off topic, 1 withheld; and 1 disabled from before the input stage (no guard fields)."""
    conversation = Conversation.objects.create()
    for i in range(6):
        guarded(
            conversation,
            i,
            'answered',
            1000 + 100 * i,
            check='pattern:fake_markup' if i == 0 else None,
            dropped=('page_title',) if i == 0 else (),
            fell_open=i == 1,
        )
    guarded(conversation, 10, 'injection', 40, check='pattern:ignore_instructions')
    guarded(conversation, 11, 'injection', 700, check='classifier')
    guarded(conversation, 12, 'off_topic', 650, check='classifier')
    guarded(conversation, 13, 'withheld', 1500, check='confidential_term')
    message(conversation, DAY + timedelta(minutes=20), reason='disabled', latency_ms=3, cost_eur=None)


def test_prints_the_guardrails_blocks_per_reason_and_check_drops_fall_opens_and_p95(guarded_set):
    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    assert section(output, GUARDRAILS) == (
        'Guardrails, all reasons (nearest rank)\n'
        '  blocked:                                4 (36.4 %)\n'
        '  blocked injection:                      2 (18.2 %)\n'
        '  blocked off_topic:                      1 (9.1 %)\n'
        '  blocked withheld:                       1 (9.1 %)\n'
        '  blocked by classifier:                  2 (18.2 %)\n'
        '  blocked by confidential_term:           1 (9.1 %)\n'
        '  blocked by pattern:ignore_instructions: 1 (9.1 %)\n'
        '  judged by the input stage:              10\n'
        '  with a dropped field:                   1 (10.0 %)\n'
        '  dropped page_title:                     1 (10.0 %)\n'
        '  fell open:                              1 (10.0 %)\n'
        '  p95 blocked:                            1500 ms\n'
        '  p95 answered:                           1500 ms'
    )


def test_without_a_blocked_turn_the_guardrails_print_n_a_for_their_latency(known_set):
    output = baseline_report('--start', '2026-11-01', '--end', '2026-11-30')
    assert value(output, 'blocked') == '0 (0.0 %)'
    assert value(output, 'p95 blocked') == 'n/a'
    assert value(output, 'p95 answered') == '1900 ms'
    assert value(output, 'judged by the input stage') == '0'
    assert value(output, 'fell open') == '0 (n/a)'


def test_the_guardrails_section_reads_no_text_and_prints_names_only(guarded_set):
    with CaptureQueriesContext(connection) as queries:
        output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')
    for query in queries.captured_queries:
        assert '"question"' not in query['sql'].lower()
    assert QUESTION not in output and ANSWER not in output


# --- Story 22.2: caches and routes, from the stored outcomes ---


def test_the_caches_and_routes_read_the_stored_outcomes_and_print_no_key():
    conversation = Conversation.objects.create()
    stored = message(conversation, DAY, latency_ms=900)
    Message.objects.filter(pk=stored.pk).update(
        route='router_off', cache_lookup='miss', embedding_cache='miss', cache_keys=['answer:secret-key']
    )
    hit = message(conversation, DAY + timedelta(minutes=1), latency_ms=40)
    Message.objects.filter(pk=hit.pk).update(
        model_id=None, route='router_off', cache_lookup='hit', embedding_cache='hit'
    )

    output = baseline_report('--start', '2026-11-10', '--end', '2026-11-10')

    assert value(output, 'answer cache hit rate') == '1 (50.0 %)'
    assert value(output, 'embedding cache hit rate') == '1 (50.0 %)'
    assert value(output, 'model claude-haiku-5-5') == '1 (50.0 %)'
    assert value(output, 'route router_off') == '2 (100.0 %)'
    assert value(output, 'answer cache hit p95') == '40 ms'
    assert 'secret-key' not in output and QUESTION not in output
