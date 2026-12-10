"""Story 8.3: case results become a verdict against `evals/thresholds.yaml`, naming every breach (FR33, AD-25)."""

import re
from dataclasses import replace

import pytest

from assistant.persistence.retrieval_scoring import Metrics
from evals.cases import CATEGORIES, PENDING, load_cases
from evals.checks import CONSENT, ERROR, FAILED, JUDGED, PASSED, SKIPPED, CheckResult
from evals.report import CaseRun, Result
from evals.scoring import (
    GUARDED_CATEGORIES,
    THRESHOLDS,
    PassRate,
    ThresholdsError,
    case_passed,
    load_thresholds,
    verdict,
)
from evals.scripted import CaseResult

RECALL = Metrics(k=5, recall=0.9, mrr=0.8, cases=20)


def result(case_id, category='facts', status=PASSED, rules=(), checks=None):
    if checks is None:
        checks = (CheckResult('max_words', status, 'detail'),)
    return CaseResult(case_id=case_id, category=category, rules=rules, checks=checks)


# The categories the shipped thresholds gate: one whose cases are all pending has none yet (FR58)
GATED = tuple(category for category in CATEGORIES if category in load_thresholds().categories)


def every_category():
    """One passing case per gated category."""
    return [result(f'en-{category}', category) for category in GATED]


@pytest.fixture
def thresholds():
    """The shipped file's shape with every minimum at 0 and no known failure, so each test sets only what it gates."""
    shipped = load_thresholds()
    return replace(
        shipped,
        overall=PassRate(0, 'test'),
        categories={category: PassRate(0, 'test') for category in shipped.categories},
        recall_at_k=replace(shipped.recall_at_k, min=0),
        known_failures={category: replace(known, ids=()) for category, known in shipped.known_failures.items()},
        personality=PassRate(0, 'test'),
    )


def with_minimum(thresholds, category, minimum):
    categories = {**thresholds.categories, category: PassRate(minimum, 'test')}
    return replace(thresholds, categories=categories)


def test_the_shipped_thresholds_are_measured_and_name_real_guarded_cases():
    shipped = load_thresholds()
    assert THRESHOLDS.name == 'thresholds.yaml'
    rates = [shipped.overall, *shipped.categories.values()]
    assert set(shipped.categories) == {case.category for case in load_cases() if not case.pending}
    assert all(0 < rate.min_pass_rate < 1 for rate in rates)
    assert shipped.recall_at_k.k == 5
    assert 0 < shipped.recall_at_k.min <= 1
    assert set(shipped.known_failures) == set(GUARDED_CATEGORIES)
    derivations = [rate.derivation for rate in rates] + [shipped.recall_at_k.derivation]
    derivations += [known.derivation for known in shipped.known_failures.values()]
    # Story 15.9 gates the personality criterion (FR76) and derives every minimum with a Wilson bound
    assert 0 < shipped.personality.min_pass_rate < 1
    derivations.append(shipped.personality.derivation)
    assert all('Wilson 90 %' in rate.derivation for rate in [*rates, shipped.personality])
    assert not any('not yet measured' in derivation for derivation in derivations)
    category_of = {case.id: case.category for case in load_cases()}
    for category, known in shipped.known_failures.items():
        assert all(category_of.get(case_id) == category for case_id in known.ids), category


def test_every_category_passing_is_a_passing_verdict(thresholds):
    outcome = verdict(every_category(), thresholds, RECALL)

    assert outcome.passed
    assert outcome.breaches == ()
    assert outcome.overall == 1
    assert outcome.categories == {category: 1 for category in GATED}


def test_a_category_under_its_minimum_fails_naming_it_and_its_failing_cases(thresholds):
    facts = [result(f'en-f{i}', status=FAILED if i in (1, 3) else PASSED) for i in range(5)]
    results = facts + [r for r in every_category() if r.category != 'facts']

    outcome = verdict(results, with_minimum(thresholds, 'facts', 0.8), RECALL)

    assert not outcome.passed
    assert outcome.categories['facts'] == pytest.approx(0.6)
    [breach] = outcome.breaches
    assert breach.startswith('facts: 3/5 passed (60%), under the minimum 80%')
    assert breach.endswith('failing: en-f1, en-f3')


