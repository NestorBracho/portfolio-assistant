"""Story 5.1: knowledge files declare what is indexed in their front matter, and knowledge/ loads as Nestor decided."""

import re

import pytest

from assistant.persistence.knowledge_files import (
    KNOWLEDGE_DIR,
    KnowledgeError,
    chunks_of,
    load_chunks,
    parse_front_matter,
)
from assistant.prompts.versions import LOG_PATH, TEMPLATE_PATH, load_current, prompt_hash, read_log, read_text

INDEXED = '---\nindexed: true\nlanguage: es\n---\n'


def write(directory, name, text):
    path = directory / name
    path.write_bytes(text.encode('utf-8'))
    return path


# Front matter


def test_a_file_without_front_matter_fails_naming_it():
    with pytest.raises(KnowledgeError, match='new.md has no front matter'):
        chunks_of('new.md', '# New\n\n## A\n\nText.\n')


def test_an_unknown_key_fails_naming_it():
    with pytest.raises(KnowledgeError, match='new.md: unknown front matter key indexd'):
        chunks_of('new.md', '---\nindexd: true\nlanguage: es\n---\n## A\n\nText.\n')


def test_editorial_keys_are_tolerated():
    text = '---\nindexed: true\nlanguage: es\nsource: x\nstatus: y\nvisibility: z\n---\n## A\n\nText.\n'
    assert [chunk.id for chunk in chunks_of('new.md', text)] == ['new/a']


@pytest.mark.parametrize(
    ('meta', 'error'),
    [
        ('language: es', '"indexed" must be true or false'),
        ('indexed: yes please', '"indexed" must be true or false'),
        ('indexed: true', 'language must be one of es, en'),
        ('indexed: true\nlanguage: fr', 'language must be one of es, en'),
        ('indexed: true\nlanguage: es\nexclude: A', '"exclude" must be a list'),
        ('indexed: true\nlanguage: es\nskip_text: [1]', '"skip_text" must be a list'),
        ('indexed: true\nlanguage: es\nurls: [a]', '"urls" must map heading paths to URLs'),
        ('indexed: true\nlanguage: es\nurls: []', '"urls" must map heading paths to URLs'),
        ('indexed: true\nlanguage: es\nurls: ""', '"urls" must map heading paths to URLs'),
        ('indexed: true\nlanguage: es\nintro: maybe', '"intro" must be true or false'),
        ('indexed: true\nlanguage: es\nurl: ""', '"url" must be a non-empty string'),
        ('- a list', 'must be a mapping'),
        ('indexed: [', 'not valid YAML'),
    ],
)
def test_invalid_front_matter_fails_naming_the_file(meta, error):
    with pytest.raises(KnowledgeError, match=error) as raised:
        chunks_of('new.md', f'---\n{meta}\n---\n## A\n\nText.\n')
    assert 'new.md' in str(raised.value)


def test_a_file_not_indexed_yields_no_chunks():
    assert chunks_of('log.md', '---\nindexed: false\n---\n# Log\n\n## A\n\nText.\n') == []


def test_an_exclusion_naming_no_section_fails_naming_the_file():
    with pytest.raises(KnowledgeError, match='new.md: "Missing" names no heading'):
        chunks_of('new.md', '---\nindexed: true\nlanguage: es\nexclude: [Missing]\n---\n## A\n\nText.\n')


def test_rules_reach_the_chunks():
    text = (
        '---\nindexed: true\nlanguage: es\nurl: /{lang}/cv/\nintro: false\nexclude:\n  - Fuera\n'
        "skip_text:\n  - '`slug`:'\nurls:\n  Caso: /{lang}/cases/caso/\n---\n"
        '# Doc\n\nIntro.\n\n## Fuera\n\nNo.\n\n## Caso\n\n`slug`: `x`\n\n### EN\n\nHello.\n\n## Otro\n\nTexto.\n'
    )
    chunks = chunks_of('doc.md', text)
    assert [(chunk.id, chunk.language, chunk.url) for chunk in chunks] == [
        ('doc/caso/en', 'en', '/en/cases/caso/'),
        ('doc/otro', 'es', '/es/cv/'),
    ]


def test_a_crlf_file_with_a_bom_reads_like_lf():
    text = INDEXED + '## A\n\nText.\n'
    assert chunks_of('a.md', '﻿' + text.replace('\n', '\r\n')) == chunks_of('a.md', text)


# A directory


def test_a_directory_loads_every_file_in_name_order(tmp_path):
    write(tmp_path, 'b.md', INDEXED + '## B\n\nB.\n')
    write(tmp_path, 'a.md', INDEXED + '## A\n\nA.\n')
    write(tmp_path, 'log.md', '---\nindexed: false\n---\n# Log\n')
    write(tmp_path, 'notes.txt', 'not markdown')

    assert [chunk.id for chunk in load_chunks(tmp_path)] == ['a/a', 'b/b']


def test_a_directory_with_a_file_without_front_matter_fails(tmp_path):
    write(tmp_path, 'a.md', INDEXED + '## A\n\nA.\n')
    write(tmp_path, 'new.md', '# New\n')
    with pytest.raises(KnowledgeError, match='new.md has no front matter'):
        load_chunks(tmp_path)


def test_an_empty_directory_fails(tmp_path):
    with pytest.raises(KnowledgeError, match='holds no .md file'):
        load_chunks(tmp_path)


# The real knowledge/


@pytest.fixture(scope='module')
def chunks():
    return load_chunks(KNOWLEDGE_DIR)


