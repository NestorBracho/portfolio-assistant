"""The citation marker Clio ends a cited answer with, and the sections it may cite (story 6.5, AD-17, AD-20).

The contract, approved in story 6.4: the answer's last non-blank line is exactly `[sources: <id>, <id>]`, with the
label `sources` in both languages and the ids separated by `, `. A missing or malformed marker is never an error: the
answer is left as written and cites nothing. Standard library only (AD-1).
"""

import re
from collections.abc import Iterable

from assistant.core.ports import Section

MARKER = re.compile(r'^\[sources:\s*([^\[\]]+?)\s*\]$')


def split(answer: str) -> tuple[str, tuple[str, ...]]:
    """The answer without its marker, and the ids the marker lists, in order.

    Without a well-formed marker on the last non-blank line, or when nothing but the marker was written, the answer
    comes back unchanged with no ids: a turn is never left with a blank answer.
    """
    lines = answer.splitlines(keepends=True)
    last = next((index for index in range(len(lines) - 1, -1, -1) if lines[index].strip()), None)
    if last is None:
        return answer, ()
    match = MARKER.match(lines[last].strip())
    if match is None:
        return answer, ()
    ids = tuple(part.strip() for part in match.group(1).split(','))
    if not all(ids):
        return answer, ()
    text = ''.join(lines[:last]).rstrip()
    if not text:
        return answer, ()
    return text, ids


def cite(ids: Iterable[str], sections: Iterable[Section]) -> tuple[str, ...]:
    """The ids of `ids` that name a retrieved section, in cited order and without repeats.

    The sections are the chunks retrieved for the turn, never the core, so an invented id, the core's id and a
    section that was not retrieved are all dropped.
    """
    retrieved = {section.id for section in sections}
    return tuple(dict.fromkeys(id_ for id_ in ids if id_ in retrieved))
