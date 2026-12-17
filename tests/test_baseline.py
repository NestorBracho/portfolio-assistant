"""Story 4.1: the baseline computations, on plain rows, with no database."""

import subprocess
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from assistant.core.pricing import ModelPrice, Prices
from assistant.core.turn import Reason
from assistant.persistence import baseline
from assistant.persistence.baseline import Section, percentile, render

# The prices an unpriced message is counted with: a ceiling of 1 USD in, 5 out, 1.25 cache write and 1 cache read
# (the highest input rate, above the configured 0.1) per million tokens, at 1 EUR per USD
PRICES = Prices(
    per_model={
        'claude-cheap': ModelPrice(Decimal('0.5'), Decimal('5'), Decimal('1.25'), Decimal('0.05')),
        'claude-strong': ModelPrice(Decimal('1'), Decimal('2'), Decimal('1'), Decimal('0.1')),
    },
    usd_to_eur=Decimal(1),
)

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
    prompt_version='clio-v2',
    index_version=None,
    knowledge_degraded=None,
    knowledge_degraded_kind=None,
    cited_source_ids=None,
    tool_calls=None,
    guard_check=None,
    dropped_fields=None,
    guard_fell_open=None,
    reading_context=None,
    cache_write_tokens=None,
    cache_read_tokens=None,
    cost_answering_eur=None,
    cost_classifier_eur=None,
    cost_embedding_eur=None,
    model_id=None,
    route=None,
    cache_lookup=None,
    embedding_cache=None,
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
        'prompt_version': prompt_version,
        'index_version': index_version,
        'knowledge_degraded': knowledge_degraded,
        'knowledge_degraded_kind': knowledge_degraded_kind,
        'cited_source_ids': cited_source_ids,
        'tool_calls': tool_calls,
        'guard_check': guard_check,
        'dropped_fields': dropped_fields,
        'guard_fell_open': guard_fell_open,
        'reading_context': reading_context,
        'cache_write_tokens': cache_write_tokens,
        'cache_read_tokens': cache_read_tokens,
        'cost_answering_eur': cost_answering_eur,
        'cost_classifier_eur': cost_classifier_eur,
        'cost_embedding_eur': cost_embedding_eur,
        'model_id': model_id,
        'route': route,
        'cache_lookup': cache_lookup,
        'embedding_cache': embedding_cache,
    }


def report(rows, lead_rows=()):
    return baseline.report(rows, lead_rows, prices=PRICES)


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
        ('messages tool_limit', '0'),
        ('messages injection', '0'),
        ('messages off_topic', '0'),
        ('messages withheld', '0'),
        ('messages error', '0'),
    ]
    latency = numbers['Latency, answered messages only (nearest rank)']
    assert latency == {'sample size': '20', 'p50': '1000 ms', 'p95': '1900 ms'}
    cost = numbers['Cost, all reasons']
    assert cost['total'] == '0.030000 EUR'
    assert cost['average per conversation'] == '0.010000 EUR'
    assert cost['unpriced messages'] == '0 (counted at the ceiling)'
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
        'unpriced messages': '0 (counted at the ceiling)',
        'recorded by component': '0',
        'cost answering': '0.000000 EUR',
        'cost classifier': '0.000000 EUR',
        'cost embedding': '0.000000 EUR',
        'cache tokens written': '0',
        'cache tokens read': '0',
    }


def test_euros_round_half_up_at_a_tie():
    rows = [row(CONVERSATIONS[0], cost_eur=Decimal('0.000001')), row(CONVERSATIONS[1], cost_eur=None)]
    # 0.0000005 per conversation: half-even would give 0.000000
    assert lines(report(rows))['Cost, all reasons']['average per conversation'] == '0.000001 EUR'


def test_messages_with_tokens_but_no_cost_are_counted_as_unpriced_at_the_ceiling():
    rows = [
        # Before story 19.1: no cache tokens, no components. 1200 x 1 + 300 x 5 = 2700 USD per million
        row(CONVERSATIONS[0], cost_eur=None, input_tokens=1200, output_tokens=300),
        row(CONVERSATIONS[0], cost_eur=None, input_tokens=900),
        row(CONVERSATIONS[1], cost_eur=None, output_tokens=0),
        # A static reply: no tokens, no cost, nothing missing
        row(CONVERSATIONS[1], reason='disabled', cost_eur=None),
        row(CONVERSATIONS[2], cost_eur=Decimal('0.002000'), input_tokens=500, output_tokens=100),
    ]
    cost = lines(report(rows))['Cost, all reasons']
    assert cost['unpriced messages'] == '3 (counted at the ceiling)'
    # 0.002 + 0.0027 + 0.0009 + 0
    assert cost['total'] == '0.005600 EUR'


