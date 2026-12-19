"""Story 9.3: the live check masks every confidential term and pays only when Clio's behaviour can change (FR28,
FR34, AD-24, AD-26). Every term here is made up."""

import io
import json
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
import yaml
from django.core.exceptions import ImproperlyConfigured

from assistant.core.confidential import parse_terms
from evals import ci
from tests.test_project import BASE, _load_settings

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_FILE = ROOT / ci.WORKFLOW


def _run(command, stdin):
    stdout, stderr = io.StringIO(), io.StringIO()
    code = ci.main([command], io.StringIO(stdin), stdout, stderr)
    return code, stdout.getvalue(), stderr.getvalue()


# The gate


@pytest.mark.parametrize(
    'path',
    [
        'assistant/core/runner.py',
        'assistant/prompts/clio.md',
        'config/settings.py',
        'knowledge/log.md',
        'assistant/adapters/anthropic_model.py',
        # The wiring imports the MCP module, and the settings load the middleware and the log formatter
        'assistant/api/mcp.py',
        'assistant/api/middleware.py',
        'assistant/api/json_log.py',
        'assistant/api/__init__.py',
        'assistant/persistence/retrieval_set.py',
        'evals/cases.yaml',
        'evals/cases.py',
        'evals/checks.py',
        'evals/scoring.py',
        'evals/results.py',
        'evals/judge.py',
        'evals/judge-instructions.md',
        'evals/retrieval.yaml',
        'evals/budget.py',
        'evals/store.py',
        'evals/management/commands/run_evals.py',
        'evals/lookup.py',
        'evals/ci.py',
        'evals/thresholds.yaml',
        'requirements.txt',
        'requirements-dev.txt',
        '.github/workflows/evals.yml',
    ],
)
def test_a_change_to_a_behaviour_path_runs_live(path):
    assert ci.needs_live([path])
    assert _run('gate', f'docs/x.md\0{path}\0') == (0, 'true\n', f'changed: {path}\n')


@pytest.mark.parametrize(
    'path',
    [
        'docs/x.md',
        'README.md',
        '.github/workflows/checks.yml',
        'tests/test_cases.py',
        'deploy/requirements.txt',
        'requirements/base.txt',
        'myassistant/x.py',
        'knowledge',
        '.env.example',
        # Since the gate was made objective: what can change neither an answer nor the verdict
        'tests/test_run_evals.py',
        'docs/results-clio-character.md',
        'evals/report.py',
        'evals/agreement.py',
        'evals/agreement-sample.yaml',
        'evals/offline_run.py',
        'evals/scripted.py',
        'evals/offline-questions.yaml',
        'evals/judge-review-281b85c.yaml',
        'evals/management/commands/export_judge_review.py',
        'evals/management/commands/compare_judge_review.py',
        'evals/management/commands/guard_report.py',
        # Story 22.2: the replay reads stored conversations on the instance and never runs in the live tier
        'evals/replay.py',
        'evals/management/commands/replay_conversations.py',
        # Story 22.3: the semantic cache's offline evaluation, run only by `replay_conversations --semantic`
        'evals/semantic.py',
        'evals/semantic_pairs.yaml',
        # Story 22.4: the comparison of the two models is run by hand and never gates
        'evals/comparison.py',
        'evals/management/commands/compare_models.py',
        'assistant/api/views.py',
        'assistant/api/serializers.py',
        'assistant/api/throttling.py',
        'scripts/derive_thresholds.py',
    ],
)
def test_a_change_elsewhere_calls_no_provider(path):
    assert not ci.needs_live([path])
    assert _run('gate', f'{path}\0') == (0, 'false\n', '')


def test_a_pull_request_touching_only_tests_docs_or_the_report_s_format_prints_false():
    changed = ['tests/test_scoring.py', 'docs/runbook.md', 'evals/report.py']
    assert _run('gate', '\0'.join(changed) + '\0') == (0, 'false\n', '')


