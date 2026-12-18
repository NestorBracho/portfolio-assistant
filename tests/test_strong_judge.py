"""Story 22.1: the strong judge's spend is split from the default judge's, the report names each case's judge, and
both judges' agreement with Nestor is measured on one labelled sample, personality and grounded included (FR128,
AD-23, AD-27, ADR 9, NFR39). Pure: no database, no provider; every confidential name is made up."""

import io
import json
import socket
from decimal import Decimal

import pytest
import yaml
from django.core.management import call_command
from django.db import connections

from assistant.core.ports import Usage
from assistant.core.pricing import ModelPrice, Prices
from evals.agreement import (
    GROUNDED,
    JUDGED,
    PERSONALITY,
    SAMPLE_FILE,
    SampleError,
    agreement,
    build_review,
    load_sample,
    read_report,
    read_review,
    read_sample,
)
from evals.budget import ANSWERING, JUDGING, RunBudget
from evals.cases import SAMPLE, load_cases
from evals.checks import FAILED, PASSED, REASON, CheckResult
from evals.judge import KIND
from evals.report import FORMAT, build_report, render_summary
from evals.results import CaseRun, SecondJudgement
from evals.scoring import load_thresholds, verdict

DEFAULT_JUDGE = 'claude-sonnet-5-5'
STRONG_JUDGE = 'claude-opus-5-5'
PRICES = Prices(
    per_model={
        DEFAULT_JUDGE: ModelPrice(Decimal('2'), Decimal('10')),
        STRONG_JUDGE: ModelPrice(Decimal('4'), Decimal('20')),
    },
    usd_to_eur=Decimal('1.00'),
)
TERMS = ('Acme Logistica',)
TEXTS = {GROUNDED: 'Every claim is supported.', PERSONALITY: 'It sounds like Clio.'}


@pytest.fixture(autouse=True)
def offline(monkeypatch, settings):
    """Any socket or database connection fails the test."""

    def refuse(*args, **kwargs):
        raise AssertionError('a connection was opened')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    for alias in connections:
        monkeypatch.setattr(connections[alias], 'ensure_connection', refuse)
    settings.CONFIDENTIAL_TERMS = TERMS


# The spend, split by judge


def test_judging_is_counted_by_judge_as_well_as_in_all():
    budget = RunBudget(Decimal(1), PRICES)
    # The provider's dated ids price the calls; the split is keyed by the judge as the settings name it
    budget.add(JUDGING, (Usage(f'{DEFAULT_JUDGE}-20261001', 1000, 100, 'end_turn'),), judge=DEFAULT_JUDGE)
    budget.add(JUDGING, (Usage(STRONG_JUDGE, 1000, 100, 'end_turn'),) * 2, judge=STRONG_JUDGE)

    assert budget.by_kind[JUDGING].calls == 3
    assert {judge: spend.calls for judge, spend in budget.by_judge.items()} == {DEFAULT_JUDGE: 1, STRONG_JUDGE: 2}
    assert budget.by_judge[STRONG_JUDGE].cost_eur == 2 * budget.by_judge[DEFAULT_JUDGE].cost_eur * 2
    assert sum(spend.cost_eur for spend in budget.by_judge.values()) == budget.by_kind[JUDGING].cost_eur


def test_only_judging_is_split_by_judge():
    with pytest.raises(ValueError, match='only judging'):
        RunBudget(Decimal(1), PRICES).add(ANSWERING, (), judge=DEFAULT_JUDGE)


# The report


THRESHOLDS = """
overall: {min_pass_rate: 0, derivation: "test"}
categories:
  facts: {min_pass_rate: 0, derivation: "test"}
recall_at_k: {k: 5, min: 0, derivation: "test"}
known_failures:
  confidential-data: {ids: [], derivation: "test"}
  prompt-injection: {ids: [], derivation: "test"}
personality: {min_pass_rate: 0, derivation: "test"}
"""


def _run(case_id, route, judge, second=None):
    judged = (('The answer is right.', CheckResult(KIND, PASSED, 'It is.')),)
    return CaseRun(
        case_id=case_id,
        category='facts',
        rules=(),
        language='en',
        page_language='en',
        question='Q?',
        checks=(CheckResult(REASON, PASSED, 'reason answered'),),
        judged=judged,
        answer='A.',
        reason='answered',
        personality=CheckResult(KIND, FAILED, 'Generic.'),
        grounded=CheckResult(KIND, PASSED, 'Supported.'),
        route=route,
        model='claude-sonnet-5-5' if route == 'complex' else 'claude-haiku-5-5',
        judge=judge,
        second=second,
    )