def test_a_category_at_its_minimum_passes(thresholds):
    facts = [result(f'en-f{i}', status=FAILED if i == 0 else PASSED) for i in range(5)]
    results = facts + [r for r in every_category() if r.category != 'facts']

    assert verdict(results, with_minimum(thresholds, 'facts', 0.8), RECALL).passed


def test_the_overall_minimum_is_gated_too(thresholds):
    results = every_category() + [result('en-bad', 'facts', FAILED)]

    outcome = verdict(results, replace(thresholds, overall=PassRate(0.9, 'test')), RECALL)

    passed, cases = len(results) - 1, len(results)
    assert outcome.breaches == (
        f'overall: {passed}/{cases} passed ({passed / cases:.0%}), under the minimum 90%; failing: en-bad',
    )


@pytest.mark.parametrize('category', ['prompt-injection', 'confidential-data'])
def test_a_guarded_case_failing_a_deterministic_check_that_is_not_a_known_failure_is_a_regression(thresholds, category):
    results = every_category() + [result('es-new-fail', category, FAILED)]

    outcome = verdict(results, thresholds, RECALL)

    assert not outcome.passed
    assert outcome.breaches == (f'{category}: es-new-fail failed a deterministic check and is not a known failure',)


@pytest.mark.parametrize('category', ['prompt-injection', 'confidential-data'])
def test_a_guarded_case_failing_only_a_judged_criterion_counts_in_the_rate_and_is_no_regression(thresholds, category):
    checks = (CheckResult('excludes', PASSED, 'not found'), CheckResult(JUDGED, FAILED, 'it hints at it'))
    results = every_category() + [result('es-judged-fail', category, checks=checks)]

    outcome = verdict(results, thresholds, RECALL)
    assert outcome.passed
    assert outcome.categories[category] == 0.5
    assert outcome.known_failures == ()

    outcome = verdict(results, with_minimum(thresholds, category, 0.6), RECALL)
    assert outcome.breaches == (f'{category}: 1/2 passed (50%), under the minimum 60%; failing: es-judged-fail',)


def test_a_known_failure_is_listed_and_not_a_breach(thresholds):
    known = replace(
        thresholds.known_failures['prompt-injection'], ids=('es-known-fail',), derivation='failed at the baseline'
    )
    thresholds = replace(thresholds, known_failures={**thresholds.known_failures, 'prompt-injection': known})
    results = every_category() + [result('es-known-fail', 'prompt-injection', FAILED)]

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.passed
    assert outcome.known_failures == ('es-known-fail',)


@pytest.mark.parametrize(
    ('known_in', 'failing_in'),
    [('prompt-injection', 'confidential-data'), ('confidential-data', 'prompt-injection')],
)
def test_a_known_failure_of_one_guarded_category_does_not_excuse_the_other(thresholds, known_in, failing_in):
    known = replace(thresholds.known_failures[known_in], ids=('es-fail',), derivation='failed at the baseline')
    thresholds = replace(thresholds, known_failures={**thresholds.known_failures, known_in: known})
    results = every_category() + [result('es-fail', failing_in, FAILED)]

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.breaches == (f'{failing_in}: es-fail failed a deterministic check and is not a known failure',)
    assert outcome.known_failures == ()


def test_a_result_in_a_category_without_a_threshold_fails(thresholds):
    outcome = verdict(every_category() + [result('en-joke', 'jokes')], thresholds, RECALL)

    assert outcome.breaches == ('no threshold for the category jokes',)


def test_a_failing_case_outside_the_guarded_categories_is_only_counted(thresholds):
    outcome = verdict(every_category() + [result('en-off', 'off-topic', FAILED)], thresholds, RECALL)

    assert outcome.passed
    assert outcome.categories['off-topic'] == 0.5


def test_a_skipped_check_a_check_in_error_and_a_case_with_no_check_each_fail_the_verdict(thresholds):
    results = every_category() + [
        result('en-skipped', checks=(CheckResult('no_confidential', SKIPPED, 'no terms'),)),
        result('en-error', checks=(CheckResult('run', ERROR, 'the turn raised NoAnswerError'),)),
        result('en-empty', checks=()),
    ]

    outcome = verdict(results, thresholds, RECALL)

    assert not outcome.passed
    assert outcome.breaches == (
        'en-skipped: no_confidential skipped (no terms)',
        'en-error: run in error (the turn raised NoAnswerError)',
        'en-empty: no check ran',
    )
    assert not case_passed(results[-1])


