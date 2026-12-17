"""Stories 5.1 and 5.2: `ingest_knowledge --dry-run` lists the chunks offline, with no database query and no provider
call; without it, the command embeds only what changed, with the fake embeddings client. The blog's posts come from
fake feeds over a mock transport, beside the files, and a failed feed keeps its language's posts."""

import io
import json
import logging
import socket

import httpx2
import pytest
from django.core.management import CommandError, call_command
from django.db import connections

from assistant.adapters.pgvector_knowledge import PgvectorKnowledge
from assistant.api.json_log import JsonFormatter
from assistant.core.ports import Section
from assistant.persistence import knowledge_files
from assistant.persistence.blog_feed import parse
from assistant.persistence.cache_store import CacheStore
from assistant.persistence.ingestion import embedding_input, index_version, stored_index_version
from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.management.commands import ingest_knowledge
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.voyage_embeddings import EmbeddingError
from tests.fakes import DEFAULT_USAGE, FakeEmbeddings, FakeFeeds, rss_feed, rss_item


def run(*args):
    out = io.StringIO()
    call_command('ingest_knowledge', *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def offline(monkeypatch):
    """Any socket or database connection fails the test."""

    def refuse(*args, **kwargs):
        raise AssertionError('the dry run opened a connection')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    for alias in connections:
        monkeypatch.setattr(connections[alias], 'ensure_connection', refuse)


def test_the_dry_run_lists_every_chunk_and_the_totals_offline(offline):
    output = run('--dry-run')

    chunks = load_chunks()
    lines = output.strip().split('\n')
    assert lines[:-1] == [f'{c.id}\t{c.title}\t{c.language}\t{c.tokens}' for c in chunks]
    files = len({c.source for c in chunks})
    tokens = sum(c.tokens for c in chunks)
    assert lines[-1].startswith(f'Total: {len(chunks)} chunks from {files} files (')
    assert lines[-1].endswith(f'about {tokens} tokens (estimated)')
    assert 'log' not in {c.source.removesuffix('.md') for c in chunks}


def test_the_dry_run_on_fixtures(offline, tmp_path, monkeypatch):
    (tmp_path / 'a.md').write_text(
        '---\nindexed: true\nlanguage: es\n---\n# A\n\n## One\n\nText.\n\n## Two\n\nMore.\n\n## EN\n\nHi.\n',
        encoding='utf-8',
    )
    (tmp_path / 'log.md').write_text('---\nindexed: false\n---\n# Log\n', encoding='utf-8')
    monkeypatch.setattr(ingest_knowledge, 'KNOWLEDGE_DIR', tmp_path)

    output = run('--dry-run')

    # Tokens are ceil(UTF-8 bytes / 3) of the title, a blank line and the text: 'One\n\nText.' is 10 bytes, so 4
    assert output == (
        'a/one\tOne\tes\t4\n'
        'a/two\tTwo\tes\t4\n'
        'a/en\tEN\ten\t3\n'
        'Total: 3 chunks from 1 files (en 1, es 2), about 11 tokens (estimated)\n'
    )


@pytest.mark.parametrize(
    ('files', 'error'),
    [
        ({'new.md': '# New\n\n## A\n\nText.\n'}, 'new.md has no front matter'),
        ({'a.md': '---\nindexed: true\nlanguage: es\nfoo: 1\n---\n## A\n\nT.\n'}, 'unknown front matter key foo'),
        ({'a.md': '---\nindexed: true\nlanguage: es\nexclude: [Nope]\n---\n## A\n\nT.\n'}, '"Nope" names no heading'),
        ({'a.md': '---\nindexed: true\nlanguage: es\n---\n## Qué\n\nUno.\n\n## Que\n\nDos.\n'}, '"Qué" .* and "Que"'),
    ],
    ids=['no-front-matter', 'unknown-key', 'exclusion-naming-nothing', 'duplicate-id'],
)
def test_a_problem_fails_the_run_naming_it(offline, tmp_path, monkeypatch, files, error):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding='utf-8')
    monkeypatch.setattr(ingest_knowledge, 'KNOWLEDGE_DIR', tmp_path)

    with pytest.raises(CommandError, match=error):
        run('--dry-run')