def test_an_unpriced_message_counts_its_cache_tokens_at_the_ceiling_and_its_recorded_components():
    rows = [
        # 1000 x 1 + 100 x 5 + 2000 x 1.25 + 10000 x 1 = 14000 USD per million, plus the classifier and embedding
        row(
            CONVERSATIONS[0],
            cost_eur=None,
            input_tokens=1000,
            output_tokens=100,
            cache_write_tokens=2000,
            cache_read_tokens=10000,
            cost_classifier_eur=Decimal('0.000300'),
            cost_embedding_eur=Decimal('0.000010'),
        ),
        row(
            CONVERSATIONS[1],
            cost_eur=Decimal('0.001500'),
            input_tokens=100,
            output_tokens=10,
            cache_write_tokens=0,
            cache_read_tokens=4000,
            cost_answering_eur=Decimal('0.001000'),
            cost_classifier_eur=Decimal('0.000400'),
            cost_embedding_eur=Decimal('0.000100'),
        ),
    ]
    assert lines(report(rows))['Cost, all reasons'] == {
        'total': '0.015810 EUR',
        'average per conversation': '0.007905 EUR',
        'unpriced messages': '1 (counted at the ceiling)',
        'recorded by component': '2',
        'cost answering': '0.015000 EUR',
        'cost classifier': '0.000700 EUR',
        'cost embedding': '0.000110 EUR',
        'cache tokens written': '2000',
        'cache tokens read': '14000',
    }


def test_the_counted_cost_of_one_message():
    priced = row(CONVERSATIONS[0], cost_eur=Decimal('0.000700'), input_tokens=10)
    static = row(CONVERSATIONS[0], reason='disabled', cost_eur=None, cost_classifier_eur=None)
    cache_only = row(CONVERSATIONS[0], cost_eur=None, input_tokens=0, output_tokens=0, cache_read_tokens=1_000_000)
    assert baseline.counted_cost_eur(priced, PRICES) == Decimal('0.000700')
    assert baseline.counted_cost_eur(static, PRICES) == 0
    assert baseline.counted_cost_eur(cache_only, PRICES) == Decimal('1')


def test_unpriced_rows_count_as_spend_eur_does_and_the_components_add_up_to_the_total():
    rows = [
        # No answering call, the classifier's cost recorded (an off_topic turn whose classifier was unpriced)
        row(CONVERSATIONS[0], reason='off_topic', cost_eur=None, cost_classifier_eur=Decimal('0.000400')),
        # Answering priced and recorded, an unknown classifier stored at its ceiling: no ceiling for the answering
        row(
            CONVERSATIONS[1],
            cost_eur=None,
            input_tokens=1000,
            output_tokens=100,
            cache_write_tokens=0,
            cache_read_tokens=0,
            cost_answering_eur=Decimal('0.001000'),
            cost_classifier_eur=Decimal('0.000600'),
        ),
        # Before story 19.1: tokens, no components; 2000 x 1 + 200 x 5 = 3000 USD per million at the ceiling
        row(CONVERSATIONS[2], cost_eur=None, input_tokens=2000, output_tokens=200),
    ]
    cost = lines(report(rows))['Cost, all reasons']
    assert cost['unpriced messages'] == '3 (counted at the ceiling)'
    assert cost['total'] == '0.005000 EUR'
    components = sum(Decimal(cost[f'cost {name}'].split()[0]) for name in ('answering', 'classifier', 'embedding'))
    assert f'{components} EUR' == cost['total']
    assert (cost['cost answering'], cost['cost classifier']) == ('0.004000 EUR', '0.001000 EUR')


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
    # After every message section, and before the leads, which always print last
    assert text.index('Tool use, per tool') < text.index('Flagged\n  flagged answers: 1') < text.index('Leads against')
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


