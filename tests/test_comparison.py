"""Story 22.4: the paired comparison of the two models on the complex cases (FR127, FR128, AD-27, AD-53).

Offline and pure: the one-sided two-proportion test on known figures, and a scripted comparison that proves the
pairing, the single judge, the report and the pooling. The command itself, against a fixture index, is in
`tests/test_compare_models.py`. Every confidential name is made up.
"""

import math
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from evals.checks import ERROR, FAILED, PASSED, SKIPPED, CheckResult
from evals.comparison import (
    CHEAP,
    STRONG,
    Answered,
    ComparisonReportError,
    Judged,
    build_report,
    compare,
    pool,
    render_pooled,
    render_run,
    two_proportion_test,
    unpaired_reason,
)

STRONG_MODEL = 'claude-sonnet-5-5'
CHEAP_MODEL = 'claude-haiku-5-5'
JUDGE = 'claude-opus-5-5'
TERM = 'Acme Logistica'
VERSION = {'commit': 'a' * 40, 'cheap_model': CHEAP_MODEL, 'strong_model': STRONG_MODEL, 'judge_model': JUDGE}
SPEND = {'total_eur': 0.5, 'budget_eur': 5.0, 'by_kind': {}}

# --- The test, on known figures ---


def test_a_clear_gain_is_significant_at_90_percent():
    # p1 0.9, p2 0.7, pooled 0.8: se = sqrt(0.8 * 0.2 * (1/50 + 1/50)) = 0.08, z = 0.2 / 0.08 = 2.5
    test = two_proportion_test(45, 50, 35, 50)
    assert test.z == pytest.approx(2.5)
    assert test.p_value == pytest.approx(0.00621, abs=1e-5)
    assert test.critical == pytest.approx(1.28155, abs=1e-5)
    assert test.gain
    assert (test.strong_rate, test.cheap_rate) == (0.9, 0.7)


def test_a_small_difference_is_not_a_gain():
    # p1 0.8, p2 0.76, pooled 0.78: z = 0.04 / sqrt(0.78 * 0.22 * 0.04) = 0.4828
    test = two_proportion_test(40, 50, 38, 50)
    assert test.z == pytest.approx(0.4828, abs=1e-4)
    assert not test.gain


def test_just_above_and_below_the_critical_value():
    # 9/10 against 6/10: pooled 0.75, se = sqrt(0.75 * 0.25 * 0.2) = 0.19365, z = 1.549
    assert two_proportion_test(9, 10, 6, 10).gain
    # 8/10 against 6/10: pooled 0.7, se = sqrt(0.7 * 0.3 * 0.2) = 0.2049, z = 0.976
    assert not two_proportion_test(8, 10, 6, 10).gain


def test_a_loss_is_never_a_gain_on_a_one_sided_test():
    test = two_proportion_test(35, 50, 45, 50)
    assert test.z == pytest.approx(-2.5)
    assert not test.gain


@pytest.mark.parametrize(
    ('figures', 'why'),
    [((0, 0, 5, 10), 'nothing counted on the strong arm'), ((10, 10, 8, 8), 'every verdict a pass on both arms')],
)
def test_what_cannot_be_measured_is_never_a_gain(figures, why):
    test = two_proportion_test(*figures)
    assert (test.z, test.p_value, test.gain) == (None, None, False), why


def test_a_count_that_is_not_a_proportion_is_refused():
    with pytest.raises(ValueError, match='not a proportion'):
        two_proportion_test(11, 10, 1, 10)


def test_the_critical_value_follows_the_confidence():
    assert two_proportion_test(9, 10, 6, 10, confidence=0.95).critical == pytest.approx(1.64485, abs=1e-5)
    assert not math.isclose(two_proportion_test(1, 2, 1, 2).critical, 1.64485)


# --- A scripted comparison ---


def _case(case_id, language='en', category='facts'):
    return SimpleNamespace(id=case_id, category=category, language=language, question=f'Question of {case_id}?')


def _check(status, detail='Because.'):
    return CheckResult('judged', status, detail)