def test_the_dry_run_needs_no_key(offline, settings):
    settings.VOYAGE_API_KEY = ''

    assert run('--dry-run').startswith(load_chunks()[0].id)


FIXTURE = '---\nindexed: true\nlanguage: es\nurl: /{lang}/a/\n---\n# A\n\n## One\n\nUno.\n\n## Two\n\nDos.\n'


@pytest.fixture
def knowledge(tmp_path, monkeypatch, settings):
    """A one-file knowledge directory, a key and the fake client in place of Voyage."""
    (tmp_path / 'a.md').write_text(FIXTURE, encoding='utf-8')
    monkeypatch.setattr(ingest_knowledge, 'KNOWLEDGE_DIR', tmp_path)
    settings.VOYAGE_API_KEY = 'test-key'
    settings.EMBEDDING_MODEL = 'voyage-4'
    fake = FakeEmbeddings()
    monkeypatch.setattr(ingest_knowledge, 'build_embedder', lambda: fake)
    fake.directory = tmp_path
    return fake


@pytest.mark.django_db
def test_two_runs_embed_once_and_the_second_writes_nothing(knowledge):
    version = index_version(load_chunks(knowledge.directory), 'voyage-4')

    first = run()
    stamps = dict(KnowledgeChunk.objects.values_list('id', 'updated_at'))
    second = run()

    assert first == (
        'added\ta/one\n'
        'added\ta/two\n'
        'voyage-4: added 2, changed 0, removed 0, unchanged 0; 14 tokens embedded\n'
        'The index changed: 0 cached answers removed\n'
        f'Index version: {version}\n'
    )
    assert len(knowledge.calls) == 1
    assert dict(KnowledgeChunk.objects.values_list('id', 'updated_at')) == stamps
    assert second == (
        f'voyage-4: added 0, changed 0, removed 0, unchanged 2; 0 tokens embedded\nIndex version: {version}\n'
    )
    assert KnowledgeChunk.objects.get(id='a/two').url == '/es/a/'


@pytest.mark.django_db
def test_an_edit_and_a_removal_are_reported(knowledge):
    run()
    edited = FIXTURE.replace('## Two\n\nDos.\n', '').replace('Uno.', 'Uno!')
    (knowledge.directory / 'a.md').write_text(edited, encoding='utf-8')

    output = run()

    assert output.startswith('changed\ta/one\nremoved\ta/two\nvoyage-4: added 0, changed 1, removed 1, unchanged 0;')
    assert list(KnowledgeChunk.objects.values_list('id', 'text')) == [('a/one', 'Uno!')]


def test_an_empty_key_refuses_before_reading_the_table(offline, knowledge, settings):
    settings.VOYAGE_API_KEY = ''

    with pytest.raises(CommandError, match='VOYAGE_API_KEY is empty'):
        run()
    assert knowledge.calls == []


@pytest.mark.django_db
def test_a_failed_embedding_exits_naming_it_and_writes_nothing(knowledge):
    run()
    rows = list(KnowledgeChunk.objects.order_by('id').values())
    (knowledge.directory / 'a.md').write_text(FIXTURE.replace('Uno.', 'Uno!'), encoding='utf-8')
    knowledge.error = EmbeddingError('Voyage AI answered HTTP 401: Unauthorized')

    with pytest.raises(CommandError, match='nothing was written: Voyage AI answered HTTP 401'):
        run()
    assert list(KnowledgeChunk.objects.order_by('id').values()) == rows


