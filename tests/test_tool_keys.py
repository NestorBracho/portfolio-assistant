"""Story 11.1: the tool keys of a knowledge file's front matter (`cases`, `stack`) land on the chunks under their
headings, and nowhere else (AD-18, AD-30)."""

import re

import pytest

from assistant.core.chunking import (
    CASE_SLUG,
    CASE_SLUG_MAX_CHARS,
    STACK_AREAS,
    ChunkingError,
    FileRules,
    split_markdown,
)
from assistant.persistence.knowledge_files import KnowledgeError, chunks_of, load_chunks
from assistant.prompts.versions import TOOLS_DIR

PUBLISHED_SLUGS = {
    'local-development-portal',
    'participatory-monitoring-app',
    'e3-django-dynamic-forms',
    'mid-term-rental-crm',
    'this-site',
}

DOC = """# Cases

## Case A

### ES

Texto A.

### EN

Text A.

## Case B

[PENDIENTE: everything]

## Case C

Text C.

## Skills

Python, React, AWS.
"""


def split(**rules):
    return {chunk.id: chunk for chunk in split_markdown('doc.md', DOC, FileRules(language='es', **rules))}


def test_the_chunks_under_a_case_heading_carry_its_slug_and_the_others_none():
    chunks = split(cases={'case-a': 'Case A', 'case-c': 'Case C'})

    assert {chunk_id: chunk.case for chunk_id, chunk in chunks.items()} == {
        'doc/case-a/es': 'case-a',
        'doc/case-a/en': 'case-a',
        'doc/case-c': 'case-c',
        'doc/skills': None,
    }


def test_a_draft_case_has_no_chunk_so_no_key():
    chunks = split(cases={'case-b': 'Case B'})
    assert not any(chunk.case == 'case-b' for chunk in chunks.values())


def test_an_excluded_case_has_no_chunk_so_no_key():
    chunks = split(cases={'case-c': 'Case C'}, exclude=('Case C',))
    assert not any(chunk.case for chunk in chunks.values())


def test_stack_areas_land_on_every_chunk_under_their_paths_in_a_fixed_order():
    chunks = split(stack={'ai': ('Skills', 'Case A › EN'), 'backend': ('Skills',)})

    assert chunks['doc/skills'].areas == ('backend', 'ai')
    assert chunks['doc/case-a/en'].areas == ('ai',)
    assert chunks['doc/case-a/es'].areas == ()


def test_the_keys_never_change_a_chunks_id_or_hash():
    plain = split()
    keyed = split(cases={'case-a': 'Case A'}, stack={'infra': ('Skills',)})
    assert {chunk_id: chunk.hash for chunk_id, chunk in plain.items()} == {
        chunk_id: chunk.hash for chunk_id, chunk in keyed.items()
    }


@pytest.mark.parametrize(
    'rules',
    [{'cases': {'case-z': 'Case Z'}}, {'stack': {'backend': ('Skills', 'Nowhere')}}],
    ids=['case', 'stack'],
)
def test_a_declared_path_that_names_no_heading_fails(rules):
    with pytest.raises(ChunkingError, match='names no heading'):
        split(**rules)


@pytest.mark.parametrize(
    ('rules', 'message'),
    [
        ({'cases': {'Case A': 'Case A'}}, 'case slug'),
        ({'cases': {'case_a': 'Case A'}}, 'case slug'),
        ({'stack': {'devops': ('Skills',)}}, 'stack area'),
        ({'cases': {'a' * (CASE_SLUG_MAX_CHARS + 1): 'Case A'}}, 'longer than 64 characters'),
    ],
)
def test_a_bad_key_is_refused(rules, message):
    with pytest.raises(ChunkingError, match=message):
        FileRules(language='es', **rules)


def test_two_slugs_naming_the_same_heading_fail():
    with pytest.raises(ChunkingError, match='"case-a" and "case-b" name the same heading'):
        split(cases={'case-a': 'Case A', 'case-b': 'Case A'})


# Front matter

FRONT = '---\nindexed: true\nlanguage: es\n{meta}\n---\n' + DOC


@pytest.mark.parametrize(
    ('meta', 'error'),
    [
        ('cases: [Case A]', '"cases" must map case slugs to heading paths'),
        ('cases:\n  case-a: [Case A]', '"cases" must map case slugs to heading paths'),
        ('cases:\n  Case-A: Case A', "new.md: case slug 'Case-A'"),
        ('stack: [backend]', '"stack" must map stack areas to non-empty lists'),
        ('stack:\n  backend: Skills', '"stack" must map stack areas to non-empty lists'),
        ('stack:\n  backend: []', '"stack" must map stack areas to non-empty lists'),
        ('stack:\n  devops: [Skills]', "new.md: stack area 'devops'"),
        ('cases:\n  case-z: Case Z', 'new.md: "Case Z" names no heading'),
        ('stack:\n  ai: [Nowhere]', 'new.md: "Nowhere" names no heading'),
    ],
)
def test_a_bad_key_in_the_front_matter_fails_the_run_naming_the_file(meta, error):
    with pytest.raises(KnowledgeError, match=error.replace('[', r'\[').replace(']', r'\]')):
        chunks_of('new.md', FRONT.format(meta=meta))


def test_the_front_matter_keys_reach_the_chunks():
    chunks = chunks_of('new.md', FRONT.format(meta='cases:\n  case-a: Case A\nstack:\n  frontend: [Skills]'))
    by_id = {chunk.id: chunk for chunk in chunks}
    assert by_id['new/case-a/en'].case == 'case-a'
    assert by_id['new/skills'].areas == ('frontend',)


def test_one_slug_declared_by_two_files_fails_the_run(tmp_path):
    for name in ('a.md', 'b.md'):
        (tmp_path / name).write_text(FRONT.format(meta='cases:\n  case-a: Case A'), encoding='utf-8')
    with pytest.raises(KnowledgeError, match='"case-a" is declared by both a.md and b.md'):
        load_chunks(tmp_path)


# The real knowledge/


def test_the_real_knowledge_knows_the_five_published_cases_and_the_four_areas():
    chunks = load_chunks()

    assert {chunk.case for chunk in chunks if chunk.case} == PUBLISHED_SLUGS
    assert {area for chunk in chunks for area in chunk.areas} == set(STACK_AREAS)
    for slug in PUBLISHED_SLUGS:
        assert {chunk.language for chunk in chunks if chunk.case == slug} == {'es', 'en'}, slug


def test_cases_5_and_6_and_draft_lines_carry_no_key():
    chunks = load_chunks()

    assert not [chunk.id for chunk in chunks if chunk.id.startswith(('home-cases/caso-5', 'home-cases/caso-6'))]
    keyed = [chunk for chunk in chunks if chunk.case or chunk.areas]
    assert not [chunk.id for chunk in keyed if '[PENDIENTE' in chunk.text or '[PENDING' in chunk.text]
    # A case's chunks all sit under its own heading
    assert all(chunk.id.startswith('home-cases/caso-') for chunk in chunks if chunk.case)


def test_the_case_tools_description_lists_exactly_the_published_slugs():
    description = (TOOLS_DIR / 'get_case_study.md').read_text(encoding='utf-8')
    declared = {chunk.case for chunk in load_chunks() if chunk.case}
    quoted = set(re.findall(r'`([^`]+)`', description))
    slug_shaped = {value for value in quoted if CASE_SLUG.match(value)}

    assert declared <= quoted, f'missing from the description: {sorted(declared - quoted)}'
    # Besides the slugs, only the argument names and the languages may be quoted
    assert slug_shaped - declared <= {'slug', 'language', 'es', 'en'}
