"""Embeds `knowledge/` and the blog's posts into the pgvector index, idempotently (FR15, FR16, ADR 8; stories 5.1 and
5.2).

    python manage.py ingest_knowledge --dry-run
    python manage.py ingest_knowledge
    python manage.py ingest_knowledge --quiet

`--dry-run` lists every chunk (id, title, language and estimated tokens) and the totals, so Nestor reviews what would
be indexed before anything is embedded. It reads the files and fetches the blog's feeds: no provider call, no database
query, no key needed.

Beside the chunks of `knowledge/`, the index holds one chunk per post of the blog's RSS feeds, one feed per language
(`BLOG_FEED_URL_ES`, `BLOG_FEED_URL_EN`; `blog_feed`). A feed that fails, for whatever reason, keeps that language's
posts already indexed, logs one JSON line `blog_feed_failed` with the language and the error's kind, and never fails
the run; the other language still refreshes. An empty feed URL turns that language off and its posts are removed.

Without it, the command embeds with Voyage AI only the chunks that are new, whose text changed or that were embedded
with another model, updates rows whose metadata alone changed, deletes the ones the files no longer produce, all in
one transaction, and prints each change, the counts, the tokens embedded and the index version. A second run with
nothing changed calls no provider and writes no row. An empty `VOYAGE_API_KEY` stops it before the table is read.
`--quiet`, as the nightly cron job runs it (deploy/crontab), prints nothing and logs one JSON line `knowledge_ingested`
with the counts, the tokens and the index version instead.

Any problem in the files (no front matter, an unknown key, a rule that matches nothing, two chunks with one id) or a
failed embedding stops it with exit 1 and writes nothing.

From story 20.2 (FR117, AD-50) a run that changes the index version empties the answer cache's prefix, leaving the
query embeddings and the rate limits alone: a stored answer is served only from the index it was answered from. A
cache that cannot be emptied is logged (`answer_cache_not_cleared`, with its kind) and never fails the run, since a hit
also checks the index version. It prints, or logs, how many answers it removed.

Every deploy runs it (story 6.3, FR17), so two runs could overlap: one started by hand during a deploy, say. A run
holds a PostgreSQL session advisory lock while it reads and writes the table; a second run that finds it held stops
at once with exit 1, writing nothing, rather than colliding with the first.
"""

import logging
from contextlib import contextmanager

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from assistant.core.chunking import ChunkingError, check_unique
from assistant.persistence import blog_feed
from assistant.persistence.cache_store import ANSWER_PREFIX, CacheFailed, CacheStore
from assistant.persistence.ingestion import stored_index_version, sync
from assistant.persistence.knowledge_files import KNOWLEDGE_DIR, KnowledgeError, load_chunks
from assistant.persistence.voyage_embeddings import EmbeddingError, VoyageEmbeddings

# The advisory lock's key, one bigint for this command alone: the first eight bytes of SHA-256('ingest_knowledge')
INGESTION_LOCK = 0x3E0AAEA6651B8EEC
# The blog's feeds, as (language, the setting naming its URL)
FEEDS = (('es', 'BLOG_FEED_URL_ES'), ('en', 'BLOG_FEED_URL_EN'))

logger = logging.getLogger('assistant.persistence.ingest_knowledge')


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


def build_feed_client():
    """The HTTP client for the blog's feeds, with the timeout of the settings; tests replace this function."""
    return blog_feed.build_client(settings.BLOG_FEED_TIMEOUT_SECONDS)


def _feed_failed(language, kind):
    logger.warning('blog feed failed', extra={'event': 'blog_feed_failed', 'language': language, 'error_kind': kind})


def clear_answers():
    """Empties the answer cache's prefix and returns how many entries it removed; None when the cache failed, logged
    with its kind and never raised."""
    try:
        return CacheStore().delete_prefix(ANSWER_PREFIX)
    except CacheFailed as failed:
        logger.warning(
            'answer cache not cleared', extra={'event': 'answer_cache_not_cleared', 'error_kind': failed.kind}
        )
        return None


def _version_before():
    """The index version before the run; None when the table is empty or mixes models, which the run then fixes."""
    try:
        return stored_index_version()
    except ValueError:
        return None


def _unique(chunks):
    try:
        check_unique(chunks)
    except ChunkingError as error:
        raise CommandError(str(error)) from None
    return chunks


