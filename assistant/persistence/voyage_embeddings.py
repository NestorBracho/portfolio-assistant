"""Turns text into vectors with Voyage AI's embeddings API (FR15, FR16, ADR 8, AD-12).

Not a port: a collaborator of `ingest_knowledge` and, from story 6.1, of the `pgvector_knowledge` adapter, which
imports it from here as `backup_storage` is imported for S3. No `voyageai` SDK: one POST to the embeddings endpoint
with `httpx2`, 5 seconds per attempt and a single retry on a timeout, a connection error, a 429 or a 5xx. Each call
returns the vectors and one `Usage` (tokens as input, zero output, stop reason `embedding`), never a cost.

`tests/fakes.py` has `FakeEmbeddings`, with the same methods; no test reaches the network.
"""

import time

import httpx2

from assistant.core.ports import Usage

ENDPOINT = 'https://api.voyageai.com/v1/embeddings'
TIMEOUT_SECONDS = 5
MAX_RETRIES = 1
RETRY_DELAY_SECONDS = 1
# The API's limit on the number of texts in one request
MAX_BATCH = 128
STOP_REASON = 'embedding'


class EmbeddingError(Exception):
    """Voyage could not embed the texts; the message says why, never the key."""


def build_client() -> httpx2.Client:
    """The HTTP client with the timeout of AD-12: 5 s per attempt."""
    return httpx2.Client(timeout=TIMEOUT_SECONDS)


def _retryable(response):
    return response.status_code == 429 or response.status_code >= 500


def _detail(response):
    try:
        detail = response.json().get('detail')
    except (ValueError, AttributeError):
        detail = None
    return str(detail or response.text or response.reason_phrase)[:200]


class VoyageEmbeddings:
    def __init__(self, model: str, dimensions: int, api_key: str, client=None, sleep=time.sleep):
        if not api_key:
            raise ValueError('VOYAGE_API_KEY is empty: set it to call Voyage AI')
        self._model = model
        self._dimensions = dimensions
        self._api_key = api_key
        self._client = client if client is not None else build_client()
        self._sleep = sleep

    def embed_documents(self, texts) -> tuple[list[list[float]], Usage]:
        """The vectors of `texts`, in order, embedded as documents to search; one `Usage` for every batch."""
        return self._embed(list(texts), 'document')

    def embed_query(self, text: str) -> tuple[list[float], Usage]:
        """The vector of one question, embedded as a query (story 6.1)."""
        vectors, usage = self._embed([text], 'query')
        return vectors[0], usage

    def embed_queries(self, texts) -> tuple[list[list[float]], Usage]:
        """The vectors of several questions, in order, embedded as queries in batches of up to 128 per call (story
        5.3's evaluation); one `Usage` for every batch."""
        return self._embed(list(texts), 'query')

    def _embed(self, texts, input_type):
        vectors, tokens = [], 0
        for start in range(0, len(texts), MAX_BATCH):
            batch = texts[start : start + MAX_BATCH]
            batch_vectors, batch_tokens = self._post(batch, input_type)
            vectors.extend(batch_vectors)
            tokens += batch_tokens
        return vectors, Usage(model_id=self._model, input_tokens=tokens, output_tokens=0, stop_reason=STOP_REASON)

    def _post(self, texts, input_type):
        payload = {
            'input': texts,
            'model': self._model,
            'input_type': input_type,
            'output_dimension': self._dimensions,
        }
        headers = {'Authorization': f'Bearer {self._api_key}'}
        for attempt in range(MAX_RETRIES + 1):
            last = attempt == MAX_RETRIES
            try:
                response = self._client.post(ENDPOINT, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
            except httpx2.TransportError as error:
                if last:
                    raise EmbeddingError(f'Voyage AI did not answer: {type(error).__name__}') from None
                self._sleep(RETRY_DELAY_SECONDS)
                continue
            if response.status_code == 200:
                return self._parse(response, len(texts))
            if _retryable(response) and not last:
                self._sleep(RETRY_DELAY_SECONDS)
                continue
            raise EmbeddingError(f'Voyage AI answered HTTP {response.status_code}: {_detail(response)}')
        raise AssertionError('unreachable')  # pragma: no cover

    def _parse(self, response, count):
        try:
            body = response.json()
            items = sorted(body['data'], key=lambda item: item['index'])
            indexes = [item['index'] for item in items]
            vectors = [[float(value) for value in item['embedding']] for item in items]
            tokens = int(body['usage']['total_tokens'])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise EmbeddingError(f'Voyage AI answered an unexpected body ({type(error).__name__}: {error})') from None
        if len(vectors) != count:
            raise EmbeddingError(f'Voyage AI returned {len(vectors)} vectors for {count} texts')
        if indexes != list(range(count)):
            raise EmbeddingError(f'Voyage AI returned the indexes {indexes}, not 0 to {count - 1}')
        wrong = next((len(vector) for vector in vectors if len(vector) != self._dimensions), None)
        if wrong is not None:
            raise EmbeddingError(f'Voyage AI returned a vector of {wrong} dimensions, not {self._dimensions}')
        return vectors, tokens
