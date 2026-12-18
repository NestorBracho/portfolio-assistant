"""The two decisions the live check's workflow makes before anything runs (FR28, FR34, AD-24, AD-26; story 9.3).

    printf '%s' "$CONFIDENTIAL_TERMS" | python3 -m evals.ci mask
    git diff -z --no-renames --name-only BASE...HEAD | python3 -m evals.ci gate

`mask` reads the raw term list on stdin, parses it exactly as `config/settings` does (`parse_terms`), and prints one
`::add-mask::` workflow command for each term and its common written forms (`_variants`: as written, lower, upper
and title case, without accents, decomposed, JSON-escaped), so GitHub hides them in every later line of the job's
log. GitHub's masking is exact: another mixing of case and accents, or a term split across lines, is not hidden;
what keeps the report and the summary clean is `run_evals`'s own masking (AD-24). It prints nothing else on stdout,
and never a term on stderr: an invalid list fails with exit 1 and the position of the term at fault. An empty list
prints nothing; the job's secret check fails it later, and only when the live tier would run.

`gate` reads the paths a pull request changed on stdin, each ended by a NUL (`git diff -z`, so no path is quoted),
and prints `true` when one of them can change Clio's behaviour (`LIVE_PATHS`), else `false`; the paths that matched
go to stderr, for the job's log. The path list exists here and nowhere else.

The workflow runs this with the runner's system `python3`, before any requirement is installed, so this module and
what it imports are standard library only. Like the core (AD-11), it never reads the environment: its input is stdin
and argv.
"""

import json
import sys
import unicodedata
from collections.abc import Iterable
from fnmatch import fnmatchcase
from typing import TextIO

from assistant.core.confidential import fold, parse_terms

# The live check's workflow, which runs this module: a change to it re-runs the live tier
WORKFLOW = '.github/workflows/evals.yml'
# What can change one of Clio's answers or the live tier's verdict: a directory (ending in `/`), a file name pattern
# at the repository root, or a path. Narrowed when the gate was made objective (2026-12-10): of `assistant/`, every
# part but the HTTP views, their serializers and throttling, which the live tier never runs (the rest of
# `assistant/api/` stays: the wiring imports its MCP module, and the settings load its middleware and log formatter);
# of `evals/`, what asks Clio, judges her and scores the run (the
# cases and their checks, the judge and its instructions, the scoring, the thresholds, the retrieval set, the
# results the verdict reads, the run's budget, its in-memory adapters, `run_evals` and, from story 17.3, the input
# classifier's timing and warm-up, which wrap and warm its calls, and from story 18.1 the recording lookup, which
# wraps production's in every turn, and from story 20.1 the embedding cache's timed store, which every turn's retrieval
# reads), and this module, which decides whether the tier runs. Tests, docs, the report's
# format (`evals/report.py`), the judge-review files, the agreement sample (read only by the manual
# `--cases sample` run, never by a gating one), `guard_report` (which reads stored questions on the instance and
# never runs in the live tier) and the offline tier's own files cannot change either, so they call no provider
LIVE_PATHS = (
    'assistant/',
    'config/',
    'knowledge/',
    'requirements*.txt',
    'evals/__init__.py',
    'evals/answer_cache.py',
    'evals/apps.py',
    'evals/budget.py',
    'evals/calendar.py',
    'evals/capabilities.py',
    'evals/cases.py',
    'evals/cases.yaml',
    'evals/checks.py',
    'evals/cache_timing.py',
    'evals/ci.py',
    'evals/guardrail_timing.py',
    'evals/judge.py',
    'evals/judge-instructions.md',
    'evals/leads.py',
    'evals/lookup.py',
    'evals/management/__init__.py',
    'evals/management/commands/__init__.py',
    'evals/management/commands/run_evals.py',
    'evals/management/commands/warm_guardrail.py',
    'evals/results.py',
    'evals/retrieval.yaml',
    'evals/scoring.py',
    'evals/store.py',
    'evals/thresholds.yaml',
    WORKFLOW,
)
# Under a directory of LIVE_PATHS, what cannot change an answer or the verdict
NOT_LIVE = ('assistant/api/views.py', 'assistant/api/serializers.py', 'assistant/api/throttling.py')


def _matches(path: str, entry: str) -> bool:
    if entry.endswith('/'):
        return path.startswith(entry)
    if '*' in entry:
        return '/' not in path and fnmatchcase(path, entry)
    return path == entry


def live_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """The paths, of those given, that can change Clio's behaviour, in order and without blanks."""
    cleaned = (path.strip() for path in paths)
    return tuple(
        path
        for path in cleaned
        if path
        and any(_matches(path, entry) for entry in LIVE_PATHS)
        and not any(_matches(path, entry) for entry in NOT_LIVE)
    )


def needs_live(paths: Iterable[str]) -> bool:
    """Whether a change to these paths needs the live tier."""
    return bool(live_paths(paths))


def _deaccent(text: str) -> str:
    """`text` without accents or other combining marks, its case kept: `DéjàVu` becomes `DejaVu`."""
    decomposed = unicodedata.normalize('NFD', text)
    return unicodedata.normalize('NFC', ''.join(char for char in decomposed if not unicodedata.combining(char)))


def _variants(term: str) -> list[str]:
    """The common ways a term can be written in a log. From the term as given and with its spaces collapsed: as
    written, without accents (case kept) and folded (`fold`); each of those as is, lower, upper and in title case;
    each of those composed (NFC) and decomposed (NFD); and each of those as JSON with `ensure_ascii` writes it
    (`\\u00f1` for `ñ`), without its quotes, when that differs. Other mixings are not covered: GitHub's masking is
    exact."""
    cased = []
    for base in (term, ' '.join(term.split())):
        for written in (base, _deaccent(base), fold(base)):
            cased.extend((written, written.lower(), written.upper(), written.title()))
    normalized = [unicodedata.normalize(form, variant) for variant in cased for form in ('NFC', 'NFD')]
    variants = []
    for variant in normalized:
        variants.append(variant)
        escaped = json.dumps(variant, ensure_ascii=True)[1:-1]
        if escaped != variant:
            variants.append(escaped)
    return variants


def _escape(data: str) -> str:
    """A workflow command's data escaped as GitHub requires, so a term with `%` or a line break stays one value."""
    return data.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def mask_commands(terms: Iterable[str]) -> tuple[str, ...]:
    """One `::add-mask::` command for each term and each of its variants, without duplicates, in order."""
    seen = dict.fromkeys(variant for term in terms for variant in _variants(term) if variant.strip())
    return tuple(f'::add-mask::{_escape(variant)}' for variant in seen)


def main(argv: list[str], stdin: TextIO, stdout: TextIO, stderr: TextIO) -> int:
    command = argv[0] if len(argv) == 1 else None
    if command == 'mask':
        try:
            terms = parse_terms(stdin.read())
        except ValueError as error:  # The message names a position, never a term
            stderr.write(f'::error::{error}\n')
            return 1
        for line in mask_commands(terms):
            stdout.write(line + '\n')
        return 0
    if command == 'gate':
        matched = live_paths(stdin.read().split('\0'))
        for path in matched:
            stderr.write(f'changed: {path}\n')
        stdout.write('true\n' if matched else 'false\n')
        return 0
    stderr.write('usage: python -m evals.ci mask|gate (input on stdin)\n')
    return 2


if __name__ == '__main__':
    # UTF-8 whatever the runner's locale, and stdin read as given: a line break inside a term stays what it was
    sys.stdin.reconfigure(encoding='utf-8', newline='')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    sys.stderr.reconfigure(encoding='utf-8')
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr))
