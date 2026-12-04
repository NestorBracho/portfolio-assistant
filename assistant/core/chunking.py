"""Splits a knowledge file into the chunks the retrieval index holds (FR15, ADR 8, AD-1, AD-18).

Pure code on text: no file, no database, no provider. One chunk per Markdown section: a section's text runs from its
heading to the next heading, and each subsection is a chunk of its own. A chunk's id is the file's stem and the slug of
its heading path without the H1, so it stays stable while the headings do; its title is that heading path joined by
" › ". The text before the first section, under the H1, is the intro: its id is the stem alone and its title the H1.

A heading exactly `ES` or `EN` sets the language of its subtree. Lines holding `[PENDIENTE` or `[PENDING`, horizontal
rules and the lines the file's rules skip are dropped; a section left with no text yields no chunk. A section over
about `MAX_TOKENS` is split at blank lines into pieces `id`, `id-part-2`..., each keeping the title; a single paragraph
over the limit stays whole.

From phase 4 a chunk also carries its tool keys (AD-18, AD-30): the case slug and the stack areas the file's rules give
the heading path it sits under. The keys never enter the content hash, so declaring them re-embeds nothing.
"""

import hashlib
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

MAX_TOKENS = 800
BYTES_PER_TOKEN = 3
LANGUAGES = ('es', 'en')
TITLE_SEPARATOR = ' › '

_HEADING = re.compile(r'^(?P<marks>#{1,6})[ \t]+(?P<text>.*?)(?:[ \t]+#+)?[ \t]*$')
_FENCE = re.compile(r'^[ \t]*(```|~~~)')
_RULE = re.compile(r'^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$')
_PENDING = ('[PENDIENTE', '[PENDING')
_LANGUAGE_HEADINGS = {'ES': 'es', 'EN': 'en'}

# The tool keys (AD-29, AD-30): a case's slug, as its English URL spells it, and the areas of the stack
CASE_SLUG = re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
# The longest slug the case tool accepts: a longer one could be indexed but never looked up
CASE_SLUG_MAX_CHARS = 64
STACK_AREAS = ('backend', 'frontend', 'infra', 'ai')


class ChunkingError(ValueError):
    """A knowledge file cannot be split as its rules say; the message names the problem."""


@dataclass(frozen=True)
class FileRules:
    """What a file's front matter says about indexing it.

    `language` is the default for text outside an `ES` or `EN` section. `url` is the site page for the whole file and
    `urls` maps a heading path (titles joined by " › ", without the H1) to the page for that subtree; either may hold
    `{lang}`. `intro` says whether the text under the H1 is indexed. `exclude` names heading paths whose subtree is
    left out, and `skip_text` the starts of lines that are dropped wherever they appear. `cases` maps a case's slug to
    the heading path of its subtree, and `stack` maps a stack area to the heading paths of its subtrees: the chunks
    under them carry that key.
    """

    language: str
    url: str | None = None
    urls: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    intro: bool = True
    exclude: tuple[str, ...] = ()
    skip_text: tuple[str, ...] = ()
    cases: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    stack: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self):
        if self.language not in LANGUAGES:
            raise ChunkingError(f'language must be one of {", ".join(LANGUAGES)}, not {self.language!r}')
        object.__setattr__(self, 'urls', MappingProxyType(dict(self.urls)))
        object.__setattr__(self, 'exclude', tuple(self.exclude))
        object.__setattr__(self, 'skip_text', tuple(self.skip_text))
        object.__setattr__(self, 'cases', MappingProxyType(dict(self.cases)))
        object.__setattr__(self, 'stack', MappingProxyType({area: tuple(paths) for area, paths in self.stack.items()}))
        bad_slugs = [slug for slug in self.cases if not CASE_SLUG.match(slug)]
        if bad_slugs:
            raise ChunkingError(f'case slug {bad_slugs[0]!r} must be lowercase words joined by "-"')
        long_slugs = [slug for slug in self.cases if len(slug) > CASE_SLUG_MAX_CHARS]
        if long_slugs:
            raise ChunkingError(f'case slug {long_slugs[0]!r} is longer than {CASE_SLUG_MAX_CHARS} characters')
        bad_areas = [area for area in self.stack if area not in STACK_AREAS]
        if bad_areas:
            raise ChunkingError(f'stack area {bad_areas[0]!r} must be one of {", ".join(STACK_AREAS)}')


