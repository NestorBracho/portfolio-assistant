"""The tab title's absence line (FR64, AD-42): what Clio was saying, cut off, built without the model.

While the visitor is away the widget keeps Clio talking in the tab title. Step 1 continues her last answer: a template
from the catalog (`Sobre {topic}, te decía…`) filled with a topic, the last heading of the first section the answer
cites, else the page title. A tab title holds at most 28 characters (NFR24); when the topic does not fit whole there is
no line, never a cut word, and the widget shows one of the catalog's generic step-1 phrases instead.
"""

import unicodedata
from collections.abc import Sequence

from assistant.core.catalog import Catalog
from assistant.core.chunking import TITLE_SEPARATOR
from assistant.core.ports import Section

# The catalog entry that holds the template, one per language; also the event the widget sends when the line was the
# last title shown
TEMPLATE_ID = 'tab-absence-line'
SLOT = '{topic}'
MAX_LENGTH = 28


def topic_for(sources: Sequence[Section], page_title: str | None) -> str | None:
    """The first cited section's last heading, else the page title; None when there is neither."""
    if sources:
        return sources[0].title.split(TITLE_SEPARATOR)[-1]
    return page_title


def absence_line(template: str | None, topic: str | None) -> str | None:
    """The template with its slot filled by `topic`, when the result fits in `MAX_LENGTH` characters; else None."""
    if not template or template.count(SLOT) != 1 or topic is None:
        return None
    # NFC, so an accent typed as two code points counts as the one character the tab shows
    topic = unicodedata.normalize('NFC', ' '.join(topic.split()))
    if not topic:
        return None
    line = unicodedata.normalize('NFC', template).replace(SLOT, topic)
    return line if len(line) <= MAX_LENGTH else None


def absence_line_for(
    catalog: Catalog, language: str, fallback: str, sources: Sequence[Section], page_title: str | None
) -> str | None:
    """The absence line for an answer in `language`, from the catalog's template; None without a template."""
    entry = catalog.event(TEMPLATE_ID)
    template = None if entry is None else entry.phrase(language, fallback)
    return absence_line(template, topic_for(sources, page_title))
