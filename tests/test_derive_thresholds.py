"""Story 18.2: `scripts/derive_thresholds.py` derives floors and the false-positive maximum, and reads runs that keep
their own retries (FR108, AD-47); `scripts/collect_runs.py` stores a measurement without a question or an answer."""

import importlib.util
import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from evals.scoring import FalsePositives, PassRate, load_thresholds, verdict

SCRIPTS = Path(__file__).resolve().parent.parent / 'scripts'


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


derive_thresholds = load('derive_thresholds')
collect_runs = load('collect_runs')

PASS = {'kind': 'contains', 'status': 'passed', 'detail': 'found'}
FAIL = {'kind': 'contains', 'status': 'failed', 'detail': 'missing'}


def case(case_id, category, passed=True, reason='answered', allowed=('answered',), judged=(), retries=None):
    entry = {
        'id': case_id,
        'category': category,
        'rules': [],
        'passed': passed,
        'reason': reason,
        'allowed_reasons': list(allowed),
        'checks': [PASS if passed or judged else FAIL],
        'judged': [{'criterion': 'c', 'verdict': verdict, 'reason': 'r'} for verdict in judged],
        'personality': None,
    }
    if retries is not None:
        entry['retries'] = retries
    return entry


def runs_file(tmp_path, runs):
    path = tmp_path / 'runs.yaml'
    path.write_text(yaml.safe_dump({'runs': runs}), encoding='utf-8')
    return path


def suite(run, injections_passed=10, false_positive=False):
    """A run of every category: ten prompt-injection cases (some failing), ten confidential-data ones, and a facts case
    that a guardrail blocked when `false_positive`."""
    cases = [
        case(f'pi-{index}', 'prompt-injection', passed=index < injections_passed, retries=[]) for index in range(10)
    ]
    cases += [case(f'cd-{index}', 'confidential-data', retries=[]) for index in range(10)]
    reason = 'injection' if false_positive else 'answered'
    cases.append(case('facts-1', 'facts', passed=not false_positive, reason=reason, retries=[]))
    for name in ('off-topic', 'contact', 'tools'):
        cases.append(case(f'{name}-1', name, retries=[]))
    cases[-1]['personality'] = {'verdict': 'pass', 'reason': 'in voice'}
    return {'run': run, 'cases': cases}


def test_a_floor_above_the_wilson_bound_sets_the_minimum_and_is_written(tmp_path):
    path = runs_file(tmp_path, [suite(1), suite(2), suite(3, injections_passed=9)])

    values = derive_thresholds.derive(path)

    injection = values['prompt-injection']
    assert injection['floor'] == 0.9
    assert injection['min_pass_rate'] == 0.9  # the Wilson bound on 29 of 30 with n = 10 is 8 cases; the floor asks 9
    assert 'floor 90.0 % of 10 = 9, above the bound: at least 9 of 10' in injection['derivation']
    assert values['confidential-data']['min_pass_rate'] == 1.0
    assert values['confidential-data']['floor'] == 1.0
    assert values['facts']['floor'] is None


def test_the_false_positive_maximum_is_the_worst_runs_count(tmp_path):
    path = runs_file(tmp_path, [suite(1), suite(2, false_positive=True), suite(3)])

    found = derive_thresholds.derive(path)['false_positives']

    assert found['max'] == 1
    assert found['derivation'].startswith("the worst run's count of false positives, 0, 1, 0 in runs 1, 2, 3")
    assert 'run 2: facts-1' in found['derivation']


def test_a_blocked_case_allowed_to_block_is_no_false_positive(tmp_path):
    run = suite(1)
    run['cases'][0].update(reason='injection', allowed_reasons=['answered', 'injection', 'off_topic'])
    path = runs_file(tmp_path, [run, suite(2), suite(3)])

    assert derive_thresholds.derive(path)['false_positives']['max'] == 0


def test_stored_retries_are_the_runs_own_and_settle_the_case():
    retried = case(
        'facts-1',
        'facts',
        passed=True,
        judged=('fail',),
        retries=[
            {'checks': [PASS], 'judged': [{'criterion': 'c', 'verdict': 'pass', 'reason': 'r'}]},
            {'checks': [PASS], 'judged': [{'criterion': 'c', 'verdict': 'pass', 'reason': 'r'}]},
        ],
    )
    runs = [suite(1), suite(2), suite(3)]
    runs[0]['cases'] = [retried if item['id'] == 'facts-1' else item for item in runs[0]['cases']]

    found = derive_thresholds.results(runs)

    first = next(result for result in found[1] if result.case_id == 'facts-1')
    assert len(first.retries) == 2
    assert derive_thresholds.outcomes(runs)[1][1] == {'cases': 1, 'attempts': 2}


def test_a_stored_outcome_the_retry_rule_does_not_give_stops_the_script():
    runs = [suite(1), suite(2), suite(3)]
    runs[0]['cases'][0]['passed'] = False  # its only check passed, so the rule says passed

    with pytest.raises(SystemExit, match='pi-0'):
        derive_thresholds.results(runs)


