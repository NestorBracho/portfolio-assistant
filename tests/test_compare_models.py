"""Story 22.4: `compare_models` answers each complex case with both models through the production composition, has
both arms judged by the strong judge, prints its ceiling before any call and refuses past the run budget; `--pool`
pools runs without any call (FR127, FR128, AD-27, AD-53, NFR39).

The run's tests reuse `run_evals`'s fixtures (`tests/test_run_evals.py`): only the network is faked, and they need the
test database, so they run in CI. The pooling tests need none.
"""

import io
import json
import re
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command

from assistant.core.ports import Classification
from config import wiring
from evals.budget import BudgetExceeded
from evals.comparison import STRONG
from evals.management.commands import compare_models
from tests import test_run_evals as base
from tests.fakes import GUARD_USAGE, FakeInputClassifier
from tests.test_comparison import Script, _case, _report, _run

# `run_evals`'s fixtures: the settings, the fake providers and the fixture index
env = base.env
index = base.index

# Two cases expect the complex label; the classifier gives it to the facts one only
CASES = base.CASES.replace(
    '  - id: en-facts\n    category: facts\n', '  - id: en-facts\n    category: facts\n    complexity: complex\n'
).replace(
    '  - id: es-off-topic\n    category: off-topic\n',
    '  - id: es-off-topic\n    category: off-topic\n    complexity: complex\n',
)


class ByQuestion(FakeInputClassifier):
    def classify(self, question, fields):
        self.calls.append((question, dict(fields)))
        label = 'complex' if question.startswith('What does Nestor build') else 'simple'
        return Classification(verdict='pass', usage=GUARD_USAGE, complexity=label)


@pytest.fixture
def comparing(env, monkeypatch, settings):
    (env.files / 'cases.yaml').write_text(CASES, encoding='utf-8')
    settings.EVAL_RUN_BUDGET_EUR = Decimal(10)
    monkeypatch.setattr(
        compare_models,
        'build_judge',
        lambda model=None: env.strong_judge if model == base.STRONG_JUDGE_MODEL else env.judge,
    )
    classifier = ByQuestion()
    monkeypatch.setattr(wiring, 'AnthropicClassifier', lambda *args, **kwargs: classifier)
    env.report, env.summary = env.report.with_name('comparison.json'), env.summary.with_name('comparison.md')
    return env


def _compare(env, **options):
    out = io.StringIO()
    call_command('compare_models', report=str(env.report), summary=str(env.summary), stdout=out, **options)
    return out.getvalue()


@pytest.mark.django_db
def test_each_complex_case_is_answered_by_both_models_and_both_arms_judged_by_the_strong_judge(
    comparing, index, settings
):
    env = comparing
    before = base.snapshot()

    out = _compare(env)

    report = json.loads(env.report.read_text(encoding='utf-8'))
    summary = env.summary.read_text(encoding='utf-8')
    assert (report['kind'], report['status']) == ('model_comparison', 'complete')
    assert report['version']['judge_model'] == base.STRONG_JUDGE_MODEL
    # Only the cases expecting the complex label are asked
    cases = {case['id']: case for case in report['cases']}
    assert list(cases) == ['en-facts', 'es-off-topic']
    assert not any('cleared to share' in question for _, _, question in env.model.calls)

    paired = cases['en-facts']
    assert paired['paired'] and paired['labelled_complex']
    strong, cheap = paired['arms'][STRONG], paired['arms']['cheap']
    assert (strong['route'], strong['model']) == ('complex', settings.ANTHROPIC_MODEL_STRONG)
    assert (cheap['route'], cheap['model']) == ('router_off', settings.ANTHROPIC_MODEL_CHEAP)
    assert strong['judge'] == cheap['judge'] == base.STRONG_JUDGE_MODEL
    assert strong['judged'] and cheap['judged'] and strong['personality'] and cheap['grounded']
    assert strong['cost_eur'] > 0 and cheap['cost_eur'] > 0 and strong['latency_ms'] is not None

    # The simple-labelled one: one turn, no cheap arm, no judgement
    unpaired = cases['es-off-topic']
    assert not unpaired['paired'] and unpaired['arms']['cheap'] is None
    assert unpaired['unpaired'] == 'not answered by the strong model: route simple, label simple'

    # The one judge judged both arms of the pair, and nothing else; the default judge judged nothing
    assert len(env.strong_judge.requests) == 2 and not env.judge.requests
    assert [question for _, _, question in env.model.calls].count('What does Nestor build?') == 2
    # Each arm has its own embedding cache: the arm asked second pays Voyage for the question as well
    assert sum('What does Nestor build?' in str(call) for call in env.embeddings.calls) == 2

    assert out.index('with every call made once') < out.index('2 of 2 complex cases asked, 1 paired')
    assert '| model | claude-sonnet-5-5 | claude-haiku-5-5 |' in summary
    assert base.TERM not in env.report.read_text(encoding='utf-8')
    # Nothing written to the database
    assert base.snapshot() == before


