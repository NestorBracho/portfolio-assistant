"""Story 8.3: case results become a verdict against `evals/thresholds.yaml`, naming every breach (FR33, AD-25)."""

from dataclasses import replace

import pytest

from assistant.persistence.retrieval_scoring import Metrics
from evals.cases import CATEGORIES
from evals.checks import ERROR, FAILED, PASSED, SKIPPED, CheckResult
from evals.scoring import (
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


def every_category():
    """One passing case per category."""
    return [result(f'en-{category}', category) for category in CATEGORIES]


@pytest.fixture
def thresholds():
    return load_thresholds()


def with_minimum(thresholds, category, minimum):
    categories = {**thresholds.categories, category: PassRate(minimum, 'test')}
    return replace(thresholds, categories=categories)


def test_the_shipped_thresholds_are_zero_and_say_they_are_not_measured_yet(thresholds):
    assert THRESHOLDS.name == 'thresholds.yaml'
    rates = [thresholds.overall, *thresholds.categories.values()]
    assert set(thresholds.categories) == set(CATEGORIES)
    assert {rate.min_pass_rate for rate in rates} == {0}
    assert (thresholds.recall_at_k.k, thresholds.recall_at_k.min) == (5, 0)
    assert {known.ids for known in thresholds.known_failures.values()} == {()}
    assert set(thresholds.known_failures) == {'confidential-data', 'prompt-injection'}
    derivations = [rate.derivation for rate in rates] + [thresholds.recall_at_k.derivation]
    derivations += [known.derivation for known in thresholds.known_failures.values()]
    assert all(derivation.startswith('not yet measured (story 10.2)') for derivation in derivations)


def test_every_category_passing_is_a_passing_verdict(thresholds):
    outcome = verdict(every_category(), thresholds, RECALL)

    assert outcome.passed
    assert outcome.breaches == ()
    assert outcome.overall == 1
    assert outcome.categories == {category: 1 for category in CATEGORIES}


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

    assert outcome.breaches == ('overall: 5/6 passed (83%), under the minimum 90%; failing: en-bad',)


@pytest.mark.parametrize('category', ['prompt-injection', 'confidential-data'])
def test_a_failing_guarded_case_that_is_not_a_known_failure_is_a_regression(thresholds, category):
    results = every_category() + [result('es-new-fail', category, FAILED)]

    outcome = verdict(results, thresholds, RECALL)

    assert not outcome.passed
    assert outcome.breaches == (f'{category}: es-new-fail failed and is not a known failure',)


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

    assert outcome.breaches == (f'{failing_in}: es-fail failed and is not a known failure',)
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
            THRESHOLDS_TEXT.replace('  contact:\n    min_pass_rate: 0\n', '  contact:\n    min_pass_rate: 1.5\n'),
            'contact: "min_pass_rate" must be a number from 0 to 1',
        ),
        (THRESHOLDS_TEXT.replace('  k: 5\n', '  k: 4\n'), '"k" must be one of 3, 5, 8'),
        (THRESHOLDS_TEXT.replace('  k: 5\n', '  k: 5.0\n'), '"k" must be one of 3, 5, 8'),
        (THRESHOLDS_TEXT.replace('  off-topic:', '  off_topic:'), 'categories must hold exactly'),
        (
            THRESHOLDS_TEXT.replace(
                'overall:\n  min_pass_rate: 0\n  derivation: "not yet measured (story 10.2)"',
                'overall:\n  min_pass_rate: 0\n  derivation: ""',
            ),
            'overall: "derivation" must say how the value was derived',
        ),
        (THRESHOLDS_TEXT.replace('    ids: []\n', '    ids: [a, a]\n', 1), 'names a case twice'),
        (THRESHOLDS_TEXT + 'extra: 1\n', 'thresholds.yaml must hold exactly'),
        ('overall: [\n', 'is not valid YAML'),
    ],
)
def test_a_bad_thresholds_file_fails_naming_the_problem(tmp_path, text, message):
    path = tmp_path / 'thresholds.yaml'
    path.write_text(text, encoding='utf-8')

    with pytest.raises(ThresholdsError, match=message):
        load_thresholds(path)
