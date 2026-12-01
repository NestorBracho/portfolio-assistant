"""Stories 5.1 and 5.2: `ingest_knowledge --dry-run` lists the chunks offline, with no database query and no provider
call; without it, the command embeds only what changed, with the fake embeddings client."""

import io
import socket

import pytest
from django.core.management import CommandError, call_command
from django.db import connections

from assistant.persistence import knowledge_files
from assistant.persistence.ingestion import index_version
from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.management.commands import ingest_knowledge
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.voyage_embeddings import EmbeddingError
from tests.fakes import FakeEmbeddings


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
