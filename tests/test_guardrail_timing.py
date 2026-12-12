"""Story 17.3: the input classifier's latency in a live run, and its warm-up on deploy (NFR30, AD-45)."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from assistant.core.ports import Classification
from config import wiring
from evals.guardrail_timing import TimedClassifier, latency_block, percentile
from evals.management.commands import warm_guardrail
from tests.fakes import FakeInputClassifier


def test_the_percentile_is_the_nearest_rank():
    values = list(range(1, 101))
    assert percentile(values, 0.95) == 95
    assert percentile(values, 0.5) == 50
    assert percentile([7.0], 0.95) == 7.0
    assert percentile([], 0.95) is None


def test_a_timed_classifier_times_each_call_and_changes_nothing():
    times = iter([0.0, 0.3, 1.0, 2.2])
    inner = FakeInputClassifier()
    timed = TimedClassifier(inner, monotonic=lambda: next(times))

    assert timed.classify('Hi', {}) == inner.outcome
    timed.classify('Hi', {'page_title': 'Home'})

    assert [round(ms) for ms in timed.timings_ms] == [300, 1200]
    assert inner.calls == [('Hi', {}), ('Hi', {'page_title': 'Home'})]
    assert latency_block(timed) == {
        'calls': 2,
        'failures': {},
        'p50_ms': 300,
        'p95_ms': 1200,
        'max_ms': 1200,
        'budget_ms': 1000,
        'within_budget': False,
    }


def test_failures_are_counted_by_kind_and_a_raise_still_raises():
    inner = FakeInputClassifier(Classification(verdict=None, failure='timeout'))
    timed = TimedClassifier(inner)
    timed.classify('Hi', {})
    inner.outcome = RuntimeError('down')
    with pytest.raises(RuntimeError):
        timed.classify('Hi', {})
    block = latency_block(timed)
    assert (block['calls'], block['failures']) == (2, {'raised': 1, 'timeout': 1})


def test_a_run_without_calls_reports_none():
    assert latency_block(None) is None
    block = latency_block(TimedClassifier(FakeInputClassifier()))
    assert (block['calls'], block['p95_ms'], block['within_budget']) == (0, None, None)


# The warm-up (story 17.3)


def test_the_warm_up_makes_one_call_and_prints_no_text(capsys, classifier_scripted):
    call_command('warm_guardrail')
    [classifier] = classifier_scripted
    assert classifier.calls == [(warm_guardrail.QUESTION, {})]
    output = capsys.readouterr().out
    assert output.startswith('input classifier: pass in ')
    assert output.rstrip().endswith('; no response')
    assert warm_guardrail.QUESTION not in output


def test_a_warm_up_that_falls_open_fails_naming_the_kind(monkeypatch):
    monkeypatch.setattr(
        wiring,
        'AnthropicClassifier',
        lambda *args, **kwargs: FakeInputClassifier(Classification(verdict=None, failure='timeout')),
    )
    with pytest.raises(CommandError, match=r'fell open \(timeout\)'):
        call_command('warm_guardrail')


def test_a_classifier_that_cannot_be_built_is_named_by_its_class(monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError('ANTHROPIC_API_KEY is empty')

    monkeypatch.setattr(wiring, 'AnthropicClassifier', refuse)
    with pytest.raises(CommandError, match='cannot be built: ValueError'):
        call_command('warm_guardrail')
