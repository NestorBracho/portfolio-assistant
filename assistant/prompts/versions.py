"""The version and hash of Clio's system prompt (AD-8).

The template's front matter holds its manual version; the hash covers the template, the log's body and, from phase 4,
each tool's full definition as the model receives it (name, description and input schema), so a change to any of them
without a version bump is caught by CI against the committed record in versions.json. The log's own front matter only
says it is not indexed (story 5.1); it never reaches the model and is not hashed. The tool descriptions live in
`tools/`, one Markdown file per tool, under the prompt's version (AD-29). From Epic 15 the hash also covers the
page-event catalog, `catalog.json`, whose labels and phrases reach the model through the history (AD-37).

From phase 5 the same record holds the input guardrail's manual version, `GUARD_VERSION` (`guard-vN`), beside the
prompt's (AD-8, AD-45). Its hash covers the core code that decides its verdicts (every module of `core/guardrails`, the
stage `input_guardrail` and `confidential`, whose `fold` the patterns use), the classifier's prompt `guardrail.md` (from
story 17.3), and the guardrails' catalog texts. This module never imports the core (AD-1): `config/wiring` reads
those and passes them to `guard_hash` as data.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

PROMPTS_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = PROMPTS_DIR / 'clio.md'
RECORD_PATH = PROMPTS_DIR / 'versions.json'
LOG_PATH = PROMPTS_DIR.parent.parent / 'knowledge' / 'log.md'
TOOLS_DIR = PROMPTS_DIR / 'tools'
# The input classifier's prompt (story 17.3, AD-45)
GUARDRAIL_PROMPT_PATH = PROMPTS_DIR / 'guardrail.md'
# The input guardrail's manual version: bump it, and record the new hash, whenever `guard_hash` changes (AD-8, AD-45)
# guard-v6 (story 19.1): the input stage's cap check prices cache tokens through `pricing.priced_eur`; no verdict
# changed
# guard-v7 (story 19.3): the classifier also labels each question `simple` or `complex` (FR124)
# guard-v8: the classifier passes a visitor asking to be remembered, or accepting Clio's offer to, as it passes a forget
# request (the false positive on `es-acuerdate-de-mi-tras-oferta` under guard-v7)
# guard-v9 (story 21.2): the stage's cap check ends the turn with the `budget_reached` variant for the message id
# (FR130, AD-54); no verdict changed. Its hash covers guard-v8's prompt change too
GUARD_VERSION = 'guard-v9'

_FRONT_MATTER = re.compile(r'\A---\n(?P<meta>.*?)\n---\n(?P<body>.*)\Z', re.DOTALL)
_VERSION = re.compile(r'^version:[ \t]*(?P<version>\S+)[ \t]*$', re.MULTILINE)


def _to_lf(text):
    return text.removeprefix('﻿').replace('\r\n', '\n').replace('\r', '\n')


def split_front_matter(text):
    """The front matter and the body after it, with LF line endings and no BOM, or None when there is none."""
    match = _FRONT_MATTER.match(_to_lf(text))
    return None if match is None else (match['meta'], match['body'])


def read_template(text):
    """Split the template into its manual version and the body that is rendered for the model."""
    parts = split_front_matter(text)
    if parts is None:
        raise ValueError('the prompt template has no front matter between two "---" lines')
    meta, body = parts
    version = _VERSION.search(meta)
    if version is None:
        raise ValueError('the prompt template front matter has no "version:" line')
    return version['version'], body


def canonical_tools(tools):
    """The tool definitions as canonical JSON: keys sorted, no ASCII escaping, in the order they are sent."""
    return json.dumps(list(tools), sort_keys=True, ensure_ascii=False)


def canonical_catalog(catalog):
    """The page-event catalog as canonical JSON (AD-37): keys sorted, no ASCII escaping, entries in file order."""
    return json.dumps(catalog, sort_keys=True, ensure_ascii=False)


def prompt_hash(template_text, log_text, tools=None, catalog=None):
    """SHA-256 hex of the template, the log when there is one, the tools and the catalog when given, the texts with
    LF line endings.

    Each part is labelled, so a missing log (None) and an empty log hash differently. `tools` are the definitions as
    sent to the model, each a mapping of `name`, `description` and `input_schema`; None hashes as before phase 4.
    `catalog` is the page-event catalog as `catalog.load_catalog` reads it, whose labels and phrases reach the model
    through the history (AD-37); None hashes as before Epic 15.
    """
    data = b'template\0' + _to_lf(template_text).encode('utf-8')
    if log_text is not None:
        data += b'\0log\0' + _to_lf(log_text).encode('utf-8')
    if tools is not None:
        data += b'\0tools\0' + canonical_tools(tools).encode('utf-8')
    if catalog is not None:
        data += b'\0catalog\0' + canonical_catalog(catalog).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def guard_hash(modules, classifier_prompt, texts):
    """SHA-256 hex of the input guardrail (AD-45): `modules` maps each module that decides its verdicts, by its path
    under `assistant/core`, to its source, `classifier_prompt` is the classifier's prompt (None before story 17.3) and
    `texts` the guardrails' catalog texts as JSON-ready data, by reason and language. Modules are hashed in name order
    with LF line endings; each part is labelled, so a missing classifier prompt and an empty one hash differently."""
    data = b'guard'
    for name in sorted(modules):
        data += b'\0module\0' + name.encode('utf-8') + b'\0' + _to_lf(modules[name]).encode('utf-8')
    if classifier_prompt is not None:
        data += b'\0classifier\0' + _to_lf(classifier_prompt).encode('utf-8')
    data += b'\0texts\0' + json.dumps(texts, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def read_text(path):
    """A file's text exactly as stored, or None when it does not exist."""
    try:
        return path.read_bytes().decode('utf-8')
    except FileNotFoundError:
        return None


def read_log(path=LOG_PATH):
    """The log's body normalised as the hash normalises it (no BOM, LF line endings), or None when it does not exist.

    Front matter, when the log has one, is left out. The model sees exactly the text that `prompt_hash` covers.
    """
    text = read_text(path)
    if text is None:
        return None
    parts = split_front_matter(text)
    return _to_lf(text) if parts is None else parts[1]


def read_tool_descriptions(names, directory=TOOLS_DIR):
    """Each tool's description, keyed by name, from `<name>.md` with LF line endings and no surrounding blank lines.
    A missing or blank file raises."""
    descriptions = {}
    for name in names:
        text = read_text(directory / f'{name}.md')
        if text is None:
            raise FileNotFoundError(f'the tool {name} has no description at {directory / f"{name}.md"}')
        description = _to_lf(text).strip()
        if not description:
            raise ValueError(f'the description of the tool {name} is blank')
        descriptions[name] = description
    return descriptions


class CurrentPrompt(NamedTuple):
    """The prompt as committed: its manual version, the hash of the template, the log and the tools, and the body to
    render."""

    version: str
    hash: str
    template: str


def load_current(template_path=TEMPLATE_PATH, log_path=LOG_PATH, tools=None, catalog=None):
    """Read the committed template and the log's body once, at wiring time, for the `generate` stage. `tools` are the
    definitions the model will receive, as sent, and `catalog` the page-event catalog; the hash covers both."""
    template_text = read_text(template_path)
    if template_text is None:
        raise FileNotFoundError(f'the prompt template {template_path} does not exist')
    version, body = read_template(template_text)
    return CurrentPrompt(
        version=version, hash=prompt_hash(template_text, read_log(log_path), tools, catalog), template=body
    )
