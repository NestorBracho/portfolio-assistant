"""AD-8: Clio's system prompt has a manual version, and its hash is recorded for every version shipped. From phase 4
the hash also covers each tool's full definition as the model receives it (name, description and input schema). From
phase 5 the same record holds the input guardrail's version (`guard-vN`) and hash (AD-45)."""

import json
import re
import subprocess
from pathlib import Path
from string import Template

import pytest

from assistant.prompts.catalog import load_catalog
from assistant.prompts.versions import (
    GUARD_VERSION,
    GUARDRAIL_PROMPT_PATH,
    LOG_PATH,
    RECORD_PATH,
    TEMPLATE_PATH,
    TOOLS_DIR,
    guard_hash,
    prompt_hash,
    read_log,
    read_template,
    read_text,
    read_tool_descriptions,
)
from config import wiring
from config.wiring import CLIO_TOOLS, tool_definitions

REPO = Path(__file__).resolve().parent.parent
BASE_REF = 'origin/main'

EXPECTED_SLOTS = [
    'log',
    'current_datetime',
    'page_language',
    'page_path',
    'page_title',
    'section',
    'fragment',
    'memory',
]

TEMPLATE = '---\nversion: clio-v9\n---\n# Clio\n\n${log}\n'

# Phase 3's evaluation cases name these rules by number (story 8.1), so each number keeps its meaning.
RULES = {
    1: 'You always answer.',
    2: 'Only what is in the log.',
    3: 'No rates, dates or commitments.',
    4: 'Content rules.',
    5: 'Honest about being an AI.',
    6: 'Short answers.',
    7: 'Language.',
    8: 'Stay in your role.',
    9: 'The visit line.',
    10: 'Memory only from this conversation.',
    11: 'Stay on topic.',
}

# FR21: the shape of the citation line that story 6.5's `generate` parses. Keep the two in step.
SOURCES_LINE = '`[sources: <id>, <id>]`'
SECTION_TAG = '`<section id="..." title="...">`'


def _no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    assert not duplicates, f'{RECORD_PATH.name} lists {duplicates} more than once'
    return dict(pairs)


def _parse_record(text):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys)


def _record():
    return _parse_record(RECORD_PATH.read_text(encoding='utf-8'))


def _git(*args):
    return subprocess.run(['git', *args], cwd=REPO, capture_output=True, text=True, encoding='utf-8')


def _record_on_main():
    """The record as committed on origin/main, or an empty one before it first lands there."""
    ref = _git('rev-parse', '--verify', '--quiet', f'{BASE_REF}^{{commit}}')
    assert ref.returncode == 0, f'{BASE_REF} is missing: fetch it (CI checks out with fetch-depth: 0)'
    path = RECORD_PATH.relative_to(REPO).as_posix()
    if _git('cat-file', '-e', f'{BASE_REF}:{path}').returncode != 0:
        return {}
    shown = _git('show', f'{BASE_REF}:{path}')
    assert shown.returncode == 0, shown.stderr
    return _parse_record(shown.stdout)


def test_the_record_is_only_appended_to():
    record = _record()
    changed = {
        version: (digest, record.get(version))
        for version, digest in _record_on_main().items()
        if record.get(version) != digest
    }
    assert not changed, (
        f'{RECORD_PATH.name} changed or removed versions already on {BASE_REF} (AD-8): {changed}. '
        'Restore them and record the change under a new version.'
    )


def _sent_tools():
    return [definition.as_sent() for definition in tool_definitions()]


def test_the_hash_of_the_template_log_and_tools_is_recorded_for_the_version():
    template_text = read_text(TEMPLATE_PATH)
    version, _ = read_template(template_text)
    actual = prompt_hash(template_text, read_log(LOG_PATH), _sent_tools(), load_catalog())
    record = _record()

    assert version in record, (
        f'{version} has no entry in {RECORD_PATH.name}. Add "{version}": "{actual}" to the record '
        '(one entry per version, never edit or remove an old one).'
    )
    expected = record[version]
    assert actual == expected, (
        f'The prompt template or the log changed but the version did not (AD-8).\n'
        f'  version:  {version}\n  expected: {expected}\n  actual:   {actual}\n'
        f'Bump "version" in {TEMPLATE_PATH.name} and add the new version with hash {actual} to {RECORD_PATH.name}.'
    )


