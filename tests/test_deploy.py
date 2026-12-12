"""Stories 2.5 and 6.3: the workflows that build and deploy the image, deploy/scripts/deploy.sh (with the ingestion
that refreshes the index on every deploy) and gunicorn's logging.

The workflows are checked as YAML. The script runs with bash in a throwaway git repository, against stub `docker`,
`curl`, `flock` and `sleep` that come first on PATH and log every call, so no test can reach Docker or the network.
"""

import json
import re
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / '.github' / 'workflows'
SCRIPT = ROOT / 'deploy' / 'scripts' / 'deploy.sh'
GUNICORN_CONF = ROOT / 'deploy' / 'gunicorn.conf.py'

BASH = shutil.which('bash')
# On Windows, the bash in System32 or WindowsApps is WSL's, which can't run these Windows paths
if BASH and any(part in BASH.lower() for part in ('system32', 'windowsapps')):
    BASH = None
GIT = shutil.which('git')
needs_bash = pytest.mark.skipif(BASH is None or GIT is None, reason='needs bash and git')

MAIN_PUSH = "github.event_name == 'push' && github.ref == 'refs/heads/main'"


def _workflow(name):
    workflow = yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))
    # YAML 1.1 reads the key `on` as True
    workflow['on'] = workflow.pop(True, workflow.get('on'))
    return workflow


def _run_scripts(workflow):
    for job in workflow['jobs'].values():
        for step in job.get('steps', []):
            if 'run' in step:
                yield step['run']


# --- The workflows ---


def test_no_expression_is_expanded_inside_a_shell_script():
    for name in ('checks.yml', 'deploy.yml'):
        for script in _run_scripts(_workflow(name)):
            assert '${{' not in script, f'{name}: pass values through env, not ${{{{ }}}} inside run'


def test_images_are_tagged_only_by_sha_and_no_aws_keys_are_used():
    for name in ('checks.yml', 'deploy.yml'):
        text = (WORKFLOWS / name).read_text(encoding='utf-8')
        assert 'latest' not in text
        assert 'aws-access-key-id' not in text
        assert 'aws-secret-access-key' not in text


def test_the_image_is_built_after_every_check_and_pushed_only_from_main():
    jobs = _workflow('checks.yml')['jobs']
    image = jobs['image']
    assert set(image['needs']) == {'lint', 'tests', 'deploy-config', 'secrets'}
    steps = image['steps']
    build = next(step for step in steps if step.get('uses', '').startswith('docker/build-push-action@'))
    assert build['with']['load'] is True
    assert build['with']['push'] is False
    assert build['with']['tags'] == '${{ steps.name.outputs.image }}'
    name = next(step for step in steps if step.get('id') == 'name')
    assert name['run'].strip() == 'echo "image=ghcr.io/${GITHUB_REPOSITORY,,}:${GITHUB_SHA}" >> "$GITHUB_OUTPUT"'

    smoke = next(step for step in steps if 'deploy/scripts/deploy.sh' in step.get('run', ''))
    pushes = [
        index
        for index, step in enumerate(steps)
        if 'docker push' in step.get('run', '') or step.get('uses', '').startswith('docker/login-action@')
    ]
    assert pushes
    assert all(steps[index].get('if') == MAIN_PUSH for index in pushes)
    # The push comes after the smoke deploy, so a failed smoke never publishes
    assert min(pushes) > steps.index(smoke)


def test_only_the_smoke_deploy_lists_knowledge_instead_of_embedding_it():
    # CI has no Voyage key, so its smoke deploy runs the ingestion as a dry run (story 6.3)
    steps = _workflow('checks.yml')['jobs']['image']['steps']
    smoke = next(step for step in steps if 'deploy/scripts/deploy.sh' in step.get('run', ''))
    assert smoke['env']['DEPLOY_INGESTION'] == 'dry-run'
    others = [step for step in steps if step is not smoke]
    assert not any('DEPLOY_INGESTION' in json.dumps(step) for step in others)
    # Production always runs the real ingestion: the Deploy workflow never names the variable
    assert 'DEPLOY_INGESTION' not in (WORKFLOWS / 'deploy.yml').read_text(encoding='utf-8')


def test_main_calls_the_deploy_workflow_after_every_job():
    jobs = _workflow('checks.yml')['jobs']
    deploy = jobs['deploy']
    assert set(deploy['needs']) == set(jobs) - {'deploy'}
    # Skipped, not failed, until Nestor turns automatic deploys on (docs/runbook-deploy.md)
    assert deploy['if'] == MAIN_PUSH + " && vars.DEPLOY_ENABLED == 'true'"
    assert deploy['uses'] == './.github/workflows/deploy.yml'
    assert deploy['with'] == {'sha': '${{ github.sha }}'}
    assert deploy['permissions'] == {'contents': 'read', 'id-token': 'write'}


