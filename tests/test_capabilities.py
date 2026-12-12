"""Before story 18.2: the list of what Clio can do that the `grounded` judge reads, built from her prompt and her
tools' definitions, never hand-copied (FR105, AD-47)."""

import pytest

from assistant.prompts.versions import TEMPLATE_PATH, read_template, read_text, read_tool_descriptions
from evals.capabilities import (
    HEADING,
    PROMPT_MARKERS,
    CapabilitiesError,
    capabilities,
    prompt_lines,
    sentences,
    tool_lines,
)
from evals.cases import TOOL_NAMES

TEXT = capabilities()


def test_every_tool_is_listed_with_the_first_sentence_of_its_own_definition():
    descriptions = read_tool_descriptions(TOOL_NAMES)
    for name in TOOL_NAMES:
        first = sentences(descriptions[name])[0]
        assert f'- {name}: {first}' in TEXT
        # The sentence is the definition's own words, as committed
        assert ' '.join(descriptions[name].split()).startswith(first)


def test_the_true_capabilities_that_failed_grounded_are_in_the_list():
    # The claims the live run of PR #115 failed: passing a proposal on, email to Nestor who replies himself, the tools
    assert 'Passes the visitor' in TEXT and 'he receives them by email and replies himself' in TEXT
    assert "Nestor's booking calendar" in TEXT and "one of Nestor's case studies" in TEXT
    assert 'this system empties them after 90 days' in TEXT


def test_each_prompt_marker_brings_its_sentence_from_the_prompt_itself():
    body = ' '.join(read_template(read_text(TEMPLATE_PATH))[1].split()).replace('**', '')
    lines = prompt_lines()
    for marker in PROMPT_MARKERS:
        assert any(marker in line for line in lines), marker
    for line in lines:
        assert line in body and f'- {line}' in TEXT


def test_a_prompt_that_no_longer_says_it_fails_loudly():
    with pytest.raises(CapabilitiesError, match='public on GitHub'):
        prompt_lines('Nestor receives these details by email. It empties it after 90 days.', ('public on GitHub',))


def test_the_list_holds_no_invented_inventory():
    # It says what Clio can do, never what the archive holds: no count of posts or cases, no case's details
    assert TEXT.startswith(HEADING)
    for claim in ('four posts', 'three posts', 'WhatsApp', 'payments', 'reservations'):
        assert claim not in TEXT


def test_sentences_keep_paths_and_drop_markers():
    assert sentences('1. **Short.** Go to `/es/cv/` now. ¿Vale? Él sigue.\n- Next one.') == [
        'Short.',
        'Go to `/es/cv/` now.',
        '¿Vale?',
        'Él sigue.',
        'Next one.',
    ]


def test_a_tool_line_reads_the_given_descriptions():
    assert tool_lines(('a',), {'a': 'Does a thing. Then more.'}) == ['a: Does a thing.']