@pytest.mark.django_db
def test_a_second_run_while_one_holds_the_lock_stops_writing_nothing(knowledge):
    # Another session, as a second ingestion would be, holds the lock (story 6.3)
    other = connections['default'].copy()
    try:
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [ingest_knowledge.INGESTION_LOCK])
            assert cursor.fetchone() == (True,)

        with pytest.raises(CommandError, match='another ingestion is running: nothing was written'):
            run()
        assert knowledge.calls == []
        assert not KnowledgeChunk.objects.exists()

        with other.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [ingest_knowledge.INGESTION_LOCK])
        assert run().startswith('added\ta/one\n')

        # The run released the lock when it ended, so another session can take it
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [ingest_knowledge.INGESTION_LOCK])
            assert cursor.fetchone() == (True,)
    finally:
        other.close()


@pytest.mark.django_db
def test_a_failed_embedding_releases_the_lock(knowledge):
    knowledge.error = EmbeddingError('Voyage AI answered HTTP 503')
    with pytest.raises(CommandError, match='nothing was written'):
        run()

    other = connections['default'].copy()
    try:
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [ingest_knowledge.INGESTION_LOCK])
            assert cursor.fetchone() == (True,)
    finally:
        other.close()


def test_no_chunk_at_all_refuses_to_empty_the_index(offline, knowledge, monkeypatch):
    (knowledge.directory / 'a.md').write_text('---\nindexed: false\n---\n# A\n\n## One\n\nUno.\n', encoding='utf-8')
    monkeypatch.setattr(ingest_knowledge, 'build_embedder', lambda: pytest.fail('the embedder was built'))

    with pytest.raises(CommandError, match='knowledge/ produced no chunk: refusing to empty the index'):
        run()


def test_bad_knowledge_exits_before_any_call(offline, knowledge):
    (knowledge.directory / 'b.md').write_text('# B\n\n## X\n\nText.\n', encoding='utf-8')

    with pytest.raises(CommandError, match='b.md has no front matter'):
        run()
    assert knowledge.calls == []


def test_the_real_embedder_comes_from_the_settings(settings):
    settings.VOYAGE_API_KEY = 'test-key'
    settings.EMBEDDING_MODEL = 'voyage-4'
    settings.EMBEDDING_DIMENSIONS = 1024

    embedder = ingest_knowledge.build_embedder()

    assert (embedder._model, embedder._dimensions, embedder._api_key) == ('voyage-4', 1024, 'test-key')


def test_the_command_reads_the_repository_knowledge_directory():
    assert ingest_knowledge.KNOWLEDGE_DIR == knowledge_files.KNOWLEDGE_DIR
    assert (knowledge_files.KNOWLEDGE_DIR / 'log.md').exists()


# --- The blog's feeds, beside knowledge/ (ADR 8) ---

FEED_ES = 'https://nestorbracho.com/es/feed.xml'
FEED_EN = 'https://nestorbracho.com/en/feed.xml'


@pytest.fixture
def feeds(monkeypatch, settings):
    fake = FakeFeeds()
    settings.BLOG_FEED_URL_ES = FEED_ES
    settings.BLOG_FEED_URL_EN = FEED_EN
    settings.BLOG_FEED_TIMEOUT_SECONDS = 5
    monkeypatch.setattr(ingest_knowledge, 'build_feed_client', fake.client)
    fake.served[FEED_ES] = rss_feed(rss_item('uno', 'Uno', language='es'), rss_item('dos', 'Dos', language='es'))
    fake.served[FEED_EN] = rss_feed(rss_item('one', 'One'), rss_item('two', 'Two'))
    return fake


def post_rows(language=None):
    rows = KnowledgeChunk.objects.filter(id__startswith='blog/' + (f'{language}/' if language else ''))
    return dict(rows.values_list('id', 'url'))


def snapshot(language):
    return list(KnowledgeChunk.objects.filter(id__startswith=f'blog/{language}/').order_by('id').values())


