"""Embeds `knowledge/` into the pgvector index, idempotently (FR15, FR16, ADR 8; stories 5.1 and 5.2).

    python manage.py ingest_knowledge --dry-run
    python manage.py ingest_knowledge

`--dry-run` lists every chunk (id, title, language and estimated tokens) and the totals, so Nestor reviews what would
be indexed before anything is embedded. It reads only the files: no provider call, no database query, no key needed.

Without it, the command embeds with Voyage AI only the chunks that are new, whose text changed or that were embedded
with another model, updates rows whose metadata alone changed, deletes the ones the files no longer produce, all in
one transaction, and prints each change, the counts, the tokens embedded and the index version. A second run with
nothing changed calls no provider and writes no row. An empty `VOYAGE_API_KEY` stops it before the table is read.

Any problem in the files (no front matter, an unknown key, a rule that matches nothing, two chunks with one id) or a
failed embedding stops it with exit 1 and writes nothing.

Every deploy runs it (story 6.3, FR17), so two runs could overlap: one started by hand during a deploy, say. A run
holds a PostgreSQL session advisory lock while it reads and writes the table; a second run that finds it held stops
at once with exit 1, writing nothing, rather than colliding with the first.
"""

from contextlib import contextmanager

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from assistant.persistence.ingestion import sync
from assistant.persistence.knowledge_files import KNOWLEDGE_DIR, KnowledgeError, load_chunks
from assistant.persistence.voyage_embeddings import EmbeddingError, VoyageEmbeddings

# The advisory lock's key, one bigint for this command alone: the first eight bytes of SHA-256('ingest_knowledge')
INGESTION_LOCK = 0x3E0AAEA6651B8EEC


@contextmanager
def ingestion_lock():
    """Holds the ingestion's session advisory lock; raises `CommandError` at once if another session holds it."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [INGESTION_LOCK])
        (acquired,) = cursor.fetchone()
    if not acquired:
        raise CommandError('another ingestion is running: nothing was written; run it again once that one ends')
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [INGESTION_LOCK])


def build_embedder():
    """The Voyage client from the settings; tests replace this function with one returning the fake."""
    return VoyageEmbeddings(
        model=settings.EMBEDDING_MODEL, dimensions=settings.EMBEDDING_DIMENSIONS, api_key=settings.VOYAGE_API_KEY
    )


class Command(BaseCommand):
    help = 'Embed knowledge/ into the pgvector index, only what changed; --dry-run lists the chunks instead.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='list the chunks and totals; write nothing')

    def handle(self, *args, dry_run=False, **options):
        if dry_run:
            self._list(self._chunks())
            return
        if not settings.VOYAGE_API_KEY:
            raise CommandError(
                'VOYAGE_API_KEY is empty: set it in the environment to embed knowledge/ '
                '(--dry-run lists the chunks without it)'
            )
        chunks = self._chunks()
        if not chunks:
            raise CommandError('knowledge/ produced no chunk: refusing to empty the index')
        embedder = build_embedder()
        model = settings.EMBEDDING_MODEL
        with ingestion_lock():
            try:
                report = sync(chunks, embedder, model)
            except EmbeddingError as error:
                raise CommandError(f'The embedding failed, nothing was written: {error}') from None
        for group in ('added', 'changed', 'removed'):
            for chunk_id in getattr(report, group):
                self.stdout.write(f'{group}\t{chunk_id}')
        self.stdout.write(
            f'{model}: added {len(report.added)}, changed {len(report.changed)}, removed {len(report.removed)}, '
            f'unchanged {len(report.unchanged)}; {report.tokens} tokens embedded'
        )
        self.stdout.write(f'Index version: {report.index_version}')

    def _chunks(self):
        try:
            return load_chunks(KNOWLEDGE_DIR)
        except KnowledgeError as error:
            raise CommandError(str(error)) from None

    def _list(self, chunks):
        for chunk in chunks:
            self.stdout.write(f'{chunk.id}\t{chunk.title}\t{chunk.language}\t{chunk.tokens}')
        files = len({chunk.source for chunk in chunks})
        tokens = sum(chunk.tokens for chunk in chunks)
        by_language = ', '.join(
            f'{language} {sum(1 for chunk in chunks if chunk.language == language)}'
            for language in sorted({chunk.language for chunk in chunks})
        )
        self.stdout.write(
            f'Total: {len(chunks)} chunks from {files} files ({by_language}), about {tokens} tokens (estimated)'
        )