def test_the_deploy_workflow_gates_outside_production_then_deploys_one_at_a_time():
    workflow = _workflow('deploy.yml')
    assert set(workflow['on']) == {'workflow_call', 'workflow_dispatch'}
    for trigger in workflow['on'].values():
        assert trigger['inputs']['sha']['required'] is True
    assert workflow['permissions'] == {'contents': 'read'}
    assert set(workflow['jobs']) == {'gate', 'deploy'}
    gate, job = workflow['jobs']['gate'], workflow['jobs']['deploy']

    # The gate never touches production, so a skipped deploy is never recorded there
    assert 'environment' not in gate
    assert gate['permissions'] == {'contents': 'read'}
    assert gate['outputs'] == {
        'image': '${{ steps.target.outputs.image }}',
        'deploy': '${{ steps.target.outputs.deploy }}',
    }
    assert gate['env'] == {'SHA': '${{ inputs.sha }}', 'REF': '${{ github.ref }}', 'EVENT': '${{ github.event_name }}'}

    assert job['needs'] == 'gate'
    assert job['if'] == "needs.gate.outputs.deploy == 'true'"
    assert job['environment'] == 'production'
    assert job['concurrency']['cancel-in-progress'] is False
    assert job['permissions'] == {'contents': 'read', 'id-token': 'write'}
    assert job['env']['SHA'] == '${{ inputs.sha }}'
    assert all('if' not in step for step in job['steps'])


def test_the_deploy_job_assumes_the_role_and_runs_one_command():
    steps = _workflow('deploy.yml')['jobs']['deploy']['steps']
    credentials = next(step for step in steps if step.get('uses', '').startswith('aws-actions/'))
    assert credentials['uses'] == 'aws-actions/configure-aws-credentials@v6'
    assert credentials['with']['role-to-assume'] == '${{ vars.AWS_DEPLOY_ROLE_ARN }}'
    assert credentials['with']['aws-region'] == '${{ vars.AWS_REGION }}'

    assert steps[-1]['env']['IMAGE'] == '${{ needs.gate.outputs.image }}'
    deploy = steps[-1]['run']
    assert 'AWS-RunShellScript' in deploy
    assert 'git show \\($script_sha):deploy/scripts/deploy.sh' in deploy
    assert '"export HOME=/root"' in deploy
    assert '[ "$status" = Success ]' in deploy
    # Only a command not registered yet is waited for; the poll outlasts the command's own timeout
    assert 'grep -q InvocationDoesNotExist' in deploy
    assert 'executionTimeout: ["1200"]' in deploy
    assert '$(seq 1 276)' in deploy


# --- The gate, run with bash ---

GATE_DOCKER_STUB = """#!/usr/bin/env bash
echo "docker $*" >> "$STUB_DIR/calls.log"
[ ! -f "$STUB_DIR/manifest-missing" ]
"""

# As GitHub runs a step: bash with -e and pipefail, from the checkout, with the stubs first on PATH and the step's
# environment passed as NAME=value arguments
GATE_RUNNER = 'export STUB_DIR="$(cd "$1" && pwd)"; export PATH="$STUB_DIR:$PATH"; cd "$2"; shift 2; exec env "$@"'