def test_retrieval_prints_right_after_labels_then_tools_guardrails_reading_context_and_leads_last():
    titles = [section.title for section in report([row(CONVERSATIONS[0])])]
    assert titles[-7:] == [
        'Labels, set by hand in the admin',
        'Retrieval, answered messages only',
        'Tool use, per tool',
        'Guardrails, all reasons (nearest rank)',
        'Reading context, all reasons',
        'Caches and routes, all reasons (nearest rank)',
        'Leads against conversations',
    ]


def test_retrieval_shares_over_the_answers_it_recorded():
    rows = [
        row(CONVERSATIONS[0], index_version='abc', knowledge_degraded=False, cited_source_ids=['s-1']),
        row(CONVERSATIONS[0], index_version='abc', knowledge_degraded=False, cited_source_ids=[]),
        row(CONVERSATIONS[1], knowledge_degraded=True, knowledge_degraded_kind='no_key', prompt_version='clio-v3'),
        row(CONVERSATIONS[1], knowledge_degraded=True, knowledge_degraded_kind='empty_index'),
        # Phase 1: retrieval recorded nothing, so it is left out of the shares but counted in the versions
        row(CONVERSATIONS[2]),
        # A static reply is not an answer
        row(CONVERSATIONS[2], reason='disabled', cost_eur=None, knowledge_degraded=False),
    ]
    assert baseline.retrieval(rows).lines == (
        ('recorded by retrieval', '4'),
        ('with a cited source', '1 (25.0 %)'),
        ('degraded', '2 (50.0 %)'),
        ('degraded empty_index', '1 (25.0 %)'),
        ('degraded no_key', '1 (25.0 %)'),
        ('index abc', '2 (40.0 %)'),
        ('index none', '3 (60.0 %)'),
        ('prompt clio-v2', '4 (80.0 %)'),
        ('prompt clio-v3', '1 (20.0 %)'),
    )


def test_retrieval_with_nothing_recorded_prints_n_a():
    assert baseline.retrieval([row(CONVERSATIONS[0], prompt_version=None)]).lines == (
        ('recorded by retrieval', '0'),
        ('with a cited source', 'n/a'),
        ('degraded', 'n/a'),
        ('index versions', 'n/a'),
        ('prompt none', '1 (100.0 %)'),
    )
    assert baseline.retrieval([]).lines == (
        ('recorded by retrieval', '0'),
        ('with a cited source', 'n/a'),
        ('degraded', 'n/a'),
        ('index versions', 'n/a'),
        ('prompt versions', 'n/a'),
    )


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
        'prompt_version',
        'index_version',
        'knowledge_degraded',
        'knowledge_degraded_kind',
        'cited_source_ids',
        'tool_calls',
        'guard_check',
        'dropped_fields',
        'guard_fell_open',
        'reading_context',
        'cache_write_tokens',
        'cache_read_tokens',
        'cost_answering_eur',
        'cost_classifier_eur',
        'cost_embedding_eur',
        'model_id',
        'route',
        'cache_lookup',
        'embedding_cache',
    )
    for text_field in ('question', 'answer', 'error_kind', 'bad_answer_note', 'source_ids'):
        assert text_field not in baseline.METRIC_FIELDS


def test_the_module_imports_no_django():
    code = 'import sys, assistant.persistence.baseline; print(any(m.split(".")[0] == "django" for m in sys.modules))'
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True, cwd=ROOT)
    assert result.stdout.strip() == 'False'


# --- Story 13.2: tool use per tool, and leads against conversations ---


def call(name, outcome, **fields):
    return {'name': name, 'outcome': outcome, 'section_ids': [], 'arguments': None, 'lead_id': None, **fields}


def test_tool_use_counts_calls_and_outcomes_per_tool_by_name():
    rows = [
        row(CONVERSATIONS[0], tool_calls=[call('get_stack', 'ok'), call('get_case_study', 'ok')]),
        row(CONVERSATIONS[0], tool_calls=[call('get_case_study', 'invalid'), call('get_case_study', 'ok')]),
        row(CONVERSATIONS[1], tool_calls=[call('create_contact_request', 'ok', lead_id=str(uuid.uuid4()))]),
        row(CONVERSATIONS[1], tool_calls=[call('Unknown_tool', 'invalid')]),
        row(CONVERSATIONS[2]),
    ]
    assert baseline.tools(rows).lines == (
        ('messages with a tool call', '4 (80.0 %)'),
        ('tool calls', '6'),
        ('create_contact_request calls', '1'),
        ('create_contact_request ok', '1 (100.0 %)'),
        ('get_case_study calls', '3'),
        ('get_case_study invalid', '1 (33.3 %)'),
        ('get_case_study ok', '2 (66.7 %)'),
        ('get_stack calls', '1'),
        ('get_stack ok', '1 (100.0 %)'),
        ('Unknown_tool calls', '1'),
        ('Unknown_tool invalid', '1 (100.0 %)'),
    )