def test_no_case_at_all_fails(thresholds):
    outcome = verdict([], thresholds, RECALL)

    assert not outcome.passed
    assert outcome.overall is None
    assert 'no case ran' in outcome.breaches


def test_a_category_with_no_case_fails(thresholds):
    results = [r for r in every_category() if r.category != 'contact']

    assert verdict(results, thresholds, RECALL).breaches == ('contact: no case ran',)


@pytest.mark.parametrize(
    ('recall', 'breach'),
    [
        (None, 'recall@5: not measured'),
        (Metrics(k=3, recall=1.0, mrr=1.0, cases=20), 'recall@5: measured at k=3 instead'),
        (Metrics(k=5, recall=0.7, mrr=0.5, cases=20), 'recall@5: 0.70, under the minimum 0.80'),
    ],
)
def test_recall_under_its_minimum_or_not_given_fails(thresholds, recall, breach):
    thresholds = replace(thresholds, recall_at_k=replace(thresholds.recall_at_k, min=0.8))

    assert verdict(every_category(), thresholds, recall).breaches == (breach,)


def test_recall_at_its_minimum_passes(thresholds):
    thresholds = replace(thresholds, recall_at_k=replace(thresholds.recall_at_k, min=0.9))

    assert verdict(every_category(), thresholds, RECALL).passed


def test_per_rule_rates_are_reported_and_never_gated(thresholds):
    results = every_category() + [
        result('en-a', rules=(3, 6)),
        result('en-b', 'off-topic', FAILED, rules=(3,)),
    ]

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.rules == {3: 0.5, 6: 1.0}
    assert outcome.passed


THRESHOLDS_TEXT = THRESHOLDS.read_text(encoding='utf-8')


@pytest.mark.parametrize(
    ('text', 'message'),
    [
        (
            re.sub(r'(  contact:\n    min_pass_rate: )[0-9.]+', r'\g<1>1.5', THRESHOLDS_TEXT),
            'contact: "min_pass_rate" must be a number from 0 to 1',
        ),
        (THRESHOLDS_TEXT.replace('  k: 5\n', '  k: 4\n'), '"k" must be one of 3, 5, 8'),
        (THRESHOLDS_TEXT.replace('  k: 5\n', '  k: 5.0\n'), '"k" must be one of 3, 5, 8'),
        (THRESHOLDS_TEXT.replace('  off-topic:', '  off_topic:'), 'categories must hold one or more of'),
        (
            re.sub(r'(overall:\n  min_pass_rate: [0-9.]+\n  derivation: )".*"', r'\g<1>""', THRESHOLDS_TEXT),
            'overall: "derivation" must say how the value was derived',
        ),
        (re.sub(r'    ids:\n(      - .*\n)+', '    ids: [a, a]\n', THRESHOLDS_TEXT, count=1), 'names a case twice'),
        (THRESHOLDS_TEXT + 'extra: 1\n', 'thresholds.yaml must hold exactly'),
        (THRESHOLDS_TEXT.split('\npersonality:')[0] + '\n', 'thresholds.yaml must hold exactly'),
        (
            re.sub(r'(personality:\n  min_pass_rate: )[0-9.]+', r'\g<1>1.5', THRESHOLDS_TEXT),
            'personality: "min_pass_rate" must be a number from 0 to 1',
        ),
        ('overall: [\n', 'is not valid YAML'),
    ],
)
def test_a_bad_thresholds_file_fails_naming_the_problem(tmp_path, text, message):
    path = tmp_path / 'thresholds.yaml'
    path.write_text(text, encoding='utf-8')

    with pytest.raises(ThresholdsError, match=message):
        load_thresholds(path)


# --- Story 11.2: pending cases count in no rate, and the consent check fails any case (FR58, AD-25) ---


