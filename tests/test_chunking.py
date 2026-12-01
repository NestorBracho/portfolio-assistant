"""Story 5.1: the pure chunking module splits a knowledge file into stable, hashed sections (ADR 8, AD-1)."""

import hashlib

import pytest

from assistant.core.chunking import (
    Chunk,
    ChunkingError,
    FileRules,
    check_unique,
    content_hash,
    estimate_tokens,
    slugify,
    split_markdown,
)

ES = FileRules(language='es')


def split(text, rules=ES, **kwargs):
    return split_markdown('doc.md', text, rules, **kwargs)


def by_id(chunks):
    return {chunk.id: chunk for chunk in chunks}


def test_a_subsection_is_a_chunk_with_its_heading_path():
    chunks = split('# Doc\n\n## A\n\n### B\n\nB text.\n\n## C\n\nC text.\n')

    assert [chunk.id for chunk in chunks] == ['doc/a/b', 'doc/c']
    b = chunks[0]
    assert b.title == 'A › B'
    assert b.text == 'B text.'
    assert b.source == 'doc.md'
    assert b.language == 'es'
    assert b.url is None


def test_a_section_runs_to_its_first_subsection_which_is_a_chunk_of_its_own():
    chunks = by_id(split('## A\n\nA text.\n\n### B\n\nB text.\n\n#### C\n\nC text.\n\n### D\n\nD text.\n'))

    assert chunks['doc/a'].text == 'A text.'
    assert chunks['doc/a/b'].text == 'B text.'
    assert chunks['doc/a/b/c'].title == 'A › B › C'
    assert chunks['doc/a/d'].title == 'A › D'


@pytest.mark.parametrize(
    ('heading', 'title'),
    [('## C#', 'C#'), ('## C# ##', 'C#'), ('## A #', 'A'), ('## F#\t#  ', 'F#')],
)
def test_only_hashes_after_a_space_close_a_heading(heading, title):
    assert split(f'{heading}\n\nText.\n')[0].title == title


def test_a_heading_inside_fenced_code_is_text():
    chunks = split('## A\n\n```\n# not a heading\n```\n')
    assert [chunk.id for chunk in chunks] == ['doc/a']
    assert '# not a heading' in chunks[0].text


@pytest.mark.parametrize(
    ('title', 'slug'),
    [
        ('Caso 4 · CRM de media estancia', 'caso-4-crm-de-media-estancia'),
        ('Qué ofrece', 'que-ofrece'),
        ('0. Cómo usar este documento', '0-como-usar-este-documento'),
        ('Formación (2017–2018)', 'formacion-20172018'),
        ('  ES  ', 'es'),
    ],
)
def test_slugs_are_ascii_lowercase_with_dashes(title, slug):
    assert slugify(title) == slug


def test_es_and_en_headings_set_the_language_of_their_subtree():
    text = '## Caso\n\n### ES\n\nHola.\n\n#### Detalle\n\nMás.\n\n### EN\n\nHello.\n\n## Otro\n\nTexto.\n'
    chunks = by_id(split(text, FileRules(language='en')))

    assert chunks['doc/caso/es'].language == 'es'
    assert chunks['doc/caso/es/detalle'].language == 'es'
    assert chunks['doc/caso/en'].language == 'en'
    assert chunks['doc/otro'].language == 'en'


def test_only_a_heading_exactly_es_or_en_sets_the_language():
    chunks = by_id(split('## ESpañol\n\nTexto.\n\n## es\n\nTexto.\n', FileRules(language='en')))
    assert {chunk.language for chunk in chunks.values()} == {'en'}


def test_the_url_takes_the_language_and_urls_by_heading_win_over_the_file_url():
    rules = FileRules(language='es', url='/{lang}/cv/', urls={'Caso': '/{lang}/cases/caso/'})
    chunks = by_id(split('## Caso\n\n### ES\n\nHola.\n\n### EN\n\nHello.\n\n## Otro\n\nTexto.\n', rules))

    assert chunks['doc/caso/es'].url == '/es/cases/caso/'
    assert chunks['doc/caso/en'].url == '/en/cases/caso/'
    assert chunks['doc/otro'].url == '/es/cv/'


def test_the_intro_is_a_chunk_titled_by_the_h1_unless_left_out():
    text = '# Mi documento\n\nIntro.\n\n## A\n\nA text.\n'

    chunks = split(text)

    assert (chunks[0].id, chunks[0].title, chunks[0].text) == ('doc', 'Mi documento', 'Intro.')
    assert [chunk.id for chunk in split(text, FileRules(language='es', intro=False))] == ['doc/a']


def test_text_is_nfc_with_lf_line_endings():
    decomposed = 'Café y acción.'
    chunk = split(f'﻿## A\r\n\r\n{decomposed}\r\nOtra línea.\r\n')[0]
    assert chunk.text == 'Café y acción.\nOtra línea.'


def test_the_hash_is_sha256_of_the_title_and_the_text():
    chunk = split('## A\n\nText.\n')[0]

    assert chunk.hash == hashlib.sha256(b'A\n\nText.').hexdigest()
    assert chunk.hash == content_hash('A', 'Text.')
    assert content_hash('A', 'Text.') != content_hash('B', 'Text.')
    assert content_hash('A', 'Text.') != content_hash('A', 'Text!')


