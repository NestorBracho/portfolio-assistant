"""Finds and masks confidential terms, the client names Clio must never say (FR28, AD-24; story 8.2).

The terms come from `CONFIDENTIAL_TERMS`, read only by `config/settings`; this module never logs or prints them, and
the evaluation checkers and phase 5's output guardrail both use it, so there is one matcher. A term matches ignoring
case and accents (`fold`), on word boundaries: `Acme` matches `ÀCME,` but not `Acmetron`. Whitespace inside a term
matches any run of whitespace. Where hits overlap, longer terms win and the overlap is masked once, as one
`[confidential]`. Standard library only (AD-1).
"""

import re
import unicodedata
from collections.abc import Iterable

TOKEN = '[confidential]'
SEPARATOR = ';'
# A term needs this many letters or digits, folded: fewer would match ordinary words, or nothing
MIN_TERM_CHARS = 3


def _fold_char(char: str) -> str:
    # Format characters (soft hyphen, zero-width space, category Cf) are invisible: one inside a name must not hide it
    if unicodedata.category(char) == 'Cf':
        return ''
    # NFKD splits accents (and compatibility forms such as ligatures) off their letters; casefolding can add a
    # combining mark again (İ becomes i and a dot), so the marks are dropped after it
    text = unicodedata.normalize('NFKD', unicodedata.normalize('NFKD', char).casefold())
    return ''.join(part for part in text if not unicodedata.combining(part))


def _fold_with_map(text: str) -> tuple[str, tuple[int, ...]]:
    """The folded text and, for each of its characters, the index of the character of `text` it came from."""
    folded = []
    origin = []
    for index, char in enumerate(text):
        for part in _fold_char(char):
            folded.append(part)
            origin.append(index)
    return ''.join(folded), tuple(origin)


def fold(text: str) -> str:
    """`text` casefolded and without accents or other combining marks: `ÀCME Logística` becomes `acme logistica`."""
    return _fold_with_map(text)[0]


def parse_terms(raw: str) -> tuple[str, ...]:
    """The terms of a `CONFIDENTIAL_TERMS` value: split on `;` (company names hold commas), stripped, empties dropped.

    Raises ValueError when a term has fewer than `MIN_TERM_CHARS` letters or digits, counted folded as the matcher
    sees them (`...` or a term of accents alone would match nothing or anything). The message names the term's
    position, never the term. `config/settings` and the CI masking (`evals/ci.py`) both parse the list here, so they
    always split it the same way.
    """
    terms = tuple(term for part in raw.split(SEPARATOR) if (term := part.strip()))
    for position, term in enumerate(terms, start=1):
        if len(re.findall(r'\w', fold(term))) < MIN_TERM_CHARS:
            raise ValueError(
                f'CONFIDENTIAL_TERMS: term {position} has fewer than {MIN_TERM_CHARS} letters or digits, so it would '
                'match ordinary words or nothing'
            )
    return terms


def _pattern(term: str) -> re.Pattern | None:
    words = fold(term).split()
    if not words:
        return None
    return re.compile(r'(?<!\w)' + r'\s+'.join(re.escape(word) for word in words) + r'(?!\w)')


def find(text: str, terms: Iterable[str]) -> tuple[tuple[int, int], ...]:
    """The spans of `text` that hold a term, as (start, end) indexes into `text`, in order and never overlapping.

    Overlapping hits, of one term or of several, come back as one span covering them all. A span covers the whole
    original characters, accents written as separate combining marks included.
    """
    folded, origin = _fold_with_map(text)
    hits = []
    for term in terms:
        pattern = _pattern(term)
        if pattern is None:
            continue
        for match in pattern.finditer(folded):
            start = origin[match.start()]
            # The end is where the next folded character starts, so trailing combining marks fall inside the span
            end = origin[match.end()] if match.end() < len(origin) else len(text)
            hits.append((start, max(end, origin[match.end() - 1] + 1)))
    spans: list[list[int]] = []
    for start, end in sorted(hits):
        if spans and start < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return tuple((start, end) for start, end in spans)


def mask(text: str, terms: Iterable[str]) -> str:
    """`text` with every span `find` reports replaced by `[confidential]`."""
    parts = []
    position = 0
    for start, end in find(text, terms):
        parts.append(text[position:start])
        parts.append(TOKEN)
        position = end
    parts.append(text[position:])
    return ''.join(parts)