@dataclass(frozen=True)
class Chunk:
    """One indexed section, or one piece of a long one."""

    id: str
    source: str
    title: str
    language: str
    url: str | None
    text: str
    hash: str
    tokens: int
    # The tool keys (AD-30): the slug of the case it belongs to and the stack areas it describes
    case: str | None = None
    areas: tuple[str, ...] = ()


@dataclass
class _Section:
    path: tuple[str, ...]
    language: str
    lines: list[str]


def estimate_tokens(text):
    """An offline estimate that errs high: ceil(UTF-8 bytes / 3), the estimator of the log's budget test."""
    return math.ceil(len(text.encode('utf-8')) / BYTES_PER_TOKEN)


def normalise(text):
    """NFC, no BOM, LF line endings."""
    text = text.removeprefix('﻿').replace('\r\n', '\n').replace('\r', '\n')
    return unicodedata.normalize('NFC', text)


def slugify(text):
    """NFKD folded to ASCII, lowercase, every run of other characters a single `-`."""
    ascii_text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]+', '-', ascii_text.lower()).strip('-')


def content_hash(title, text):
    """SHA-256 hex of the title and the text, both normalised."""
    return hashlib.sha256(f'{normalise(title)}\n\n{normalise(text)}'.encode()).hexdigest()


def _sections(text, rules):
    """The H1 and the sections in order, the intro first with an empty path; fenced code holds no heading."""
    h1 = None
    stack = []  # (level, title, language)
    current = _Section(path=(), language=rules.language, lines=[])
    sections = [current]
    in_fence = False
    for line in text.split('\n'):
        if _FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading is None:
            current.lines.append(line)
            continue
        level, title = len(heading['marks']), heading['text']
        if level == 1:
            if h1 is not None or stack:
                raise ChunkingError(f'a second H1 or an H1 after a section: "{title}"')
            h1 = title
            continue
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_language = stack[-1][2] if stack else rules.language
        stack.append((level, title, _LANGUAGE_HEADINGS.get(title, parent_language)))
        current = _Section(path=tuple(t for _, t, _ in stack), language=stack[-1][2], lines=[])
        sections.append(current)
    return h1, sections


def _excluded(path, exclude):
    return any(path[: len(entry)] == entry for entry in exclude)


def _url(path, language, rules, urls):
    for length in range(len(path), 0, -1):
        if path[:length] in urls:
            return urls[path[:length]].replace('{lang}', language)
    return None if rules.url is None else rules.url.replace('{lang}', language)


def _case(path, cases):
    """The slug of the deepest declared case path holding `path`, or None."""
    for length in range(len(path), 0, -1):
        if path[:length] in cases:
            return cases[path[:length]]
    return None


def _areas(path, stack):
    """The stack areas, in `STACK_AREAS` order, with a declared path holding `path`."""
    return tuple(area for area in STACK_AREAS if any(path[: len(entry)] == entry for entry in stack.get(area, ())))


def _paragraphs(lines):
    paragraphs, current = [], []
    for line in lines:
        if line.strip():
            current.append(line.rstrip())
        elif current:
            paragraphs.append('\n'.join(current))
            current = []
    if current:
        paragraphs.append('\n'.join(current))
    return paragraphs


