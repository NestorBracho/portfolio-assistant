"""The citation marker Clio ends a cited answer with, and the sections it may cite (story 6.5, AD-17, AD-20).

The contract, approved in story 6.4: the answer's last non-blank line is exactly `[sources: <id>, <id>]`, with the
label `sources` in both languages and the ids separated by `, `. The model does not always keep to it, and the visitor
must never see the marker, so `split` takes off whatever looks like one at the end of the answer: on its own line or
after the text, with no id, an empty id, another label (`Sources`, `fuentes`), extra brackets or no closing bracket
(an answer cut off mid-marker). A marker that is not at the end is left as written. None of this is an error: the
answer cites the ids it can read, which `cite` then filters, or nothing. Standard library only (AD-1).
"""

import re
from collections.abc import Iterable

from assistant.core.ports import Section

MARKER = re.compile(
    r'(?P<text>.*)\[\s*(?:sources|fuentes)\s*:(?P<ids>(?:[^\n\[\]]|\[[^\n\[\]]*\])*)\]?\s*$', re.IGNORECASE
)


def split(answer: str) -> tuple[str, tuple[str, ...]]:
    """The answer without its marker, and the ids the marker lists, in order.

    A marker anywhere but at the end of the last non-blank line is not one: the answer comes back unchanged with no
    ids. Neither does an answer that is nothing but a marker lose it: a turn is never left with a blank answer.
    """
    lines = answer.splitlines(keepends=True)
    last = next((index for index in range(len(lines) - 1, -1, -1) if lines[index].strip()), None)
    if last is None:
        return answer, ()
    match = MARKER.match(lines[last])
    if match is None:
        return answer, ()
    text = (''.join(lines[:last]) + match.group('text')).rstrip()
    if not text:
        return answer, ()
    ids = tuple(id_ for part in match.group('ids').split(',') if (id_ := part.strip(' \t[]')))
    return text, ids


def cite(ids: Iterable[str], sections: Iterable[Section]) -> tuple[str, ...]:
    """The ids of `ids` that name a retrieved section, in cited order and without repeats.

    The sections are the chunks retrieved for the turn, never the core, so an invented id, the core's id and a
    section that was not retrieved are all dropped.
    """
    retrieved = {section.id for section in sections}
    return tuple(dict.fromkeys(id_ for id_ in ids if id_ in retrieved))