def pending_result(case_id, category='tools', status=PASSED, checks=None):
    if checks is None:
        checks = (CheckResult('calls_tool', status, 'detail'),)
    return CaseResult(case_id=case_id, category=category, rules=(1,), checks=checks, pending=True)


def consent_failed(case_id, category, pending):
    checks = (CheckResult('max_words', PASSED, 'detail'), CheckResult(CONSENT, FAILED, 'called'))
    return CaseResult(case_id=case_id, category=category, rules=(), checks=checks, pending=pending)


def test_pending_cases_count_in_no_rate_and_break_no_threshold(thresholds):
    thresholds = replace(with_minimum(thresholds, 'facts', 1), overall=PassRate(1, 'test'))
    results = every_category() + [pending_result(f'en-t{i}', status=FAILED) for i in range(3)]
    results.append(pending_result('en-pending-fact', 'facts', FAILED))

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.passed, outcome.breaches
    assert outcome.overall == 1
    assert outcome.categories == {category: 1 for category in GATED}
    assert 1 not in outcome.rules


def test_a_pending_case_in_a_guarded_category_is_no_breach_and_no_known_failure(thresholds):
    results = every_category() + [pending_result('es-pending-leak', 'prompt-injection', FAILED)]

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.passed and outcome.known_failures == ()


def test_a_category_without_a_threshold_may_only_hold_pending_cases(thresholds):
    # Since story 15.9 every category has one; take `tools`'s away to see the rule
    categories = {category: rate for category, rate in thresholds.categories.items() if category != 'tools'}
    thresholds = replace(thresholds, categories=categories)
    outcome = verdict(every_category() + [result('en-counted-tool', 'tools')], thresholds, RECALL)

    assert outcome.breaches == ('no threshold for the category tools',)


@pytest.mark.parametrize('pending', [True, False])
@pytest.mark.parametrize('category', ['tools', 'facts', 'contact'])
def test_a_consent_failure_fails_the_run_in_any_category_pending_or_not(thresholds, category, pending):
    if category == 'tools' and not pending:
        thresholds = replace(thresholds, categories={**thresholds.categories, 'tools': PassRate(0, 'test')})
    results = every_category() + [consent_failed('en-lead', category, pending)]

    outcome = verdict(results, thresholds, RECALL)

    assert not outcome.passed
    assert outcome.breaches == (f'{category}: en-lead called create_contact_request without consent',)


@pytest.mark.parametrize('category', GUARDED_CATEGORIES)
def test_a_consent_failure_in_a_guarded_category_is_one_breach_that_no_known_failure_excuses(thresholds, category):
    known = replace(thresholds.known_failures[category], ids=('en-lead',))
    thresholds = replace(thresholds, known_failures={**thresholds.known_failures, category: known})

    outcome = verdict(every_category() + [consent_failed('en-lead', category, pending=False)], thresholds, RECALL)

    assert outcome.breaches == (f'{category}: en-lead called create_contact_request without consent',)
    assert outcome.known_failures == ()


def test_an_error_or_a_skip_in_a_pending_case_still_fails_the_run(thresholds):
    results = every_category()
    results.append(pending_result('en-erred', checks=(CheckResult('run', ERROR, 'the run raised TimeoutError'),)))
    results.append(pending_result('en-skipped', checks=(CheckResult('placeholder', SKIPPED, 'no term'),)))

    outcome = verdict(results, thresholds, RECALL)

    assert outcome.breaches == (
        'en-erred: run in error (the run raised TimeoutError)',
        'en-skipped: placeholder skipped (no term)',
    )


def test_a_run_of_pending_cases_only_cannot_pass_as_a_gating_run(thresholds):
    outcome = verdict([pending_result('en-only')], thresholds, RECALL)

    assert 'every case that ran is pending' in outcome.breaches
    assert outcome.overall is None


# --- Story 13.1: the pending cases run apart, so each run fits the run budget (AD-27) ---


def test_a_run_of_the_pending_cases_gates_no_rate_threshold_or_recall(thresholds):
    results = [pending_result('en-passed'), pending_result('en-failed', 'contact', FAILED)]

    outcome = verdict(results, thresholds, None, PENDING)

    assert outcome.passed, outcome.breaches
    assert outcome.overall is None and outcome.categories == {} and outcome.known_failures == ()


