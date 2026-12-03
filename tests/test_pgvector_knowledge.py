"""Stories 6.1 and 6.2: the `pgvector_knowledge` adapter gives the core, then the sections nearest the question, and
the core alone, degraded with a kind, when retrieval fails."""

import inspect
import logging
import math

import pytest
from django.conf import settings

from assistant.adapters.file_knowledge import SOURCE_ID
from assistant.adapters.pgvector_knowledge import PgvectorKnowledge, query_text, render
from assistant.core.ports import Exchange, KnowledgeSource, Section
from assistant.persistence import knowledge_search
from assistant.persistence.ingestion import StoredIndex, stored_index, stored_index_version
from assistant.persistence.knowledge_search import Hit
from assistant.persistence.models import KnowledgeChunk
from assistant.persistence.voyage_embeddings import EmbeddingError
from assistant.prompts.versions import read_log
from tests.fakes import FakeEmbeddings

pytestmark = pytest.mark.django_db

MODEL = 'fake-embedding-model'
LOGGER = 'assistant.adapters.pgvector_knowledge'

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


def add(chunk_id, vector, title=None, url='/es/a/', text=None, model=MODEL):
    KnowledgeChunk.objects.create(
        id=chunk_id,
        file='a.md',
        title=title or f'Title {chunk_id}',
        language='es',
        url=url,
        text=text or f'Text of {chunk_id}.',
        content_hash=f'hash-{chunk_id}',
        embedding_model=model,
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
    assert isinstance(PgvectorKnowledge(embedder, 5, core, model=MODEL), KnowledgeSource)


def test_a_first_question_gets_the_core_then_k_chunks_by_rank(embedder, core):
    ranked = index_near(embedder, QUESTION, 7)

    knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert embedder.calls == [('query', [QUESTION])]
    assert knowledge.source_ids == (SOURCE_ID, *ranked[:5])
    blocks = knowledge.text.split('\n\n<section ')
    assert blocks[0] == '\n# The core\n\nNestor builds things.'
    assert [block.split('"')[1] for block in blocks[1:]] == ranked[:5]
    assert knowledge.usages == (embedder.embed_query(QUESTION)[1],)
    assert knowledge.index_version == stored_index_version()
    assert knowledge.index_version is not None
    assert [section.id for section in knowledge.sections] == ranked[:5]
    assert (knowledge.degraded, knowledge.degraded_kind) == (False, None)


def test_a_follow_up_embeds_the_previous_question_then_the_question(embedder, core):
    index_near(embedder, QUESTION, 1)
    PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, HISTORY)

    assert embedder.calls == [('query', [f'¿Y antes?\n{QUESTION}'])]
    assert query_text(QUESTION, HISTORY) == f'¿Y antes?\n{QUESTION}'
    assert query_text(QUESTION, ()) == QUESTION


def test_a_page_title_is_embedded_first(embedder, core):
    index_near(embedder, QUESTION, 1)
    adapter = PgvectorKnowledge(embedder, 5, core, model=MODEL)

    adapter.knowledge_for(QUESTION, HISTORY, page_title='Rebuilding a WMS')
    adapter.knowledge_for(QUESTION, (), page_title='Rebuilding a WMS')
    adapter.knowledge_for(QUESTION, (), page_title=None)

    assert embedder.calls == [
        ('query', [f'Rebuilding a WMS\n¿Y antes?\n{QUESTION}']),
        ('query', [f'Rebuilding a WMS\n{QUESTION}']),
        ('query', [QUESTION]),
    ]
    assert query_text(QUESTION, HISTORY, None) == query_text(QUESTION, HISTORY)
    assert query_text(QUESTION, HISTORY, '') == query_text(QUESTION, HISTORY)


def test_k_and_the_query_vector_reach_the_search(embedder, core):
    calls = []

    def search(vector, k):
        calls.append((vector, k))
        return []

    index_near(embedder, QUESTION, 1)
    PgvectorKnowledge(embedder, 3, core, search=search, model=MODEL).knowledge_for(QUESTION, ())

    assert calls == [(embedder.vector(QUESTION), 3)]


def test_the_adapter_uses_the_one_search_function_and_reads_the_stored_index():
    parameters = inspect.signature(PgvectorKnowledge.__init__).parameters
    assert parameters['search'].default is knowledge_search.search
    assert parameters['index'].default is stored_index


