"""Story 5.2: `sync` embeds only what is new or changed, in one transaction, and computes the index version."""

import dataclasses

import pytest

from assistant.core.chunking import Chunk, content_hash, estimate_tokens
from assistant.persistence.ingestion import embedding_input, index_version, sync
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.voyage_embeddings import EmbeddingError
from tests.fakes import FakeEmbeddings

MODEL = 'voyage-4'

pytestmark = pytest.mark.django_db


def make_chunk(chunk_id, text='Some text.', title=None, url=None, language='es', source='a.md'):
    title = title or chunk_id
    return Chunk(
        id=chunk_id,
        source=source,
        title=title,
        language=language,
        url=url,
        text=text,
        hash=content_hash(title, text),
        tokens=estimate_tokens(f'{title}\n\n{text}'),
    )


def edited(chunk, **changes):
    chunk = dataclasses.replace(chunk, **changes)
    return dataclasses.replace(chunk, hash=content_hash(chunk.title, chunk.text))


CHUNKS = [make_chunk('a/one', 'Uno.'), make_chunk('a/two', 'Dos.', url='/es/cv/'), make_chunk('a/en', 'Hi.')]


def stamps():
    return dict(KnowledgeChunk.objects.values_list('id', 'updated_at'))


def test_the_first_run_embeds_every_chunk_as_documents():
    fake = FakeEmbeddings()

    report = sync(CHUNKS, fake, MODEL)

    assert report.added == ('a/one', 'a/two', 'a/en')
    assert (report.changed, report.removed, report.unchanged) == ((), (), ())
    assert report.tokens == 21
    assert report.index_version == index_version(CHUNKS, MODEL)
    assert fake.calls == [('document', [embedding_input(chunk) for chunk in CHUNKS])]
    row = KnowledgeChunk.objects.get(id='a/two')
    assert (row.file, row.title, row.language, row.url, row.text) == ('a.md', 'a/two', 'es', '/es/cv/', 'Dos.')
    assert (row.content_hash, row.embedding_model) == (CHUNKS[1].hash, MODEL)
    assert list(row.embedding) == fake.vector('a/two\n\nDos.')
    assert KnowledgeChunk.objects.get(id='a/one').url == ''


def test_a_second_run_with_nothing_changed_calls_no_provider_and_writes_no_row():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    before = stamps()
    fake = FakeEmbeddings()

    report = sync(CHUNKS, fake, MODEL)

    assert fake.calls == []
    assert stamps() == before
    assert report.unchanged == ('a/one', 'a/two', 'a/en')
    assert (report.added, report.changed, report.removed, report.tokens) == ((), (), (), 0)


def test_an_edited_section_alone_is_embedded_again():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    before = stamps()
    chunks = [CHUNKS[0], edited(CHUNKS[1], text='Dos, editado.'), CHUNKS[2]]
    fake = FakeEmbeddings()

    report = sync(chunks, fake, MODEL)

    assert fake.calls == [('document', ['a/two\n\nDos, editado.'])]
    assert report.changed == ('a/two',)
    assert report.unchanged == ('a/one', 'a/en')
    row = KnowledgeChunk.objects.get(id='a/two')
    assert (row.text, row.content_hash) == ('Dos, editado.', chunks[1].hash)
    assert list(row.embedding) == fake.vector('a/two\n\nDos, editado.')
    after = stamps()
    assert after['a/two'] > before['a/two']
    assert (after['a/one'], after['a/en']) == (before['a/one'], before['a/en'])


@pytest.mark.parametrize(
    'changes', [{'url': '/en/cv/'}, {'language': 'en'}, {'source': 'b.md'}], ids=['url', 'language', 'file']
)
def test_a_metadata_change_updates_the_row_without_embedding(changes):
    first = FakeEmbeddings()
    sync(CHUNKS, first, MODEL)
    chunks = [CHUNKS[0], dataclasses.replace(CHUNKS[1], **changes), CHUNKS[2]]
    fake = FakeEmbeddings()

    report = sync(chunks, fake, MODEL)

    assert fake.calls == []
    assert (report.changed, report.tokens) == (('a/two',), 0)
    row = KnowledgeChunk.objects.get(id='a/two')
    assert (row.url, row.language, row.file) == (chunks[1].url, chunks[1].language, chunks[1].source)
    assert list(row.embedding) == first.vector('a/two\n\nDos.')


def test_a_new_model_embeds_every_chunk_again():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    fake = FakeEmbeddings()

    report = sync(CHUNKS, fake, 'voyage-4-large')

    assert fake.calls == [('document', [embedding_input(chunk) for chunk in CHUNKS])]
    assert report.changed == ('a/one', 'a/two', 'a/en')
    assert set(KnowledgeChunk.objects.values_list('embedding_model', flat=True)) == {'voyage-4-large'}
    assert report.index_version != index_version(CHUNKS, MODEL)


def test_a_removed_section_deletes_its_row():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    fake = FakeEmbeddings()

    report = sync(CHUNKS[:2], fake, MODEL)

    assert fake.calls == []
    assert report.removed == ('a/en',)
    assert set(KnowledgeChunk.objects.values_list('id', flat=True)) == {'a/one', 'a/two'}


def test_a_failed_embedding_writes_nothing():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    rows = list(KnowledgeChunk.objects.order_by('id').values())
    fake = FakeEmbeddings()
    fake.error = EmbeddingError('Voyage AI answered HTTP 500: boom')
    chunks = [edited(CHUNKS[0], text='Changed.'), dataclasses.replace(CHUNKS[1], url='/x/'), make_chunk('a/new')]

    with pytest.raises(EmbeddingError, match='HTTP 500'):
        sync(chunks, fake, MODEL)

    assert list(KnowledgeChunk.objects.order_by('id').values()) == rows


def test_an_embedder_returning_too_few_vectors_writes_nothing():
    sync(CHUNKS, FakeEmbeddings(), MODEL)
    rows = list(KnowledgeChunk.objects.order_by('id').values())

    class ShortEmbeddings(FakeEmbeddings):
        def embed_documents(self, texts):
            vectors, usage = super().embed_documents(texts)
            return vectors[:-1], usage

    chunks = [edited(CHUNKS[0], text='Changed.'), CHUNKS[1], CHUNKS[2], make_chunk('a/new')]

    with pytest.raises(EmbeddingError, match='1 vectors for 2 texts'):
        sync(chunks, ShortEmbeddings(), MODEL)

    assert list(KnowledgeChunk.objects.order_by('id').values()) == rows


def test_the_index_version_depends_on_ids_hashes_and_model_only():
    version = index_version(CHUNKS, MODEL)

    assert len(version) == 64
    assert index_version(list(reversed(CHUNKS)), MODEL) == version
    assert index_version([CHUNKS[0], dataclasses.replace(CHUNKS[1], url='/x/'), CHUNKS[2]], MODEL) == version
    assert index_version([CHUNKS[0], edited(CHUNKS[1], text='Other.'), CHUNKS[2]], MODEL) != version
    assert index_version(CHUNKS[:2], MODEL) != version
    assert index_version(CHUNKS, 'voyage-4-lite') != version
