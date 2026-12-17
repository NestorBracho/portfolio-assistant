"""Writes one run's judged criteria into a review file Nestor fills blind (FR36; story 10.1).

    python manage.py export_judge_review <report.json> <review.yaml> [--case <id> ...] [--all-criteria]

Reads the report `run_evals` wrote (the subset `evals/agreement.py` documents) and writes, per case, the question,
the answer and each judged criterion, masked with `CONFIDENTIAL_TERMS` (AD-24), with an empty verdict and reason and
without the judge's verdicts. Criteria the judge marked `error` are left out, and their count is printed. It calls no
provider, touches no database, writes nothing but the output file and refuses, with exit 1, to overwrite one. With
`--case`, once per case id, it writes only those cases, for a partial review (story 10.1's second round). With
`--all-criteria` (story 22.1) each case also lists its grounded and personality criteria after its own, with their
sentences, so one labelled sample measures every judged criterion, the judges' agreement on personality included.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.core.confidential import mask
from evals.agreement import GROUNDED as GROUNDED_KIND
from evals.agreement import PERSONALITY as PERSONALITY_KIND
from evals.agreement import ReportError, ReviewError, build_review, load_report
from evals.judge import GROUNDED, PERSONALITY

# The sentences of the criteria the report keeps by kind only (story 22.1)
CRITERIA_TEXTS = {GROUNDED_KIND: GROUNDED, PERSONALITY_KIND: PERSONALITY}


class Command(BaseCommand):
    help = "Export a run report's judged criteria, masked and without the judge's verdicts, for a blind review."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('report', help='the JSON report of one run_evals run')
        parser.add_argument('output', help='the review file to write; it must not exist')
        parser.add_argument(
            '--case', action='append', dest='cases', metavar='ID', help='review only this case; repeat for several'
        )
        parser.add_argument(
            '--all-criteria',
            action='store_true',
            help="list the grounded and personality criteria too, after each case's own (story 22.1)",
        )

    def handle(self, *args, **options):
        terms = settings.CONFIDENTIAL_TERMS
        output = Path(options['output'])
        try:
            report = load_report(Path(options['report']), CRITERIA_TEXTS if options['all_criteria'] else None)
        except ReportError as error:
            raise CommandError(mask(f'The report cannot be used: {error}', terms)) from None
        reviewable = sum(len(case.reviewable) for case in report.cases)
        if not reviewable:
            raise CommandError(
                f'The report has no judged criterion to review ({report.errors} marked error by the judge)'
            )
        try:
            text = build_review(report, terms, only=options['cases'])
        except ReviewError as error:
            raise CommandError(mask(f'The review cannot be written: {error}', terms)) from None
        try:
            with output.open('x', encoding='utf-8', newline='\n') as file:
                file.write(text)
        except FileExistsError:
            raise CommandError(mask(f'{output} already exists: choose another name or move it', terms)) from None
        except OSError as error:
            raise CommandError(mask(f'{output} cannot be written: {error.strerror or error}', terms)) from None
        cases = sum(
            1 for case in report.cases if case.reviewable and (not options['cases'] or case.id in options['cases'])
        )
        if options['cases']:
            reviewable = sum(len(case.reviewable) for case in report.cases if case.id in options['cases'])
        self.stdout.write(mask(f'Wrote {reviewable} judged criteria from {cases} cases to {output}', terms))
        self.stdout.write(f'Left out: {report.errors} criteria the judge marked error')