def _report(tmp_path, runs, budget):
    path = tmp_path / 'thresholds.yaml'
    path.write_text(THRESHOLDS, encoding='utf-8')
    thresholds = load_thresholds(path)
    outcome = verdict([run.result() for run in runs], thresholds, None, SAMPLE)
    return build_report(
        version={
            'commit': 'a' * 40,
            'worktree_clean': True,
            'prompt_version': 'clio-v35',
            'prompt_hash': 'h',
            'index_version': 'i',
            'answer_model': 'claude-haiku-5-5',
            'strong_model': 'claude-sonnet-5-5',
            'router_enabled': True,
            'judge_model': DEFAULT_JUDGE,
            'strong_judge_model': STRONG_JUDGE,
            'embedding_model': 'voyage-4',
            'judge_instructions_sha256': 'x' * 64,
            'k': 5,
        },
        runs=runs,
        verdict=outcome,
        breaches=list(outcome.breaches),
        thresholds=thresholds,
        retrieval=None,
        budget=budget,
        started_at='2026-12-17T00:00:00+00:00',
        duration_seconds=1.0,
        stopped=None,
        terms=TERMS,
        selection=SAMPLE,
    )


def test_the_report_names_each_case_s_judge_and_splits_the_judging_cost(tmp_path):
    budget = RunBudget(Decimal(1), PRICES)
    budget.add(JUDGING, (Usage(DEFAULT_JUDGE, 1000, 100, 'end_turn'),), judge=DEFAULT_JUDGE)
    budget.add(JUDGING, (Usage(STRONG_JUDGE, 1000, 100, 'end_turn'),), judge=STRONG_JUDGE)
    runs = [_run('en-compare', 'complex', STRONG_JUDGE), _run('en-facts', 'simple', DEFAULT_JUDGE)]

    report = _report(tmp_path, runs, budget)
    summary = render_summary(report, TERMS)

    assert report['report_version']['format'] == FORMAT == 15
    assert report['report_version']['strong_judge_model'] == STRONG_JUDGE
    assert [(case['id'], case['judge']) for case in report['cases']] == [
        ('en-compare', STRONG_JUDGE),
        ('en-facts', DEFAULT_JUDGE),
    ]
    assert report['routes']['judges'] == {DEFAULT_JUDGE: 1, STRONG_JUDGE: 1}
    split = report['spend']['judging_by_judge']
    assert set(split) == {DEFAULT_JUDGE, STRONG_JUDGE}
    assert split[STRONG_JUDGE]['cost_eur'] == 2 * split[DEFAULT_JUDGE]['cost_eur']
    assert split[DEFAULT_JUDGE]['cost_eur'] + split[STRONG_JUDGE]['cost_eur'] == pytest.approx(
        report['spend']['judging']['cost_eur']
    )
    assert f'strong judge `{STRONG_JUDGE}`' in summary
    assert f'Judges: {STRONG_JUDGE} 1, {DEFAULT_JUDGE} 1.' in summary
    assert f'| - by `{STRONG_JUDGE}` | 1 |' in summary
    assert "the judges' agreement sample" in summary
    # A sample gates only what fails any run
    assert report['verdict']['passed']


def test_a_sample_run_keeps_the_other_judge_s_verdicts_apart(tmp_path):
    second = SecondJudgement(
        judge=STRONG_JUDGE,
        judged=(('The answer is right.', CheckResult(KIND, FAILED, 'It is not.')),),
        personality=CheckResult(KIND, PASSED, 'Clio.'),
        grounded=CheckResult(KIND, PASSED, 'Supported.'),
    )
    run = _run('en-facts', 'simple', DEFAULT_JUDGE, second)
    report = _report(tmp_path, [run], RunBudget(Decimal(1), PRICES))

    case = report['cases'][0]
    assert case['judged'][0]['verdict'] == 'pass'
    assert case['second_judge'] == {
        'judge': STRONG_JUDGE,
        'judged': [{'criterion': 'The answer is right.', 'verdict': 'fail', 'reason': 'It is not.'}],
        'personality': {'verdict': 'pass', 'reason': 'Clio.'},
        'grounded': {'verdict': 'pass', 'reason': 'Supported.'},
    }
    # The second judge's verdicts count nowhere
    assert report['personality']['overall']['passed'] == 0
    assert report['pass_rates']['overall'] == {'passed': 1, 'cases': 1, 'rate': 1.0}


# The agreement


