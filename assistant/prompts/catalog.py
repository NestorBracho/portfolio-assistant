"""The catalog of page events and triggers (FR61, AD-37): read, checked and put in canonical form.

`catalog.json` holds a manual version (`catalog-v<number>`) and its entries: id, kind (`event` or `trigger`), whether
it is significant, the label the model reads and one phrase per language. The phrases and labels reach the model
through the history, so the prompt hash covers the canonical form (AD-8): an edit to the catalog needs a new prompt
version, and a new catalog version for the widget's cache. The file is public text (NFR26).

This module returns plain data; `config.wiring` builds the core's `Catalog` from it.
"""

import json
import re
from pathlib import Path

from assistant.prompts.versions import read_text

CATALOG_PATH = Path(__file__).resolve().parent / 'catalog.json'
LANGUAGES = ('es', 'en')
KINDS = ('event', 'trigger')
# The shape the API accepts for an event id: anything else is refused before it reaches the runner
MAX_ID_LENGTH = 64
ID_PATTERN = re.compile(r'(?=.{1,64}\Z)[a-z0-9]+(-[a-z0-9]+)*')
# At most 32 characters, as `Message.catalog_version` holds
VERSION_PATTERN = re.compile(r'catalog-v[1-9][0-9]{0,22}')
_ENTRY_KEYS = {'id', 'kind', 'significant', 'label', 'phrases'}


class CatalogError(ValueError):
    """The catalog file does not have the shape this module documents."""


def parse_catalog(text):
    """The catalog in `text`, checked: a dict with `version` and `entries`, each entry a dict of exactly the documented
    keys. Raises `CatalogError` naming the first problem."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise CatalogError(f'the catalog is not JSON: {error}') from None
    if not isinstance(data, dict) or set(data) != {'version', 'entries'}:
        raise CatalogError('the catalog must be an object with exactly "version" and "entries"')
    version = data['version']
    if not isinstance(version, str) or VERSION_PATTERN.fullmatch(version) is None:
        raise CatalogError(f'the catalog version must look like catalog-v1, not {version!r}')
    entries = data['entries']
    if not isinstance(entries, list):
        raise CatalogError('"entries" must be a list')
    seen = set()
    for position, entry in enumerate(entries, start=1):
        _check_entry(position, entry)
        if entry['id'] in seen:
            raise CatalogError(f'the id {entry["id"]} appears more than once')
        seen.add(entry['id'])
    return {'version': version, 'entries': entries}


def _check_entry(position, entry):
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        raise CatalogError(f'entry {position} must have exactly the keys {sorted(_ENTRY_KEYS)}')
    entry_id = entry['id']
    if not isinstance(entry_id, str) or ID_PATTERN.fullmatch(entry_id) is None:
        raise CatalogError(f'entry {position}: the id must be a lowercase slug of at most {MAX_ID_LENGTH} characters')
    if entry['kind'] not in KINDS:
        raise CatalogError(f'{entry_id}: the kind must be one of {KINDS}')
    if not isinstance(entry['significant'], bool):
        raise CatalogError(f'{entry_id}: "significant" must be true or false')
    if not isinstance(entry['label'], str) or not entry['label'].strip():
        raise CatalogError(f'{entry_id}: the label must be non-empty text')
    phrases = entry['phrases']
    if not isinstance(phrases, dict) or set(phrases) != set(LANGUAGES):
        raise CatalogError(f'{entry_id}: "phrases" must have exactly the languages {LANGUAGES}')
    for language, phrase in phrases.items():
        if not isinstance(phrase, str) or not phrase.strip():
            raise CatalogError(f'{entry_id}: the {language} phrase must be non-empty text')


def load_catalog(path=CATALOG_PATH):
    """The committed catalog, checked. A missing file raises."""
    text = read_text(path)
    if text is None:
        raise FileNotFoundError(f'the catalog {path} does not exist')
    return parse_catalog(text)


def public_catalog(catalog):
    """What the API serves to the widget: the version and each entry's id, kind, significance and phrases. The
    label is for the model only."""
    return {
        'version': catalog['version'],
        'entries': [
            {key: entry[key] for key in ('id', 'kind', 'significant', 'phrases')} for entry in catalog['entries']
        ],
    }