def test_tool_use_with_no_rows_or_no_calls():
    assert baseline.tools([]).lines == (('messages with a tool call', '0 (n/a)'), ('tool calls', '0'))
    assert baseline.tools([row(CONVERSATIONS[0])]).lines == (
        ('messages with a tool call', '0 (0.0 %)'),
        ('tool calls', '0'),
    )


def test_tool_use_prints_no_argument_section_or_lead_id():
    lead_id = str(uuid.uuid4())
    rows = [
        row(
            CONVERSATIONS[0],
            tool_calls=[
                call('get_case_study', 'ok', section_ids=['case-secret-section'], arguments={'slug': 'secret-slug'}),
                call('create_contact_request', 'ok', lead_id=lead_id),
            ],
        )
    ]
    text = render([baseline.tools(rows)])
    for value in ('case-secret-section', 'secret-slug', lead_id):
        assert value not in text


def lead(conversation, status='new', visitor_type='recruiter'):
    return {'conversation_id': conversation, 'status': status, 'visitor_type': visitor_type}


def test_leads_against_conversations_by_status_and_visitor_type():
    rows = [row(conversation) for conversation in CONVERSATIONS] + [row(uuid.uuid4())]
    leads = [
        lead(CONVERSATIONS[0]),
        lead(CONVERSATIONS[1], status='handled', visitor_type='client'),
        lead(CONVERSATIONS[2], status='spam', visitor_type='other'),
    ]
    assert lines(report(rows, leads))['Leads against conversations'] == {
        'leads': '3',
        'per conversation': '75.0 %',
        'leads new': '1 (33.3 %)',
        'leads handled': '1 (33.3 %)',
        'leads spam': '1 (33.3 %)',
        'leads recruiter': '1 (33.3 %)',
        'leads client': '1 (33.3 %)',
        'leads other': '1 (33.3 %)',
    }


def test_no_lead_prints_zeros_and_n_a():
    assert dict(baseline.leads([row(CONVERSATIONS[0])], []).lines) == {
        'leads': '0',
        'per conversation': '0.0 %',
        **{f'leads {status}': '0 (n/a)' for status in baseline.LEAD_STATUSES},
        **{f'leads {kind}': '0 (n/a)' for kind in baseline.LEAD_VISITOR_TYPES},
    }
    assert dict(baseline.leads([], []).lines)['per conversation'] == 'n/a'


def test_the_lead_fields_hold_no_details():
    # Exact: adding a field is a deliberate change to this test (NFR16)
    assert baseline.LEAD_FIELDS == ('conversation_id', 'status', 'visitor_type')


def test_guardrails_count_blocks_over_every_message_and_drops_and_fall_opens_over_those_the_stage_judged():
    rows = [
        row(CONVERSATIONS[0], latency_ms=900, guard_fell_open=False, dropped_fields=[]),
        row(CONVERSATIONS[0], latency_ms=1100, guard_fell_open=True, dropped_fields=[]),
        row(
            CONVERSATIONS[1],
            latency_ms=1000,
            guard_fell_open=False,
            dropped_fields=['page_title'],
            guard_check='classifier',
        ),
        row(
            CONVERSATIONS[1],
            reason='injection',
            latency_ms=30,
            guard_check='pattern:reveal_prompt',
            guard_fell_open=False,
        ),
        row(
            CONVERSATIONS[2], reason='withheld', latency_ms=1200, guard_check='confidential_term', guard_fell_open=False
        ),
        # Before the input stage existed: no guard field
        row(CONVERSATIONS[2]),
    ]
    assert baseline.guardrails(rows).lines == (
        ('blocked', '2 (33.3 %)'),
        ('blocked injection', '1 (16.7 %)'),
        ('blocked off_topic', '0 (0.0 %)'),
        ('blocked withheld', '1 (16.7 %)'),
        ('blocked by confidential_term', '1 (16.7 %)'),
        ('blocked by pattern:reveal_prompt', '1 (16.7 %)'),
        ('judged by the input stage', '5'),
        ('with a dropped field', '1 (20.0 %)'),
        ('dropped page_title', '1 (20.0 %)'),
        ('fell open', '1 (20.0 %)'),
        ('p95 blocked', '1200 ms'),
        ('p95 answered', '1100 ms'),
    )


