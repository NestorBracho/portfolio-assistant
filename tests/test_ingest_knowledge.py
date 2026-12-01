"""Story 5.1: `ingest_knowledge --dry-run` lists the chunks offline, with no database query and no provider call."""

import io
import socket

import pytest
from django.core.management import CommandError, call_command
from django.db import connections

from assistant.persistence import knowledge_files
from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.management.commands import ingest_knowledge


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


def test_without_dry_run_it_says_the_ingestion_arrives_in_story_5_2(offline):
    with pytest.raises(CommandError, match='story 5.2'):
        run()


def test_the_command_reads_the_repository_knowledge_directory():
    assert ingest_knowledge.KNOWLEDGE_DIR == knowledge_files.KNOWLEDGE_DIR
    assert (knowledge_files.KNOWLEDGE_DIR / 'log.md').exists()