def test_sections_carry_titles_and_urls_and_an_empty_url_is_none(embedder, core):
    vector = embedder.vector(QUESTION)
    add('cv/experiencia', vector, title='CV › Experiencia', url='/es/cv/')
    add('cv/idiomas', [-value for value in vector], title='CV › Idiomas', url='')

    knowledge = PgvectorKnowledge(embedder, 2, core, model=MODEL).knowledge_for(QUESTION, ())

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


def test_an_empty_index_degrades_to_the_core_without_spending(embedder, core, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert embedder.calls == []
    assert knowledge.text == read_log(core)
    assert (knowledge.source_ids, knowledge.usages, knowledge.index_version, knowledge.sections) == (
        (SOURCE_ID,),
        (),
        None,
        (),
    )
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, 'empty_index')
    assert degraded_kinds(caplog) == ['empty_index']


def test_no_embedder_degrades_every_turn_to_the_core_as_no_key(core, embedder):
    index_near(embedder, QUESTION, 3)

    knowledge = PgvectorKnowledge(None, 5, core, model=MODEL).knowledge_for(QUESTION, HISTORY)

    assert knowledge.text == read_log(core) == '\n# The core\n\nNestor builds things.\n\n'
    assert (knowledge.source_ids, knowledge.usages, knowledge.index_version, knowledge.sections) == (
        (SOURCE_ID,),
        (),
        None,
        (),
    )
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, 'no_key')


def test_no_embedder_is_logged_once_at_construction_and_never_per_turn(core, caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        adapter = PgvectorKnowledge(None, 5, core, model=MODEL)
        adapter.knowledge_for(QUESTION, ())
        adapter.knowledge_for(QUESTION, HISTORY)

    records = [record for record in caplog.records if record.name == LOGGER]
    assert [(record.event, record.error_kind) for record in records] == [('retrieval_off', 'no_key')]
    assert records[0].levelno == logging.WARNING


def test_an_embedder_logs_nothing_at_construction(embedder, core, caplog):
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        PgvectorKnowledge(embedder, 5, core, model=MODEL)

    assert [record for record in caplog.records if record.name == LOGGER] == []


@pytest.mark.parametrize(
    'error', [EmbeddingError('timed out'), TimeoutError('slow'), ValueError('bad body')], ids=lambda e: type(e).__name__
)
def test_an_embedding_error_degrades_to_the_core_with_the_index_version(embedder, core, caplog, error):
    index_near(embedder, QUESTION, 3)
    embedder.error = error

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, HISTORY)

    assert knowledge.text == read_log(core)
    assert (knowledge.source_ids, knowledge.usages, knowledge.sections) == ((SOURCE_ID,), (), ())
    assert knowledge.index_version == stored_index_version() is not None
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, type(error).__name__)
    assert degraded_kinds(caplog) == [type(error).__name__]


def test_an_unreadable_index_degrades_before_the_embedding_is_paid(embedder, core, caplog):
    def mixed_models():
        raise ValueError('the index holds rows embedded with several models')

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL, index=mixed_models).knowledge_for(QUESTION, ())

    assert embedder.calls == []
    assert (knowledge.text, knowledge.source_ids, knowledge.usages) == (read_log(core), (SOURCE_ID,), ())
    assert knowledge.index_version is None
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, 'ValueError')
    assert degraded_kinds(caplog) == ['ValueError']


def test_an_index_with_mixed_models_in_the_database_degrades(embedder, core):
    add('a/one', embedder.vector('x'))
    add('a/two', embedder.vector('y'), model='voyage-3')

    knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert embedder.calls == []
    assert (knowledge.degraded, knowledge.degraded_kind, knowledge.index_version) == (True, 'ValueError', None)


def test_an_index_embedded_with_another_model_degrades_naming_its_version(embedder, core, caplog):
    add('a/one', embedder.vector(QUESTION), model='voyage-3')

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert embedder.calls == []
    assert (knowledge.text, knowledge.source_ids, knowledge.usages) == (read_log(core), (SOURCE_ID,), ())
    assert knowledge.index_version == stored_index_version() is not None
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, 'model_mismatch')
    assert degraded_kinds(caplog) == ['model_mismatch']


