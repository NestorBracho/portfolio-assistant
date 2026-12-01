"""Story 6.1: the `pgvector_knowledge` adapter gives the core, then the sections nearest the question."""

import inspect
import math

import pytest
from django.conf import settings

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.adapters.pgvector_knowledge import PgvectorKnowledge, query_text, render
from assistant.core.ports import Exchange, KnowledgeSource, Section
from assistant.persistence import knowledge_search
from assistant.persistence.ingestion import stored_index_version
from assistant.persistence.knowledge_search import Hit
from assistant.persistence.models import KnowledgeChunk
from assistant.prompts.versions import read_log
from tests.fakes import FakeEmbeddings

pytestmark = pytest.mark.django_db

QUESTION = '¿Qué hizo en Acme?'
HISTORY = (Exchange(question='¿Quién es Nestor?', answer='Un ingeniero.'), Exchange(question='¿Y antes?', answer='…'))


@pytest.fixture
def embedder():
    return FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS)


@pytest.fixture
def core(tmp_path):
    path = tmp_path / 'log.md'
    path.write_text('\n# The core\n\nNestor builds things.\n\n', encoding='utf-8')
    return path


def add(chunk_id, vector, title=None, url='/es/a/', text=None):
    KnowledgeChunk.objects.create(
        id=chunk_id,
        file='a.md',
        title=title or f'Title {chunk_id}',
        language='es',
        url=url,
        text=text or f'Text of {chunk_id}.',
        content_hash=f'hash-{chunk_id}',
        embedding_model='fake-embedding-model',
        embedding=vector,
    )


def index_near(embedder, query, count):
    """`count` chunks whose cosine distance to `query`'s vector grows with their number; ids sort against rank."""
    target = embedder.vector(query)
    norm = math.sqrt(sum(value * value for value in target))
    unit_target = [value / norm for value in target]
    # A unit vector orthogonal to the query's: the first axis minus its projection on the query
    away = [(1.0 if i == 0 else 0.0) - unit_target[0] * value for i, value in enumerate(unit_target)]
    away_norm = math.sqrt(sum(value * value for value in away))
    away = [value / away_norm for value in away]
    for rank in range(count):
        angle = (rank + 1) * 0.1
        vector = [math.cos(angle) * t + math.sin(angle) * a for t, a in zip(unit_target, away, strict=True)]
        add(f'z/{count - rank}', vector)
    return [f'z/{count - rank}' for rank in range(count)]


def test_the_adapter_satisfies_the_port(embedder, core):
    assert isinstance(PgvectorKnowledge(embedder, 5, core), KnowledgeSource)


def test_a_first_question_gets_the_core_then_k_chunks_by_rank(embedder, core):
    ranked = index_near(embedder, QUESTION, 7)

    knowledge = PgvectorKnowledge(embedder, 5, core).knowledge_for(QUESTION, ())

    assert embedder.calls == [('query', [QUESTION])]
    assert knowledge.source_ids == (SOURCE_ID, *ranked[:5])
    blocks = knowledge.text.split('\n\n<section ')
    assert blocks[0] == '\n# The core\n\nNestor builds things.'
    assert [block.split('"')[1] for block in blocks[1:]] == ranked[:5]
    assert knowledge.usages == (embedder.embed_query(QUESTION)[1],)
    assert knowledge.index_version == stored_index_version()
    assert knowledge.index_version is not None
    assert [section.id for section in knowledge.sections] == ranked[:5]


def test_a_follow_up_embeds_the_previous_question_then_the_question(embedder, core):
    PgvectorKnowledge(embedder, 5, core).knowledge_for(QUESTION, HISTORY)

    assert embedder.calls == [('query', [f'¿Y antes?\n{QUESTION}'])]
    assert query_text(QUESTION, HISTORY) == f'¿Y antes?\n{QUESTION}'
    assert query_text(QUESTION, ()) == QUESTION


def test_k_and_the_query_vector_reach_the_search(embedder, core):
    calls = []

    def search(vector, k):
        calls.append((vector, k))
        return []

    PgvectorKnowledge(embedder, 3, core, search=search).knowledge_for(QUESTION, ())

    assert calls == [(embedder.vector(QUESTION), 3)]


def test_the_adapter_uses_the_one_search_function():
    search = inspect.signature(PgvectorKnowledge.__init__).parameters['search'].default
    assert search is knowledge_search.search


