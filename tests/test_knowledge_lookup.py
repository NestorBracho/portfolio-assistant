"""Story 11.1: the ingestion writes the tool keys, and the `KnowledgeLookup` port reads them from the index through
`pgvector_lookup` over `persistence/knowledge_lookup` (FR41, FR42; AD-18, AD-24, AD-30)."""

import dataclasses
import io

import pytest
from django.core.management import call_command

from assistant.adapters.pgvector_lookup import PgvectorLookup
from assistant.core import confidential
from assistant.core.chunking import Chunk, content_hash, estimate_tokens
from assistant.core.ports import KnowledgeLookup, LookedUpSection, Lookup, Section
from assistant.persistence.ingestion import stored_index_version, sync
from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.management.commands import ingest_knowledge
from assistant.persistence.models import KnowledgeChunk
from tests.fakes import FakeEmbeddings
from tests.test_tool_keys import PUBLISHED_SLUGS

MODEL = 'voyage-4'

pytestmark = pytest.mark.django_db


def make_chunk(chunk_id, language='es', case=None, areas=(), url=None):
    text = f'Text of {chunk_id}.'
    return Chunk(
        id=chunk_id,
        source='a.md',
        title=f'Title {chunk_id}',
        language=language,
        url=url,
        text=text,
        hash=content_hash(f'Title {chunk_id}', text),
        tokens=estimate_tokens(text),
        case=case,
        areas=tuple(areas),
    )


CHUNKS = [
    make_chunk('a/portal/es', 'es', case='portal', url='/es/cases/portal/'),
    make_chunk('a/portal/en', 'en', case='portal', url='/en/cases/portal/'),
    make_chunk('a/crm/es', 'es', case='crm'),
    make_chunk('a/skills/es', 'es', areas=('backend', 'ai')),
    make_chunk('a/skills/en', 'en', areas=('backend',)),
    make_chunk('a/other', 'es'),
]


def _section(chunk_id, url=None):
    return Section(id=chunk_id, title=f'Title {chunk_id}', url=url)


# The ingestion


def test_the_ingestion_writes_the_tool_keys():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    rows = {row.id: (row.case_slug, row.stack_areas) for row in KnowledgeChunk.objects.all()}
    assert rows['a/portal/en'] == ('portal', [])
    assert rows['a/skills/es'] == ('', ['backend', 'ai'])
    assert rows['a/other'] == ('', [])


def test_a_key_change_updates_the_row_without_a_new_embedding():
    fake = FakeEmbeddings()
    sync(CHUNKS, fake, MODEL)

    report = sync([dataclasses.replace(CHUNKS[0], case='portal-2'), *CHUNKS[1:]], fake, MODEL)

    assert len(fake.calls) == 1
    assert report.changed == ('a/portal/es',)
    assert KnowledgeChunk.objects.get(id='a/portal/es').case_slug == 'portal-2'


def test_rerunning_ingest_knowledge_on_the_real_unchanged_base_changes_no_row(monkeypatch, settings):
    settings.VOYAGE_API_KEY = 'test-key'
    settings.EMBEDDING_MODEL = MODEL
    settings.BLOG_FEED_URL_ES = ''
    settings.BLOG_FEED_URL_EN = ''
    fake = FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS)
    monkeypatch.setattr(ingest_knowledge, 'build_embedder', lambda: fake)

    call_command('ingest_knowledge', stdout=io.StringIO())
    rows = {row.id: (row.updated_at, row.case_slug, row.stack_areas) for row in KnowledgeChunk.objects.all()}
    out = io.StringIO()
    call_command('ingest_knowledge', stdout=out)

    assert len(fake.calls) == 1
    assert 'added 0, changed 0, removed 0' in out.getvalue()
    assert {row.id: (row.updated_at, row.case_slug, row.stack_areas) for row in KnowledgeChunk.objects.all()} == rows
    assert {slug for _, slug, _ in rows.values() if slug} == PUBLISHED_SLUGS


# The lookup


def test_the_adapter_implements_the_port_and_builds_without_the_database(django_assert_num_queries):
    with django_assert_num_queries(0):
        lookup = PgvectorLookup()
    assert isinstance(lookup, KnowledgeLookup)


def test_the_pages_are_every_distinct_indexed_url_sorted():
    sync([*CHUNKS, make_chunk('a/portal/es-2', 'es', case='portal', url='/es/cases/portal/')], FakeEmbeddings(), MODEL)

    assert PgvectorLookup().page_urls() == ('/en/cases/portal/', '/es/cases/portal/')


def test_a_case_in_one_language_returns_that_languages_sections():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    assert PgvectorLookup().case_study('portal', 'en') == Lookup(
        sections=(LookedUpSection(_section('a/portal/en', '/en/cases/portal/'), 'en', 'Text of a/portal/en.'),)
    )


def test_a_case_without_a_language_returns_both_ordered_by_language_then_id():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    lookup = PgvectorLookup().case_study('portal')

    assert [(found.section.id, found.language) for found in lookup.sections] == [
        ('a/portal/en', 'en'),
        ('a/portal/es', 'es'),
    ]
    assert lookup.known == ()