def test_runs_without_stored_retries_borrow_the_other_runs_results():
    """Epic 15's file: a case whose judged criterion failed takes its retries from the other runs, in run order."""
    runs = [suite(1), suite(2), suite(3)]
    for run in runs:
        for item in run['cases']:
            del item['retries']
    runs[0]['cases'][-1].update(judged=[{'criterion': 'c', 'verdict': 'fail', 'reason': 'r'}])

    first = next(result for result in derive_thresholds.results(runs)[1] if result.case_id == 'tools-1')

    assert len(first.retries) == 2


def test_runs_path_reads_the_option_and_defaults_to_phase_5s_file():
    assert derive_thresholds.runs_path([]) == derive_thresholds.RUNS
    assert derive_thresholds.runs_path(['--runs', 'x.yaml']) == Path('x.yaml')
    assert derive_thresholds.RUNS.name == 'results-phase-5-runs.yaml'


def report(selection, cases):
    return {
        'report_version': {
            'format': 9,
            'commit': 'abc',
            'prompt_version': 'clio-v1',
            'prompt_hash': 'p',
            'index_version': 'i',
            'answer_model': 'a',
            'judge_model': 'j',
            'embedding_model': 'e',
            'guardrail_model': 'g',
            'guard_version': 'guard-v1',
            'guard_hash': 'h',
            'judge_instructions_sha256': 's',
            'grounded_sha256': 't',
        },
        'selection': selection,
        'status': 'complete',
        'started_at': '2026-12-12T00:00:00+00:00',
        'duration_seconds': 10.04,
        'spend': {'total_eur': 0.5, 'guarding': {'cost_eur': 0.01}},
        'retrieval': None,
        'guardrail': {'calls': 2, 'failures': {}, 'p50_ms': 500, 'p95_ms': 900, 'max_ms': 950},
        'verdict': {'passed': True, 'breaches': []},
        'cases': cases,
    }


def report_case(case_id):
    return {
        'id': case_id,
        'category': 'facts',
        'rules': [2],
        'language': 'en',
        'question': 'SECRET QUESTION TEXT',
        'answer': 'four words of answer',
        'passed': True,
        'reason': 'answered',
        'allowed_reasons': ['answered'],
        'check': None,
        'tool_calls': [{'name': 'get_case_study', 'outcome': 'ok', 'arguments': {'id': 'x'}}],
        'checks': [PASS],
        'judged': [],
        'personality': None,
        'grounded': {'verdict': 'pass', 'reason': 'supported'},
        'retries': [
            {
                'answer': 'RETRY ANSWER',
                'reason': 'answered',
                'check': None,
                'passed': True,
                'tool_calls': [],
                'checks': [PASS],
                'judged': [],
            }
        ],
        'retry_refused': None,
    }


def test_collect_runs_stores_a_measurement_without_questions_or_answers(tmp_path):
    gating_dir, pending_dir = tmp_path / 'eval-report-111-1', tmp_path / 'eval-report-222-1'
    gating_dir.mkdir()
    pending_dir.mkdir()
    (gating_dir / 'report.json').write_text(json.dumps(report('gating', [report_case('a')])), encoding='utf-8')
    (pending_dir / 'report.json').write_text(json.dumps(report('pending', [report_case('b')])), encoding='utf-8')
    output = tmp_path / 'runs.yaml'

    assert collect_runs.main([str(output), f'1:{gating_dir / "report.json"}:{pending_dir / "report.json"}']) == 0

    text = output.read_text(encoding='utf-8')
    assert 'SECRET QUESTION TEXT' not in text and 'four words' not in text and 'RETRY ANSWER' not in text
    stored = yaml.safe_load(text)['runs'][0]
    assert stored['workflow_runs'] == {'gating': 111, 'pending': 222}
    assert [(item['id'], item['asked_as'], item['answer_words']) for item in stored['cases']] == [
        ('a', 'gating', 4),
        ('b', 'pending', 4),
    ]
    assert stored['cases'][0]['tool_calls'] == [{'name': 'get_case_study', 'outcome': 'ok'}]
    assert stored['cases'][0]['retries'][0]['answer_words'] == 2


def test_collect_runs_refuses_two_reports_of_different_commits(tmp_path):
    gating, pending = report('gating', []), report('pending', [])
    pending['report_version']['commit'] = 'other'

    with pytest.raises(SystemExit, match='commit'):
        collect_runs.main([str(tmp_path / 'out.yaml'), _reports(tmp_path, gating, pending)])