def test_sections_carry_titles_and_urls_and_an_empty_url_is_none(embedder, core):
    vector = embedder.vector(QUESTION)
    add('cv/experiencia', vector, title='CV › Experiencia', url='/es/cv/')
    add('cv/idiomas', [-value for value in vector], title='CV › Idiomas', url='')

    knowledge = PgvectorKnowledge(embedder, 2, core).knowledge_for(QUESTION, ())

    assert knowledge.sections == (
        Section(id='cv/experiencia', title='CV › Experiencia', url='/es/cv/'),
        Section(id='cv/idiomas', title='CV › Idiomas', url=None),
    )


def test_a_section_renders_with_its_id_and_escaped_title_after_a_blank_line():
    hit = Hit(id='a/"x"', title='Tom & <Jerry>', url='', language='es', text='Body.', similarity=1.0)

    assert (
        render('Core.', [hit])
        == 'Core.\n\n<section id="a/&quot;x&quot;" title="Tom &amp; &lt;Jerry&gt;">\nBody.\n</section>'
    )


def test_an_empty_index_gives_the_core_alone_with_the_usage(embedder, core):
    knowledge = PgvectorKnowledge(embedder, 5, core).knowledge_for(QUESTION, ())

    assert knowledge.text == read_log(core)
    assert knowledge.source_ids == (SOURCE_ID,)
    assert knowledge.index_version is None
    assert knowledge.sections == ()
    assert len(knowledge.usages) == 1
    assert knowledge.usages[0].stop_reason == 'embedding'


def test_no_embedder_gives_the_core_alone_without_usage_or_index(core, embedder):
    index_near(embedder, QUESTION, 3)

    knowledge = PgvectorKnowledge(None, 5, core).knowledge_for(QUESTION, HISTORY)

    assert knowledge.text == read_log(core) == '\n# The core\n\nNestor builds things.\n\n'
    assert (knowledge.source_ids, knowledge.usages, knowledge.index_version, knowledge.sections) == (
        (SOURCE_ID,),
        (),
        None,
        (),
    )


def test_an_embedding_error_propagates(embedder, core):
    embedder.error = TimeoutError('slow')

    with pytest.raises(TimeoutError):
        PgvectorKnowledge(embedder, 5, core).knowledge_for(QUESTION, ())


def test_an_index_version_error_raises_before_the_embedding_is_paid(embedder, core):
    def mixed_models():
        raise ValueError('the index holds rows embedded with several models')

    with pytest.raises(ValueError, match='several models'):
        PgvectorKnowledge(embedder, 5, core, index_version=mixed_models).knowledge_for(QUESTION, ())
    assert embedder.calls == []


def test_sections_follow_the_core_without_its_trailing_blank_lines():
    hit = Hit(id='a/b', title='T', url='', language='es', text='Body.', similarity=1.0)

    assert render('Core.\n\n\n', [hit]) == 'Core.\n\n<section id="a/b" title="T">\nBody.\n</section>'
    assert render('Core.\n\n\n', []) == 'Core.\n\n\n'


def test_a_search_error_propagates(embedder, core):
    def search(vector, k):
        raise RuntimeError('the database is gone')

    with pytest.raises(RuntimeError):
        PgvectorKnowledge(embedder, 5, core, search=search).knowledge_for(QUESTION, ())


def test_the_index_version_is_read_on_every_turn(embedder, core):
    adapter = PgvectorKnowledge(embedder, 5, core)
    assert adapter.knowledge_for(QUESTION, ()).index_version is None

    add('late/chunk', embedder.vector(QUESTION))

    assert adapter.knowledge_for(QUESTION, ()).index_version == stored_index_version() is not None


def test_the_default_core_is_the_log(embedder):
    assert PgvectorKnowledge(None, 5).knowledge_for(QUESTION, ()).text == read_log()


def test_a_missing_core_fails_at_construction(tmp_path):
    with pytest.raises(FileNotFoundError, match='missing.md'):
        PgvectorKnowledge(None, 5, tmp_path / 'missing.md')


def test_a_blank_core_fails_at_construction(tmp_path):
    path = tmp_path / 'blank.md'
    path.write_text('  \n', encoding='utf-8')
    with pytest.raises(ValueError, match='blank.md'):
        PgvectorKnowledge(None, 5, path)


def test_k_below_one_is_refused(core):
    with pytest.raises(ValueError, match='k must be at least 1'):
        PgvectorKnowledge(None, 0, core)