def test_the_same_text_with_other_line_endings_hashes_alike():
    assert split('## A\n\nOne.\nTwo.\n')[0].hash == split('## A\r\n\r\nOne.\r\nTwo.\r\n')[0].hash


def test_pending_lines_are_dropped_and_an_emptied_section_yields_no_chunk():
    text = (
        '## A\n\n- Problema: real.\n- Resultado: [PENDIENTE]\n- Result: [PENDING: later]\n\n'
        '## B\n\n- Problema: [PENDIENTE]\n'
    )
    chunks = split(text)

    assert [chunk.id for chunk in chunks] == ['doc/a']
    assert chunks[0].text == '- Problema: real.'


def test_horizontal_rules_are_dropped():
    assert split('## A\n\nText.\n\n---\n')[0].text == 'Text.'


def test_skip_text_drops_the_lines_that_start_with_it():
    rules = FileRules(language='es', skip_text=('`slug`:', '`captura`:'))
    text = '## Caso\n\n`slug`: `x` · `grupo`: otros\n`captura`: [PENDIENTE: luego]\n\n### ES\n\nTexto.\n'
    assert [chunk.id for chunk in split(text, rules)] == ['doc/caso/es']


def test_skip_text_matching_no_line_fails():
    with pytest.raises(ChunkingError, match='skip_text "`slug`:" matches no indexed line'):
        split('## A\n\nText.\n', FileRules(language='es', skip_text=('`slug`:',)))


def test_an_excluded_heading_path_drops_its_subtree():
    rules = FileRules(language='es', exclude=('A', 'C › D'))
    text = '## A\n\nA.\n\n### B\n\nB.\n\n## C\n\nC.\n\n### D\n\nD.\n\n### E\n\nE.\n'
    assert [chunk.id for chunk in split(text, rules)] == ['doc/c', 'doc/c/e']


@pytest.mark.parametrize('entry', ['Missing', 'A › Missing'])
def test_an_exclusion_naming_no_heading_fails(entry):
    with pytest.raises(ChunkingError, match=f'doc.md: "{entry}" names no heading'):
        split('## A\n\nA.\n', FileRules(language='es', exclude=(entry,)))


def test_a_urls_key_naming_no_heading_fails():
    with pytest.raises(ChunkingError, match='"Missing" names no heading'):
        split('## A\n\nA.\n', FileRules(language='es', urls={'Missing': '/x/'}))


def test_a_long_section_splits_at_paragraphs_keeping_the_title():
    paragraphs = [f'Paragraph {n} ' + 'x' * 200 for n in range(5)]
    text = '## Long\n\n' + '\n\n'.join(paragraphs) + '\n'

    chunks = split(text, max_tokens=150)

    assert [chunk.id for chunk in chunks] == ['doc/long', 'doc/long-part-2', 'doc/long-part-3']
    assert {chunk.title for chunk in chunks} == {'Long'}
    assert '\n\n'.join(chunk.text for chunk in chunks) == '\n\n'.join(paragraphs)
    assert all(chunk.tokens <= 150 for chunk in chunks)
    assert len({chunk.hash for chunk in chunks}) == 3


def test_a_single_huge_paragraph_stays_whole():
    paragraph = 'y' * 3_000
    chunks = split(f'## Huge\n\n{paragraph}\n', max_tokens=100)
    assert [(chunk.id, chunk.text) for chunk in chunks] == [('doc/huge', paragraph)]


def test_the_default_limit_is_about_800_tokens():
    small = '## A\n\n' + '\n\n'.join(['z' * 600] * 3) + '\n'  # 1,804 bytes, about 602 tokens
    large = '## A\n\n' + '\n\n'.join(['z' * 600] * 5) + '\n'  # about 1,003 tokens
    assert len(split(small)) == 1
    assert len(split(large)) == 2


def test_tokens_estimate_the_title_and_the_text():
    chunk = split('## Título\n\nTexto.\n')[0]
    assert chunk.tokens == estimate_tokens('Título\n\nTexto.')


def test_two_headings_slugging_alike_fail_naming_both_titles():
    with pytest.raises(ChunkingError, match='"doc/que-ofrece": "Qué ofrece" .* and "Que ofrece"'):
        split('## Qué ofrece\n\nUno.\n\n## Que ofrece\n\nDos.\n')


def test_a_heading_with_no_slug_fails():
    with pytest.raises(ChunkingError, match='"···" has no slug'):
        split('## ···\n\nText.\n')


def test_a_second_h1_fails():
    with pytest.raises(ChunkingError, match='second H1'):
        split('# One\n\n## A\n\nA.\n\n# Two\n')


def test_check_unique_names_both_chunks():
    def chunk(source, title):
        return Chunk('same', source, title, 'es', None, 't', 'h', 1)

    with pytest.raises(ChunkingError, match=r'"same": "One" \(a.md\) and "Two" \(b.md\)'):
        check_unique([chunk('a.md', 'One'), chunk('b.md', 'Two')])


def test_an_unknown_language_is_refused():
    with pytest.raises(ChunkingError, match='language must be one of es, en'):
        FileRules(language='fr')


def test_the_same_input_gives_the_same_chunks():
    text = '# Doc\n\nIntro.\n\n## A\n\n### ES\n\nHola.\n'
    assert split(text) == split(text)
