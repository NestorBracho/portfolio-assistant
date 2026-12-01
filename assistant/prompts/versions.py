"""The version and hash of Clio's system prompt (AD-8).

The template's front matter holds its manual version; the hash covers the template and the log's body, so a change to
either one without a version bump is caught by CI against the committed record in versions.json. The log's own front
matter only says it is not indexed (story 5.1); it never reaches the model and is not hashed.
"""

import hashlib
import re
from pathlib import Path
from typing import NamedTuple

PROMPTS_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = PROMPTS_DIR / 'clio.md'
RECORD_PATH = PROMPTS_DIR / 'versions.json'
LOG_PATH = PROMPTS_DIR.parent.parent / 'knowledge' / 'log.md'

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


def prompt_hash(template_text, log_text):
    """SHA-256 hex of the template and, when there is one, the log, both with LF line endings.

    Each part is labelled, so a missing log (None) and an empty log hash differently.
    """
    data = b'template\0' + _to_lf(template_text).encode('utf-8')
    if log_text is not None:
        data += b'\0log\0' + _to_lf(log_text).encode('utf-8')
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


class CurrentPrompt(NamedTuple):
    """The prompt as committed: its manual version, the hash of the template and the log, and the body to render."""

    version: str
    hash: str
    template: str


def load_current(template_path=TEMPLATE_PATH, log_path=LOG_PATH):
    """Read the committed template and the log's body once, at wiring time, for the `generate` stage."""
    template_text = read_text(template_path)
    if template_text is None:
        raise FileNotFoundError(f'the prompt template {template_path} does not exist')
    version, body = read_template(template_text)
    return CurrentPrompt(version=version, hash=prompt_hash(template_text, read_log(log_path)), template=body)