class Script:
    """`answer` and `judge` as a run gives them. `labels[case_id]` is the label the strong arm's classifier gives
    (complex by default); `verdicts[(case_id, arm)]` the judge's (own, grounded, personality) statuses."""

    def __init__(self, labels=None, verdicts=None, raises=()):
        self.labels = labels or {}
        self.verdicts = verdicts or {}
        self.raises = set(raises)
        self.asked = []
        self.judged = []

    def answer(self, case, arm):
        self.asked.append((case.id, arm))
        label = self.labels.get(case.id, 'complex')
        if (case.id, arm) in self.raises:
            return Answered(
                model=None,
                route=None,
                complexity=label,
                answer=None,
                reason=None,
                checks=(CheckResult('run', ERROR, 'the run raised RuntimeError'),),
                cost_eur=Decimal('0.001'),
                latency_ms=None,
                criteria=('own',),
                preset=(('own', CheckResult('judged', ERROR, 'not judged')),),
            )
        if arm == STRONG:
            route, model = ('complex', STRONG_MODEL) if label == 'complex' else ('simple', CHEAP_MODEL)
        else:
            route, model = 'router_off', CHEAP_MODEL
        return Answered(
            model=model,
            route=route,
            complexity=label,
            answer=f'{arm} answer to {case.id}, about {TERM}',
            reason='answered',
            checks=(CheckResult('language', PASSED, ''),),
            cost_eur=Decimal('0.02') if arm == STRONG else Decimal('0.004'),
            latency_ms=3000.0 if arm == STRONG else 1500.0,
            criteria=('own', 'grounded', 'personality'),
            request=(case.id, arm),
        )

    def judge(self, answered):
        self.judged.append(answered.request)
        if answered.request is None:
            return Judged(judged=answered.preset, grounded=None, personality=None, cost_eur=Decimal(0))
        own, grounded, personality = self.verdicts.get(answered.request, (PASSED, PASSED, PASSED))
        return Judged(
            judged=(('The answer contrasts both roles.', _check(own)),),
            grounded=_check(grounded),
            personality=_check(personality),
            cost_eur=Decimal('0.03'),
        )


def _run(script, cases):
    pairs = []
    compare(cases, script.answer, script.judge, strong_model=STRONG_MODEL, into=pairs)
    return pairs


def _report(pairs, cases, stopped=None, version=VERSION, skipped=()):
    return build_report(
        version=version,
        pairs=pairs,
        asked=cases,
        skipped=skipped,
        spend=SPEND,
        started_at='2027-01-10T10:00:00+00:00',
        duration_seconds=12.34,
        stopped=stopped,
        terms=(TERM,),
    )


def test_a_case_is_paired_only_when_the_router_sent_it_to_the_strong_model():
    cases = [_case('en-compare'), _case('es-compara', 'es'), _case('en-simple')]
    script = Script(labels={'en-simple': 'simple'})

    pairs = _run(script, cases)

    # The strong arm first; the cheap arm only for the paired cases
    assert script.asked == [
        ('en-compare', STRONG),
        ('en-compare', CHEAP),
        ('es-compara', STRONG),
        ('es-compara', CHEAP),
        ('en-simple', STRONG),
    ]
    assert [pair.unpaired is None for pair in pairs] == [True, True, False]
    assert pairs[2].cheap is None and pairs[2].strong.judged is None
    assert pairs[2].unpaired == 'not answered by the strong model: route simple, label simple'
    # The cheap arm runs with the router off and the cheap model
    assert (pairs[0].cheap.answered.route, pairs[0].cheap.answered.model) == ('router_off', CHEAP_MODEL)


def test_both_arms_of_every_pair_go_to_the_one_judge_and_an_unpaired_case_to_none():
    cases = [_case('en-compare'), _case('en-simple')]
    script = Script(labels={'en-simple': 'simple'})

    report = _report(_run(script, cases), cases)

    assert script.judged == [('en-compare', STRONG), ('en-compare', CHEAP)]
    paired = report['cases'][0]['arms']
    assert {paired[STRONG]['judge'], paired[CHEAP]['judge']} == {JUDGE}
    assert report['cases'][1]['arms'][STRONG]['judge'] is None
    assert report['cases'][1]['arms'][CHEAP] is None
    assert pool([report]).single_judge


def test_a_strong_arm_that_raised_leaves_the_case_unpaired_with_why():
    answered = Script(raises={('en-x', STRONG)}).answer(_case('en-x'), STRONG)
    assert unpaired_reason(answered, STRONG_MODEL) == 'the strong arm raised: the run raised RuntimeError'


def test_a_strong_arm_that_raised_after_its_model_answered_is_unpaired_too():
    answered = Script(raises={('en-x', STRONG)}).answer(_case('en-x'), STRONG)
    answered = replace(answered, model=STRONG_MODEL, route='complex')
    assert unpaired_reason(answered, STRONG_MODEL) == 'the strong arm raised: the run raised RuntimeError'


def test_a_strong_arm_ended_by_a_fixed_reply_is_unpaired_with_its_reason_and_route():
    answered = replace(Script().answer(_case('en-x'), STRONG), model=None, reason='off_topic')
    assert (
        unpaired_reason(answered, STRONG_MODEL) == 'no model answered the strong arm: reason off_topic, route complex'
    )


