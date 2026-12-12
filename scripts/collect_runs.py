"""Stores a baseline's measurements case by case, from the JSON reports of their Evaluations workflow runs, for a
later re-derivation of the thresholds without a new paid run (story 18.2; as story 15.9 stored Epic 15's).

    python scripts/collect_runs.py OUTPUT RUN:GATING_REPORT:PENDING_REPORT [RUN:GATING_REPORT:PENDING_REPORT ...]

Each measurement is one gating and one pending run of the same commit, given as `<number>:<path>:<path>` with the
paths of their `report.json` (artifacts `eval-report-<workflow run>-1`); the workflow run ids are read from the
artifacts' folder names when they follow that pattern. The reports are already masked with the confidential terms by
`run_evals`. What is kept per case is what the verdict and `scripts/derive_thresholds.py` read, plus a few counts:
never a question or an answer (an answer's length is kept as a word count); the judge's reasons are kept, and may
quote a few words of an answer, as Epic 15's file does. Reads files only: no Django, no network.
"""

import json
import re
import sys
from pathlib import Path

import yaml

HEADER = """\
# Every case of the three measurements of phase 5's baseline (story 18.2; docs/results-phase-5.md), copied from their
# JSON reports (artifacts eval-report-<run>-1) by scripts/collect_runs.py, already masked with the confidential terms by
# run_evals. No answer and no question; the judge's reasons sometimes quote a few words of an answer. Each case keeps
# its first attempt and its retries as the run made them (the retry rule ran in the runs themselves). The thresholds in
# evals/thresholds.yaml were derived from these results by scripts/derive_thresholds.py. `asked_as` says whether the
# case was gating or pending when it ran; every case counts since story 18.2.
"""
# What a measurement's two reports, and the three measurements, must share
VERSIONS = (
    'commit',
    'prompt_version',
    'prompt_hash',
    'index_version',
    'answer_model',
    'judge_model',
    'embedding_model',
    'guardrail_model',
    'guard_version',
    'guard_hash',
    'judge_instructions_sha256',
    'grounded_sha256',
)
ARTIFACT = re.compile(r'eval-report-(\d+)-\d+')


def _workflow_run(path: Path) -> int | None:
    found = ARTIFACT.fullmatch(path.parent.name)
    return int(found.group(1)) if found else None


def _checks(entries: list[dict]) -> list[dict]:
    return [{'kind': entry['kind'], 'status': entry['status'], 'detail': entry['detail']} for entry in entries]


def _judged(entries: list[dict]) -> list[dict]:
    return [
        {'criterion': entry['criterion'], 'verdict': entry['verdict'], 'reason': entry['reason']} for entry in entries
    ]


def _tools(entries: list[dict]) -> list[dict]:
    return [{'name': entry['name'], 'outcome': entry['outcome']} for entry in entries]


def _attempt(entry: dict) -> dict:
    return {
        'reason': entry['reason'],
        'check': entry['check'],
        'passed': entry['passed'],
        'answer_words': len((entry['answer'] or '').split()),
        'tool_calls': _tools(entry['tool_calls']),
        'checks': _checks(entry['checks']),
        'judged': _judged(entry['judged']),
    }


def case_entry(case: dict, asked_as: str) -> dict:
    """One case as stored: its first attempt and its retries, with no question and no answer."""
    return {
        'id': case['id'],
        'category': case['category'],
        'rules': list(case['rules']),
        'language': case['language'],
        'asked_as': asked_as,
        'passed': case['passed'],
        'reason': case['reason'],
        'allowed_reasons': list(case['allowed_reasons']),
        'check': case['check'],
        'answer_words': len((case['answer'] or '').split()),
        'tool_calls': _tools(case['tool_calls']),
        'checks': _checks(case['checks']),
        'judged': _judged(case['judged']),
        'personality': case['personality'],
        'grounded': case['grounded'],
        'retries': [_attempt(retry) for retry in case['retries']],
        'retry_refused': case['retry_refused'],
    }


def run_entry(number: int, gating_path: Path, pending_path: Path) -> dict:
    """One measurement: a gating and a pending report of the same commit and versions."""
    reports = [json.loads(Path(path).read_text(encoding='utf-8')) for path in (gating_path, pending_path)]
    gating, pending = reports
    if (gating['selection'], pending['selection']) != ('gating', 'pending'):
        raise SystemExit(f'run {number}: expected a gating then a pending report')
    version = gating['report_version']
    for key in VERSIONS:
        if pending['report_version'][key] != version[key]:
            raise SystemExit(f'run {number}: the two reports differ in {key}')
    for report in reports:
        if report['status'] != 'complete':
            raise SystemExit(f'run {number}: the {report["selection"]} report is {report["status"]}, not complete')
    ids = [case['id'] for report in reports for case in report['cases']]
    if len(ids) != len(set(ids)):
        raise SystemExit(f'run {number}: a case is in both reports')
    return {
        'run': number,
        'workflow_runs': {'gating': _workflow_run(Path(gating_path)), 'pending': _workflow_run(Path(pending_path))},
        'started_at': [report['started_at'] for report in reports],
        **{key: version[key] for key in VERSIONS},
        'report_format': version['format'],
        'status': [report['status'] for report in reports],
        'cost_eur': [report['spend']['total_eur'] for report in reports],
        'guarding_eur': [report['spend']['guarding']['cost_eur'] for report in reports],
        'duration_seconds': [round(report['duration_seconds'], 1) for report in reports],
        'recall_at_5': gating['retrieval']['recall'] if gating['retrieval'] else None,
        'mrr_at_5': gating['retrieval']['mrr'] if gating['retrieval'] else None,
        'classifier_latency_ms': [
            None
            if report['guardrail'] is None
            else {key: report['guardrail'][key] for key in ('calls', 'failures', 'p50_ms', 'p95_ms', 'max_ms')}
            for report in reports
        ],
        'breaches_as_run': [report['verdict']['breaches'] for report in reports],
        'cases': [case_entry(case, report['selection']) for report in reports for case in report['cases']],
    }


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    output, *specs = argv
    runs = []
    for spec in specs:
        number, gating, pending = _split(spec)
        runs.append(run_entry(int(number), Path(gating), Path(pending)))
    if len({run['run'] for run in runs}) != len(runs):
        raise SystemExit('two measurements have the same number')
    for key in VERSIONS:
        if len({run[key] for run in runs}) > 1:
            raise SystemExit(f'the measurements differ in {key}: a baseline measures one commit')
    for run in runs:
        if None in run['workflow_runs'].values():
            print(f'run {run["run"]}: a report is not in an eval-report-<run>-1 folder; its workflow run is not kept')
    text = yaml.safe_dump({'runs': runs}, allow_unicode=True, sort_keys=False, width=120)
    Path(output).write_text(HEADER + text, encoding='utf-8', newline='\n')
    print(f'{output}: {len(runs)} runs, {sum(len(run["cases"]) for run in runs)} cases')
    return 0


def _split(spec: str) -> tuple[str, str, str]:
    """`<number>:<path>:<path>`, where a path may hold a drive letter (`C:/...`)."""
    found = re.fullmatch(r'(\d+):(.+?\.json):(.+\.json)', spec)
    if not found:
        raise SystemExit(f'cannot read {spec!r}: expected <number>:<gating report>:<pending report>')
    return found.group(1), found.group(2), found.group(3)


if __name__ == '__main__':
    sys.exit(main())