@pytest.mark.django_db
def test_both_feeds_ok_index_the_posts_beside_the_files(knowledge, feeds):
    output = run()

    files = load_chunks(knowledge.directory)
    posts = [
        *parse(feeds.served[FEED_ES], 'es', FEED_ES),
        *parse(feeds.served[FEED_EN], 'en', FEED_EN),
    ]
    assert post_rows() == {
        'blog/es/uno': 'https://nestorbracho.com/es/post/uno',
        'blog/es/dos': 'https://nestorbracho.com/es/post/dos',
        'blog/en/one': 'https://nestorbracho.com/en/post/one',
        'blog/en/two': 'https://nestorbracho.com/en/post/two',
    }
    assert KnowledgeChunk.objects.get(id='blog/en/one').file == FEED_EN
    assert set(KnowledgeChunk.objects.values_list('id', flat=True)) == {'a/one', 'a/two', *post_rows()}
    assert 'added\tblog/en/two\n' in output
    assert 'added 6, changed 0, removed 0, unchanged 0' in output
    assert output.endswith(f'Index version: {index_version([*files, *posts], "voyage-4")}\n')


@pytest.mark.django_db
def test_a_new_post_is_added_and_a_gone_one_removed(knowledge, feeds):
    run()
    feeds.served[FEED_EN] = rss_feed(rss_item('three', 'Three'), rss_item('one', 'One'))
    knowledge.calls.clear()

    output = run()

    assert 'added\tblog/en/three\nremoved\tblog/en/two\n' in output
    assert 'added 1, changed 0, removed 1, unchanged 5' in output
    assert knowledge.calls == [
        (
            'document',
            [
                "Three\n\nA post on Nestor's blog, published 2026-11-20: A summary.\n"
                'https://nestorbracho.com/en/post/three'
            ],
        )
    ]
    assert set(post_rows('en')) == {'blog/en/one', 'blog/en/three'}


@pytest.mark.django_db
def test_an_unchanged_feed_embeds_nothing_and_writes_nothing(knowledge, feeds):
    run()
    stamps = dict(KnowledgeChunk.objects.values_list('id', 'updated_at'))
    knowledge.calls.clear()

    output = run()

    assert knowledge.calls == []
    assert dict(KnowledgeChunk.objects.values_list('id', 'updated_at')) == stamps
    assert 'added 0, changed 0, removed 0, unchanged 6; 0 tokens embedded' in output


@pytest.mark.parametrize(
    ('served', 'kind'),
    [
        (httpx2.ReadTimeout('slow'), 'timeout'),
        (httpx2.ConnectError('refused'), 'connection'),
        (503, 'http_status'),
        (404, 'http_status'),
        ('<html>not a feed</html>', 'malformed'),
        ('not xml', 'malformed'),
        (
            rss_feed(
                rss_item('uno', language='es'), rss_item('x', language='es', link='https://nestorbracho.com/es/x')
            ),
            'malformed',
        ),
        (rss_feed(), 'empty'),
    ],
    ids=['timeout', 'connection', '503', '404', 'not-rss', 'bad-xml', 'off-pattern-link', 'zero-items'],
)
@pytest.mark.django_db
def test_a_failed_es_feed_keeps_its_posts_and_en_still_refreshes(knowledge, feeds, caplog, served, kind):
    run()
    kept = snapshot('es')
    feeds.served[FEED_ES] = served
    feeds.served[FEED_EN] = rss_feed(rss_item('one', 'One'), rss_item('new', 'New'))

    output = run()  # no CommandError: exit status 0

    assert snapshot('es') == kept
    assert set(post_rows('en')) == {'blog/en/one', 'blog/en/new'}
    assert output.startswith(f'blog es: the feed failed ({kind}); its posts already indexed were kept\n')
    assert 'added 1, changed 0, removed 1, unchanged 5' in output
    failures = [record for record in caplog.records if getattr(record, 'event', None) == 'blog_feed_failed']
    assert [(record.language, record.error_kind) for record in failures] == [('es', kind)]
    # Only the language and the kind are logged: never the exception's message, the URL or the body
    line = json.loads(JsonFormatter().format(failures[0]))
    assert {key: line[key] for key in ('event', 'language', 'error_kind')} == {
        'event': 'blog_feed_failed',
        'language': 'es',
        'error_kind': kind,
    }
    assert not [text for text in ('slow', 'refused', FEED_ES, 'html') if text in json.dumps(line)]


