"""Story 5.3: the search ranks the index's rows by cosine distance to the query, exactly."""

import pytest
from django.conf import settings
from django.db import connection

from assistant.persistence.knowledge_search import Hit, search
from assistant.persistence.models import KnowledgeChunk

pytestmark = pytest.mark.django_db


def unit(*values):
    """A vector of the index's dimensions whose first components are `values`."""
    return [*values, *([0.0] * (settings.EMBEDDING_DIMENSIONS - len(values)))]


def add(chunk_id, vector, language='es'):
    KnowledgeChunk.objects.create(
        id=chunk_id,
        file='a.md',
        title=f'Title {chunk_id}',
        language=language,
        url=f'/{language}/a/',
        text=f'Text of {chunk_id}.',
        content_hash='h',
        embedding_model='voyage-4',
        embedding=vector,
    )


@pytest.fixture
def index():
    add('a/same', unit(1, 0))
    add('a/close', unit(1, 1))
    add('a/orthogonal', unit(0, 1), language='en')
    add('a/opposite', unit(-1, 0))


def test_the_nearest_chunks_come_first_by_cosine(index):
    hits = search(unit(2, 0), 4)

    assert [hit.id for hit in hits] == ['a/same', 'a/close', 'a/orthogonal', 'a/opposite']
    assert [round(hit.similarity, 6) for hit in hits] == [1.0, round(2**-0.5, 6), 0.0, -1.0]


def test_k_bounds_the_results_and_a_hit_carries_the_chunk(index):
    hits = search(unit(0, 3), 2)

    assert hits[0] == Hit(
        id='a/orthogonal',
        title='Title a/orthogonal',
        url='/en/a/',
        language='en',
        text='Text of a/orthogonal.',
        similarity=pytest.approx(1.0),
    )
    assert [hit.id for hit in hits] == ['a/orthogonal', 'a/close']


def test_equal_distances_go_to_the_smaller_id():
    add('b/two', unit(1, 0))
    add('b/one', unit(1, 0))

    assert [hit.id for hit in search(unit(1, 0), 2)] == ['b/one', 'b/two']


def test_an_empty_index_finds_nothing():
    assert search(unit(1, 0), 5) == []


def test_k_below_one_is_refused():
    with pytest.raises(ValueError, match='k must be at least 1'):
        search(unit(1, 0), 0)


def test_the_table_has_no_approximate_index():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE tablename = %s AND (indexdef ILIKE '%%hnsw%%' "
            "OR indexdef ILIKE '%%ivfflat%%')",
            [KnowledgeChunk._meta.db_table],
        )
        assert cursor.fetchall() == []
