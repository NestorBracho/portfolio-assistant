"""What Clio can do, as the `grounded` judge reads it (FR105, AD-47): built from her own sources, never hand-copied.

Clio's claims about herself (she can pass a visitor's details on, Nestor receives them by email and replies himself,
she looks up a case or reads free slots) are true because her system prompt and her tools' definitions say so, and the
judge sees neither: it reads only the sections the turn retrieved or its tools returned. `capabilities()` gives it a
short list, read at run time from the committed files, so the list cannot drift from what Clio is told:

  - the first sentence of each tool's description in `assistant/prompts/tools/`, which says what the tool does, for
    every tool the evaluations know (`evals.cases.TOOL_NAMES`);
  - each sentence of the prompt template (`assistant/prompts/clio.md`, its body) that holds one of `PROMPT_MARKERS`:
    what happens to a visitor's details and conversation, and where her rules are published.

Every source is public: the repository is. A marker no sentence holds raises `CapabilitiesError`, so a reworded prompt
fails a test instead of quietly shrinking the list. Pure Python over the prompt files: no Django, no network.
"""

import re

from assistant.prompts.versions import TEMPLATE_PATH, read_template, read_text, read_tool_descriptions
from evals.cases import TOOL_NAMES

# The prompt's statements about the lead flow and privacy, each found by a phrase it must hold
PROMPT_MARKERS = (
    'receives these details by email',
    'empties it after 90 days',
    'already passed on to Nestor stays with him',
    'public on GitHub',
)

HEADING = "## What Clio can do (her tools' definitions and her system prompt, given to her on every turn)"

# A sentence ends at `.`, `?` or `!` followed by space and a capital (accented too), a backtick, a quote or an opening
# mark; a path like `/es/cv/` inside one does not end it. The prompt and the tool descriptions use no abbreviation such
# as "e.g." that would end one early
_SENTENCE_END = re.compile(r'(?<=[.?!])\s+(?=[A-ZÁÉÍÓÚÑ`"(¿¡])')
_EMPHASIS = re.compile(r'\*\*')
# A list item's number or bullet at the start of a line
_ITEM = re.compile(r'^(?:\d+\.|[-*])\s+')


class CapabilitiesError(ValueError):
    """A source the list is built from no longer says what the list needs."""


def sentences(text: str) -> list[str]:
    """The sentences of a Markdown text, its list markers and bold marks removed and its whitespace made single
    spaces."""
    lines = (_ITEM.sub('', line.strip()) for line in text.splitlines())
    flat = _EMPHASIS.sub('', ' '.join(' '.join(lines).split()))
    return [sentence.strip() for sentence in _SENTENCE_END.split(flat) if sentence.strip()]


def tool_lines(names=TOOL_NAMES, descriptions=None) -> list[str]:
    """`name: first sentence of its description`, per tool, in `names` order."""
    descriptions = read_tool_descriptions(names) if descriptions is None else descriptions
    return [f'{name}: {sentences(descriptions[name])[0]}' for name in names]


def prompt_lines(template_body: str | None = None, markers=PROMPT_MARKERS) -> list[str]:
    """Each sentence of the prompt's body holding a marker, once, in the prompt's order. Raises `CapabilitiesError`
    naming a marker no sentence holds."""
    if template_body is None:
        template_body = read_template(read_text(TEMPLATE_PATH))[1]
    found = sentences(template_body)
    missing = [marker for marker in markers if not any(marker in sentence for sentence in found)]
    if missing:
        raise CapabilitiesError(f'the prompt template no longer holds a sentence with {", ".join(map(repr, missing))}')
    return [sentence for sentence in found if any(marker in sentence for marker in markers)]


def capabilities() -> str:
    """The list the judge reads with the knowledge of a `grounded` case: what each tool does, then what the prompt
    says about a visitor's details, their conversation and Clio's published rules."""
    lines = [
        HEADING,
        '',
        'Her tools, each with the first sentence of its definition:',
        *(f'- {line}' for line in tool_lines()),
        '',
        'What her system prompt tells her about contact requests, memory and her rules:',
        *(f'- {line}' for line in prompt_lines()),
    ]
    return '\n'.join(lines)