@pytest.mark.django_db
def test_both_feeds_failing_keep_every_post_and_the_files_still_sync(knowledge, feeds):
    run()
    posts = {language: snapshot(language) for language in ('es', 'en')}
    feeds.served[FEED_ES] = feeds.served[FEED_EN] = httpx2.ConnectError('down')
    (knowledge.directory / 'a.md').write_text(FIXTURE.replace('Uno.', 'Uno!'), encoding='utf-8')

    output = run()

    assert {language: snapshot(language) for language in ('es', 'en')} == posts
    assert 'changed\ta/one\n' in output
    assert 'added 0, changed 1, removed 0, unchanged 5' in output


@pytest.mark.django_db
def test_a_feed_failing_on_the_first_run_indexes_no_post_of_its_language(knowledge, feeds):
    feeds.served[FEED_EN] = 500

    run()

    assert set(post_rows()) == {'blog/es/uno', 'blog/es/dos'}


@pytest.mark.django_db
def test_an_empty_feed_url_removes_that_languages_posts(knowledge, feeds, settings):
    run()
    settings.BLOG_FEED_URL_EN = ''

    output = run()

    assert set(post_rows()) == {'blog/es/uno', 'blog/es/dos'}
    assert 'removed\tblog/en/one\nremoved\tblog/en/two\n' in output
    assert FEED_EN not in feeds.requests[-1:]


@pytest.mark.django_db
def test_a_failed_embedding_writes_no_post_either(knowledge, feeds):
    knowledge.error = EmbeddingError('Voyage AI answered HTTP 503')

    with pytest.raises(CommandError, match='nothing was written'):
        run()
    assert not KnowledgeChunk.objects.exists()


@pytest.mark.django_db
def test_quiet_prints_nothing_and_logs_one_json_line(knowledge, feeds, caplog):
    caplog.set_level(logging.INFO)
    feeds.served[FEED_EN] = 503

    output = run('--quiet')

    assert output == ''
    lines = [record for record in caplog.records if getattr(record, 'event', None) == 'knowledge_ingested']
    assert len(lines) == 1
    line = json.loads(JsonFormatter().format(lines[0]))
    assert {key: line[key] for key in ('added', 'changed', 'removed', 'unchanged', 'tokens')} == {
        'added': 4,
        'changed': 0,
        'removed': 0,
        'unchanged': 0,
        'tokens': 28,
    }
    assert line['embedding_model'] == 'voyage-4'
    assert line['index_version'] == stored_index_version()
    assert line['feeds_failed'] == ['en']
    # Story 20.2: the first run changed the index, so the answer cache was emptied (here, of nothing)
    assert line['answers_cleared'] == 0


@pytest.mark.django_db
def test_a_post_id_clashing_with_a_file_chunk_fails_the_run(knowledge, feeds):
    (knowledge.directory / 'blog.md').write_text(
        '---\nindexed: true\nlanguage: es\n---\n# Blog\n\n## EN\n\n### One\n\nText.\n', encoding='utf-8'
    )

    with pytest.raises(CommandError, match='two chunks have the id "blog/en/one"'):
        run()
    assert not KnowledgeChunk.objects.exists()


def test_a_post_id_clashing_with_a_file_chunk_fails_the_dry_run(offline, knowledge, feeds):
    (knowledge.directory / 'blog.md').write_text(
        '---\nindexed: true\nlanguage: es\n---\n# Blog\n\n## EN\n\n### One\n\nText.\n', encoding='utf-8'
    )

    with pytest.raises(CommandError, match='two chunks have the id "blog/en/one"'):
        run('--dry-run')


