"""Story 5.2: the Voyage client, against a stubbed transport; no test reaches the network."""

import json
from decimal import Decimal

import httpx2
import pytest
from django.core.exceptions import ImproperlyConfigured

from assistant.core.ports import Usage
from assistant.core.pricing import ModelPrice
from assistant.persistence import voyage_embeddings
from assistant.persistence.voyage_embeddings import EmbeddingError, VoyageEmbeddings
from tests.test_project import _load_settings

DIMENSIONS = 4


class Stub:
    """Answers each request with the next of `answers`: a status code, or an exception to raise. Status 200 answers
    with one vector per input text."""

    def __init__(self, *answers, tokens=5):
        self.answers = list(answers)
        self.tokens = tokens
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        if answer != 200:
            return httpx2.Response(answer, json={'detail': f'status {answer}'})
        texts = json.loads(request.content)['input']
        data = [{'object': 'embedding', 'index': i, 'embedding': [float(i)] * DIMENSIONS} for i in range(len(texts))]
        # Out of order on purpose: the client sorts by index
        return httpx2.Response(
            200,
            json={'object': 'list', 'data': data[::-1], 'model': 'voyage-4', 'usage': {'total_tokens': self.tokens}},
        )

    def bodies(self):
        return [json.loads(request.content) for request in self.requests]


def client_for(stub, **kwargs):
    http = httpx2.Client(transport=httpx2.MockTransport(stub))
    return VoyageEmbeddings('voyage-4', DIMENSIONS, 'test-key', client=http, sleep=lambda seconds: None, **kwargs)


def test_documents_are_embedded_with_the_model_input_type_and_dimensions():
    stub = Stub(tokens=12)

    vectors, usage = client_for(stub).embed_documents(['uno', 'dos'])

    assert vectors == [[0.0] * DIMENSIONS, [1.0] * DIMENSIONS]
    assert usage == Usage(model_id='voyage-4', input_tokens=12, output_tokens=0, stop_reason='embedding')
    (request,) = stub.requests
    assert str(request.url) == 'https://api.voyageai.com/v1/embeddings'
    assert request.method == 'POST'
    assert request.headers['authorization'] == 'Bearer test-key'
    assert stub.bodies() == [
        {'input': ['uno', 'dos'], 'model': 'voyage-4', 'input_type': 'document', 'output_dimension': DIMENSIONS}
    ]
    assert request.extensions['timeout'] == {'connect': 5, 'read': 5, 'write': 5, 'pool': 5}


def test_a_query_is_embedded_as_a_query():
    stub = Stub(tokens=3)

    vector, usage = client_for(stub).embed_query('¿Quién es Nestor?')

    assert vector == [0.0] * DIMENSIONS
    assert usage.input_tokens == 3
    assert stub.bodies()[0]['input_type'] == 'query'


def test_several_queries_go_in_one_call_as_queries():
    stub = Stub(tokens=9)

    vectors, usage = client_for(stub).embed_queries(['¿Uno?', 'Two?', 'Three?'])

    assert vectors == [[0.0] * DIMENSIONS, [1.0] * DIMENSIONS, [2.0] * DIMENSIONS]
    assert usage.input_tokens == 9
    assert [(body['input_type'], body['input']) for body in stub.bodies()] == [('query', ['¿Uno?', 'Two?', 'Three?'])]


def test_more_than_128_texts_go_in_batches_with_one_usage():
    stub = Stub(tokens=10)

    vectors, usage = client_for(stub).embed_documents([f'text {i}' for i in range(300)])

    assert [len(body['input']) for body in stub.bodies()] == [128, 128, 44]
    assert len(vectors) == 300
    assert usage.input_tokens == 30


def test_no_text_makes_no_call():
    stub = Stub()

    vectors, usage = client_for(stub).embed_documents([])

    assert (vectors, usage.input_tokens, stub.requests) == ([], 0, [])


@pytest.mark.parametrize(
    'first',
    [
        429,
        500,
        503,
        httpx2.ReadTimeout('slow'),
        httpx2.ConnectError('refused'),
        httpx2.RemoteProtocolError('peer closed'),
    ],
    ids=['429', '500', '503', 'timeout', 'connection', 'protocol'],
)
def test_one_retry_on_a_transient_failure(first):
    stub = Stub(first, 200)

    vectors, _ = client_for(stub).embed_documents(['uno'])

    assert len(stub.requests) == 2
    assert vectors == [[0.0] * DIMENSIONS]


@pytest.mark.parametrize(
    ('answers', 'error'),
    [
        ((500, 502), 'HTTP 502: status 502'),
        ((httpx2.ReadTimeout('slow'), httpx2.ReadTimeout('slow')), 'did not answer: ReadTimeout'),
    ],
    ids=['two-5xx', 'two-timeouts'],
)
def test_a_second_failure_raises(answers, error):
    stub = Stub(*answers)

    with pytest.raises(EmbeddingError, match=error):
        client_for(stub).embed_documents(['uno'])
    assert len(stub.requests) == 2


@pytest.mark.parametrize('status', [400, 401, 403])
def test_a_client_error_is_not_retried(status):
    stub = Stub(status)

    with pytest.raises(EmbeddingError, match=f'HTTP {status}'):
        client_for(stub).embed_documents(['uno'])
    assert len(stub.requests) == 1