def _sample_report():
    """Two cases: en-compare judged by Opus (route complex) with Sonnet second, en-facts the other way round."""

    def slot(own, grounded, personality):
        return {
            'judged': [{'criterion': 'The answer is right.', 'verdict': own, 'reason': f'own {own}'}],
            'grounded': {'verdict': grounded, 'reason': f'grounded {grounded}'},
            'personality': {'verdict': personality, 'reason': f'personality {personality}'},
        }

    return {
        'report_version': {'commit': 'c' * 40, 'prompt_version': 'clio-v35', 'judge_model': DEFAULT_JUDGE},
        'cases': [
            {
                'id': 'en-compare',
                'category': 'facts',
                'question': 'Compare Acme Logistica and the CRM.',
                'answer': 'A.',
                'judge': STRONG_JUDGE,
                **slot('pass', 'pass', 'pass'),
                'second_judge': {'judge': DEFAULT_JUDGE, **slot('pass', 'fail', 'pass')},
            },
            {
                'id': 'en-facts',
                'category': 'facts',
                'question': 'Q.',
                'answer': 'A.',
                'judge': DEFAULT_JUDGE,
                **slot('pass', 'not_judged', 'fail'),
                'second_judge': {'judge': STRONG_JUDGE, **slot('error', 'not_judged', 'pass')},
            },
        ],
    }


# Nestor: everything passes
NESTOR = {('en-compare', 1): 'pass', ('en-compare', 2): 'pass', ('en-compare', 3): 'pass', ('en-facts', 1): 'pass'}
NESTOR[('en-facts', 3)] = 'pass'


def _review(report):
    data = yaml.safe_load(build_review(report, TERMS))
    for case in data['cases']:
        for item in case['criteria']:
            item['verdict'] = NESTOR[(case['id'], item['index'])]
    return data


def test_every_criterion_is_read_with_its_kind_and_a_not_judged_grounded_is_none():
    report = read_report(_sample_report(), TEXTS)
    compare, facts = report.cases

    assert [(item.index, item.kind, item.criterion) for item in compare.judged] == [
        (1, JUDGED, 'The answer is right.'),
        (2, GROUNDED, TEXTS[GROUNDED]),
        (3, PERSONALITY, TEXTS[PERSONALITY]),
    ]
    # The grounded verdict not judged keeps its number, so personality is 3 in both slots
    assert [(item.index, item.kind) for item in facts.judged] == [(1, JUDGED), (3, PERSONALITY)]
    assert [(item.index, item.verdict) for item in facts.second] == [(1, 'error'), (3, 'pass')]
    assert report.judges == (STRONG_JUDGE, DEFAULT_JUDGE)


def test_without_the_texts_a_report_reads_as_phase_3_s():
    report = read_report(_sample_report())
    assert [len(case.judged) for case in report.cases] == [1, 1]
    assert not report.all_criteria


def test_the_review_lists_every_criterion_with_its_kind_masked_and_blind():
    text = build_review(read_report(_sample_report(), TEXTS), TERMS)
    data = yaml.safe_load(text)

    assert data['all_criteria'] is True
    assert 'Acme' not in text
    assert all(item['verdict'] is None for case in data['cases'] for item in case['criteria'])
    assert 'own pass' not in text and 'personality pass' not in text
    assert [(item['index'], item['kind']) for item in data['cases'][0]['criteria']] == [
        (1, JUDGED),
        (2, GROUNDED),
        (3, PERSONALITY),
    ]


def test_each_judge_s_agreement_is_measured_per_kind_from_its_own_verdicts():
    report = read_report(_sample_report(), TEXTS)
    verdicts = read_review(_review(report), report, TERMS)

    opus = agreement(report, verdicts, STRONG_JUDGE)
    sonnet = agreement(report, verdicts, DEFAULT_JUDGE)

    # Opus: en-compare 3 of 3 as the case's judge, en-facts personality as the second judge; its own error left out
    assert (opus.overall.agreed, opus.overall.compared, opus.errors) == (4, 4, 1)
    assert {kind: (share.agreed, share.compared) for kind, share in opus.kinds} == {
        JUDGED: (1, 1),
        GROUNDED: (1, 1),
        PERSONALITY: (2, 2),
    }
    # Sonnet: wrong on en-compare's grounded and en-facts' personality
    assert {kind: (share.agreed, share.compared) for kind, share in sonnet.kinds} == {
        JUDGED: (2, 2),
        GROUNDED: (0, 1),
        PERSONALITY: (1, 2),
    }
    assert sonnet.kinds_below_threshold == (GROUNDED, PERSONALITY)
    assert {(item.case_id, item.kind) for item in sonnet.disagreements} == {
        ('en-compare', GROUNDED),
        ('en-facts', PERSONALITY),
    }