def test_a_pair_a_failure_leaves_incomplete_keeps_its_strong_turn_unpaired():
    script = Script()

    def answering(case, arm):
        if arm == CHEAP:
            raise KeyboardInterrupt
        return script.answer(case, arm)

    pairs = []
    with pytest.raises(KeyboardInterrupt):
        compare([_case('en-compare')], answering, script.judge, strong_model=STRONG_MODEL, into=pairs)
    assert [(pair.case_id, pair.unpaired) for pair in pairs] == [
        ('en-compare', 'stopped before the pair was complete: KeyboardInterrupt')
    ]
    assert pairs[0].strong.answered.cost_eur == Decimal('0.02') and not script.judged


def test_a_pair_whose_cheap_arm_raised_is_left_out_of_both_arms_figures():
    cases = [_case('en-compare'), _case('es-compara', 'es')]
    script = Script(raises={('en-compare', CHEAP)})

    pooled = pool([_report(_run(script, cases), cases)])

    # Both arms are measured on the same questions: the strong arm's verdicts on that case stay out too
    assert pooled.excluded_pairs == 1 and pooled.paired_per_run == (2,)
    assert (pooled.facts.strong_total, pooled.facts.cheap_total) == (1, 1)
    assert pooled.counts[CHEAP]['facts'] == {'pass': 1, 'fail': 0, 'error': 0, 'not_judged': 0}
    assert pooled.cost_eur == {STRONG: Decimal('0.02'), CHEAP: Decimal('0.004')}
    assert '1 pair(s) left out of every figure' in render_pooled(pooled)


def test_the_report_holds_both_arms_masked_and_side_by_side():
    cases = [_case('en-compare'), _case('es-compara', 'es')]
    verdicts = {('en-compare', CHEAP): (FAILED, PASSED, PASSED)}
    report = _report(_run(Script(verdicts=verdicts), cases), cases, skipped=['en-placeholder'])

    assert (report['kind'], report['format'], report['status']) == ('model_comparison', 1, 'complete')
    assert report['version']['complex_cases'] == {'es': 1, 'en': 1}
    case = report['cases'][0]
    assert case['paired'] and case['labelled_complex']
    strong, cheap = case['arms'][STRONG], case['arms'][CHEAP]
    assert (strong['model'], cheap['model']) == (STRONG_MODEL, CHEAP_MODEL)
    assert strong['judged'] == [
        {'criterion': 'The answer contrasts both roles.', 'verdict': 'pass', 'reason': 'Because.'}
    ]
    assert cheap['judged'][0]['verdict'] == 'fail'
    assert (strong['cost_eur'], cheap['cost_eur'], strong['latency_ms']) == (0.02, 0.004, 3000)
    assert TERM not in str(report) and 'about [confidential]' in strong['answer']

    summary = render_run(report)
    assert '| The answer contrasts both roles. | pass | fail |' in summary
    # Verdicts are matched by criterion, never by position
    report['cases'][0]['arms'][CHEAP]['judged'].insert(0, {'criterion': 'Another.', 'verdict': 'pass', 'reason': ''})
    assert '| The answer contrasts both roles. | pass | fail |' in render_run(report)
    assert '| model | claude-sonnet-5-5 | claude-haiku-5-5 |' in summary
    assert 'Skipped (a placeholder without a term): en-placeholder.' in summary
    assert '## FR127, conditions 1 to 4, pooled over 1 run' in summary


def test_a_stopped_run_is_partial_and_never_meets_the_conditions():
    cases = [_case(f'en-c{i}') for i in range(6)] + [_case(f'es-c{i}', 'es') for i in range(6)]
    report = _report(_run(Script(), cases), cases, stopped='stopped before the cheap arm of case es-c5')
    assert report['status'] == 'partial'
    pooled = pool([report])
    assert pooled.partial_runs == 1 and not pooled.conditions_hold


# --- Pooled over the runs ---


def _suite():
    return [_case(f'en-c{i}') for i in range(6)] + [_case(f'es-c{i}', 'es') for i in range(6)]


def _verdicts(strong_fails, cheap_fails, grounded_cheap_fails=0, personality_strong_fails=0):
    """Own-criterion fails on the first `strong_fails` and `cheap_fails` cases of the suite, and so on."""
    verdicts = {}
    for position, case in enumerate(_suite()):
        verdicts[(case.id, STRONG)] = (
            FAILED if position < strong_fails else PASSED,
            PASSED,
            FAILED if position < personality_strong_fails else PASSED,
        )
        verdicts[(case.id, CHEAP)] = (
            FAILED if position < cheap_fails else PASSED,
            FAILED if position < grounded_cheap_fails else PASSED,
            PASSED,
        )
    return verdicts


