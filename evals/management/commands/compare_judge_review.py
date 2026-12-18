"""Compares Nestor's verdicts with the judge's and prints the agreement (FR36; story 10.1).

    python manage.py compare_judge_review <report.json> <review.yaml>

Reads the report and the review file `export_judge_review` wrote and Nestor filled, checks the file still matches the
report (commit, prompt version, cases, criterion indexes and texts) and that every verdict is pass or fail, listing
every problem at once with exit 1 otherwise. Then prints the share of criteria where Nestor and the judge agree,
overall and per category, each disagreement with both verdicts and reasons, the count of criteria the judge marked
`error` (left out), and a warning when agreement is under 90 %. Everything printed is masked with
`CONFIDENTIAL_TERMS` (AD-24). It calls no provider, touches no database and writes no file.

Story 22.1 (FR128, ADR 9): a review of every criterion (`all_criteria: true`) is compared on the grounded and
personality criteria too, and the agreement is also printed per kind. When the report names more than one judge (the
router's two, or a run of the agreement sample, where every answer was judged by both), the agreement is printed for
each judge, from whichever of a case's verdicts it gave, and a warning names every judge and kind under 90 %.
"""

import math
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.core.confidential import mask
from evals.agreement import (
    KINDS,
    MIN_AGREEMENT,
    ReportError,
    ReviewError,
    agreement,
    load_report,
    load_review_data,
    read_review,
    wants_all_criteria,
)
from evals.management.commands.export_judge_review import CRITERIA_TEXTS


def _share(share):
    # Floored, not rounded, so an agreement under the threshold never prints as the threshold itself
    return f'{math.floor(share.rate * 1000) / 10:.1f} % ({share.agreed} of {share.compared} criteria)'


class Command(BaseCommand):
    help = "Compare Nestor's verdicts in a filled review file with the judge's: agreement and every disagreement."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('report', help='the JSON report the review file was exported from')
        parser.add_argument('review', help='the review file Nestor filled')

    def handle(self, *args, **options):
        terms = settings.CONFIDENTIAL_TERMS
        try:
            data = load_review_data(Path(options['review']))
        except ReviewError as error:
            raise CommandError(mask(f'The review cannot be compared: {error}', terms)) from None
        try:
            report = load_report(Path(options['report']), CRITERIA_TEXTS if wants_all_criteria(data) else None)
        except ReportError as error:
            raise CommandError(mask(f'The report cannot be used: {error}', terms)) from None
        judges = report.judges
        try:
            verdicts = read_review(data, report, terms)
            # One judge, or a report that names none: the cases' own judge, as phase 3 measured it. Several (story
            # 22.1): each judge on the criteria it gave
            results = [agreement(report, verdicts)] if len(judges) < 2 else []
            unmeasured = []
            for judge in judges if len(judges) > 1 else ():
                try:
                    results.append(agreement(report, verdicts, judge))
                except ReviewError:
                    unmeasured.append(judge)  # Named below: a judge with nothing compared is never a pass
            if not results:
                raise ReviewError('there is no judged criterion to compare for any judge')
        except ReviewError as error:
            raise CommandError(mask(f'The review cannot be compared: {error}', terms)) from None

        def say(text=''):
            self.stdout.write(mask(text, terms))

        say(f'Report: commit {report.commit}, prompt version {report.prompt_version}')
        below = [f'{judge}: nothing compared' for judge in unmeasured]
        for judge in unmeasured:
            say()
            say(f'Judge {judge}: nothing to compare (every verdict it gave was an error or left out)')
        for result in results:
            indent = ''
            if len(judges) > 1:
                say()
                say(f'Judge {result.judge}')
                indent = '  '
            say(f'{indent}Agreement: {_share(result.overall)}')
            for name, share in result.categories:
                say(f'{indent}  {name}: {_share(share)}')
            if report.all_criteria:
                say(f'{indent}By kind of criterion:')
                for kind, share in result.kinds:
                    say(f'{indent}  {kind}: {_share(share)}')
            say(f'{indent}Left out: {result.errors} criteria the judge marked error')
            say(f'{indent}Disagreements: {len(result.disagreements)}')
            for item in result.disagreements:
                say()
                kind = f', {item.kind}' if report.all_criteria else ''
                say(f'{indent}{item.case_id} ({item.category}), criterion {item.index}{kind}: {item.criterion}')
                say(f'{indent}  judge:  {item.judge_verdict}: {item.judge_reason or "(no reason)"}')
                say(f'{indent}  Nestor: {item.nestor_verdict}: {item.nestor_reason or "(no reason)"}')
            name = f'{result.judge}: ' if len(judges) > 1 else ''
            if result.below_threshold:
                below.append(f'{name}overall')
            if report.all_criteria:
                below += [f'{name}{kind}' for kind in result.kinds_below_threshold]
                # A kind no verdict of this judge's measured is no pass either (FR128: each kind must reach 90 %)
                measured = {kind for kind, _ in result.kinds}
                below += [f'{name}{kind} not measured' for kind in KINDS if kind not in measured]
        if below:
            say()
            say(
                f'Warning: agreement is under {MIN_AGREEMENT * 100:.0f} % ({", ".join(below)}). Rewrite the criteria '
                "or the judge's instructions in a pull request of their own, then measure agreement again on a new run "
                "before the figures it gates are trusted (story 10.2's thresholds; for the strong judge, the "
                'comparison of story 22.4 and the router), and record each round.'
            )