def test_knowledge_loads_with_unique_ids(chunks):
    assert chunks
    assert len({chunk.id for chunk in chunks}) == len(chunks)


def test_no_chunk_holds_a_pending_line(chunks):
    for chunk in chunks:
        assert '[PENDIENTE' not in chunk.text and '[PENDING' not in chunk.text, chunk.id


def test_no_chunk_comes_from_the_log(chunks):
    assert not [chunk.id for chunk in chunks if chunk.source == 'log.md']


@pytest.mark.parametrize(
    'prefix',
    [
        'cv-content/0-',
        'home-cases/0-',
        'home-cases/1-',
        'home-cases/2-',
        'home-cases/caso-5-',
        'home-cases/caso-6-',
        'home-cases/textos-de-la-home',
    ],
)
def test_excluded_sections_yield_no_chunk(chunks, prefix):
    assert not [chunk.id for chunk in chunks if chunk.id.startswith(prefix)]


def test_no_intro_from_the_cv_or_the_cases(chunks):
    ids = {chunk.id for chunk in chunks}
    assert 'cv-content' not in ids
    assert 'home-cases' not in ids
    assert 'gitlab-experience' in ids


def test_no_editorial_line_is_indexed(chunks):
    editorial = [
        '`slug`:',
        '`grupo`:',
        '`captura`:',
        'Antes de publicar',
        'mantener el enlace actual',
        'keep the current link',
        'no se nombra la empresa',
        'Mismas reglas que el resto',
        'Estado:',
    ]
    for chunk in chunks:
        for text in editorial:
            assert text not in chunk.text, (chunk.id, text)


def test_each_published_case_has_its_es_and_en_sections_with_its_page(chunks):
    cases = {
        'caso-1-portal-de-desarrollo-local': 'local-development-portal',
        'caso-2-app-movil-de-monitoreo-participativo': 'participatory-monitoring-app',
        'caso-3-e3-django-dynamic-forms': 'e3-django-dynamic-forms',
        'caso-4-crm-de-media-estancia': 'mid-term-rental-crm',
        'caso-7-este-sitio': 'this-site',
    }
    found = {chunk.id: chunk for chunk in chunks}
    for case, slug in cases.items():
        for language in ('es', 'en'):
            chunk = found[f'home-cases/{case}/{language}']
            assert chunk.language == language
            assert chunk.url == f'/{language}/cases/{slug}/'
    assert not [chunk.id for chunk in chunks if chunk.source == 'home-cases.md' and chunk.id.count('/') < 2]


def test_the_cv_points_at_its_page_in_each_language(chunks):
    for chunk in chunks:
        if chunk.source == 'cv-content.md':
            assert chunk.url == f'/{chunk.language}/cv/', chunk.id


CORE_SECTIONS = ('Disponibilidad', 'Qué ofrece', 'Sobre Clio', 'Secciones del sitio')


def test_the_profile_repeats_the_core_sections_verbatim_and_leaves_them_out_of_the_index():
    """The profile reads whole, but the core is in every prompt: its copies would only take retrieval slots."""
    meta, body = parse_front_matter('profile.md', read_text(KNOWLEDGE_DIR / 'profile.md'))
    assert tuple(meta['exclude']) == CORE_SECTIONS
    log = read_log()
    sections = {part.split('\n', 1)[0]: part for part in body.split('\n## ')[1:]}
    for title in CORE_SECTIONS:
        assert f'## {sections[title].rstrip()}\n' in log, title
    assert '## Cómo trabaja' not in log


def test_how_he_works_is_the_only_profile_chunk(chunks):
    assert [chunk.id for chunk in chunks if chunk.source == 'profile.md'] == ['profile/como-trabaja']


def test_every_chunk_id_is_quoted_verbatim_in_a_section_tag(chunks):
    """Story 6.5 matches the ids of the sources line against `source_ids`: an id needing no attribute escaping is what
    the model sees and copies."""
    for chunk in chunks:
        assert re.fullmatch(r'[a-z0-9]+(?:[/-][a-z0-9]+)*', chunk.id), chunk.id


def test_the_faq_exists_is_indexed_and_loads():
    text = (KNOWLEDGE_DIR / 'faq.md').read_bytes().decode('utf-8')
    meta, _ = parse_front_matter('faq.md', text)
    assert meta['indexed'] is True
    chunks_of('faq.md', text)


def test_how_he_works_points_at_its_page(chunks):
    urls = {chunk.title: chunk.url for chunk in chunks if chunk.source == 'profile.md'}
    assert urls == {'Cómo trabaja': '/es/how-i-work/'}


# The log is the core: not indexed, and its body is what the model sees


def test_the_log_says_it_is_not_indexed_and_its_body_is_what_the_model_sees():
    raw = read_text(LOG_PATH)
    assert raw.startswith('---\nindexed: false\n---\n')
    body = read_log()
    assert body == raw.removeprefix('---\nindexed: false\n---\n')
    assert body.startswith('# El log de Nestor\n')
    assert load_current().hash == prompt_hash(read_text(TEMPLATE_PATH), body)


def test_read_log_strips_front_matter_only_when_there_is_one(tmp_path):
    plain = write(tmp_path, 'plain.md', '# Log\r\n\r\nText.\r\n')
    with_meta = write(tmp_path, 'meta.md', '﻿---\r\nindexed: false\r\n---\r\n# Log\r\n\r\nText.\r\n')
    assert read_log(plain) == read_log(with_meta) == '# Log\n\nText.\n'
