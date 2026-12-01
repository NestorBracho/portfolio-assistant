"""Story 5.3: `evaluate_retrieval` on a fixture index with the fake embeddings client: it prints recall@k and MRR for
k = 3, 5, 8, the unanswerable cases' top similarity, the index version and the date, and writes nothing."""

import io
import math
from dataclasses import dataclass
from datetime import date

import pytest
from django.conf import settings as django_settings
from django.core.management import CommandError, call_command

from assistant.adapters import anthropic_model
from assistant.persistence.ingestion import StoredIndex, index_version, stored_index, stored_index_version
from assistant.persistence.management.commands import evaluate_retrieval
from assistant.persistence.models import Conversation, KnowledgeChunk, Message
from assistant.persistence.retrieval_set import RETRIEVAL_SET
from assistant.persistence.voyage_embeddings import EmbeddingError
from tests.fakes import FakeEmbeddings

MODEL = 'voyage-4'

CASES = """
cases:
  - id: es-uno
    question: "¿Uno?"
    language: es
    expected: [a/c0]
  - id: en-middle
    question: "Middle?"
    language: en
    expected: [a/c6]
  - id: en-miss
    question: "Miss?"
    language: en
    expected: [a/c9]
  - id: en-none
    question: "Nothing?"
    language: en
    expected: []
    category: off-topic
"""

# Chunk a/ci is the unit vector on axis i. "Middle?" and "Miss?" weigh a/c1 to a/c9 by 9 down to 1, so they rank
# them in that order: a/c6 sixth, a/c9 ninth (outside the top 8), and a/c0, weighed 0, last
WEIGHTS = {i: 10 - i for i in range(1, 10)}
TOP_OF_RANKED = 9 / math.sqrt(sum(w * w for w in WEIGHTS.values()))


def axes(weights):
    vector = [0.0] * django_settings.EMBEDDING_DIMENSIONS
    for axis, weight in weights.items():
        vector[axis] = float(weight)
    return vector


QUERY_VECTORS = {
    '¿Uno?': axes({0: 1}),
    'Middle?': axes(WEIGHTS),
    'Miss?': axes(WEIGHTS),
    # Half on a/c0, half on an axis no chunk holds
    'Nothing?': axes({0: 1, 20: 1}),
}


class MappedEmbeddings(FakeEmbeddings):
    """The fake, with chosen vectors for the fixture's questions."""

    def vector(self, text):
        return QUERY_VECTORS[text] if text in QUERY_VECTORS else super().vector(text)


def run():
    out = io.StringIO()
    call_command('evaluate_retrieval', stdout=out)
    return out.getvalue()


@pytest.fixture
def fake(tmp_path, monkeypatch, settings):
    """A four-case retrieval set, a key, the model and the fake client in place of Voyage."""
    path = tmp_path / 'retrieval.yaml'
    path.write_text(CASES, encoding='utf-8')
    monkeypatch.setattr(evaluate_retrieval, 'RETRIEVAL_SET', path)
    monkeypatch.setattr(evaluate_retrieval, 'utc_today', lambda: date(2026, 12, 1))
    settings.VOYAGE_API_KEY = 'test-key'
    settings.EMBEDDING_MODEL = MODEL
    embeddings = MappedEmbeddings(model=MODEL)
    monkeypatch.setattr(evaluate_retrieval, 'build_embedder', lambda: embeddings)
    embeddings.path = path
    return embeddings


def add(chunk_id, vector, model=MODEL):
    KnowledgeChunk.objects.create(
        id=chunk_id,
        file='a.md',
        title=chunk_id,
        language='es',
        text=f'Text of {chunk_id}.',
        content_hash=f'hash-{chunk_id}',
        embedding_model=model,
        embedding=vector,
    )


CHUNK_IDS = [f'a/c{i}' for i in range(10)]


@pytest.fixture
def index(fake):
    for i, chunk_id in enumerate(CHUNK_IDS):
        add(chunk_id, axes({i: 1}))


def snapshot():
    return (
        list(KnowledgeChunk.objects.order_by('id').values()),
        Conversation.objects.count(),
        Message.objects.count(),
    )


@dataclass(frozen=True)
class Stored:
    id: str
    hash: str


@pytest.mark.django_db
def test_it_prints_the_metrics_the_index_version_and_the_date_and_writes_nothing(fake, index, monkeypatch):
    def no_claude(*args, **kwargs):
        raise AssertionError('a language model was built')

    monkeypatch.setattr(anthropic_model.AnthropicModel, '__init__', no_claude)
    before = snapshot()

    output = run()

    version = index_version([Stored(chunk_id, f'hash-{chunk_id}') for chunk_id in CHUNK_IDS], MODEL)
    # Ranks 1, 6 and a miss: recall 1/3 at 3 and 5, 2/3 at 8; MRR (1 + 1/6) / 3 at 8
    assert output == (
        'es-uno\tes\t1\t1.000\n'
        f'en-middle\ten\t6\t{TOP_OF_RANKED:.3f}\n'
        f'en-miss\ten\t-\t{TOP_OF_RANKED:.3f}\n'
        f'en-none\ten\tn/a\t{2**-0.5:.3f}\n'
        'Answerable cases: 3\n'
        'recall@3 0.333\tMRR@3 0.333\n'
        'recall@5 0.333\tMRR@5 0.333\n'
        'recall@8 0.667\tMRR@8 0.389\n'
        'Unanswerable cases: 1\n'
        f'unanswerable\ten-none\ttop similarity {2**-0.5:.3f}\n'
        'voyage-4: 28 tokens embedded\n'
        f'Index version: {version}\n'
        'Date: 2026-12-01 (UTC)\n'
    )
    # One call, every question embedded as a query
    assert fake.calls == [('query', ['¿Uno?', 'Middle?', 'Miss?', 'Nothing?'])]
    assert snapshot() == before