def test_the_template_has_exactly_the_expected_slots():
    _, body = read_template(read_text(TEMPLATE_PATH))
    template = Template(body)
    found = template.get_identifiers()
    assert template.is_valid(), f'the template has a malformed "$" placeholder; expected only {EXPECTED_SLOTS}'
    assert sorted(found) == sorted(EXPECTED_SLOTS), f'expected slots {EXPECTED_SLOTS}, found {found}'


def test_the_version_is_clio_v_and_a_number():
    version, _ = read_template(read_text(TEMPLATE_PATH))
    assert re.fullmatch(r'clio-v[1-9]\d*', version), f'{version!r} is not of the form clio-v<N>'


RECORDED = r'(clio|guard)-v[1-9]\d*'


def test_the_record_maps_versions_to_sha256_hashes():
    record = _record()
    assert record
    for version, digest in record.items():
        assert re.fullmatch(RECORDED, version), f'{version!r} is not of the form clio-v<N> or guard-v<N>'
        assert re.fullmatch(r'[0-9a-f]{64}', digest), f'{version}: {digest!r} is not a 64-character hex SHA-256'


def _highest(prefix):
    return max((v for v in _record() if v.startswith(prefix)), key=lambda v: int(v.removeprefix(prefix)))


def test_the_version_is_the_highest_recorded():
    version, _ = read_template(read_text(TEMPLATE_PATH))
    highest = _highest('clio-v')
    assert version == highest, f'{version} is not the highest recorded version ({highest}); never reuse or roll back'


def test_a_bom_prefixed_template_reads_and_hashes_like_the_plain_one():
    assert read_template('﻿' + TEMPLATE) == read_template(TEMPLATE)
    assert prompt_hash('﻿' + TEMPLATE, None) == prompt_hash(TEMPLATE, None)


def test_the_body_is_the_text_after_the_front_matter():
    assert read_template(TEMPLATE) == ('clio-v9', '# Clio\n\n${log}\n')


def test_crlf_template_reads_like_lf():
    assert read_template(TEMPLATE.replace('\n', '\r\n')) == read_template(TEMPLATE)


@pytest.mark.parametrize('text', ['# no front matter\n', '---\ntitle: Clio\n---\nbody\n'], ids=['none', 'no-version'])
def test_a_template_without_a_version_is_refused(text):
    with pytest.raises(ValueError):
        read_template(text)


def test_line_endings_do_not_change_the_hash():
    log = 'line one\nline two\n'
    assert prompt_hash(TEMPLATE.replace('\n', '\r\n'), log.replace('\n', '\r\n')) == prompt_hash(TEMPLATE, log)


def test_without_a_log_the_hash_covers_the_template_alone():
    assert prompt_hash(TEMPLATE, None) != prompt_hash(TEMPLATE, '')
    assert prompt_hash(TEMPLATE, None) != prompt_hash(TEMPLATE, 'the log')


def test_a_change_to_the_template_or_the_log_changes_the_hash():
    base = prompt_hash(TEMPLATE, 'the log')
    assert prompt_hash(TEMPLATE + ' ', 'the log') != base
    assert prompt_hash(TEMPLATE, 'the log.') != base
    assert re.fullmatch(r'[0-9a-f]{64}', base)


def _body():
    return read_template(read_text(TEMPLATE_PATH))[1]


def _flat(text):
    """The text with every run of whitespace as one space, so rewrapping a paragraph changes nothing."""
    return ' '.join(text.split())


