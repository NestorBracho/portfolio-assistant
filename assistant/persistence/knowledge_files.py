"""Reads `knowledge/*.md` and returns every chunk the retrieval index should hold (FR13, FR15, ADR 8).

Each file opens with YAML front matter between two `---` lines saying whether it is indexed and how:

    indexed: true            # required; false: the file yields no chunks (log.md)
    language: es             # required when indexed: es or en, for text outside an ES or EN section
    url: /{lang}/cv/         # optional: the site page for the whole file; {lang} becomes the chunk's language
    urls:                    # optional: a page per heading path (titles joined by " › ", without the H1)
      Caso 1 · Portal: /{lang}/cases/local-development-portal/
    intro: false             # optional, default true: whether the text under the H1 is indexed
    exclude:                 # optional: heading paths left out with their subtree
      - 0. Cómo usar este documento
    skip_text:               # optional: lines starting with these are dropped
      - '`slug`:'
    cases:                   # optional: a case's slug and the heading path of its subtree (the tools' keys, AD-30)
      local-development-portal: Caso 1 · Portal de desarrollo local
    stack:                   # optional: a stack area (backend, frontend, infra, ai) and the heading paths it covers
      backend: [ES › Habilidades técnicas, EN › Technical skills]

`source`, `status` and `visibility` are editorial and tolerated. Any other key, a file without front matter, a rule
that matches nothing, a slug that is not lowercase words joined by `-`, an area outside the four, or one slug declared
by two files fails the whole run with one `KnowledgeError` naming the file and the problem. A case or area whose
subtree yields no chunk (excluded, or only drafts) simply carries no key, so the tools do not know it. Reused by the
ingestion (story 5.2) and the retrieval evaluation (story 5.3).
"""

from pathlib import Path

import yaml

from assistant.core.chunking import ChunkingError, FileRules, check_unique, normalise, split_markdown
from assistant.prompts.versions import split_front_matter

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent.parent / 'knowledge'

RULE_KEYS = frozenset({'indexed', 'language', 'url', 'urls', 'intro', 'exclude', 'skip_text', 'cases', 'stack'})
EDITORIAL_KEYS = frozenset({'source', 'status', 'visibility'})


class KnowledgeError(ValueError):
    """A knowledge file cannot be read or split; the message names the file and the problem."""


def _string_list(name, value, value_name):
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise KnowledgeError(f'{name}: "{value_name}" must be a list of non-empty strings')
    return tuple(value)


def _optional_string(name, value, value_name):
    if value is not None and not (isinstance(value, str) and value.strip()):
        raise KnowledgeError(f'{name}: "{value_name}" must be a non-empty string')
    return value


def _cases(name, value):
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(slug, str) and isinstance(path, str) and path.strip() for slug, path in value.items()
    ):
        raise KnowledgeError(f'{name}: "cases" must map case slugs to heading paths')
    return value


def _stack(name, value):
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(area, str) and isinstance(paths, list) and paths for area, paths in value.items()
    ):
        raise KnowledgeError(f'{name}: "stack" must map stack areas to non-empty lists of heading paths')
    return {area: _string_list(name, paths, f'stack: {area}') for area, paths in value.items()}


def parse_front_matter(name, text):
    """The front matter as a dict and the body after it. Raises `KnowledgeError` naming the file."""
    parts = split_front_matter(normalise(text))
    if parts is None:
        raise KnowledgeError(f'{name} has no front matter between two "---" lines; say at least "indexed: true|false"')
    meta_text, body = parts
    try:
        meta = yaml.safe_load(meta_text)
    except yaml.YAMLError as error:
        raise KnowledgeError(f'{name}: the front matter is not valid YAML ({error})') from None
    if not isinstance(meta, dict):
        raise KnowledgeError(f'{name}: the front matter must be a mapping of keys to values')
    unknown = sorted(str(key) for key in meta if key not in RULE_KEYS | EDITORIAL_KEYS)
    if unknown:
        raise KnowledgeError(
            f'{name}: unknown front matter key {", ".join(unknown)}; '
            f'known: {", ".join(sorted(RULE_KEYS | EDITORIAL_KEYS))}'
        )
    return meta, body


def rules_from(name, meta):
    """The `FileRules` of an indexed file, or None when the file says `indexed: false`."""
    indexed = meta.get('indexed')
    if not isinstance(indexed, bool):
        raise KnowledgeError(f'{name}: "indexed" must be true or false')
    if not indexed:
        return None
    urls = meta.get('urls')
    urls = {} if urls is None else urls
    if not isinstance(urls, dict) or not all(
        isinstance(key, str) and isinstance(value, str) and value.strip() for key, value in urls.items()
    ):
        raise KnowledgeError(f'{name}: "urls" must map heading paths to URLs')
    intro = meta.get('intro', True)
    if not isinstance(intro, bool):
        raise KnowledgeError(f'{name}: "intro" must be true or false')
    try:
        return FileRules(
            language=meta.get('language'),
            url=_optional_string(name, meta.get('url'), 'url'),
            urls=urls,
            intro=intro,
            exclude=_string_list(name, meta.get('exclude'), 'exclude'),
            skip_text=_string_list(name, meta.get('skip_text'), 'skip_text'),
            cases=_cases(name, meta.get('cases')),
            stack=_stack(name, meta.get('stack')),
        )
    except ChunkingError as error:
        raise KnowledgeError(f'{name}: {error}') from None


def _rules_and_chunks(name, text):
    meta, body = parse_front_matter(name, text)
    rules = rules_from(name, meta)
    if rules is None:
        return None, []
    try:
        return rules, split_markdown(name, body, rules)
    except ChunkingError as error:
        message = str(error)
        raise KnowledgeError(message if name in message else f'{name}: {message}') from None


def chunks_of(name, text):
    """The chunks of one file's text; `name` is the file's name, such as `cv-content.md`."""
    return _rules_and_chunks(name, text)[1]


def load_chunks(directory=KNOWLEDGE_DIR):
    """Every chunk of every `*.md` file in `directory`, files in name order. Raises `KnowledgeError` on any problem."""
    directory = Path(directory)
    paths = sorted(directory.glob('*.md'), key=lambda path: path.name)
    if not paths:
        raise KnowledgeError(f'{directory} holds no .md file')
    chunks = []
    declared = {}
    for path in paths:
        rules, file_chunks = _rules_and_chunks(path.name, path.read_bytes().decode('utf-8'))
        for slug in () if rules is None else rules.cases:
            other = declared.setdefault(slug, path.name)
            if other != path.name:
                raise KnowledgeError(f'the case slug "{slug}" is declared by both {other} and {path.name}')
        chunks.extend(file_chunks)
    try:
        check_unique(chunks)
    except ChunkingError as error:
        raise KnowledgeError(str(error)) from None
    return chunks
