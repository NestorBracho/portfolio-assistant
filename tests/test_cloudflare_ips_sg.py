"""deploy/scripts/cloudflare-ips-sg.sh, run with bash against stub `curl` and `aws` that come first on PATH.

The stubs log every call; each test asserts they were called, so a test can never reach the real AWS or Cloudflare.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'deploy' / 'scripts' / 'cloudflare-ips-sg.sh'

BASH = shutil.which('bash')
# On Windows, the bash in System32 or WindowsApps is WSL's, which can't run these Windows paths
if BASH and any(part in BASH.lower() for part in ('system32', 'windowsapps')):
    BASH = None
pytestmark = pytest.mark.skipif(BASH is None, reason='needs bash')

CLOUDFLARE_V4 = ['173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22', '141.101.64.0/18']
CLOUDFLARE_V6 = ['2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32', '2405:8100::/32']

CURL_STUB = """#!/usr/bin/env bash
echo "curl $*" >> "$STUB_DIR/calls.log"
case "$*" in
    *ips-v4*) cat "$STUB_DIR/cf-v4.txt" ;;
    *ips-v6*) cat "$STUB_DIR/cf-v6.txt" ;;
    *) exit 22 ;;
esac
"""

AWS_STUB = """#!/usr/bin/env bash
echo "aws $*" >> "$STUB_DIR/calls.log"
case "$*" in
    *describe-security-group-rules*"'-1'"*) cat "$STUB_DIR/broad.txt" ;;
    *describe-security-group-rules*"CidrIpv6]"*) cat "$STUB_DIR/rules-v6.txt" ;;
    *describe-security-group-rules*"CidrIpv4]"*) cat "$STUB_DIR/rules-v4.txt" ;;
    *describe*) exit 99 ;;
esac
"""

# Puts the stub directory first on PATH (as a path bash understands, on Windows too) and runs the script
RUNNER = 'export STUB_DIR="$(cd "$1" && pwd)"; export PATH="$STUB_DIR:$PATH"; shift; exec bash "$@"'


def _write(path, text):
    path.write_text(text, encoding='utf-8', newline='\n')


@pytest.fixture
def stubs(tmp_path):
    for name, text in (('curl', CURL_STUB), ('aws', AWS_STUB)):
        _write(tmp_path / name, text)
        (tmp_path / name).chmod(0o755)
    _write(tmp_path / 'cf-v4.txt', '\n'.join(CLOUDFLARE_V4) + '\n')
    _write(tmp_path / 'cf-v6.txt', '\n'.join(CLOUDFLARE_V6) + '\n')
    # Two Cloudflare ranges already allowed, plus a stale 0.0.0.0/0 on 443; IPv6 has one of five
    _write(tmp_path / 'rules-v4.txt', 'sgr-cf1\t173.245.48.0/20\nsgr-stale\t0.0.0.0/0\nsgr-cf2\t103.21.244.0/22\n')
    _write(tmp_path / 'rules-v6.txt', 'sgr-cf6\t2400:cb00::/32\n')
    _write(tmp_path / 'broad.txt', '')
    return tmp_path


def _run(stubs, *args):
    result = subprocess.run(
        [BASH, '-c', RUNNER, 'runner', str(stubs), SCRIPT.as_posix(), *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = (stubs / 'calls.log').read_text(encoding='utf-8').splitlines()
    # The stubs, not the real tools, answered
    assert any(call.startswith('curl ') for call in calls), result.stderr
    return result, calls


def _changes(calls):
    return [
        call for call in calls if 'authorize-security-group-ingress' in call or 'revoke-security-group-ingress' in call
    ]


@pytest.mark.parametrize(
    ('file', 'content'),
    [
        ('cf-v6.txt', '2400:cb00::/32\n2606:4700::/32\n2803:f800::/32\n'),
        ('cf-v4.txt', '173.245.48.0/20\n<html>error</html>\n103.22.200.0/22\n103.31.4.0/22\n141.101.64.0/18\n'),
    ],
    ids=['short-v6', 'malformed-v4'],
)
def test_a_bad_cloudflare_list_changes_nothing(stubs, file, content):
    _write(stubs / file, content)
    result, calls = _run(stubs, 'sg-123', '--apply')
    assert result.returncode != 0
    assert _changes(calls) == []


def test_a_dry_run_only_describes(stubs):
    result, calls = _run(stubs, 'sg-123')
    assert result.returncode == 0, result.stderr
    aws_calls = [call for call in calls if call.startswith('aws ')]
    assert aws_calls
    assert all('describe-security-group-rules' in call for call in aws_calls)
    assert 'stale    v4  0.0.0.0/0' in result.stdout
    assert '--apply' in result.stdout


def test_apply_authorizes_the_missing_ranges_and_revokes_the_stale_rules(stubs):
    result, calls = _run(stubs, 'sg-123', '--apply')
    assert result.returncode == 0, result.stderr
    authorized = sorted(
        call.split('CidrIp=')[1].split(',')[0] if 'CidrIp=' in call else call.split('CidrIpv6=')[1].split(',')[0]
        for call in calls
        if 'authorize-security-group-ingress' in call
    )
    assert authorized == sorted(CLOUDFLARE_V4[2:] + CLOUDFLARE_V6[1:])
    revoked = [call.split('--security-group-rule-ids ')[1] for call in calls if 'revoke-security-group-ingress' in call]
    assert revoked == ['sgr-stale']


def test_a_broad_rule_is_reported_and_never_revoked(stubs):
    # The 443 rules already match Cloudflare's; only an all-traffic rule from anywhere is left
    _write(stubs / 'rules-v4.txt', ''.join(f'sgr-v4-{n}\t{cidr}\n' for n, cidr in enumerate(CLOUDFLARE_V4)))
    _write(stubs / 'rules-v6.txt', ''.join(f'sgr-v6-{n}\t{cidr}\n' for n, cidr in enumerate(CLOUDFLARE_V6)))
    _write(stubs / 'broad.txt', 'sgr-broad\t-1\t-1\t-1\t0.0.0.0/0\n')
    result, calls = _run(stubs, 'sg-123', '--apply')
    assert result.returncode == 0, result.stderr
    assert 'broad    0.0.0.0/0' in result.stdout
    assert 'sgr-broad' in result.stdout
    assert 'by hand' in result.stdout
    assert 'already matches' not in result.stdout
    assert _changes(calls) == []
