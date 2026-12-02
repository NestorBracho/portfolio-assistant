"""Compares Nestor's verdicts with the judge's and prints the agreement (FR36; story 10.1).

    python manage.py compare_judge_review <report.json> <review.yaml>

Reads the report and the review file `export_judge_review` wrote and Nestor filled, checks the file still matches the
report (commit, prompt version, cases, criterion indexes and texts) and that every verdict is pass or fail, listing
every problem at once with exit 1 otherwise. Then prints the share of criteria where Nestor and the judge agree,
overall and per category, each disagreement with both verdicts and reasons, the count of criteria the judge marked
`error` (left out), and a warning when agreement is under 90 %. Everything printed is masked with
`CONFIDENTIAL_TERMS` (AD-24). It calls no provider, touches no database and writes no file.
"""

import math
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.core.confidential import mask
from evals.agreement import MIN_AGREEMENT, ReportError, ReviewError, agreement, load_report, load_review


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
            report = load_report(Path(options['report']))
        except ReportError as error:
            raise CommandError(mask(f'The report cannot be used: {error}', terms)) from None
        try:
            verdicts = load_review(Path(options['review']), report, terms)
            result = agreement(report, verdicts)
        except ReviewError as error:
            raise CommandError(mask(f'The review cannot be compared: {error}', terms)) from None

        def say(text=''):
            self.stdout.write(mask(text, terms))

        say(f'Report: commit {report.commit}, prompt version {report.prompt_version}')
        say(f'Agreement: {_share(result.overall)}')
        for name, share in result.categories:
            say(f'  {name}: {_share(share)}')
        say(f'Left out: {result.errors} criteria the judge marked error')
        say(f'Disagreements: {len(result.disagreements)}')
        for item in result.disagreements:
            say()
            say(f'{item.case_id} ({item.category}), criterion {item.index}: {item.criterion}')
            say(f'  judge:  {item.judge_verdict}: {item.judge_reason or "(no reason)"}')
            say(f'  Nestor: {item.nestor_verdict}: {item.nestor_reason or "(no reason)"}')
        if result.below_threshold:
            say()
            say(
                f"Warning: agreement is under {MIN_AGREEMENT * 100:.0f} %. Rewrite the criteria or the judge's "
                'instructions in a pull request of their own, then measure agreement again on a new run before '
                'story 10.2 sets the thresholds, and record each round.'
            )
