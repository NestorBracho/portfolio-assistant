"""The tab title's absence line (story 15.3: FR64, AD-42, NFR24)."""

import pytest

from assistant.core.absence import MAX_LENGTH, TEMPLATE_ID, absence_line, absence_line_for, topic_for
from assistant.core.ports import Section
from config import wiring

ES = 'Sobre {topic}, te decía…'
EN = 'About {topic}, I was saying…'


def test_the_topic_is_the_first_cited_sections_last_heading():
    sources = (Section('cv/en/summary', 'EN › Summary', '/en/cv/'), Section('faq/x', 'FAQ › Other', None))
    assert topic_for(sources, 'A page') == 'Summary'


def test_a_title_without_a_heading_path_is_the_topic_whole():
    assert topic_for((Section('post/x', 'Un post', 'https://example.com/x'),), None) == 'Un post'


def test_a_decomposed_accent_counts_as_one_character():
    composed = 'x' * 10 + 'é'
    decomposed = 'x' * 10 + 'e\u0301'
    assert absence_line(ES, decomposed) == absence_line(ES, composed) == f'Sobre {composed}, te decía…'


def test_a_language_the_template_lacks_falls_back():
    catalog = wiring.build_catalog()
    assert absence_line_for(catalog, 'fr', 'en', (), 'WMS') == 'About WMS, I was saying…'


def test_without_a_citation_the_topic_is_the_page_title():
    assert topic_for((), 'El WMS') == 'El WMS'


def test_without_a_citation_or_a_page_title_there_is_no_topic():
    assert topic_for((), None) is None


@pytest.mark.parametrize(
    ('template', 'topic', 'line'),
    [
        (ES, 'el WMS', 'Sobre el WMS, te decía…'),
        (EN, 'the WMS', 'About the WMS, I was saying…'),
        (ES, '  Perfil \n', 'Sobre Perfil, te decía…'),
    ],
)
def test_a_topic_that_fits_fills_the_template(template, topic, line):
    assert absence_line(template, topic) == line
    assert len(line) <= MAX_LENGTH


@pytest.mark.parametrize(
    ('template', 'topic'),
    [
        # Nestor's decision: a topic that does not fit whole gives no line, never a cut word
        (EN, 'Professional experience'),
        (ES, 'Experiencia profesional'),
        (EN, None),
        (EN, '   '),
        (None, 'the WMS'),
        ('', 'the WMS'),
        ('No slot here', 'the WMS'),
        ('{topic} and {topic}', 'x'),
    ],
)
def test_there_is_no_line_when_it_cannot_be_built_whole(template, topic):
    assert absence_line(template, topic) is None


def test_the_line_is_never_longer_than_a_tab_title():
    for size in range(40):
        line = absence_line(EN, 'x' * size)
        assert line is None or len(line) <= MAX_LENGTH
    assert absence_line(EN, 'x' * 7) is not None
    assert absence_line(EN, 'x' * 8) is None


def test_the_committed_catalog_holds_the_template_in_both_languages():
    catalog = wiring.build_catalog()
    sources = (Section('cases/wms', 'Cases › WMS', None),)
    assert absence_line_for(catalog, 'es', 'en', sources, None) == 'Sobre WMS, te decía…'
    assert absence_line_for(catalog, 'en', 'en', sources, None) == 'About WMS, I was saying…'
    assert catalog.event(TEMPLATE_ID) is not None


def test_a_catalog_without_the_template_gives_no_line():
    from assistant.core.catalog import Catalog

    assert absence_line_for(Catalog(), 'es', 'en', (), 'El WMS') is None