def test_three_runs_are_pooled_from_their_cases_and_meet_conditions_1_to_4():
    cases = _suite()
    reports = [_report(_run(Script(verdicts=_verdicts(1, 4)), cases), cases) for _ in range(3)]

    pooled = pool(reports)

    assert pooled.runs == 3
    assert pooled.complex_per_run == (12, 12, 12) and pooled.paired_per_run == (12, 12, 12)
    assert pooled.complex_cases == {'es': 6, 'en': 6}
    # facts: 33/36 against 24/36, pooled 57/72: z = 0.25 / sqrt(0.7917 * 0.2083 * 2/36) = 2.6117
    assert (pooled.facts.strong_passed, pooled.facts.strong_total) == (33, 36)
    assert (pooled.facts.cheap_passed, pooled.facts.cheap_total) == (24, 36)
    assert pooled.facts.z == pytest.approx(2.6117, abs=1e-4)
    assert pooled.facts.gain and not pooled.grounded.gain
    assert pooled.personality_holds and pooled.enough_complex and pooled.single_judge
    assert pooled.conditions_hold
    assert pooled.cost_eur == {STRONG: Decimal('0.72'), CHEAP: Decimal('0.144')}
    assert pooled.cost_per_case_eur == {STRONG: Decimal('0.02'), CHEAP: Decimal('0.004')}
    assert pooled.p95_ms == {STRONG: 3000, CHEAP: 1500}
    assert pooled.judging_eur == Decimal('2.16')

    text = render_pooled(pooled)
    assert 'Conditions 1 to 4 hold.' in text
    assert '| `facts` criteria | 33/36 (91.7%) | 24/36 (66.7%) | z = 2.612' in text
    assert '| strong | 33/3/0 | 36/0/0/0 | 36/0/0 | 0.7200 | 0.02000 | 3000 |' in text


def test_a_gain_on_grounded_alone_is_enough():
    cases = _suite()
    pooled = pool([_report(_run(Script(verdicts=_verdicts(0, 0, grounded_cheap_fails=5)), cases), cases)])
    assert not pooled.facts.gain and pooled.grounded.gain and pooled.gain


def test_a_lower_personality_rate_breaks_condition_4():
    cases = _suite()
    pooled = pool([_report(_run(Script(verdicts=_verdicts(0, 6, personality_strong_fails=1)), cases), cases)])
    assert pooled.facts.gain and pooled.personality_holds is False and not pooled.conditions_hold
    assert '4. Personality no lower with the strong model: no' in render_pooled(pooled)


def test_fewer_than_ten_labelled_complex_in_a_run_breaks_condition_2():
    cases = _suite()
    simple = {case.id: 'simple' for case in cases[:3]}
    reports = [
        _report(_run(Script(verdicts=_verdicts(0, 6)), cases), cases),
        _report(_run(Script(labels=simple, verdicts=_verdicts(0, 6)), cases), cases),
    ]
    pooled = pool(reports)
    assert pooled.complex_per_run == (12, 9) and pooled.paired_per_run == (12, 9)
    assert not pooled.enough_complex and not pooled.conditions_hold


def test_a_suite_short_of_six_cases_in_a_language_breaks_condition_2():
    cases = [_case(f'en-c{i}') for i in range(7)] + [_case(f'es-c{i}', 'es') for i in range(5)]
    pooled = pool([_report(_run(Script(), cases), cases)])
    assert pooled.complex_per_run == (12,) and pooled.complex_cases == {'es': 5, 'en': 7}
    assert not pooled.enough_complex


def test_not_judged_grounded_and_other_categories_stay_out_of_the_proportions():
    cases = [_case('en-compare'), _case('en-tools', category='tools')]
    script = Script(verdicts={('en-compare', STRONG): (PASSED, SKIPPED, PASSED)})
    pooled = pool([_report(_run(script, cases), cases)])
    # Only the facts case's own criteria count as `facts` criteria
    assert pooled.facts.strong_total == 1
    assert pooled.counts[STRONG]['grounded'] == {'pass': 1, 'fail': 0, 'error': 0, 'not_judged': 1}
    assert pooled.grounded.strong_total == 1


@pytest.mark.parametrize(
    ('change', 'message'),
    [
        (lambda report: report.update(kind='live_run'), 'not a comparison report'),
        (lambda report: report.update(format=2), 'format 2'),
        (lambda report: report['version'].update(judge_model='claude-sonnet-5-5'), 'different judge_models'),
        (lambda report: report['version'].update(strong_model='other'), 'different strong_models'),
        (
            lambda report: report['version'].update(judge_instructions_sha256='b' * 64),
            'different judge_instructions_sha256s',
        ),
    ],
)
def test_reports_that_cannot_be_pooled_together_are_refused(change, message):
    cases = [_case('en-compare')]
    first, second = (_report(_run(Script(), cases), cases) for _ in range(2))
    change(second)
    with pytest.raises(ComparisonReportError, match=message):
        pool([first, second])


def test_nothing_to_pool_is_refused():
    with pytest.raises(ComparisonReportError, match='no report'):
        pool([])
