"""The page-event catalog (story 15.2: FR61, AD-8, AD-37, NFR26)."""

import copy
import json

import pytest

from assistant.api.serializers import EVENT_ID
from assistant.core import catalog as core_catalog
from assistant.core import confidential
from assistant.core.catalog import Catalog, CatalogEntry, EntryKind
from assistant.prompts.catalog import (
    CATALOG_PATH,
    ID_PATTERN,
    LANGUAGES,
    CatalogError,
    load_catalog,
    parse_catalog,
    public_catalog,
)
from assistant.prompts.versions import prompt_hash
from config import wiring

ENTRY = {
    'id': 'owl-cv-first',
    'kind': 'event',
    'significant': True,
    'label': 'the visitor clicked the owl',
    'phrases': {'es': 'Hola.', 'en': 'Hello.'},
}


def _catalog(*entries, version='catalog-v1'):
    return json.dumps({'version': version, 'entries': list(entries)})


def test_the_committed_catalog_is_valid_and_versioned():
    catalog = load_catalog()
    assert catalog['version'].startswith('catalog-v')
    assert catalog['entries'], 'the catalog has at least one entry'
    for entry in catalog['entries']:
        assert set(entry['phrases']) == set(LANGUAGES)


def test_the_theme_has_its_five_events_and_only_the_protest_is_significant():
    # Story 15.4 (FR65): the ids blogweb's theme.js sends; the protest is stored, the rest pass
    entries = {entry['id']: entry for entry in load_catalog()['entries']}
    assert {entry_id for entry_id in entries if entry_id.startswith('theme-')} == {
        'theme-protest',
        'theme-give-in',
        'theme-back-to-dark',
        'theme-keeps-changing',
        'theme-system-light',
    }
    theme = {
        entry_id: entries.get(entry_id)
        for entry_id in (
            'theme-protest',
            'theme-give-in',
            'theme-back-to-dark',
            'theme-keeps-changing',
            'theme-system-light',
        )
    }
    assert all(entry is not None and entry['kind'] == 'event' for entry in theme.values()), theme
    assert {entry_id for entry_id, entry in theme.items() if entry['significant']} == {'theme-protest'}


TAB_IDS = {
    'tab-absence-line',
    'tab-keeps-talking-1',
    'tab-keeps-talking-2',
    'tab-notices-1',
    'tab-notices-2',
    'tab-notices-3',
    'tab-accepts-1',
    'tab-accepts-2',
    'tab-accepts-3',
}


def test_the_tab_titles_are_significant_events_of_at_most_28_characters():
    # Story 15.3 (FR64, NFR24): the widget sends only the last title shown, so every one is significant; the
    # template's fixed text fits too, and its slot appears once in each language
    entries = {entry['id']: entry for entry in load_catalog()['entries']}
    assert {entry_id for entry_id in entries if entry_id.startswith('tab-')} == TAB_IDS
    for entry_id in TAB_IDS:
        entry = entries[entry_id]
        assert (entry['kind'], entry['significant']) == ('event', True), entry_id
        for phrase in entry['phrases'].values():
            # The template leaves room for a topic of at least four characters
            limit = 24 if entry_id == 'tab-absence-line' else 28
            assert len(phrase.replace('{topic}', '')) <= limit, (entry_id, phrase)
            assert phrase.count('{topic}') == (1 if entry_id == 'tab-absence-line' else 0), (entry_id, phrase)


def test_the_catalog_is_public_text(settings):
    # NFR26: no confidential term; the terms come from the setting the evaluations use
    text = CATALOG_PATH.read_text(encoding='utf-8')
    assert confidential.find(text, settings.CONFIDENTIAL_TERMS) == ()


def test_every_layer_agrees_on_the_shape_of_an_id():
    assert ID_PATTERN.pattern == core_catalog.ID_PATTERN.pattern == EVENT_ID.pattern
    assert ID_PATTERN.fullmatch('a' * 64)
    assert not ID_PATTERN.fullmatch('a' * 65)