class Gate:
    """A clone whose origin/main holds two commits (and a branch off it), with the gate step's script."""

    def __init__(self, tmp_path):
        origin = tmp_path / 'origin'
        self.checkout = tmp_path / 'checkout'
        self.stubs = tmp_path / 'stubs'
        _git(tmp_path, 'init', '--quiet', '--initial-branch=main', str(origin))
        _write(origin / 'a.txt', 'one\n')
        _git(origin, 'add', '.')
        _git(origin, 'commit', '--quiet', '-m', 'first')
        self.old_sha = _git(origin, 'rev-parse', 'HEAD')
        _write(origin / 'a.txt', 'two\n')
        _git(origin, 'commit', '--quiet', '-am', 'second')
        self.head = _git(origin, 'rev-parse', 'HEAD')
        _git(origin, 'checkout', '--quiet', '-b', 'feature')
        _write(origin / 'a.txt', 'three\n')
        _git(origin, 'commit', '--quiet', '-am', 'off main')
        self.off_main = _git(origin, 'rev-parse', 'HEAD')
        _git(origin, 'checkout', '--quiet', 'main')
        _git(tmp_path, 'clone', '--quiet', '--no-single-branch', str(origin), str(self.checkout))

        _write(self.stubs / 'docker', GATE_DOCKER_STUB)
        (self.stubs / 'docker').chmod(0o755)
        _write(self.stubs / 'calls.log', '')
        steps = _workflow('deploy.yml')['jobs']['gate']['steps']
        _write(self.stubs / 'gate.sh', next(step for step in steps if step.get('id') == 'target')['run'])
        self.output = tmp_path / 'github-output'

    def run(self, sha, event='push', ref='refs/heads/main'):
        _write(self.output, '')
        env = {
            'SHA': sha,
            'REF': ref,
            'EVENT': event,
            'GITHUB_SHA': self.head,
            'GITHUB_REPOSITORY': 'NestorBracho/portfolio-assistant',
            'GITHUB_OUTPUT': self.output.as_posix(),
        }
        script = (self.stubs / 'gate.sh').as_posix()
        result = subprocess.run(
            [BASH, '-c', GATE_RUNNER, 'runner', str(self.stubs), str(self.checkout)]
            + [f'{name}={value}' for name, value in env.items()]
            + ['bash', '--noprofile', '--norc', '-eo', 'pipefail', script],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        lines = self.output.read_text(encoding='utf-8').splitlines()
        return result, dict(line.split('=', 1) for line in lines if line)


@pytest.fixture
def gate(tmp_path):
    if BASH is None or GIT is None:
        pytest.skip('needs bash and git')
    return Gate(tmp_path)


def test_the_gate_deploys_a_push_at_mains_head(gate):
    result, outputs = gate.run(gate.head)
    assert result.returncode == 0, result.stderr
    assert outputs == {'image': f'ghcr.io/nestorbracho/portfolio-assistant:{gate.head}', 'deploy': 'true'}
    assert 'manifest inspect' in (gate.stubs / 'calls.log').read_text(encoding='utf-8')


def test_the_gate_skips_a_push_main_has_moved_past(gate):
    result, outputs = gate.run(gate.old_sha)
    assert result.returncode == 0, result.stderr
    assert outputs == {'deploy': 'false'}


def test_the_gate_deploys_an_older_sha_by_hand(gate):
    result, outputs = gate.run(gate.old_sha, event='workflow_dispatch')
    assert result.returncode == 0, result.stderr
    assert outputs == {'image': f'ghcr.io/nestorbracho/portfolio-assistant:{gate.old_sha}', 'deploy': 'true'}


@pytest.mark.parametrize(
    ('case', 'ref'),
    [
        ('off-main', 'refs/heads/main'),
        ('short', 'refs/heads/main'),
        ('head', 'refs/heads/feature'),
        ('no-image', 'refs/heads/main'),
    ],
    ids=['sha-not-on-main', 'short-sha', 'ref-not-main', 'image-not-published'],
)
def test_the_gate_refuses(gate, case, ref):
    sha = {'off-main': gate.off_main, 'short': gate.head[:12], 'head': gate.head, 'no-image': gate.head}[case]
    if case == 'no-image':
        _write(gate.stubs / 'manifest-missing', '')
    result, outputs = gate.run(sha, event='workflow_dispatch', ref=ref)
    assert result.returncode != 0
    assert 'deploy' not in outputs


# --- deploy/scripts/deploy.sh ---

DOCKER_STUB = r"""#!/usr/bin/env bash
echo "docker API_IMAGE=${API_IMAGE:-} $*" >> "$STUB_DIR/calls.log"
case "$*" in
    *' run --rm api python manage.py migrate'*)
        cp .env "$STUB_DIR/env-at-migrate"
        [ -f "$STUB_DIR/migrate-fails" ] && exit 1
        exit 0 ;;
    *' run --rm api python manage.py ingest_knowledge'*)
        cp .env "$STUB_DIR/env-at-ingest"
        if [ -f "$STUB_DIR/ingest-fails" ]; then
            echo "CommandError: The embedding failed, nothing was written" >&2
            exit 1
        fi
        echo "Index version: 0123abcd"
        exit 0 ;;
    *' manage.py warm_guardrail'*)
        if [ -f "$STUB_DIR/warm-up-fails" ]; then
            echo "CommandError: the input classifier fell open (timeout)" >&2
            exit 1
        fi
        echo "input classifier: pass in 900 ms"
        exit 0 ;;
    *' run --rm --no-deps nginx nginx -t'*)
        [ ! -f "$STUB_DIR/nginx-t-fails" ] ;;
    *' up '*)
        cp .env "$STUB_DIR/env-at-up"
        [ -f "$STUB_DIR/up-fails" ] && exit 1
        exit 0 ;;
    *' exec -T nginx cat '*) cat "$STUB_DIR/nginx-conf"; exit 0 ;;
    *' ps --quiet api'*) echo cafe1234; exit 0 ;;
    *' ps --quiet cron'*) echo beef5678; exit 0 ;;
    *' config --services'*) echo api; [ -f "$STUB_DIR/no-cron" ] || echo cron; exit 0 ;;
    'image inspect --format {{.Id}} '*) echo sha256:new; exit 0 ;;
    'image inspect '*) [ -f "$STUB_DIR/image-present" ] ;;
    'pull '*) touch "$STUB_DIR/image-present" ;;
    'inspect --format {{.Image}} cafe1234') cat "$STUB_DIR/running-image" ;;
    'inspect --format {{.Image}} beef5678') cat "$STUB_DIR/cron-image" 2>/dev/null || cat "$STUB_DIR/running-image" ;;
    *) exit 0 ;;
esac
"""

CURL_STUB = """#!/usr/bin/env bash
echo "curl $*" >> "$STUB_DIR/calls.log"
cat "$STUB_DIR/health-status"
"""

FLOCK_STUB = """#!/usr/bin/env bash
echo "flock $*" >> "$STUB_DIR/calls.log"
[ ! -f "$STUB_DIR/lock-busy" ]
"""

SLEEP_STUB = '#!/usr/bin/env bash\n'

# Puts the stub directory first on PATH (as a path bash understands, on Windows too), then runs the script from the
# checkout, as the workflow does, with DEPLOY_INGESTION unset as on the host unless a NAME=value argument sets it
RUNNER = (
    'export STUB_DIR="$(cd "$1" && pwd)"; export PATH="$STUB_DIR:$PATH"; cd "$2"; shift 2; '
    'unset DEPLOY_INGESTION; exec env "$@"'
)

ENV_FILE = 'DJANGO_SECRET_KEY=test-only\nAPI_IMAGE=ghcr.io/owner/repo:' + '0' * 40 + '\nPOSTGRES_PASSWORD=test-only\n'
NGINX_CONF = 'server { listen 443 ssl; }\n'


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def _git(cwd, *args):
    return subprocess.run(
        [GIT, '-c', 'user.name=test', '-c', 'user.email=test@example.com', *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


class Host:
    """A checkout at the older of two commits of a local origin, with .env and stubs, ready to deploy the newer."""

    def __init__(self, tmp_path):
        self.stubs = tmp_path / 'stubs'
        origin = self.origin = tmp_path / 'origin'
        self.checkout = tmp_path / 'checkout'

        _git(tmp_path, 'init', '--quiet', '--initial-branch=main', str(origin))
        _write(origin / '.gitignore', '.env\n')
        # Both commits come after story 5.2, so the deploy runs the ingestion
        _write(origin / 'assistant' / 'persistence' / 'ingestion.py', '')
        _write(origin / 'deploy' / 'docker-compose.yml', 'services: {}\n')
        _write(origin / 'deploy' / 'docker-compose.prod.yml', 'services: {}\n')
        _write(origin / 'deploy' / 'nginx' / 'api.conf', NGINX_CONF)
        _git(origin, 'add', '.')
        _git(origin, 'commit', '--quiet', '-m', 'first')
        self.old_sha = _git(origin, 'rev-parse', 'HEAD')
        _write(origin / 'deploy' / 'docker-compose.prod.yml', 'services: {api: {}}\n')
        _git(origin, 'commit', '--quiet', '-am', 'second')
        self.sha = _git(origin, 'rev-parse', 'HEAD')
        self.image = f'ghcr.io/owner/repo:{self.sha}'

        _git(tmp_path, 'clone', '--quiet', str(origin), str(self.checkout))
        _git(self.checkout, 'checkout', '--quiet', '--detach', self.old_sha)
        _write(self.checkout / '.env', ENV_FILE)

        for name, text in (('docker', DOCKER_STUB), ('curl', CURL_STUB), ('flock', FLOCK_STUB), ('sleep', SLEEP_STUB)):
            _write(self.stubs / name, text)
            (self.stubs / name).chmod(0o755)
        _write(self.stubs / 'nginx-conf', NGINX_CONF)
        _write(self.stubs / 'running-image', 'sha256:new\n')
        _write(self.stubs / 'health-status', '200')
        _write(self.stubs / 'calls.log', '')

    def deploy(self, image=None, sha=None, ingestion=None):
        settings = [] if ingestion is None else [f'DEPLOY_INGESTION={ingestion}']
        result = subprocess.run(
            [BASH, '-c', RUNNER, 'runner', str(self.stubs), str(self.checkout), *settings, 'bash', SCRIPT.as_posix()]
            + [image or self.image, sha or self.sha],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return result, (self.stubs / 'calls.log').read_text(encoding='utf-8').splitlines()

    def head(self):
        return _git(self.checkout, 'rev-parse', 'HEAD')

    def env(self):
        return (self.checkout / '.env').read_text(encoding='utf-8')


@pytest.fixture
def host(tmp_path):
    if BASH is None or GIT is None:
        pytest.skip('needs bash and git')
    return Host(tmp_path)


def _docker(calls):
    return [call for call in calls if call.startswith('docker ')]


def _index(calls, fragment):
    return next(i for i, call in enumerate(calls) if fragment in call)


@needs_bash
@pytest.mark.parametrize(
    ('image', 'sha'),
    [
        ('ghcr.io/owner/repo:{sha}', '{short}'),
        ('ghcr.io/owner/repo:{sha}', '{upper}'),
        ('ghcr.io/owner/repo:latest', '{sha}'),
        ('ghcr.io/owner/repo:{other}', '{sha}'),
        ('ghcr.io/owner/repo:{sha}; rm -rf /', '{sha}'),
        ('ghcr.io/Owner/repo:{sha}', '{sha}'),
    ],
    ids=['short-sha', 'uppercase-sha', 'latest', 'other-tag', 'injection', 'uppercase-image'],
)
def test_a_malformed_argument_changes_nothing(host, image, sha):
    values = {'sha': host.sha, 'short': host.sha[:12], 'upper': host.sha.upper(), 'other': host.old_sha}
    result, calls = host.deploy(image.format(**values), sha.format(**values))
    assert result.returncode != 0
    assert calls == []
    assert host.head() == host.old_sha
    assert host.env() == ENV_FILE


@needs_bash
def test_a_deploy_fetches_pulls_migrates_records_the_image_and_starts(host):
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    assert host.head() == host.sha
    docker = _docker(calls)

    # In order: pull, migrate and ingest with the new image, start, verify
    pull = _index(docker, f'docker API_IMAGE= pull --quiet {host.image}')
    migrate = _index(docker, ' run --rm api python manage.py migrate --noinput')
    ingest = _index(docker, ' run --rm api python manage.py ingest_knowledge')
    up = _index(docker, ' up -d --wait')
    check = _index(docker, 'inspect --format {{.Image}} cafe1234')
    assert pull < migrate < ingest < up < check
    for step in (migrate, ingest):
        assert docker[step].startswith(f'docker API_IMAGE={host.image} compose --env-file .env ')
        assert '-f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml' in docker[step]
    # The real ingestion, not the dry run, and its report reaches the output
    assert docker[ingest].endswith(' run --rm api python manage.py ingest_knowledge')
    assert 'deploy: ingesting knowledge/' in result.stdout
    assert 'Index version: 0123abcd' in result.stdout

    # .env names the new image only after the migrations and the ingestion, and keeps every other line
    assert (host.stubs / 'env-at-migrate').read_text(encoding='utf-8') == ENV_FILE
    assert (host.stubs / 'env-at-ingest').read_text(encoding='utf-8') == ENV_FILE
    expected = f'DJANGO_SECRET_KEY=test-only\nPOSTGRES_PASSWORD=test-only\nAPI_IMAGE={host.image}\n'
    assert (host.stubs / 'env-at-up').read_text(encoding='utf-8') == expected
    assert host.env() == expected
    # The copy of .env is gone, and was never in the checkout
    assert not list(host.checkout.glob('*env.deploy.*'))
    assert not list((host.checkout / '.git').glob('env.deploy.*'))

    # nginx's configuration did not change, so nginx is left alone
    assert not any('nginx nginx -t' in call or '--force-recreate nginx' in call for call in docker)
    (health,) = [call for call in calls if call.startswith('curl ')]
    assert '--resolve clio.nestorbracho.com:443:127.0.0.1 https://clio.nestorbracho.com/healthz' in health


@needs_bash
def test_a_checkout_already_at_the_sha_with_the_image_loaded_neither_fetches_nor_pulls(host):
    # As in CI's smoke: no origin to fetch from, so a fetch would fail the deploy
    _git(host.checkout, 'checkout', '--quiet', '--detach', host.sha)
    _git(host.checkout, 'remote', 'remove', 'origin')
    _write(host.stubs / 'image-present', '')
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    assert not any(' pull ' in call for call in _docker(calls))


@needs_bash
def test_an_edited_checkout_is_refused_before_anything_changes(host):
    _write(host.checkout / 'deploy' / 'nginx' / 'api.conf', 'edited by hand\n')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert 'edited tracked files' in result.stderr
    assert _docker(calls) == []
    assert host.head() == host.old_sha
    assert host.env() == ENV_FILE


@needs_bash
@pytest.mark.parametrize(
    'lines',
    [
        'REQUIRE_CONFIDENTIAL_TERMS=true\nCONFIDENTIAL_TERMS=\n',
        'REQUIRE_CONFIDENTIAL_TERMS="True"\n',
        'CONFIDENTIAL_TERMS=Zorvex Placeholder\nREQUIRE_CONFIDENTIAL_TERMS=on\nCONFIDENTIAL_TERMS=" ; "\n',
        'REQUIRE_CONFIDENTIAL_TERMS=false\nREQUIRE_CONFIDENTIAL_TERMS=1\nCONFIDENTIAL_TERMS=\r\n',
        'REQUIRE_CONFIDENTIAL_TERMS=true  # production\nCONFIDENTIAL_TERMS=   # none yet\n',
        'export REQUIRE_CONFIDENTIAL_TERMS=on\nexport CONFIDENTIAL_TERMS=\n',
    ],
    ids=['empty', 'missing', 'last-empty-wins', 'last-require-wins', 'comments', 'export'],
)
def test_required_terms_missing_from_env_are_refused_before_anything_changes(host, lines):
    # FR101, AD-11: production's .env turns the requirement on; an empty list never reaches a restart
    env = ENV_FILE + lines
    _write(host.checkout / '.env', env)
    result, calls = host.deploy()
    assert result.returncode != 0
    assert 'REQUIRE_CONFIDENTIAL_TERMS is on and CONFIDENTIAL_TERMS is empty' in result.stderr
    assert calls == []
    assert host.head() == host.old_sha
    assert (host.checkout / '.env').read_bytes() == env.encode()


@needs_bash
@pytest.mark.parametrize(
    'lines',
    [
        'REQUIRE_CONFIDENTIAL_TERMS=true\nCONFIDENTIAL_TERMS=Zorvex Placeholder;Quillon Test Co\n',
        "REQUIRE_CONFIDENTIAL_TERMS=yes\nCONFIDENTIAL_TERMS='Zorvex Placeholder'\n",
    ],
)
def test_required_terms_in_env_let_the_deploy_go_on_without_printing_them(host, lines):
    _write(host.checkout / '.env', ENV_FILE + lines)
    result, _ = host.deploy()
    assert result.returncode == 0, result.stderr
    assert 'deploy: the confidential terms are set' in result.stdout
    assert 'Zorvex' not in result.stdout + result.stderr


@needs_bash
@pytest.mark.parametrize('lines', ['', 'REQUIRE_CONFIDENTIAL_TERMS=false\nCONFIDENTIAL_TERMS=\n'])
def test_without_the_requirement_an_empty_list_deploys_as_ci_smoke_does(host, lines):
    _write(host.checkout / '.env', ENV_FILE + lines)
    result, _ = host.deploy()
    assert result.returncode == 0, result.stderr
    assert 'confidential terms' not in result.stdout


@needs_bash
def test_a_deploy_already_running_is_refused(host):
    _write(host.stubs / 'lock-busy', '')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert 'another deploy is running' in result.stderr
    assert _docker(calls) == []
    assert host.head() == host.old_sha


@needs_bash
def test_a_failed_migration_puts_the_checkout_back_and_leaves_env_and_the_containers_alone(host):
    _write(host.stubs / 'migrate-fails', '')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert host.env() == ENV_FILE
    assert host.head() == host.old_sha
    assert 'putting the checkout back' in result.stderr
    assert not any(' up ' in call for call in _docker(calls))


@needs_bash
def test_a_failed_migration_never_ingests(host):
    _write(host.stubs / 'migrate-fails', '')
    _, calls = host.deploy()
    assert not any('ingest_knowledge' in call for call in _docker(calls))


@needs_bash
def test_a_failed_ingestion_puts_the_checkout_back_and_leaves_env_and_the_containers_alone(host):
    _write(host.stubs / 'ingest-fails', '')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert 'deploy: the ingestion failed; the index is as it was' in result.stderr
    assert 'nothing was written' in result.stderr
    assert host.env() == ENV_FILE
    assert host.head() == host.old_sha
    assert 'putting the checkout back' in result.stderr
    docker = _docker(calls)
    assert any('ingest_knowledge' in call for call in docker)
    assert not any(' up ' in call for call in docker)
    assert not list((host.checkout / '.git').glob('env.deploy.*'))


@needs_bash
def test_a_failed_dry_run_puts_the_checkout_back_and_leaves_env_and_the_containers_alone(host):
    _write(host.stubs / 'ingest-fails', '')
    result, calls = host.deploy(ingestion='dry-run')
    assert result.returncode != 0
    assert "deploy: the ingestion's dry run failed" in result.stderr
    assert host.env() == ENV_FILE
    assert host.head() == host.old_sha
    assert 'putting the checkout back' in result.stderr
    assert not any(' up ' in call for call in _docker(calls))


@needs_bash
def test_a_rollback_to_a_commit_before_the_ingestion_skips_it_and_starts(host):
    # A phase 1 commit: no assistant/persistence/ingestion.py, so its image has no real ingest_knowledge
    _git(host.origin, 'rm', '--quiet', 'assistant/persistence/ingestion.py')
    _git(host.origin, 'commit', '--quiet', '-m', 'before story 5.2')
    sha = _git(host.origin, 'rev-parse', 'HEAD')
    image = f'ghcr.io/owner/repo:{sha}'
    result, calls = host.deploy(image, sha)
    assert result.returncode == 0, result.stderr
    assert f'deploy: commit {sha} predates the ingestion (story 5.2): the index is left as it is' in result.stdout
    docker = _docker(calls)
    assert not any('ingest_knowledge' in call for call in docker)
    assert _index(docker, 'manage.py migrate') < _index(docker, ' up -d --wait')
    assert f'API_IMAGE={image}\n' in host.env()


def _commit_the_warm_up(host):
    """A commit from story 17.3 on: it has the input classifier's warm-up command. The image and sha to deploy."""
    _write(host.origin / 'evals' / 'management' / 'commands' / 'warm_guardrail.py', '')
    _git(host.origin, 'add', '.')
    _git(host.origin, 'commit', '--quiet', '-m', 'story 17.3')
    sha = _git(host.origin, 'rev-parse', 'HEAD')
    return f'ghcr.io/owner/repo:{sha}', sha


@needs_bash
def test_a_deploy_warms_up_the_input_classifier_after_the_migrations(host):
    image, sha = _commit_the_warm_up(host)
    result, calls = host.deploy(image, sha)
    assert result.returncode == 0, result.stderr
    docker = _docker(calls)
    warm = _index(docker, ' run --rm --no-deps api python manage.py warm_guardrail')
    assert _index(docker, 'manage.py migrate') < warm < _index(docker, ' up -d --wait')
    assert docker[warm].startswith(f'docker API_IMAGE={image} compose --env-file .env ')
    assert 'deploy: warming up the input classifier' in result.stdout
    assert 'input classifier: pass in 900 ms' in result.stdout


@needs_bash
def test_a_failed_warm_up_never_stops_the_deploy(host):
    image, sha = _commit_the_warm_up(host)
    _write(host.stubs / 'warm-up-fails', '')
    result, calls = host.deploy(image, sha)
    assert result.returncode == 0, result.stderr
    assert "the input classifier's warm-up failed; the deploy goes on" in result.stdout + result.stderr
    assert any(' up -d --wait' in call for call in _docker(calls))
    assert f'API_IMAGE={image}\n' in host.env()


@needs_bash
def test_a_commit_before_the_classifier_has_no_warm_up(host):
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    assert not any('warm_guardrail' in call for call in _docker(calls))


@needs_bash
def test_the_smoke_deploy_runs_the_ingestion_as_a_dry_run(host):
    result, calls = host.deploy(ingestion='dry-run')
    assert result.returncode == 0, result.stderr
    docker = _docker(calls)
    ingest = _index(docker, 'ingest_knowledge')
    assert docker[ingest].endswith(' run --rm api python manage.py ingest_knowledge --dry-run')
    assert _index(docker, 'manage.py migrate') < ingest < _index(docker, ' up -d --wait')
    assert 'DEPLOY_INGESTION=dry-run' in result.stdout


@needs_bash
@pytest.mark.parametrize('value', ['skip', 'off', 'dry_run', 'DRY-RUN'])
def test_an_unknown_ingestion_mode_is_refused_before_anything_changes(host, value):
    result, calls = host.deploy(ingestion=value)
    assert result.returncode != 0
    assert "DEPLOY_INGESTION must be unset or 'dry-run'" in result.stderr
    assert calls == []
    assert host.head() == host.old_sha
    assert host.env() == ENV_FILE


@needs_bash
def test_a_rejected_nginx_configuration_fails_before_migrating(host):
    _write(host.stubs / 'nginx-conf', 'the configuration nginx read before the checkout\n')
    _write(host.stubs / 'nginx-t-fails', '')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert host.env() == ENV_FILE
    assert host.head() == host.old_sha
    assert not any('manage.py migrate' in call or ' up ' in call for call in _docker(calls))


@needs_bash
def test_a_release_that_fails_its_healthchecks_fails_and_env_names_it(host):
    _write(host.stubs / 'up-fails', '')
    result, _ = host.deploy()
    assert result.returncode != 0
    assert f'API_IMAGE={host.image}\n' in host.env()
    # .env already names the new image, so the checkout stays with it
    assert host.head() == host.sha


@needs_bash
def test_a_release_that_never_answers_fails_and_env_names_it(host):
    _write(host.stubs / 'health-status', '502')
    result, calls = host.deploy()
    assert result.returncode != 0
    assert 'answered 502' in result.stderr
    assert len([call for call in calls if call.startswith('curl ')]) == 10
    assert f'API_IMAGE={host.image}\n' in host.env()


@needs_bash
def test_a_container_running_another_image_fails(host):
    _write(host.stubs / 'running-image', 'sha256:old\n')
    result, _ = host.deploy()
    assert result.returncode != 0
    assert 'the api container runs sha256:old' in result.stderr


@needs_bash
def test_a_changed_nginx_configuration_is_checked_then_nginx_recreated(host):
    _write(host.stubs / 'nginx-conf', 'the configuration nginx read before the checkout\n')
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    docker = _docker(calls)
    check = _index(docker, ' run --rm --no-deps nginx nginx -t')
    migrate = _index(docker, 'manage.py migrate')
    up = _index(docker, ' up -d --wait')
    recreate = _index(docker, '--no-deps --force-recreate nginx')
    assert check < migrate < up < recreate


@needs_bash
def test_a_deploy_checks_that_the_cron_container_runs_the_image_too(host):
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    docker = _docker(calls)
    up = _index(docker, ' up -d --wait')
    api = _index(docker, 'inspect --format {{.Image}} cafe1234')
    cron = _index(docker, 'inspect --format {{.Image}} beef5678')
    assert up < api < cron
    assert docker[_index(docker, ' ps --quiet cron')].startswith(f'docker API_IMAGE={host.image} compose ')


@needs_bash
def test_a_cron_container_running_another_image_fails(host):
    _write(host.stubs / 'cron-image', 'sha256:old\n')
    result, _ = host.deploy()
    assert result.returncode != 0
    assert f'the cron container runs sha256:old, not {host.image}' in result.stderr
    # .env already names the new image, as for the api
    assert f'API_IMAGE={host.image}\n' in host.env()


@needs_bash
def test_a_rollback_to_a_commit_without_the_cron_service_checks_only_the_api(host):
    _write(host.stubs / 'no-cron', '')
    _write(host.stubs / 'cron-image', 'sha256:old\n')
    result, calls = host.deploy()
    assert result.returncode == 0, result.stderr
    docker = _docker(calls)
    assert not any(' ps --quiet cron' in call for call in docker)
    # The newer cron container is removed, not left running with the newer crontab
    assert '--remove-orphans' in docker[_index(docker, ' up -d --wait --wait-timeout 180')]


# --- gunicorn's logging ---


def _logconfig_dict():
    return runpy.run_path(str(GUNICORN_CONF))['logconfig_dict']


# gunicorn merges logconfig_dict over its defaults one top-level key at a time, then hands it to dictConfig. Run in
# a fresh interpreter so the test's own logging is left alone
_GUNICORN_LOGGING = """
import json, logging, logging.config, sys
config = {'root': {'handlers': ['console']}, 'handlers': {'console': {'class': 'logging.StreamHandler'}}}
config.update(json.loads(sys.argv[1]))
logging.config.dictConfig(config)
logging.getLogger('gunicorn.error').info('Booting worker with pid: %s', 42)
logging.getLogger('gunicorn.access').info('GET /healthz 200')
"""


def test_gunicorn_logs_its_own_lines_as_json_and_no_access_line():
    config = _logconfig_dict()
    # Every key gunicorn's defaults set is replaced whole, so none of its plain-text handlers survives
    assert {'formatters', 'handlers', 'root', 'loggers'} <= set(config)
    assert config['loggers']['gunicorn.access']['handlers'] == ['null']
    assert config['handlers']['null'] == {'class': 'logging.NullHandler'}

    result = subprocess.run(
        [sys.executable, '-c', _GUNICORN_LOGGING, json.dumps(config)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    (line,) = result.stdout.splitlines()
    record = json.loads(line)
    assert record['logger'] == 'gunicorn.error'
    assert record['level'] == 'INFO'
    assert record['message'] == 'Booting worker with pid: 42'
    assert 'healthz' not in result.stdout + result.stderr


def test_gunicorn_turns_the_config_into_json_and_a_silent_access_log():
    glogging = pytest.importorskip('gunicorn.glogging', reason='gunicorn runs only on Unix')
    assert set(glogging.CONFIG_DEFAULTS) <= set(_logconfig_dict())
    script = f"""
import runpy
from gunicorn.config import Config
from gunicorn.glogging import Logger
cfg = Config()
cfg.set('logconfig_dict', runpy.run_path({str(GUNICORN_CONF)!r})['logconfig_dict'])
log = Logger(cfg)
log.info('Listening at: %s', 'http://0.0.0.0:8000')
log.access_log.info('GET /healthz 200')
"""
    result = subprocess.run(
        [sys.executable, '-c', script], cwd=ROOT, capture_output=True, text=True, timeout=60, check=True
    )
    (line,) = result.stdout.splitlines()
    assert json.loads(line)['message'] == 'Listening at: http://0.0.0.0:8000'
    assert result.stderr == ''


# --- Nothing account-specific in the repository ---

_NEW_FILES = [
    WORKFLOWS / 'checks.yml',
    WORKFLOWS / 'deploy.yml',
    SCRIPT,
    ROOT / 'docs' / 'runbook-deploy.md',
]


@pytest.mark.parametrize('path', _NEW_FILES, ids=lambda path: path.name)
def test_no_account_id_instance_id_or_address_is_written_down(path):
    text = path.read_text(encoding='utf-8')
    assert not re.search(r'(?<![\w-])\d{12}(?![\w-])', text), 'an AWS account id'
    assert not re.search(r'\bi-[0-9a-f]{8,17}\b', text), 'an instance id'
    addresses = set(re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b', text)) - {'127.0.0.1', '0.0.0.0'}
    assert not addresses
