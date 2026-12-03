"""Measures what the knowledge search finds on the retrieval set (FR24, ADR 8; story 5.3).

    python manage.py evaluate_retrieval

Embeds every question of `evals/retrieval.yaml` as a query, in batches of up to 128 per Voyage call, searches the
index for the 8 nearest chunks of each, and prints one line per case (id, language, rank of the first expected chunk,
`-` for a miss or `n/a` for an unanswerable case, top similarity), then recall@k and the mean reciprocal rank for
k = 3, 5 and 8 over the answerable cases, the top similarity of each unanswerable case, the tokens embedded, the index
version and the UTC date.

It calls only the embedding provider, never Claude, and writes no row and no file: the results go to stdout. It
refuses, with exit 1 and before any call, when `VOYAGE_API_KEY` is empty, the retrieval set is malformed or has no
answerable case, the index is empty, its rows were embedded with another model than `EMBEDDING_MODEL` (or with
several), or it lacks a chunk the set expects. The checks and the measurement are `persistence/retrieval_run`'s,
which `run_evals` (story 9.2) shares.
"""

from datetime import UTC, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.persistence.management.commands.ingest_knowledge import build_embedder
from assistant.persistence.retrieval_run import IndexNotReady, VectorCountMismatch, check_index, measure
from assistant.persistence.retrieval_scoring import KS
from assistant.persistence.retrieval_set import RETRIEVAL_SET, RetrievalSetError, load_cases
from assistant.persistence.voyage_embeddings import EmbeddingError


def utc_today():
    """Today's date in UTC; tests replace it."""
    return datetime.now(UTC).date()


class Command(BaseCommand):
    help = 'Score the knowledge search on evals/retrieval.yaml: recall@k and MRR for k = 3, 5, 8. Writes nothing.'
    requires_system_checks = []

    def handle(self, *args, **options):
        if not settings.VOYAGE_API_KEY:
            raise CommandError('VOYAGE_API_KEY is empty: set it in the environment to embed the questions')
        try:
            cases = load_cases(RETRIEVAL_SET)
        except RetrievalSetError as error:
            raise CommandError(f'The retrieval set cannot be read: {error}') from None
        if not any(case.answerable for case in cases):
            raise CommandError('The retrieval set has no answerable case to score')
        model = settings.EMBEDDING_MODEL
        try:
            version = check_index(model, cases)
        except IndexNotReady as error:
            raise CommandError(str(error)) from None

        embedder = build_embedder()
        try:
            rows, metrics, usage = measure(cases, embedder, KS)
        except EmbeddingError as error:
            raise CommandError(f'The questions could not be embedded: {error}') from None
        except VectorCountMismatch as error:
            raise CommandError(str(error)) from None

        unanswerable = []
        for row in rows:
            case = row.case
            if not case.answerable:
                unanswerable.append((case.id, row.top))
            # `n/a` for an unanswerable case, which expects nothing; `-` for a miss in the top 8
            shown = 'n/a' if not case.answerable else '-' if row.rank is None else str(row.rank)
            self.stdout.write(f'{case.id}\t{case.language}\t{shown}\t{row.top:.3f}')

        self.stdout.write(f'Answerable cases: {sum(1 for row in rows if row.case.answerable)}')
        for metric in metrics:
            self.stdout.write(f'recall@{metric.k} {metric.recall:.3f}\tMRR@{metric.k} {metric.mrr:.3f}')
        self.stdout.write(f'Unanswerable cases: {len(unanswerable)}')
        for case_id, top in unanswerable:
            self.stdout.write(f'unanswerable\t{case_id}\ttop similarity {top:.3f}')
        self.stdout.write(f'{model}: {usage.input_tokens} tokens embedded')
        self.stdout.write(f'Index version: {version}')
        self.stdout.write(f'Date: {utc_today().isoformat()} (UTC)')