def test_a_key_without_chunks_in_the_language_asked_returns_all_of_them():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    lookup = PgvectorLookup().case_study('crm', 'en')

    assert [found.section for found in lookup.sections] == [_section('a/crm/es')]


def test_a_stack_area_returns_every_chunk_that_carries_it():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    assert [found.section.id for found in PgvectorLookup().stack('backend').sections] == ['a/skills/en', 'a/skills/es']
    assert [found.section.id for found in PgvectorLookup().stack('ai', 'en').sections] == ['a/skills/es']


def test_an_unknown_key_returns_no_section_and_the_known_keys():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    assert PgvectorLookup().case_study('wms') == Lookup(sections=(), known=('crm', 'portal'))
    assert PgvectorLookup().stack('frontend') == Lookup(sections=(), known=('ai', 'backend'))


def test_an_empty_index_knows_nothing():
    assert PgvectorLookup().case_study('portal') == Lookup(sections=(), known=())


@pytest.fixture
def real_index(settings):
    sync(load_chunks(), FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS), MODEL)


@pytest.mark.usefixtures('real_index')
@pytest.mark.parametrize('slug', ['payments-and-b2b', 'warehouse-management-system', 'pagos-y-b2b'])
def test_an_excluded_or_draft_case_is_unknown_and_the_error_lists_the_five_published(slug):
    lookup = PgvectorLookup().case_study(slug)

    assert lookup.sections == ()
    assert set(lookup.known) == PUBLISHED_SLUGS


def test_a_draft_or_excluded_case_declared_in_the_front_matter_is_unknown(tmp_path):
    (tmp_path / 'a.md').write_text(
        '---\nindexed: true\nlanguage: es\nexclude:\n  - Hidden\ncases:\n  shown: Shown\n  hidden: Hidden\n'
        '  draft: Draft\n---\n# Cases\n\n## Shown\n\nPublished.\n\n## Hidden\n\nSecret.\n\n'
        '## Draft\n\n[PENDIENTE: all of it]\n',
        encoding='utf-8',
    )
    sync(load_chunks(tmp_path), FakeEmbeddings(), MODEL)

    for slug in ('hidden', 'draft'):
        assert PgvectorLookup().case_study(slug) == Lookup(sections=(), known=('shown',))


@pytest.mark.usefixtures('real_index')
def test_no_published_case_or_area_carries_a_confidential_term(settings):
    terms = settings.CONFIDENTIAL_TERMS
    if not terms:
        pytest.skip('CONFIDENTIAL_TERMS is empty here: set it to run this check against the real knowledge')
    lookup = PgvectorLookup()
    results = [lookup.case_study(slug) for slug in PUBLISHED_SLUGS]
    results += [lookup.stack(area) for area in ('backend', 'frontend', 'infra', 'ai')]
    leaks = [
        found.section.id
        for result in results
        for found in result.sections
        if confidential.find(f'{found.section.title}\n{found.text}', terms)
    ]
    # Ids only: never a term or the text around it (AD-24)
    assert leaks == []


def test_an_excluded_anonymous_case_never_reaches_a_lookup_with_its_client(tmp_path):
    """The same check with a stand-in term, so it runs everywhere: the excluded case names the client, the published
    anonymous case does not, and no lookup result carries the term."""
    terms = ('Example Logistics',)
    (tmp_path / 'a.md').write_text(
        '---\nindexed: true\nlanguage: en\nexclude:\n  - Warehouse\ncases:\n  crm: CRM\n  warehouse: Warehouse\n'
        '---\n# Cases\n\n## CRM\n\nA CRM for an anonymous client.\n\n'
        '## Warehouse\n\nA warehouse system for Example Logistics.\n',
        encoding='utf-8',
    )
    sync(load_chunks(tmp_path), FakeEmbeddings(), MODEL)
    lookup = PgvectorLookup()

    results = [lookup.case_study(slug) for slug in ('crm', 'warehouse')]

    assert [found.section.id for found in results[0].sections] == ['a/crm']
    assert results[1].sections == ()
    texts = [f'{found.section.title}\n{found.text}' for result in results for found in result.sections]
    assert not any(confidential.find(text, terms) for text in texts)
    assert not KnowledgeChunk.objects.filter(text__contains='Example Logistics').exists()


# Story 20.2 (AD-50): what an answer cache hit is checked against


def test_sections_gives_the_current_index_version_and_the_chunks_in_the_order_asked():
    sync(CHUNKS, FakeEmbeddings(), MODEL)

    version, found = PgvectorLookup().sections(('a/skills/es', 'a/portal/en', 'gone', 'a/skills/es'))

    assert version == stored_index_version()
    assert [item.section.id for item in found] == ['a/skills/es', 'a/portal/en']
    assert found[1] == LookedUpSection(
        section=_section('a/portal/en', '/en/cases/portal/'), language='en', text='Text of a/portal/en.'
    )


def test_sections_on_an_empty_index_has_no_version_and_no_chunk():
    assert PgvectorLookup().sections(('a/portal/es',)) == (None, ())