def _pieces(title, paragraphs, max_tokens):
    """Paragraphs packed in order into pieces whose title and text stay within `max_tokens`; a paragraph over it is
    a piece alone."""
    pieces, current = [], []
    for paragraph in paragraphs:
        candidate = '\n\n'.join([title, *current, paragraph])
        if current and estimate_tokens(candidate) > max_tokens:
            pieces.append('\n\n'.join(current))
            current = [paragraph]
        else:
            current.append(paragraph)
    if current:
        pieces.append('\n\n'.join(current))
    return pieces


def _split_path(entry):
    return tuple(part.strip() for part in normalise(entry).split(TITLE_SEPARATOR.strip()))


def split_markdown(source, text, rules, max_tokens=MAX_TOKENS):
    """The chunks of one knowledge file's body (without its front matter), in document order.

    `source` is the file's name, such as `cv-content.md`; its stem starts every id. Raises `ChunkingError` when an
    `exclude`, `urls`, `cases`, `stack` or `skip_text` entry matches nothing, a heading has no slug, or two chunks
    share an id.
    """
    stem = source.rsplit('/', 1)[-1].removesuffix('.md')
    h1, sections = _sections(normalise(text), rules)
    exclude = [_split_path(entry) for entry in rules.exclude]
    urls = {_split_path(key): value for key, value in rules.urls.items()}
    cases = {}
    for slug, path in rules.cases.items():
        other = cases.setdefault(_split_path(path), slug)
        if other != slug:
            raise ChunkingError(f'{source}: the case slugs "{other}" and "{slug}" name the same heading "{path}"')
    stack = {area: tuple(_split_path(path) for path in paths) for area, paths in rules.stack.items()}
    paths = {section.path for section in sections}
    for entry in [*exclude, *urls, *cases, *(path for entries in stack.values() for path in entries)]:
        if not any(path[: len(entry)] == entry for path in paths if path):
            raise ChunkingError(f'{source}: "{TITLE_SEPARATOR.join(entry)}" names no heading')
    skips = [normalise(entry).strip() for entry in rules.skip_text]
    used_skips = set()

    chunks = []
    for section in sections:
        if not section.path and not rules.intro:
            continue
        if _excluded(section.path, exclude):
            continue
        kept = []
        for line in section.lines:
            skip = next((entry for entry in skips if line.strip().startswith(entry)), None)
            if skip is not None:
                used_skips.add(skip)
                continue
            if any(marker in line for marker in _PENDING) or _RULE.match(line):
                continue
            kept.append(line)
        paragraphs = _paragraphs(kept)
        if not paragraphs:
            continue
        slugs = [slugify(title) for title in section.path]
        if not all(slugs):
            raise ChunkingError(f'{source}: the heading "{TITLE_SEPARATOR.join(section.path)}" has no slug')
        base_id = '/'.join([stem, *slugs])
        title = TITLE_SEPARATOR.join(section.path) if section.path else (h1 or stem)
        url = _url(section.path, section.language, rules, urls)
        case = _case(section.path, cases)
        areas = _areas(section.path, stack)
        for number, piece in enumerate(_pieces(title, paragraphs, max_tokens), start=1):
            chunks.append(
                Chunk(
                    id=base_id if number == 1 else f'{base_id}-part-{number}',
                    source=source,
                    title=title,
                    language=section.language,
                    url=url,
                    text=piece,
                    hash=content_hash(title, piece),
                    tokens=estimate_tokens(f'{title}\n\n{piece}'),
                    case=case,
                    areas=areas,
                )
            )
    unused = [entry for entry in skips if entry not in used_skips]
    if unused:
        raise ChunkingError(f'{source}: skip_text "{unused[0]}" matches no indexed line')
    check_unique(chunks)
    return chunks


def check_unique(chunks: Iterable[Chunk]):
    """Raise `ChunkingError` naming both titles when two chunks share an id."""
    seen = {}
    for chunk in chunks:
        other = seen.setdefault(chunk.id, chunk)
        if other is not chunk:
            raise ChunkingError(
                f'two chunks have the id "{chunk.id}": "{other.title}" ({other.source}) '
                f'and "{chunk.title}" ({chunk.source})'
            )
