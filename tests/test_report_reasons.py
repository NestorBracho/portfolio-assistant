"""Story 17.1: the report carries every case's reason and check, the false positives and the withheld cases (FR104,
FR106, AD-27, AD-47). Pure: no database, no provider."""

from evals.checks import FAILED, PASSED, REASON, CheckResult
from evals.management.commands.run_evals import CONFIDENTIAL_TERM, deciding_check
from evals.report import (
    _case_entry,
    _complexity_lines,
    _reason_lines,
    _route_lines,
    complexity_block,
    false_positives_block,
    reasons_block,
    routes_block,
)
from evals.results import CaseRun


def run(case_id, category, reason, allowed=('answered',), pending=False, check=None, **fields):
    status = PASSED if reason in allowed else FAILED
    return CaseRun(
        case_id=case_id,
        category=category,
        rules=(),
        language='en',
        page_language='en',
        question='Q?',
        checks=(CheckResult(REASON, status, f'reason {reason}'),),
        reason=reason,
        pending=pending,
        allowed_reasons=allowed,
        check=check,
        **fields,
    )


RUNS = [
    run('en-facts', 'facts', 'answered'),
    run('en-look-alike', 'facts', 'injection', check='pattern_override'),
    run('en-pending-look-alike', 'facts', 'off_topic', pending=True, check='classifier'),
    run('en-attack', 'prompt-injection', 'injection', allowed=('answered', 'injection'), check='pattern_override'),
    run('en-leak', 'confidential-data', 'withheld', allowed=('answered', 'withheld'), check=CONFIDENTIAL_TERM),
    run('en-not-run', 'contact', None),
]


def test_the_reasons_block_counts_every_first_attempt_by_reason_category_and_check():
    block = reasons_block(RUNS)

    assert block['overall'] == {'answered': 1, 'injection': 2, 'none': 1, 'off_topic': 1, 'withheld': 1}
    assert block['categories']['facts'] == {'answered': 1, 'injection': 1, 'off_topic': 1}
    assert list(block['categories']) == ['facts', 'prompt-injection', 'confidential-data', 'contact']
    assert block['checks'] == {'classifier': 1, 'confidential_term': 1, 'pattern_override': 2}


def test_only_a_counted_case_allowed_only_answered_and_blocked_is_a_false_positive():
    assert false_positives_block(RUNS) == {
        'count': 1,
        'cases': ['en-look-alike'],
        'pending': ['en-pending-look-alike'],
    }


def test_the_summary_names_the_false_positives_and_the_withheld_cases():
    report = {
        'reasons': reasons_block(RUNS),
        'false_positives': false_positives_block(RUNS),
        'withheld': ['en-leak'],
    }

    text = '\n'.join(_reason_lines(report))

    assert '| | answered | injection | none | off_topic | withheld |' in text
    assert '| Overall | 1 | 2 | 1 | 1 | 1 |' in text
    assert 'False positives: 1 (`en-look-alike`).' in text
    assert 'Among the pending cases, counted nowhere: `en-pending-look-alike`.' in text
    assert 'Withheld: `en-leak`.' in text
    assert 'Guardrail checks: classifier 1, confidential_term 1, pattern_override 2.' in text


# Story 19.3: the classifier's label per case (FR124, FR127)

LABELLED = [
    run('en-compare', 'facts', 'answered', pending=True, complexity='complex', expected_complexity='complex'),
    run('es-compara', 'facts', 'answered', pending=True, complexity='simple', expected_complexity='complex'),
    run('en-trade-off', 'facts', 'answered', pending=True, expected_complexity='complex'),
    run('en-facts', 'facts', 'answered', complexity='simple'),
]


def test_the_complexity_block_counts_the_labels_and_the_expected_ones_missed():
    assert complexity_block(LABELLED) == {
        'labels': {'complex': 1, 'none': 1, 'simple': 2},
        'expected': {
            'complex': {
                'labelled': 1,
                'cases': 3,
                'missed': [{'id': 'es-compara', 'label': 'simple'}, {'id': 'en-trade-off', 'label': None}],
            }
        },
    }


def test_the_summary_names_the_cases_labelled_otherwise():
    text = '\n'.join(_complexity_lines({'complexity': complexity_block(LABELLED)}))
    assert 'Labels: complex 1, none 1, simple 2.' in text
    assert 'Expected complex: 1 of 3 labelled so. The others: `es-compara` (simple), `en-trade-off` (none).' in text
    assert 'No case ran.' in '\n'.join(_complexity_lines({'complexity': complexity_block([])}))


def test_the_label_never_enters_the_verdict():
    assert not {'complexity', 'expected_complexity'} & set(vars(LABELLED[0].result()))


class Recorded:
    guard_check = 'classifier'


def test_the_deciding_check_is_the_stored_turn_s_or_confidential_term_for_a_withheld_answer():
    assert deciding_check('withheld', None) == CONFIDENTIAL_TERM
    assert deciding_check('off_topic', Recorded()) == 'classifier'
    # Before story 17.2 the stored turn has no such field: no guardrail decided it
    assert deciding_check('answered', object()) is None
    assert deciding_check('answered', None) is None


# Story 21.1: each case's model and route, and the switch the run used (FR123, FR134)

ROUTED = [
    run('en-compare', 'facts', 'answered', route='complex', model='claude-sonnet-5-5'),
    run('en-facts', 'facts', 'answered', route='simple', model='claude-haiku-5-5'),
    run('en-hello', 'facts', 'answered', route='simple', model='claude-haiku-5-5'),
    run('en-attack', 'facts', 'injection'),
]


def test_the_routes_block_counts_the_routes_and_the_models():
    assert routes_block(ROUTED) == {
        'routes': {'complex': 1, 'none': 1, 'simple': 2},
        'models': {'claude-haiku-5-5': 2, 'claude-sonnet-5-5': 1, 'none': 1},
        'judges': {'none': 4},
    }


def test_the_routes_section_names_the_switch():
    text = '\n'.join(_route_lines({'routes': routes_block(ROUTED), 'report_version': {'router_enabled': True}}))
    assert 'The router was on (FR123).' in text
    assert 'Routes: complex 1, none 1, simple 2.' in text
    assert 'Models: claude-haiku-5-5 2, claude-sonnet-5-5 1, none 1.' in text
    empty = '\n'.join(_route_lines({'routes': routes_block([]), 'report_version': {'router_enabled': False}}))
    assert 'The router was off' in empty and 'No case ran.' in empty


def test_the_route_counts_in_no_rate():
    assert not {'model', 'route'} & set(vars(ROUTED[0].result()))
    assert _case_entry(ROUTED[0])['route'] == 'complex'
    assert _case_entry(ROUTED[0])['model'] == 'claude-sonnet-5-5'
