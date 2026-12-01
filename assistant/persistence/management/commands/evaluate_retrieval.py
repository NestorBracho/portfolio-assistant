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
several), or it lacks a chunk the set expects.
"""

from datetime import UTC, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.persistence.ingestion import stored_index_version
from assistant.persistence.knowledge_search import search
from assistant.persistence.management.commands.ingest_knowledge import build_embedder
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.retrieval_scoring import KS, first_rank, score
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
        version = self._check_index(model, cases)

        embedder = build_embedder()
        try:
            vectors, usage = embedder.embed_queries([case.question for case in cases])
        except EmbeddingError as error:
            raise CommandError(f'The questions could not be embedded: {error}') from None
        if len(vectors) != len(cases):
            raise CommandError(f'The embedder returned {len(vectors)} vectors for {len(cases)} questions')

        ranks, unanswerable = [], []
        for case, vector in zip(cases, vectors, strict=True):
            hits = search(vector, max(KS))
            top = hits[0].similarity if hits else 0.0
            rank = first_rank(case.expected, [hit.id for hit in hits])
            if case.answerable:
                ranks.append(rank)
            else:
                unanswerable.append((case.id, top))
            # `n/a` for an unanswerable case, which expects nothing; `-` for a miss in the top 8
            shown = 'n/a' if not case.answerable else '-' if rank is None else str(rank)
            self.stdout.write(f'{case.id}\t{case.language}\t{shown}\t{top:.3f}')

        self.stdout.write(f'Answerable cases: {len(ranks)}')
        for metrics in score(ranks, KS):
            self.stdout.write(f'recall@{metrics.k} {metrics.recall:.3f}\tMRR@{metrics.k} {metrics.mrr:.3f}')
        self.stdout.write(f'Unanswerable cases: {len(unanswerable)}')
        for case_id, top in unanswerable:
            self.stdout.write(f'unanswerable\t{case_id}\ttop similarity {top:.3f}')
        self.stdout.write(f'{model}: {usage.input_tokens} tokens embedded')
        self.stdout.write(f'Index version: {version}')
        self.stdout.write(f'Date: {utc_today().isoformat()} (UTC)')

    def _check_index(self, model, cases):
        """The stored index version, once the index is known to be non-empty, embedded with `model` alone and holding
        every chunk the cases expect."""
        try:
            version = stored_index_version()
        except ValueError as error:
            raise CommandError(
                f'The index cannot be scored, {error}; EMBEDDING_MODEL is {model}: '
                'run `manage.py ingest_knowledge` to re-embed it'
            ) from None
        if version is None:
            raise CommandError('The knowledge index is empty: run `manage.py ingest_knowledge` first')
        stored = KnowledgeChunk.objects.values_list('embedding_model', flat=True).first()
        if stored != model:
            raise CommandError(
                f'The index was embedded with {stored}, but EMBEDDING_MODEL is {model}: '
                'run `manage.py ingest_knowledge` to re-embed it'
            )
        expected = {chunk_id for case in cases for chunk_id in case.expected}
        present = set(KnowledgeChunk.objects.filter(id__in=expected).values_list('id', flat=True))
        missing = sorted(expected - present)
        if missing:
            raise CommandError(
                f'The index lacks chunks the retrieval set expects ({", ".join(missing)}): '
                'run `manage.py ingest_knowledge` to rebuild it from this commit'
            )
        return version