@pytest.mark.django_db
def test_the_stored_index_version_is_the_one_ingestion_prints(fake, index):
    assert stored_index_version() == index_version(
        [Stored(chunk_id, f'hash-{chunk_id}') for chunk_id in reversed(CHUNK_IDS)], MODEL
    )


@pytest.mark.django_db
def test_the_stored_index_version_of_an_empty_or_mixed_index(fake):
    assert stored_index_version() is None
    add('a/one', fake.vector('x'))
    add('a/two', fake.vector('y'), model='voyage-3')

    with pytest.raises(ValueError, match='several models: voyage-3, voyage-4'):
        stored_index_version()


@pytest.mark.django_db
def test_the_stored_index_names_its_version_and_model(fake, index):
    assert stored_index() == StoredIndex(version=stored_index_version(), model=MODEL)


@pytest.mark.django_db
def test_the_stored_index_of_an_empty_or_mixed_index(fake):
    assert stored_index() is None
    add('a/one', fake.vector('x'))
    add('a/two', fake.vector('y'), model='voyage-3')

    with pytest.raises(ValueError, match='several models: voyage-3, voyage-4'):
        stored_index()


@pytest.mark.django_db
def test_an_empty_index_refuses(fake):
    with pytest.raises(CommandError, match='index is empty: run `manage.py ingest_knowledge` first'):
        run()
    assert fake.calls == []


@pytest.mark.django_db
def test_an_index_embedded_with_another_model_refuses_naming_both(fake, settings):
    add('a/one', fake.vector('x'), model='voyage-3')

    with pytest.raises(CommandError, match='embedded with voyage-3, but EMBEDDING_MODEL is voyage-4'):
        run()
    assert fake.calls == []


@pytest.mark.django_db
def test_an_index_embedded_with_two_models_refuses_naming_them(fake, index):
    add('b/old', fake.vector('x'), model='voyage-3')

    with pytest.raises(CommandError, match='several models: voyage-3, voyage-4; EMBEDDING_MODEL is voyage-4'):
        run()
    assert fake.calls == []


@pytest.mark.django_db
def test_an_index_lacking_an_expected_chunk_refuses_naming_it(fake, index):
    KnowledgeChunk.objects.filter(id__in=['a/c6', 'a/c9']).delete()

    with pytest.raises(CommandError, match=r'lacks chunks the retrieval set expects \(a/c6, a/c9\).*ingest_knowledge'):
        run()
    assert fake.calls == []


def test_a_set_without_an_answerable_case_refuses_before_any_call(fake, monkeypatch):
    # Not marked django_db: touching the database would fail the test
    fake.path.write_text('cases:\n  - id: en-none\n    question: Q?\n    language: en\n    expected: []\n', 'utf-8')
    monkeypatch.setattr(evaluate_retrieval, 'build_embedder', lambda: pytest.fail('the embedder was built'))

    with pytest.raises(CommandError, match='no answerable case to score'):
        run()


def test_an_empty_key_refuses_before_any_call_or_query(fake, settings):
    # Not marked django_db: touching the database would fail the test
    settings.VOYAGE_API_KEY = ''

    with pytest.raises(CommandError, match='VOYAGE_API_KEY is empty'):
        run()
    assert fake.calls == []


def test_a_bad_case_refuses_naming_it(fake):
    fake.path.write_text(CASES.replace('category: off-topic', 'notes: x'), encoding='utf-8')

    with pytest.raises(CommandError, match='retrieval set cannot be read: en-none: unknown key notes'):
        run()
    assert fake.calls == []


@pytest.mark.django_db
def test_a_failed_embedding_exits_naming_it(fake, index):
    fake.error = EmbeddingError('Voyage AI answered HTTP 401: Unauthorized')

    with pytest.raises(CommandError, match='could not be embedded: Voyage AI answered HTTP 401'):
        run()


@pytest.mark.django_db
def test_one_vector_too_few_exits_and_writes_nothing(fake, index, monkeypatch):
    before = snapshot()
    embed_queries = fake.embed_queries

    def one_too_few(texts):
        vectors, usage = embed_queries(texts)
        return vectors[:-1], usage

    monkeypatch.setattr(fake, 'embed_queries', one_too_few)

    with pytest.raises(CommandError, match='returned 3 vectors for 4 questions'):
        run()
    assert snapshot() == before


def test_the_command_reads_the_repository_retrieval_set():
    assert evaluate_retrieval.RETRIEVAL_SET == RETRIEVAL_SET


def test_the_command_reuses_the_ingestion_embedder():
    from assistant.persistence.management.commands import ingest_knowledge

    assert evaluate_retrieval.build_embedder is ingest_knowledge.build_embedder