class Command(BaseCommand):
    help = (
        "Embed knowledge/ and the blog's posts into the pgvector index, only what changed; --dry-run lists the chunks "
        'instead.'
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='list the chunks and totals; write nothing')
        parser.add_argument(
            '--quiet', action='store_true', help='print nothing; log one JSON line with the counts (for cron)'
        )

    def handle(self, *args, dry_run=False, quiet=False, **options):
        if dry_run:
            self._dry_run()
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
        failed = []
        with ingestion_lock(), build_feed_client() as client:
            # Under the lock, so the posts a failed feed keeps are the ones in the table this run writes
            for language, setting in FEEDS:
                posts, kind = blog_feed.posts_for(language, getattr(settings, setting), client)
                if kind is not None:
                    _feed_failed(language, kind)
                    failed.append((language, kind))
                chunks = [*chunks, *posts]
            _unique(chunks)
            before = _version_before()
            try:
                report = sync(chunks, embedder, model)
            except EmbeddingError as error:
                raise CommandError(f'The embedding failed, nothing was written: {error}') from None
        # After the run committed: an answer stored from the old index is never served (AD-50)
        cleared = clear_answers() if report.index_version != before else 0
        if quiet:
            logger.info(
                'knowledge ingested',
                extra={
                    'event': 'knowledge_ingested',
                    'embedding_model': model,
                    'added': len(report.added),
                    'changed': len(report.changed),
                    'removed': len(report.removed),
                    'unchanged': len(report.unchanged),
                    'tokens': report.tokens,
                    'index_version': report.index_version,
                    'answers_cleared': cleared,
                    'feeds_failed': [language for language, _ in failed],
                },
            )
            return
        for language, kind in failed:
            self.stdout.write(f'blog {language}: the feed failed ({kind}); its posts already indexed were kept')
        for group in ('added', 'changed', 'removed'):
            for chunk_id in getattr(report, group):
                self.stdout.write(f'{group}\t{chunk_id}')
        self.stdout.write(
            f'{model}: added {len(report.added)}, changed {len(report.changed)}, removed {len(report.removed)}, '
            f'unchanged {len(report.unchanged)}; {report.tokens} tokens embedded'
        )
        if report.index_version != before:
            removed = (
                'the answer cache could not be emptied' if cleared is None else f'{cleared} cached answers removed'
            )
            self.stdout.write(f'The index changed: {removed}')
        self.stdout.write(f'Index version: {report.index_version}')

    def _chunks(self):
        try:
            return load_chunks(KNOWLEDGE_DIR)
        except KnowledgeError as error:
            raise CommandError(str(error)) from None

    def _dry_run(self):
        chunks = self._chunks()
        feeds = []
        with build_feed_client() as client:
            for language, setting in FEEDS:
                url = getattr(settings, setting)
                if not url:
                    continue
                try:
                    feeds.append((language, url, blog_feed.fetch_posts(language, url, client), None))
                except blog_feed.FeedError as error:
                    _feed_failed(language, error.kind)
                    feeds.append((language, url, [], error.kind))
        _unique([*chunks, *(post for _, _, posts, _ in feeds for post in posts)])
        self._list(chunks)
        for language, url, posts, kind in feeds:
            if kind is not None:
                self.stdout.write(
                    f'Blog {language}: the feed failed ({kind}); a run would keep the posts already indexed'
                )
                continue
            self._print(posts)
            tokens = sum(post.tokens for post in posts)
            self.stdout.write(f'Blog {language}: {len(posts)} posts from {url}, about {tokens} tokens (estimated)')

    def _print(self, chunks):
        for chunk in chunks:
            self.stdout.write(f'{chunk.id}\t{chunk.title}\t{chunk.language}\t{chunk.tokens}')

    def _list(self, chunks):
        self._print(chunks)
        files = len({chunk.source for chunk in chunks})
        tokens = sum(chunk.tokens for chunk in chunks)
        by_language = ', '.join(
            f'{language} {sum(1 for chunk in chunks if chunk.language == language)}'
            for language in sorted({chunk.language for chunk in chunks})
        )
        self.stdout.write(
            f'Total: {len(chunks)} chunks from {files} files ({by_language}), about {tokens} tokens (estimated)'
        )