def test_rules_1_to_11_keep_their_numbers_and_titles():
    found = {int(number): title for number, title in re.findall(r'^(\d+)\. \*\*(.+?)\*\*', _body(), re.MULTILINE)}
    assert found == RULES


def test_rule_2_bounds_the_log_to_the_core_and_this_questions_sections():
    match = re.search(r'^2\. .*?(?=^3\. )', _body(), re.MULTILINE | re.DOTALL)
    assert match, 'rule 2 is not followed by rule 3'
    rule = _flat(match[0])
    assert 'core' in rule
    assert 'sections found for that question' in rule


def test_the_prompt_describes_the_slot_as_the_core_then_labelled_sections():
    body = _body()
    assert SECTION_TAG in body
    assert body.index('**The core**') < body.index('**The sections**') < body.index('<log>\n${log}\n</log>')
    assert 'the core wins' in _flat(body)


def test_the_prompt_asks_for_one_sources_line_in_the_documented_shape():
    body = _body()
    assert body.count(SOURCES_LINE) == 1
    citing = _flat(body[body.index('# Citing sections') :])
    assert 'never the core' in citing
    assert 'add no such line' in citing
    # Rule 9's visit line stays the final line: a goodbye carries no sources line, so the marker is always last
    assert 'visit line of rule 9, it stays the final line and you add no sources line' in citing


# The tools in the hash (AD-8, AD-29)

TOOL = {'name': 't', 'description': 'Does t.', 'input_schema': {'type': 'object', 'properties': {}}}


def test_without_tools_the_hash_is_the_one_before_phase_4():
    assert prompt_hash(TEMPLATE, 'the log', None) == prompt_hash(TEMPLATE, 'the log')
    assert prompt_hash(TEMPLATE, 'the log', []) != prompt_hash(TEMPLATE, 'the log')


@pytest.mark.parametrize(
    'edited',
    [
        {**TOOL, 'name': 'u'},
        {**TOOL, 'description': 'Does t, better.'},
        {**TOOL, 'input_schema': {'type': 'object', 'properties': {'a': {'type': 'string'}}}},
    ],
    ids=['name', 'description', 'schema'],
)
def test_any_edit_to_a_tool_definition_changes_the_hash(edited):
    assert prompt_hash(TEMPLATE, 'the log', [edited]) != prompt_hash(TEMPLATE, 'the log', [TOOL])


def test_the_tools_hash_ignores_key_order_but_not_tool_order():
    reordered = dict(reversed(list(TOOL.items())))
    other = {**TOOL, 'name': 'u'}
    assert prompt_hash(TEMPLATE, None, [reordered]) == prompt_hash(TEMPLATE, None, [TOOL])
    assert prompt_hash(TEMPLATE, None, [TOOL, other]) != prompt_hash(TEMPLATE, None, [other, TOOL])


def test_a_definition_edited_without_a_version_bump_fails_naming_the_hash_to_record(monkeypatch):
    sent = _sent_tools()
    sent[0] = {**sent[0], 'description': sent[0]['description'] + ' Edited.'}
    monkeypatch.setattr(f'{__name__}._sent_tools', lambda: sent)
    expected = prompt_hash(read_text(TEMPLATE_PATH), read_log(LOG_PATH), sent, load_catalog())

    with pytest.raises(AssertionError) as raised:
        test_the_hash_of_the_template_log_and_tools_is_recorded_for_the_version()

    assert expected in str(raised.value)


def test_every_clio_tool_has_a_description_and_nothing_else_is_in_the_folder():
    descriptions = read_tool_descriptions(CLIO_TOOLS)
    assert all(description.strip() for description in descriptions.values())
    assert sorted(path.stem for path in TOOLS_DIR.glob('*.md')) == sorted(CLIO_TOOLS)


def test_the_prompt_carries_anthropics_line_for_tools_without_thinking():
    assert (
        'When you use a tool, you may say a brief sentence first. If no tool can express what the user asked for, say '
        'so instead of guessing. Do not include internal or system XML tags in your response.'
    ) in _flat(_body())