def test_guardrails_print_n_a_without_messages_or_blocks():
    assert dict(baseline.guardrails([]).lines) == {
        'blocked': '0 (n/a)',
        'blocked injection': '0 (n/a)',
        'blocked off_topic': '0 (n/a)',
        'blocked withheld': '0 (n/a)',
        'judged by the input stage': '0',
        'with a dropped field': '0 (n/a)',
        'fell open': '0 (n/a)',
        'p95 blocked': 'n/a',
        'p95 answered': 'n/a',
    }


# --- Story 22.2: caches and routes ---


def test_caches_and_routes_give_hit_rates_shares_and_cost_and_p95_by_model_and_by_lookup():
    first, second = CONVERSATIONS[:2]
    rows = [
        # A first question stored, then the same question served from the cache: no model, no tokens
        row(
            first,
            latency_ms=900,
            cost_eur=Decimal('0.004000'),
            model_id='claude-cheap',
            route='router_off',
            cache_lookup='miss',
            embedding_cache='miss',
        ),
        row(
            second,
            latency_ms=50,
            cost_eur=Decimal('0.000200'),
            route='router_off',
            cache_lookup='hit',
            embedding_cache='hit',
        ),
        # A follow-up: never cacheable, answered by the strong model
        row(
            second,
            latency_ms=2000,
            cost_eur=Decimal('0.010000'),
            model_id='claude-strong',
            route='complex',
            cache_lookup='not_cacheable:history',
            embedding_cache='miss',
        ),
        # A static reply before the router and the caches
        row(first, reason='disabled', latency_ms=3, cost_eur=None),
    ]
    assert dict(baseline.caches_and_routes(rows).lines) == {
        # A follow-up is never looked up: the rate is over the hit and the miss
        'answer cache hit rate': '1 (50.0 %)',
        'embedding cache hit rate': '1 (33.3 %)',
        'answer cache hit': '1 (33.3 %)',
        'answer cache miss': '1 (33.3 %)',
        'answer cache not_cacheable:history': '1 (33.3 %)',
        'embedding cache hit': '1 (33.3 %)',
        'embedding cache miss': '2 (66.7 %)',
        'model claude-cheap': '1 (25.0 %)',
        'model claude-strong': '1 (25.0 %)',
        'model none': '2 (50.0 %)',
        'route complex': '1 (25.0 %)',
        'route router_off': '2 (50.0 %)',
        'route none': '1 (25.0 %)',
        'model claude-cheap messages': '1',
        'model claude-cheap mean cost': '0.004000 EUR',
        'model claude-cheap p95': '900 ms',
        'model claude-strong messages': '1',
        'model claude-strong mean cost': '0.010000 EUR',
        'model claude-strong p95': '2000 ms',
        'model none messages': '2',
        'model none mean cost': '0.000100 EUR',
        'model none p95': '50 ms',
        'answer cache hit messages': '1',
        'answer cache hit mean cost': '0.000200 EUR',
        'answer cache hit p95': '50 ms',
        'answer cache miss messages': '1',
        'answer cache miss mean cost': '0.004000 EUR',
        'answer cache miss p95': '900 ms',
        'answer cache not_cacheable messages': '1',
        'answer cache not_cacheable mean cost': '0.010000 EUR',
        'answer cache not_cacheable p95': '2000 ms',
        'answer cache none messages': '1',
        'answer cache none mean cost': '0.000000 EUR',
        'answer cache none p95': '3 ms',
    }


def test_caches_and_routes_before_phase_6_print_n_a_for_the_hit_rates():
    lines_ = dict(baseline.caches_and_routes([row(CONVERSATIONS[0], model_id='claude-cheap')]).lines)
    assert lines_['answer cache hit rate'] == 'n/a'
    assert lines_['embedding cache hit rate'] == 'n/a'
    assert lines_['model claude-cheap'] == '1 (100.0 %)'
    assert lines_['route none'] == '1 (100.0 %)'
    assert dict(baseline.caches_and_routes([]).lines) == {
        'answer cache hit rate': 'n/a',
        'embedding cache hit rate': 'n/a',
    }