@pytest.mark.parametrize(
    'broken',
    [
        'not json',
        json.dumps([]),
        json.dumps({'version': 'catalog-v1'}),
        _catalog(version='v1'),
        _catalog(version='catalog-v' + '1' * 24),
        _catalog({**ENTRY, 'id': 'Owl CV'}),
        _catalog({**ENTRY, 'id': 'a' * 65}),
        _catalog({**ENTRY, 'kind': 'click'}),
        _catalog({**ENTRY, 'significant': 'yes'}),
        _catalog({**ENTRY, 'label': ' '}),
        _catalog({**ENTRY, 'phrases': {'es': 'Hola.'}}),
        _catalog({**ENTRY, 'phrases': {'es': 'Hola.', 'en': ''}}),
        _catalog({**ENTRY, 'extra': 1}),
        _catalog(ENTRY, ENTRY),
    ],
)
def test_a_malformed_catalog_is_refused(broken):
    with pytest.raises(CatalogError):
        parse_catalog(broken)


def test_the_public_catalog_leaves_the_label_out():
    served = public_catalog(parse_catalog(_catalog(ENTRY)))
    assert served == {
        'version': 'catalog-v1',
        'entries': [{'id': 'owl-cv-first', 'kind': 'event', 'significant': True, 'phrases': ENTRY['phrases']}],
    }


@pytest.mark.parametrize(('key', 'value'), [('label', 'another label'), ('phrases', {'es': 'Otra.', 'en': 'Other.'})])
def test_the_prompt_hash_covers_the_catalogs_labels_and_phrases(key, value):
    catalog = parse_catalog(_catalog(ENTRY))
    edited = copy.deepcopy(catalog)
    edited['entries'][0][key] = value
    assert prompt_hash('t', 'l', [], catalog) != prompt_hash('t', 'l', [], edited)
    assert prompt_hash('t', 'l', []) != prompt_hash('t', 'l', [], catalog)


def test_without_a_catalog_the_hash_is_the_one_before_epic_15():
    assert prompt_hash('t', 'l', []) == prompt_hash('t', 'l', [], None)


def test_wiring_builds_the_cores_catalog_from_the_file():
    built = wiring.build_catalog(parse_catalog(_catalog(ENTRY, {**ENTRY, 'id': 'start', 'kind': 'trigger'})))
    assert built.version == 'catalog-v1'
    assert built.event('owl-cv-first') == CatalogEntry(
        'owl-cv-first', EntryKind.EVENT, True, 'the visitor clicked the owl', ENTRY['phrases']
    )
    # A trigger is not an event, and an unknown id is nothing
    assert built.event('start') is None
    assert built.event('unknown') is None


def test_an_empty_catalog_knows_no_event():
    assert Catalog().event('owl-cv-first') is None
    assert Catalog().version is None


def test_a_phrase_falls_back_to_the_other_language():
    entry = CatalogEntry('x', EntryKind.EVENT, True, 'label', {'en': 'Hello.'})
    assert entry.phrase('es', 'en') == 'Hello.'
    assert entry.phrase('en', 'es') == 'Hello.'


# Story 15.6: the owl's trigger and its five phrases (FR63, FR67)


def test_the_committed_catalog_has_the_owl_trigger_and_its_five_phrases():
    entries = {entry['id']: entry for entry in load_catalog()['entries']}
    assert entries['owl-first-click']['kind'] == 'trigger'
    cycles = [entries[f'owl-cycle-{number}'] for number in range(1, 6)]
    assert all(entry['kind'] == 'event' and entry['significant'] for entry in cycles)
    assert [entry['phrases']['es'] for entry in cycles] == [
        '¿Sí?',
        'Eso era un ala.',
        '¿Comprobando si estoy viva? Técnicamente, no.',
        'Me doy la vuelta. Con dignidad.',
        'Me mudo de directorio.',
    ]


def test_no_owl_phrase_says_clicks_are_recorded():
    owl = [entry for entry in load_catalog()['entries'] if entry['id'].startswith('owl-')]
    words = ('click', 'clic', 'record', 'registr', 'count', 'cuent', 'track')
    for entry in owl:
        for phrase in entry['phrases'].values():
            assert not any(word in phrase.lower() for word in words), (entry['id'], phrase)