def test_the_prompt_lets_tool_sections_be_cited_and_only_those():
    body = _body()
    tools = _flat(body[body.index('# Tools') : body.index('# The log')])
    assert 'get_case_study' in tools and 'get_stack' in tools
    assert 'never cite a section that neither the log nor a tool gave you' in tools
    assert 'think' not in tools.lower()


def test_a_catalog_edited_without_a_version_bump_fails_naming_the_hash_to_record(monkeypatch):
    # Story 15.2 (AD-8, AD-37): the catalog's labels and phrases reach the model, so the hash covers them
    catalog = load_catalog()
    edited = {**catalog, 'entries': [{**catalog['entries'][0], 'label': 'an edited label'}, *catalog['entries'][1:]]}
    monkeypatch.setattr(f'{__name__}.load_catalog', lambda: edited)
    expected = prompt_hash(read_text(TEMPLATE_PATH), read_log(LOG_PATH), _sent_tools(), edited)

    with pytest.raises(AssertionError) as raised:
        test_the_hash_of_the_template_log_and_tools_is_recorded_for_the_version()

    assert expected in str(raised.value)


# The input guardrail's version and hash (AD-8, AD-45)


def test_the_guard_hash_is_recorded_for_its_version():
    version, actual = wiring.current_guard()
    record = _record()
    assert version == GUARD_VERSION
    assert version in record, (
        f'{version} has no entry in {RECORD_PATH.name}. Add "{version}": "{actual}" to the record '
        '(one entry per version, never edit or remove an old one).'
    )
    expected = record[version]
    assert actual == expected, (
        f'The input guardrail changed but its version did not (AD-8, AD-45).\n'
        f'  version:  {version}\n  expected: {expected}\n  actual:   {actual}\n'
        f'Bump GUARD_VERSION in versions.py and add the new version with hash {actual} to {RECORD_PATH.name}.'
    )


def test_the_guard_version_is_guard_v_and_a_number_and_the_highest_recorded():
    assert re.fullmatch(r'guard-v[1-9]\d*', GUARD_VERSION)
    assert GUARD_VERSION == _highest('guard-v')


def test_the_guard_hash_covers_the_code_that_decides_the_verdicts():
    modules = wiring.guardrail_modules()
    assert set(modules) == {
        'guardrails/__init__.py',
        'guardrails/patterns.py',
        'guardrails/language.py',
        'stages/input_guardrail.py',
        'confidential.py',
    }


@pytest.mark.parametrize('part', ['text', 'module'])
def test_a_guardrail_change_without_a_version_bump_fails_naming_the_hash_to_record(monkeypatch, part):
    modules, texts = wiring.guardrail_modules(), wiring.guardrail_texts()
    if part == 'text':
        texts['injection']['en'] = [texts['injection']['en'][0] + ' Edited.', *texts['injection']['en'][1:]]
        monkeypatch.setattr(wiring, 'guardrail_texts', lambda: texts)
    else:
        modules['guardrails/patterns.py'] += '\n# an edited pattern\n'
        monkeypatch.setattr(wiring, 'guardrail_modules', lambda: modules)
    expected = guard_hash(modules, read_text(GUARDRAIL_PROMPT_PATH), texts)

    with pytest.raises(AssertionError) as raised:
        test_the_guard_hash_is_recorded_for_its_version()

    assert expected in str(raised.value)


def test_the_guard_hash_labels_its_parts():
    modules, texts = {'patterns.py': 'x = 1\n'}, {'injection': {'en': ['a']}}
    base = guard_hash(modules, None, texts)
    assert guard_hash(modules, '', texts) != base
    assert guard_hash({'patterns.py': 'x = 1\r\n'}, None, texts) == base
    assert guard_hash({'other.py': 'x = 1\n'}, None, texts) != base
    assert guard_hash(modules, None, {'injection': {'en': ['b']}}) != base
    assert re.fullmatch(r'[0-9a-f]{64}', base)
