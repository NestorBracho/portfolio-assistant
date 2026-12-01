"""The citation marker (story 6.5): `split` takes it off the answer, `cite` keeps only retrieved sections."""

import pytest

from assistant.core.citations import cite, split
from assistant.core.ports import Section

SECTIONS = (Section('cv/a', 'CV › A', '/en/cv/'), Section('case/b', 'Cases › B', None))


@pytest.mark.parametrize(
    ('answer', 'text', 'ids'),
    [
        ('Text.\n\n[sources: cv/a, case/b]', 'Text.', ('cv/a', 'case/b')),
        ('Text.\n[sources: cv/a]', 'Text.', ('cv/a',)),
        ('Text.\n\n[sources: cv/a]\n\n  \n', 'Text.', ('cv/a',)),
        ('Text.\r\n\r\n[sources: cv/a,case/b]\r\n', 'Text.', ('cv/a', 'case/b')),
        ('Text.\n  [sources:   cv/a ,  case/b  ]  ', 'Text.', ('cv/a', 'case/b')),
        ('First.\n\nSecond.\n\n[sources: cv/a]', 'First.\n\nSecond.', ('cv/a',)),
    ],
    ids=['cited', 'one-newline', 'trailing-blank-lines', 'crlf', 'loose-spacing', 'multi-paragraph'],
)
def test_a_well_formed_marker_is_taken_off_and_its_ids_returned_in_order(answer, text, ids):
    assert split(answer) == (text, ids)


@pytest.mark.parametrize(
    'answer',
    [
        'Text.',
        'Text.\n\n[sources:]',
        'Text.\n\n[sources: ]',
        'Text.\n\n[Sources: cv/a]',
        'Text.\n\n[fuentes: cv/a]',
        'Text.\n\n[sources: cv/a]\n\nMore text.',
        'Text.\n\n[sources: cv/a',
        'Text.\n\n[sources: cv/a, , case/b]',
        'Text.\n\n[sources: cv/a,]',
        'Text.\n\n[sources: [cv/a]]',
        'Text. [sources: cv/a]',
        '[sources: cv/a]',
        '\n\n[sources: cv/a]\n',
        '',
        '   \n',
    ],
    ids=[
        'no-marker',
        'empty-marker',
        'blank-marker',
        'capitalised-label',
        'other-label',
        'marker-not-last',
        'unclosed',
        'empty-id',
        'trailing-comma',
        'nested-brackets',
        'marker-inline',
        'only-a-marker',
        'only-a-marker-with-blank-lines',
        'empty-answer',
        'blank-answer',
    ],
)
def test_without_a_well_formed_marker_the_answer_is_unchanged_and_cites_nothing(answer):
    assert split(answer) == (answer, ())


def test_cite_keeps_retrieved_ids_in_cited_order():
    assert cite(('case/b', 'cv/a'), SECTIONS) == ('case/b', 'cv/a')


def test_cite_drops_invented_core_and_repeated_ids():
    assert cite(('cv/a', 'made/up', 'knowledge/log.md', 'cv/a'), SECTIONS) == ('cv/a',)


def test_without_sections_nothing_is_cited():
    assert cite(('cv/a', 'case/b'), ()) == ()
