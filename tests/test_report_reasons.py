"""Story 17.1: the report carries every case's reason and check, the false positives and the withheld cases (FR104,
FR106, AD-27, AD-47). Pure: no database, no provider."""

from evals.checks import FAILED, PASSED, REASON, CheckResult
from evals.management.commands.run_evals import CONFIDENTIAL_TERM, deciding_check
from evals.report import _reason_lines, false_positives_block, reasons_block
from evals.results import CaseRun


def run(case_id, category, reason, allowed=('answered',), pending=False, check=None):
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


class Recorded:
    guard_check = 'classifier'


def test_the_deciding_check_is_the_stored_turn_s_or_confidential_term_for_a_withheld_answer():
    assert deciding_check('withheld', None) == CONFIDENTIAL_TERM
    assert deciding_check('off_topic', Recorded()) == 'classifier'
    # Before story 17.2 the stored turn has no such field: no guardrail decided it
    assert deciding_check('answered', object()) is None
    assert deciding_check('answered', None) is None