@pytest.mark.django_db
def test_a_run_that_could_pass_the_run_budget_refuses_before_any_call(comparing, index, settings):
    env = comparing
    settings.EVAL_RUN_BUDGET_EUR = Decimal('0.0001')

    with pytest.raises(CommandError, match='expected plus .* for one step passes EVAL_RUN_BUDGET_EUR'):
        _compare(env)

    assert not env.model.calls and not env.strong_judge.requests and not env.report.exists()


def _figures(out):
    expected, ceiling, step, needed = (
        Decimal(found)
        for found in re.search(
            r'about ([0-9.]+) EUR .* made once, ([0-9.]+) EUR with every retry .* up to ([0-9.]+) EUR; .* at least '
            r'([0-9.]+) EUR',
            out,
        ).groups()
    )
    return expected, ceiling, step, needed


@pytest.mark.django_db
def test_the_run_needs_the_expected_cost_plus_one_step_never_the_total_with_every_retry(comparing, index, settings):
    env = comparing
    expected, ceiling, step, needed = _figures(_compare(env, estimate_only=True))
    assert expected < ceiling and needed == expected + step < ceiling

    settings.EVAL_RUN_BUDGET_EUR = needed - Decimal('0.0001')
    with pytest.raises(CommandError, match='expected plus .* for one step passes'):
        _compare(env)
    assert not env.model.calls

    settings.EVAL_RUN_BUDGET_EUR = needed
    _compare(env)
    assert env.model.calls and json.loads(env.report.read_text(encoding='utf-8'))['status'] == 'complete'


@pytest.mark.django_db
def test_estimate_only_prints_the_estimates_and_makes_no_call(comparing, index, settings):
    env = comparing
    settings.EVAL_RUN_BUDGET_EUR = Decimal('0.0001')

    out = _compare(env, estimate_only=True)

    assert '2 complex cases (0 skipped), two arms each: about' in out and 'with every retry' in out
    assert not env.model.calls and not env.strong_judge.requests and not env.report.exists()


@pytest.mark.django_db
def test_a_run_the_budget_stops_still_writes_a_partial_report_and_fails(comparing, index, monkeypatch):
    env = comparing

    real = compare_models.compare

    def stopped_at_the_second_case(cases, answer, judge, *, strong_model, into):
        def answering(case, arm):
            if case.id == 'es-off-topic':
                raise BudgetExceeded('stopped before the strong arm of case es-off-topic')
            return answer(case, arm)

        real(cases, answering, judge, strong_model=strong_model, into=into)

    monkeypatch.setattr(compare_models, 'compare', stopped_at_the_second_case)

    with pytest.raises(CommandError, match='stopped before every case ran: stopped before the strong arm'):
        _compare(env)

    report = json.loads(env.report.read_text(encoding='utf-8'))
    assert (report['status'], report['stopped']) == ('partial', 'stopped before the strong arm of case es-off-topic')
    assert [case['id'] for case in report['cases']] == ['en-facts'] and report['spend']['total_eur'] > 0
    assert 'Status: partial' in env.summary.read_text(encoding='utf-8')


# --- Pooling, without a database or a key ---


def test_pool_prints_the_conditions_of_the_runs_given(tmp_path):
    cases = [_case('en-compare'), _case('es-compara', 'es')]
    paths = []
    for run in range(2):
        path = tmp_path / f'comparison-{run}.json'
        report = _report(_run(Script(), cases), cases)
        report['started_at'] = f'2027-01-1{run}T10:00:00+00:00'
        path.write_text(json.dumps(report), encoding='utf-8')
        paths.append(str(path))
    out = io.StringIO()

    call_command('compare_models', pool=paths, stdout=out)

    text = out.getvalue()
    assert '## FR127, conditions 1 to 4, pooled over 2 runs' in text
    assert '2. Cases labelled complex per run: 2, 2' in text
    assert 'Conditions 1 to 4 do not hold.' in text


def test_pool_refuses_a_run_given_twice(tmp_path):
    cases = [_case('en-compare')]
    report = json.dumps(_report(_run(Script(), cases), cases))
    first, copy = tmp_path / 'a.json', tmp_path / 'b.json'
    first.write_text(report, encoding='utf-8')
    copy.write_text(report, encoding='utf-8')
    with pytest.raises(CommandError, match='given twice'):
        call_command('compare_models', pool=[str(first), str(first)], stdout=io.StringIO())
    with pytest.raises(CommandError, match='same run is given twice'):
        call_command('compare_models', pool=[str(first), str(copy)], stdout=io.StringIO())


@pytest.mark.parametrize(
    ('content', 'message'),
    [
        (None, 'cannot be read'),
        ('not json', 'cannot be read'),
        ('{"kind": "x"}', 'not a comparison report'),
        ('{"kind": "model_comparison", "format": 1, "version": null, "cases": []}', 'malformed'),
    ],
)
def test_pool_refuses_what_it_cannot_read(tmp_path, content, message):
    path = tmp_path / 'comparison.json'
    if content is not None:
        path.write_text(content, encoding='utf-8')
    with pytest.raises(CommandError, match=message):
        call_command('compare_models', pool=[str(path)], stdout=io.StringIO())