def test_every_evals_file_is_either_live_or_named_as_not_live():
    """A new file under evals/ must be placed on purpose: what can change an answer or the verdict, or not."""
    not_live = {
        'evals/report.py',
        'evals/agreement.py',
        'evals/agreement-sample.yaml',
        'evals/offline_run.py',
        'evals/scripted.py',
        'evals/offline-questions.yaml',
        'evals/management/commands/export_judge_review.py',
        'evals/management/commands/compare_judge_review.py',
        'evals/management/commands/guard_report.py',
        'evals/replay.py',
        'evals/management/commands/replay_conversations.py',
        'evals/semantic.py',
        'evals/semantic_pairs.yaml',
        'evals/comparison.py',
        'evals/management/commands/compare_models.py',
    }
    tracked = subprocess.run(
        ['git', 'ls-files', 'evals'], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    for path in tracked:
        if path.startswith('evals/judge-review-') or path in not_live:
            assert not ci.needs_live([path]), path
        else:
            assert ci.needs_live([path]), path


def test_no_change_and_blank_entries_are_not_live():
    assert _run('gate', '') == (0, 'false\n', '')
    assert _run('gate', '\0  \0') == (0, 'false\n', '')
    assert ci.live_paths(['docs/a.md', ' knowledge/x.md \r', 'evals/ci.py']) == ('knowledge/x.md', 'evals/ci.py')


def test_paths_git_would_quote_are_read_as_written_since_they_end_with_a_nul():
    # Without -z, git writes `assistant/a"b.py` as `"assistant/a\"b.py"`, which no prefix matches
    odd = 'assistant/a"b\\c\td.py'
    assert _run('gate', f'docs/x.md\0{odd}\0') == (0, 'true\n', f'changed: {odd}\n')
    assert _run('gate', 'docs/a\nassistant/b.md\0') == (0, 'false\n', '')  # a newline is part of a name


# The masking


def test_each_term_and_its_common_written_forms_are_masked_once():
    code, stdout, stderr = _run('mask', ' Acme ; Ñandú Co ;')

    assert (code, stderr) == (0, '')
    lines = stdout.splitlines()
    assert lines[:3] == ['::add-mask::Acme', '::add-mask::acme', '::add-mask::ACME']
    assert len(lines) == len(set(lines))
    assert all(line.startswith('::add-mask::') for line in lines)
    masked = {line.removeprefix('::add-mask::') for line in lines[3:]}
    composed = {'Ñandú Co', 'ñandú co', 'ÑANDÚ CO', 'Nandu Co', 'nandu co', 'NANDU CO'}
    assert composed <= masked
    assert {unicodedata.normalize('NFD', form) for form in composed} <= masked
    assert {json.dumps(form)[1:-1] for form in composed} <= masked


def test_accents_are_stripped_with_the_case_kept():
    assert '::add-mask::DejaVu Labs' in ci.mask_commands(['DéjàVu Labs'])


def test_decomposed_forms_are_masked():
    commands = ci.mask_commands(['Ñandú Co'])
    assert '::add-mask::' + unicodedata.normalize('NFD', 'Ñandú Co') in commands
    assert '::add-mask::' + unicodedata.normalize('NFD', 'ÑANDÚ CO') in commands


def test_json_escaped_forms_are_masked_only_when_they_differ():
    commands = ci.mask_commands(['Ñandú Co'])
    assert '::add-mask::\\u00d1and\\u00fa Co' in commands
    assert '::add-mask::N\\u0303andu\\u0301 Co' in commands  # the decomposed form, as JSON writes it
    assert ci.mask_commands(['Acme']) == ('::add-mask::Acme', '::add-mask::acme', '::add-mask::ACME')


def test_spaces_inside_a_term_are_masked_as_written_and_collapsed():
    assert ci.mask_commands(['Nimbus  Freight'])[:2] == ('::add-mask::Nimbus  Freight', '::add-mask::nimbus  freight')
    assert '::add-mask::Nimbus Freight' in ci.mask_commands(['Nimbus  Freight'])


def test_a_decomposed_accent_is_masked_composed():
    decomposed = 'Ñandú Co'
    assert decomposed != 'Ñandú Co'
    assert '::add-mask::Ñandú Co' in ci.mask_commands([decomposed])


def test_odd_characters_are_escaped_so_each_term_stays_one_command():
    code, stdout, _ = _run('mask', 'Zorvex 50%\r\nLtd;Acme')

    assert code == 0
    lines = stdout.split('\n')
    assert lines[-1] == ''
    assert lines[0] == '::add-mask::Zorvex 50%25%0D%0ALtd'
    assert all(line.startswith('::add-mask::') and '\r' not in line for line in lines[:-1])
    assert '::add-mask::Zorvex 50%25 Ltd' in lines  # the collapsed form


def test_an_empty_list_masks_nothing():
    assert _run('mask', '') == (0, '', '')
    assert _run('mask', ' ; ;') == (0, '', '')


@pytest.mark.parametrize(('raw', 'position'), [('Acme;Zq', 2), ('Zq ; Acme', 1), ('Acme;Nimbus;...', 3)])
def test_an_invalid_list_fails_naming_the_position_never_the_term(raw, position):
    code, stdout, stderr = _run('mask', raw)

    assert (code, stdout) == (1, '')
    assert stderr.startswith('::error::CONFIDENTIAL_TERMS: ')
    assert f'term {position} has fewer than 3 letters or digits' in stderr
    assert not any(term.strip().lower() in stderr.lower() for term in raw.split(';'))


def test_an_unknown_command_prints_its_usage():
    assert _run('masks', 'Acme')[0] == 2
    assert ci.main([], io.StringIO(''), io.StringIO(), io.StringIO()) == 2


def test_the_runner_python_runs_it_with_the_standard_library_alone():
    # The workflow calls it with the runner's python3 before installing anything: without site-packages (-S), every
    # module it imports must come from the standard library or from this repository's own packages
    probe = (
        'import sys; sys.path.insert(0, sys.argv[1]); '
        "before = {m.split('.')[0] for m in sys.modules}; import evals.ci; "
        "new = {m.split('.')[0] for m in sys.modules} - before; "
        "print(sorted(new - set(sys.stdlib_module_names) - {'assistant', 'evals'}))"
    )
    result = subprocess.run(
        [sys.executable, '-I', '-S', '-c', probe, str(ROOT)], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == '[]'

    masked = subprocess.run(
        [sys.executable, '-m', 'evals.ci', 'mask'],
        cwd=ROOT,
        input='Ñandú Co\r\n;Acme'.encode(),
        capture_output=True,
        check=True,
    )
    lines = masked.stdout.decode('utf-8').split('\n')
    assert lines[0] == '::add-mask::Ñandú Co' and '::add-mask::Acme' in lines


# One parser for settings and CI


@pytest.mark.parametrize(
    'raw',
    ['', ' Acme Logistica, S.A. ;; Nimbus Freight ; ', '$Zorvex Dollar Ltd;Acme', ' Acme ; Ñandú Co ;'],
)
def test_settings_split_the_list_as_ci_does(monkeypatch, raw):
    assert _load_settings(monkeypatch, **BASE, CONFIDENTIAL_TERMS=raw).CONFIDENTIAL_TERMS == parse_terms(raw)


@pytest.mark.parametrize('raw', ['Acme;Zq', 'a b;Acme', 'Acme;́́́'])
def test_settings_refuse_a_list_with_the_same_message(monkeypatch, raw):
    with pytest.raises(ValueError) as parsed:
        parse_terms(raw)
    with pytest.raises(ImproperlyConfigured) as loaded:
        _load_settings(monkeypatch, **BASE, CONFIDENTIAL_TERMS=raw)

    assert str(loaded.value) == str(parsed.value)


# The workflow


def _workflow():
    return yaml.safe_load(WORKFLOW_FILE.read_text(encoding='utf-8'))


def _triggers(workflow):
    return workflow.get('on', workflow.get(True))  # YAML 1.1 reads a bare `on` as true


def test_the_workflow_lives_where_the_gate_says_and_is_one_of_its_paths():
    assert WORKFLOW_FILE.is_file()
    assert ci.needs_live([ci.WORKFLOW])


def test_the_workflow_runs_on_pull_requests_to_main_weekly_and_by_hand_never_on_push():
    triggers = _triggers(_workflow())

    # The weekly schedule is paused until phase 6 closes (2026-12-18); restoring it restores these two lines:
    # {'pull_request', 'schedule', 'workflow_dispatch'} and triggers['schedule'] == [{'cron': '17 5 * * 1'}]
    assert set(triggers) == {'pull_request', 'workflow_dispatch'}
    # GitHub's default activity types, and ready_for_review: marking a draft ready runs the live tier
    assert triggers['pull_request'] == {
        'branches': ['main'],
        'types': ['opened', 'synchronize', 'reopened', 'ready_for_review'],
    }
    code = [line.split('#')[0] for line in WORKFLOW_FILE.read_text(encoding='utf-8').splitlines()]
    assert not any('pull_request_target' in line for line in code)
    assert not any('paths' in (options or {}) for options in triggers.values() if isinstance(options, dict))


def test_the_workflow_only_reads_and_has_one_job_with_the_check_name():
    workflow = _workflow()

    # pull-requests: read only for the draft lookup
    assert workflow['permissions'] == {'contents': 'read', 'pull-requests': 'read'}
    assert list(workflow['jobs']) == ['live-evals']
    assert 'permissions' not in workflow['jobs']['live-evals']
    assert workflow['defaults'] == {'run': {'shell': 'bash'}}


SECRETS = ('ANTHROPIC_API_KEY', 'VOYAGE_API_KEY', 'CONFIDENTIAL_TERMS')


def test_secrets_reach_only_the_steps_that_need_them_and_the_terms_are_masked_first():
    workflow = _workflow()
    job = workflow['jobs']['live-evals']
    assert 'env' not in workflow and 'secrets.' not in str(job['env'])
    steps = job['steps']
    names = [step.get('name', step.get('uses')) for step in steps]
    by_name = dict(zip(names, steps, strict=True))

    def secrets_of(name):
        return sorted(secret for secret in SECRETS if f'secrets.{secret}' in str(by_name[name]))

    assert {name for name in names if 'secrets.' in str(by_name[name])} == {
        'Mask the confidential terms',
        'The secrets are set',
        'Build the index',
        'Run the evaluations',
    }
    assert secrets_of('Mask the confidential terms') == ['CONFIDENTIAL_TERMS']
    assert secrets_of('Build the index') == ['VOYAGE_API_KEY']
    assert secrets_of('Run the evaluations') == sorted(SECRETS)
    # The masking comes before the gate and before every step that runs Django
    first_django = min(index for index, step in enumerate(steps) if 'manage.py' in step.get('run', ''))
    assert names.index('Mask the confidential terms') < names.index("Does this change Clio's behaviour?") < first_django
    assert 'set -x' not in WORKFLOW_FILE.read_text(encoding='utf-8')


def test_every_paid_step_waits_for_the_gate_and_the_report_is_kept_whatever_failed():
    steps = _workflow()['jobs']['live-evals']['steps']
    gate = next(index for index, step in enumerate(steps) if step.get('id') == 'gate')
    paid, kept = steps[gate + 1 : -2], steps[-2:]

    assert [step.get('name', step.get('uses')) for step in paid] == [
        'The secrets are set',
        'actions/setup-python@v7',
        'Install the requirements',
        'Migrate',
        'Build the index',
        'Run the evaluations',
    ]
    assert all(step['if'] == "steps.gate.outputs.live == 'true'" for step in paid)
    assert [step['name'] for step in kept] == ['Keep the report', 'Show the summary']
    assert all(step['if'] == "${{ !cancelled() && steps.gate.outputs.live == 'true' }}" for step in kept)
    assert kept[0]['uses'] == 'actions/upload-artifact@v7'
    assert kept[0]['with'] == {
        'name': 'eval-report-${{ github.run_id }}-${{ github.run_attempt }}',
        'path': 'eval-output/report.json',
        'if-no-files-found': 'ignore',
    }


def _git(repo, *args):
    identity = ['-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false']
    return subprocess.run(['git', *identity, *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _commit(repo, message):
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', message)
    return _git(repo, 'rev-parse', 'HEAD').strip()


def _run_gate_step(monkeypatch, tmp_path, cwd, **env):
    """The gate step's own script, run by bash as the workflow runs it, with the repository's evals/ci.py."""
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('bash is not installed')
    step = next(step for step in _workflow()['jobs']['live-evals']['steps'] if step.get('id') == 'gate')
    output, summary = tmp_path / 'output', tmp_path / 'summary'
    output.write_text(''), summary.write_text('')
    # The runner's python3 stands for this interpreter, with the repository importable from any directory
    python3 = f'python3() {{ PYTHONPATH="{ROOT.as_posix()}" "{Path(sys.executable).as_posix()}" "$@"; }}\n'
    variables = {
        'GITHUB_OUTPUT': output.as_posix(),
        'GITHUB_STEP_SUMMARY': summary.as_posix(),
        'DRAFT': '',
        'BASE_SHA': '',
        'HEAD_SHA': '',
        **env,
    }
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    subprocess.run([bash, '-eo', 'pipefail', '-c', python3 + step['run']], cwd=cwd, check=True, capture_output=True)
    return output.read_text(encoding='utf-8'), summary.read_text(encoding='utf-8')


def test_a_run_asks_the_gating_cases_unless_a_manual_run_picks_the_pending_ones():
    """Each run fits EVAL_RUN_BUDGET_EUR: pull requests and the weekly run ask the gating cases, a manual run either
    those or the pending ones, never both (AD-27)."""
    cases = _triggers(_workflow())['workflow_dispatch']['inputs']['cases']
    assert cases == {
        'description': cases['description'],
        'type': 'choice',
        'options': ['gating', 'pending', 'contact', 'sample'],
        'default': 'gating',
    }
    step = next(step for step in _workflow()['jobs']['live-evals']['steps'] if step.get('id') == 'run_evals')
    assert step['env']['CASES'] == "${{ inputs.cases || 'gating' }}"
    assert step['run'] == 'python manage.py run_evals --cases "$CASES"'


def test_only_a_gating_run_reports_under_the_required_check_s_name():
    """A manual run on a pull request's branch reports on its head commit, so one of fewer cases needs another name."""
    assert _workflow()['jobs']['live-evals']['name'] == (
        "${{ (inputs.cases || 'gating') == 'gating' && 'live-evals' || format('evals-{0}', inputs.cases) }}"
    )


def test_a_category_measured_a_second_time_is_flagged_on_the_run_s_page():
    """The next full run's reader must find it (docs/runbook.md), and a report that cannot be read breaks nothing."""
    step = next(step for step in _workflow()['jobs']['live-evals']['steps'] if step.get('name') == 'Show the summary')
    assert "jq -r '.second_measurement.category // empty' eval-output/report.json || true" in step['run']
    assert '::warning title=Second measurement::' in step['run']


def test_the_gate_step_calls_no_provider_for_a_draft_whatever_it_changed(monkeypatch, tmp_path):
    output, summary = _run_gate_step(
        monkeypatch, tmp_path, ROOT, EVENT='pull_request', DRAFT='true', BASE_SHA='not-a-commit', HEAD_SHA='nor-this'
    )

    assert output == 'live=false\n'
    assert summary == 'A draft pull request: no provider was called. Mark it ready for review to run the live tier.\n'


def test_the_gate_reads_the_draft_state_when_the_run_starts_not_from_the_event():
    """A ready-for-review and a push in the same moment: the run that survives the concurrency group can carry the
    event's stale `draft: true` (PR #120). The gate takes the state GitHub reports when the run starts."""
    steps = _workflow()['jobs']['live-evals']['steps']
    ids = [step.get('id') for step in steps]
    lookup = steps[ids.index('draft')]
    gate = steps[ids.index('gate')]

    assert ids.index('draft') < ids.index('gate')
    assert lookup['if'] == "github.event_name == 'pull_request'"
    assert 'gh api "repos/$REPO/pulls/$NUMBER" --jq .draft' in lookup['run']
    assert lookup['env']['GH_TOKEN'] == '${{ github.token }}'
    assert gate['env']['DRAFT'] == '${{ steps.draft.outputs.draft }}'


def test_the_gate_step_runs_live_on_a_schedule(monkeypatch, tmp_path):
    output, summary = _run_gate_step(monkeypatch, tmp_path, ROOT, EVENT='schedule')

    assert output == 'live=true\n'
    assert summary == "Clio's behaviour can have changed (event: schedule): the live tier runs.\n"


def test_the_gate_step_compares_a_pull_request_with_its_base(monkeypatch, tmp_path):
    repo = tmp_path / 'repo'
    (repo / 'docs').mkdir(parents=True)
    _git(repo, 'init', '-q')
    (repo / 'docs' / 'a.md').write_text('a')
    base = _commit(repo, 'base')
    (repo / 'docs' / 'a.md').write_text('b')
    docs_only = _commit(repo, 'docs')
    (repo / 'evals').mkdir()
    (repo / 'evals' / 'cases.yaml').write_text('c')
    behaviour = _commit(repo, 'evals')

    output, summary = _run_gate_step(
        monkeypatch, tmp_path, repo, EVENT='pull_request', BASE_SHA=base, HEAD_SHA=docs_only
    )
    assert output == 'live=false\n'
    assert 'no provider was called' in summary

    output, _ = _run_gate_step(monkeypatch, tmp_path, repo, EVENT='pull_request', BASE_SHA=base, HEAD_SHA=behaviour)
    assert output == 'live=true\n'

    # Ready for review: GitHub gives `draft` as false
    output, _ = _run_gate_step(
        monkeypatch, tmp_path, repo, EVENT='pull_request', DRAFT='false', BASE_SHA=base, HEAD_SHA=behaviour
    )
    assert output == 'live=true\n'