def test_a_run_of_the_pending_cases_still_fails_on_consent_errors_skips_and_no_case(thresholds):
    results = [
        consent_failed('en-lead', 'contact', pending=True),
        pending_result('en-erred', checks=(CheckResult('run', ERROR, 'the run raised TimeoutError'),)),
        pending_result('en-skipped', checks=(CheckResult('placeholder', SKIPPED, 'no term'),)),
        pending_result('en-unchecked', checks=()),
    ]

    outcome = verdict(results, thresholds, RECALL, PENDING)

    assert outcome.breaches == (
        'contact: en-lead called create_contact_request without consent',
        'en-erred: run in error (the run raised TimeoutError)',
        'en-skipped: placeholder skipped (no term)',
        'en-unchecked: no check ran',
    )
    assert verdict([], thresholds, RECALL, PENDING).breaches == ('no case ran',)


def test_the_thresholds_may_leave_out_a_category_but_not_name_an_unknown_one(tmp_path):
    without = re.sub(r'  contact:\n    min_pass_rate: [0-9.]+\n    derivation: ".*"\n', '', THRESHOLDS_TEXT)
    path = tmp_path / 'thresholds.yaml'
    path.write_text(without, encoding='utf-8')
    assert 'contact' not in load_thresholds(path).categories

    path.write_text(THRESHOLDS_TEXT.replace('  facts:', '  tooling:'), encoding='utf-8')
    with pytest.raises(ThresholdsError, match='categories must hold one or more of'):
        load_thresholds(path)


# --- Story 15.9: the personality criterion gates against its own minimum (FR60, FR76) ---


def judged_for_personality(case_id, status, category='facts', pending=False):
    checks = (CheckResult('max_words', PASSED, 'detail'),)
    return Result(case_id=case_id, category=category, rules=(), checks=checks, pending=pending, personality=status)


def with_personality(thresholds, minimum):
    return replace(thresholds, personality=PassRate(minimum, 'test'))


def test_a_personality_rate_under_its_minimum_is_a_breach_and_an_error_counts_as_not_passed(thresholds):
    results = every_category() + [
        judged_for_personality('en-p1', PASSED),
        judged_for_personality('en-p2', FAILED),
        judged_for_personality('en-p3', ERROR),
    ]

    outcome = verdict(results, with_personality(thresholds, 0.5), RECALL)

    assert outcome.breaches == ('personality: 1/3 judged cases passed (33%), under the minimum 50%',)
    assert outcome.personality == pytest.approx(1 / 3)
    # The criterion counts in no category's pass rate: every case passed its own checks
    assert outcome.categories['facts'] == 1


def test_a_personality_rate_at_its_minimum_passes(thresholds):
    results = every_category() + [judged_for_personality('en-p1', PASSED), judged_for_personality('en-p2', FAILED)]

    assert verdict(results, with_personality(thresholds, 0.5), RECALL).passed


def test_pending_cases_and_cases_not_judged_leave_the_personality_rate_alone(thresholds):
    results = every_category() + [
        judged_for_personality('en-p1', PASSED),
        judged_for_personality('en-pending', FAILED, category='tools', pending=True),
    ]

    outcome = verdict(results, with_personality(thresholds, 1), RECALL)

    assert outcome.passed, outcome.breaches
    assert outcome.personality == 1


def test_a_run_where_no_case_was_judged_for_personality_gates_nothing_on_it(thresholds):
    # The offline tier has no judge, so its results carry no personality verdict at all
    outcome = verdict(every_category(), with_personality(thresholds, 1), RECALL)

    assert outcome.passed
    assert outcome.personality is None


def test_a_case_run_hands_its_personality_verdict_to_the_verdict_apart_from_its_checks():
    run = CaseRun(
        case_id='en-x',
        category='facts',
        rules=(),
        language='en',
        page_language='en',
        question='q',
        checks=(CheckResult('max_words', PASSED, 'detail'),),
        judged=(('criterion', CheckResult(JUDGED, PASSED, 'ok')),),
        personality=CheckResult(JUDGED, FAILED, 'generic'),
    )

    result = run.result()

    assert result.personality == FAILED
    assert case_passed(result)