def test_sections_follow_the_core_without_its_trailing_blank_lines():
    hit = Hit(id='a/b', title='T', url='', language='es', text='Body.', similarity=1.0)

    assert render('Core.\n\n\n', [hit]) == 'Core.\n\n<section id="a/b" title="T">\nBody.\n</section>'
    assert render('Core.\n\n\n', []) == 'Core.\n\n\n'


def test_a_search_error_degrades_keeping_the_embedding_usage(embedder, core, caplog):
    def search(vector, k):
        raise RuntimeError('the database is gone')

    def index():
        return StoredIndex(version='v' * 64, model=MODEL)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL, search=search, index=index).knowledge_for(
            QUESTION, ()
        )

    assert embedder.calls == [('query', [QUESTION])]
    assert (knowledge.text, knowledge.source_ids, knowledge.sections) == (read_log(core), (SOURCE_ID,), ())
    assert knowledge.usages == (embedder.embed_query(QUESTION)[1],)
    assert knowledge.index_version == 'v' * 64
    assert (knowledge.degraded, knowledge.degraded_kind) == (True, 'RuntimeError')
    assert degraded_kinds(caplog) == ['RuntimeError']


def test_degraded_log_lines_carry_the_kind_and_never_the_question_or_the_error(embedder, core, caplog):
    index_near(embedder, QUESTION, 2)
    embedder.error = EmbeddingError(f'Voyage refused: {QUESTION}')

    with caplog.at_level(logging.DEBUG):
        PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, HISTORY)

    [record] = [record for record in caplog.records if record.name == LOGGER]
    assert (record.levelno, record.event, record.error_kind) == (
        logging.WARNING,
        'knowledge_degraded',
        'EmbeddingError',
    )
    assert record.exc_info is None
    for text in (QUESTION, HISTORY[-1].question, 'Voyage refused'):
        assert text not in caplog.text
        assert text not in record.getMessage()


def test_a_healthy_turn_logs_nothing(embedder, core, caplog):
    index_near(embedder, QUESTION, 2)

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert not knowledge.degraded
    assert [record for record in caplog.records if record.name == LOGGER] == []


def degraded_kinds(caplog):
    return [record.error_kind for record in caplog.records if getattr(record, 'event', None) == 'knowledge_degraded']


def test_the_index_version_is_read_on_every_turn(embedder, core):
    adapter = PgvectorKnowledge(embedder, 5, core, model=MODEL)
    first = adapter.knowledge_for(QUESTION, ())
    assert first.index_version is None
    assert (first.degraded, first.degraded_kind) == (True, 'empty_index')

    add('late/chunk', embedder.vector(QUESTION))

    later = adapter.knowledge_for(QUESTION, ())
    assert later.index_version == stored_index_version() is not None
    assert (later.degraded, later.degraded_kind) == (False, None)


def test_a_long_exception_name_is_clipped_to_the_kind_column(embedder, core):
    long_error = type('E' * 100, (Exception,), {})
    embedder.error = long_error('boom')
    index_near(embedder, QUESTION, 1)

    knowledge = PgvectorKnowledge(embedder, 5, core, model=MODEL).knowledge_for(QUESTION, ())

    assert knowledge.degraded_kind == 'E' * 64


def test_the_default_core_is_the_log(embedder):
    assert PgvectorKnowledge(None, 5, model=MODEL).knowledge_for(QUESTION, ()).text == read_log()


@pytest.mark.parametrize('with_embedder', [False, True])
def test_a_missing_core_fails_at_construction(tmp_path, embedder, with_embedder):
    with pytest.raises(FileNotFoundError, match='missing.md'):
        PgvectorKnowledge(embedder if with_embedder else None, 5, tmp_path / 'missing.md', model=MODEL)


def test_a_blank_core_fails_at_construction(tmp_path):
    path = tmp_path / 'blank.md'
    path.write_text('  \n', encoding='utf-8')
    with pytest.raises(ValueError, match='blank.md'):
        PgvectorKnowledge(None, 5, path, model=MODEL)


def test_k_below_one_is_refused(core):
    with pytest.raises(ValueError, match='k must be at least 1'):
        PgvectorKnowledge(None, 0, core, model=MODEL)