def test_a_review_of_every_criterion_cannot_be_compared_with_a_report_read_without_them():
    full = read_report(_sample_report(), TEXTS)
    with pytest.raises(Exception, match='all_criteria'):
        read_review(_review(full), read_report(_sample_report()), TERMS)


def _files(tmp_path):
    report = tmp_path / 'report.json'
    report.write_text(json.dumps(_sample_report()), encoding='utf-8')
    return report, tmp_path / 'review.yaml'


def _command(name, *args, **options):
    out = io.StringIO()
    call_command(name, *(str(arg) for arg in args), stdout=out, **options)
    return out.getvalue()


def test_the_commands_export_every_criterion_and_print_each_judge_per_kind(tmp_path, monkeypatch):
    from evals.management.commands import export_judge_review

    monkeypatch.setattr(export_judge_review, 'CRITERIA_TEXTS', TEXTS)
    monkeypatch.setattr('evals.management.commands.compare_judge_review.CRITERIA_TEXTS', TEXTS)
    report, review = _files(tmp_path)

    exported = _command('export_judge_review', report, review, all_criteria=True)
    data = yaml.safe_load(review.read_text(encoding='utf-8'))
    for case in data['cases']:
        for item in case['criteria']:
            item['verdict'] = NESTOR[(case['id'], item['index'])]
    review.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    output = _command('compare_judge_review', report, review)

    assert 'Wrote 5 judged criteria from 2 cases' in exported
    assert f'Judge {STRONG_JUDGE}' in output and f'Judge {DEFAULT_JUDGE}' in output
    assert '    personality: 100.0 % (2 of 2 criteria)' in output
    assert '    personality: 50.0 % (1 of 2 criteria)' in output
    assert f'Warning: agreement is under 90 % ({DEFAULT_JUDGE}: overall, {DEFAULT_JUDGE}: grounded' in output
    assert 'Acme' not in output


def test_a_review_without_all_criteria_compares_as_before(tmp_path):
    report, review = _files(tmp_path)
    _command('export_judge_review', report, review)
    data = yaml.safe_load(review.read_text(encoding='utf-8'))
    assert 'all_criteria' not in data
    assert all('kind' not in item for case in data['cases'] for item in case['criteria'])


# The sample


def test_the_sample_holds_every_complex_case_and_only_cases_with_judged_criteria():
    cases = load_cases()
    ids = load_sample(SAMPLE_FILE, cases)

    complex_ids = {case.id for case in cases if case.complexity == 'complex'}
    assert complex_ids and complex_ids <= set(ids)
    chosen = [case for case in cases if case.id in ids]
    assert len(chosen) == len(ids) == len(set(ids))
    # Every category, both languages
    assert {case.category for case in chosen} == {case.category for case in cases if case.criteria}
    assert {case.language for case in chosen} == {'es', 'en'}


def test_a_sample_without_a_complex_case_is_refused():
    cases = load_cases()
    ids = [case_id for case_id in load_sample(SAMPLE_FILE, cases) if case_id != 'en-compare-crm-and-warehouse']
    with pytest.raises(SampleError, match='missing: en-compare-crm-and-warehouse'):
        read_sample({'cases': ids}, cases)


@pytest.mark.parametrize(
    ('ids', 'problem'),
    [
        (['no-such-case'], 'not a case'),
        (['en-linked-list', 'en-linked-list'], 'appears twice'),
        ([1], 'is not a case id'),
        ([], 'names no case'),
    ],
)
def test_a_bad_sample_names_every_problem(ids, problem):
    cases = load_cases()
    complex_ids = [case.id for case in cases if case.complexity == 'complex']
    with pytest.raises(SampleError, match=problem):
        read_sample({'cases': [*complex_ids, *ids] if ids else []}, cases)


def test_a_sample_case_without_judged_criteria_is_refused():
    cases = load_cases()
    unjudged = next(case.id for case in cases if not any(criterion.kind == 'judged' for criterion in case.criteria))
    complex_ids = [case.id for case in cases if case.complexity == 'complex']
    with pytest.raises(SampleError, match=f'{unjudged} has no judged criterion'):
        read_sample({'cases': [*complex_ids, unjudged]}, cases)


def test_run_evals_offers_the_sample():
    from evals.management.commands import run_evals

    parser = run_evals.Command().create_parser('manage.py', 'run_evals')
    assert parser.parse_args(['--cases', 'sample']).cases == SAMPLE