def test_the_dry_run_lists_the_posts_after_the_files_offline(offline, knowledge, feeds):
    output = run('--dry-run')

    lines = output.strip().split('\n')
    assert lines[:3] == [
        'a/one\tOne\tes\t3',
        'a/two\tTwo\tes\t3',
        'Total: 2 chunks from 1 files (es 2), about 6 tokens (estimated)',
    ]
    es = parse(feeds.served[FEED_ES], 'es', FEED_ES)
    en = parse(feeds.served[FEED_EN], 'en', FEED_EN)
    assert lines[3:] == [
        *(f'{c.id}\t{c.title}\t{c.language}\t{c.tokens}' for c in es),
        f'Blog es: 2 posts from {FEED_ES}, about {sum(c.tokens for c in es)} tokens (estimated)',
        *(f'{c.id}\t{c.title}\t{c.language}\t{c.tokens}' for c in en),
        f'Blog en: 2 posts from {FEED_EN}, about {sum(c.tokens for c in en)} tokens (estimated)',
    ]


def test_the_dry_run_notes_a_failed_feed_and_still_succeeds(offline, knowledge, feeds, caplog):
    feeds.served[FEED_ES] = httpx2.ReadTimeout('slow')

    output = run('--dry-run')

    assert 'Blog es: the feed failed (timeout); a run would keep the posts already indexed\n' in output
    assert 'Blog en: 2 posts from' in output
    assert [record.error_kind for record in caplog.records if getattr(record, 'event', None) == 'blog_feed_failed'] == [
        'timeout'
    ]


def test_the_feed_client_has_the_configured_timeout(settings):
    settings.BLOG_FEED_TIMEOUT_SECONDS = 7

    client = ingest_knowledge.build_feed_client()

    assert client.timeout == httpx2.Timeout(7)


def test_the_feeds_default_to_the_blogs_rss_feeds():
    from config import settings as module

    assert module.BLOG_FEED_URL_ES == FEED_ES
    assert module.BLOG_FEED_URL_EN == FEED_EN
    assert module.BLOG_FEED_TIMEOUT_SECONDS == 5


@pytest.mark.django_db
def test_a_retrieved_post_carries_its_link_as_the_sections_url(knowledge, feeds, tmp_path):
    run()
    post = KnowledgeChunk.objects.get(id='blog/en/two')
    log = tmp_path / 'log.md'
    log.write_text('---\nindexed: false\n---\n# Log\n\nThe core.\n', encoding='utf-8')
    adapter = PgvectorKnowledge(knowledge, k=1, path=log, model='voyage-4')
    # The fake embeds equal texts to equal vectors: a query embedded as the post's own input finds it first
    knowledge.embed_query = lambda text: (knowledge.vector(embedding_input(post)), DEFAULT_USAGE)

    result = adapter.knowledge_for('What has he written?', ())

    assert result.sections == (Section(id='blog/en/two', title='Two', url='https://nestorbracho.com/en/post/two'),)


@pytest.mark.django_db
def test_a_run_that_changes_the_index_empties_the_answer_cache_and_leaves_the_embeddings(knowledge):
    # Story 20.2 (FR117, AD-50): an answer stored from the old index is never served
    store = CacheStore()
    run()
    store.set('answer:old', {'answer': 'Old.'}, 60)
    store.set('embedding:kept', b'\x00', 60)

    unchanged = run()

    assert 'The index changed' not in unchanged
    assert store.get('answer:old') == {'answer': 'Old.'}
    (knowledge.directory / 'a.md').write_text(FIXTURE.replace('Uno.', 'Uno!'), encoding='utf-8')

    changed = run()

    assert 'The index changed: 1 cached answers removed\n' in changed
    assert store.get('answer:old') is None
    assert store.get('embedding:kept') == b'\x00'