def answering(body):
    return lambda request: httpx2.Response(200, json=body)


VECTOR = [0.0] * DIMENSIONS


@pytest.mark.parametrize(
    ('body', 'error'),
    [
        ({'usage': {'total_tokens': 1}}, "unexpected body \\(KeyError: 'data'\\)"),
        ({'data': [{'index': 0, 'embedding': VECTOR}]}, "unexpected body \\(KeyError: 'usage'\\)"),
        ({'data': [{'index': 0, 'embedding': VECTOR}], 'usage': {'total_tokens': 1}}, '1 vectors for 2 texts'),
        (
            {
                'data': [{'index': 0, 'embedding': VECTOR}, {'index': 0, 'embedding': VECTOR}],
                'usage': {'total_tokens': 1},
            },
            r'the indexes \[0, 0\], not 0 to 1',
        ),
    ],
    ids=['no-data', 'no-usage', 'short-data', 'duplicate-indexes'],
)
def test_a_malformed_answer_is_refused(body, error):
    with pytest.raises(EmbeddingError, match=error):
        client_for(answering(body)).embed_documents(['uno', 'dos'])


EMBEDDING_VARIABLES = (
    'VOYAGE_API_KEY',
    'EMBEDDING_MODEL',
    'EMBEDDING_DIMENSIONS',
    'EMBEDDING_PRICE_USD_PER_MTOK',
    'RETRIEVAL_K',
)
SETTINGS = {'DJANGO_SECRET_KEY': 'test-only', 'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}


def _embedding_settings(monkeypatch, **variables):
    for name in EMBEDDING_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return _load_settings(monkeypatch, **SETTINGS, **variables)


def test_the_embedding_settings_default_to_voyage_4_at_1024_dimensions(monkeypatch):
    module = _embedding_settings(monkeypatch)

    assert (module.VOYAGE_API_KEY, module.EMBEDDING_MODEL, module.EMBEDDING_DIMENSIONS) == ('', 'voyage-4', 1024)


@pytest.mark.parametrize('value', ['0', '-1', 'abc', '１０２４', ' '])
def test_bad_dimensions_stop_startup(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='EMBEDDING_DIMENSIONS'):
        _embedding_settings(monkeypatch, EMBEDDING_DIMENSIONS=value)


def test_a_blank_model_stops_startup(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match='EMBEDDING_MODEL'):
        _embedding_settings(monkeypatch, EMBEDDING_MODEL='  ')


def test_a_whitespace_key_is_empty(monkeypatch):
    assert _embedding_settings(monkeypatch, VOYAGE_API_KEY='  ').VOYAGE_API_KEY == ''


def test_the_embedding_is_priced_at_its_list_price_with_no_output_and_k_defaults_to_five(monkeypatch):
    module = _embedding_settings(monkeypatch)

    assert module.EMBEDDING_PRICE_USD_PER_MTOK == Decimal('0.06')
    assert module.MODEL_PRICES.price_for('voyage-4') == ModelPrice(Decimal('0.06'), Decimal('0'))
    assert module.RETRIEVAL_K == 5


def test_the_embedding_price_and_k_come_from_the_environment(monkeypatch):
    module = _embedding_settings(
        monkeypatch, EMBEDDING_MODEL='voyage-9', EMBEDDING_PRICE_USD_PER_MTOK='0.2', RETRIEVAL_K='8'
    )

    assert module.MODEL_PRICES.price_for('voyage-9') == ModelPrice(Decimal('0.2'), Decimal('0'))
    assert module.RETRIEVAL_K == 8


@pytest.mark.parametrize('value', ['0', '-1', 'abc', ''])
def test_a_bad_embedding_price_stops_startup(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='EMBEDDING_PRICE_USD_PER_MTOK'):
        _embedding_settings(monkeypatch, EMBEDDING_PRICE_USD_PER_MTOK=value)


@pytest.mark.parametrize('value', ['0', '-1', 'abc', '５', ' '])
def test_a_bad_k_stops_startup(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='RETRIEVAL_K'):
        _embedding_settings(monkeypatch, RETRIEVAL_K=value)


def test_an_embedding_model_named_like_a_claude_model_stops_startup(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match='EMBEDDING_MODEL'):
        _embedding_settings(monkeypatch, EMBEDDING_MODEL='claude-haiku-5-5')


def test_a_vector_of_the_wrong_size_is_refused():
    def wrong(request):
        data = [{'index': 0, 'embedding': [0.0, 1.0]}]
        return httpx2.Response(200, json={'data': data, 'usage': {'total_tokens': 1}})

    with pytest.raises(EmbeddingError, match='2 dimensions, not 4'):
        client_for(wrong).embed_documents(['uno'])


def test_an_empty_key_is_refused():
    with pytest.raises(ValueError, match='VOYAGE_API_KEY'):
        VoyageEmbeddings('voyage-4', DIMENSIONS, '')


def test_the_default_client_has_the_timeouts_of_ad_12():
    client = voyage_embeddings.build_client()

    assert client.timeout == httpx2.Timeout(5)
    assert (voyage_embeddings.TIMEOUT_SECONDS, voyage_embeddings.MAX_RETRIES) == (5, 1)