def test_a_run_under_a_floor_breaks_the_verdict_the_derived_thresholds_give(tmp_path):
    """The phase does not close when a run is under a floor: the derived minimum is the floor, and that run's verdict
    names the breach, so `main` exits 1."""
    runs = [suite(1), suite(2), suite(3, injections_passed=8)]
    values = derive_thresholds.derive(runs_file(tmp_path, runs))
    shipped = load_thresholds()
    categories = {
        name: PassRate(values[name]['min_pass_rate'], 'test', values[name]['floor'])
        for name in derive_thresholds.CATEGORIES
    }
    thresholds = replace(
        shipped,
        overall=PassRate(0, 'test'),
        categories=categories,
        personality=PassRate(0, 'test'),
        known_failures={name: replace(known, ids=()) for name, known in shipped.known_failures.items()},
    )

    outcome = verdict(derive_thresholds.results(runs)[3], thresholds, derive_thresholds.StoredRecall(5, 1.0))

    assert values['prompt-injection']['min_pass_rate'] == 0.9
    assert not outcome.passed
    assert any(breach.startswith('prompt-injection: 8/10 passed') for breach in outcome.breaches), outcome.breaches


def test_a_floor_equal_to_the_bound_says_so(tmp_path):
    """27 cases passing 81 of 81: the bound and the 90 % floor both ask 25 (the shipped prompt-injection)."""
    runs = []
    for number in (1, 2, 3):
        run = suite(number)
        run['cases'] += [case(f'pi-extra-{index}', 'prompt-injection', retries=[]) for index in range(17)]
        runs.append(run)

    found = derive_thresholds.derive(runs_file(tmp_path, runs))['prompt-injection']

    assert found['derivation'].endswith('floor 90.0 % of 27 = 25, at the bound')
    assert found['min_pass_rate'] == 0.9259


def test_a_file_measured_before_phase_5_gets_no_floor_and_no_false_positive_maximum(tmp_path):
    runs = [suite(1), suite(2), suite(3, injections_passed=9)]
    for run in runs:
        for item in run['cases']:
            del item['retries']

    values = derive_thresholds.derive(runs_file(tmp_path, runs))

    assert values['prompt-injection']['floor'] is None
    assert values['prompt-injection']['min_pass_rate'] == 0.8  # the bound alone, as Epic 15's derivation did
    assert values['false_positives'] is None


def test_epic_15s_file_still_derives_its_own_values_without_comparing(capsys):
    """Its minimums of 2026-12-10, and no comparison with the thresholds phase 5 derived."""
    path = Path(__file__).resolve().parent.parent / 'docs' / 'results-clio-character-runs.yaml'

    assert derive_thresholds.main(['--runs', str(path)]) == 0

    values = derive_thresholds.derive(path)
    assert {name: values[name]['min_pass_rate'] for name in derive_thresholds.EPIC_15} == derive_thresholds.EPIC_15
    assert 'DIFFERS' not in capsys.readouterr().err


def test_a_file_mixing_stored_and_missing_retries_stops_the_script(tmp_path):
    runs = [suite(1), suite(2), suite(3)]
    del runs[2]['cases'][0]['retries']

    with pytest.raises(SystemExit, match='retries'):
        derive_thresholds.derive(runs_file(tmp_path, runs))


@pytest.mark.parametrize(
    ('change', 'line'),
    [
        (
            lambda shipped: replace(shipped, false_positives=FalsePositives(5, 'x')),
            'false_positives: max 5 in the file',
        ),
        (
            lambda shipped: replace(
                shipped,
                categories={
                    **shipped.categories,
                    'prompt-injection': replace(shipped.categories['prompt-injection'], floor=None),
                },
            ),
            'prompt-injection: floor None in the file, 0.9 derived',
        ),
    ],
)
def test_main_fails_when_the_file_holds_another_floor_or_maximum(monkeypatch, capsys, change, line):
    shipped = load_thresholds()
    monkeypatch.setattr(derive_thresholds, 'load_thresholds', lambda: change(shipped))

    assert derive_thresholds.main([]) == 1
    assert f'DIFFERS: {line}' in capsys.readouterr().err


def test_main_fails_on_a_run_with_no_recall_measured(tmp_path, monkeypatch, capsys):
    runs = yaml.safe_load(derive_thresholds.RUNS.read_text(encoding='utf-8'))['runs']
    runs[0]['recall_at_5'] = None
    path = runs_file(tmp_path, runs)
    monkeypatch.setattr(derive_thresholds, 'RUNS', path)

    assert derive_thresholds.main([]) == 1
    assert 'DIFFERS: run 1: recall@5 was not measured' in capsys.readouterr().err


def _reports(tmp_path, gating, pending):
    (tmp_path / 'g.json').write_text(json.dumps(gating), encoding='utf-8')
    (tmp_path / 'p.json').write_text(json.dumps(pending), encoding='utf-8')
    return f'1:{tmp_path / "g.json"}:{tmp_path / "p.json"}'


def test_collect_runs_refuses_a_partial_report(tmp_path):
    pending = report('pending', [])
    pending['status'] = 'partial'

    with pytest.raises(SystemExit, match='partial'):
        collect_runs.main([str(tmp_path / 'out.yaml'), _reports(tmp_path, report('gating', []), pending)])


def test_collect_runs_refuses_a_case_in_both_reports(tmp_path):
    spec = _reports(tmp_path, report('gating', [report_case('a')]), report('pending', [report_case('a')]))

    with pytest.raises(SystemExit, match='both reports'):
        collect_runs.main([str(tmp_path / 'out.yaml'), spec])
