"""The answer cache's rules, as pure code (FR116, FR117, FR119, NFR37; AD-50, AD-51; story 20.2).

One module holds every rule, so no rule is checked in one place and another elsewhere:

- `normalise`: the question as its key reads it. Unicode NFC, case folded, whitespace collapsed, a leading `¿` or `¡`
  stripped with trailing whitespace, and a run of trailing `?` or of trailing `!` collapsed into one; every other
  character is kept, accents and a final `?` or `.` included, so a question and a statement never share a key;
- `not_cacheable`: the rules known before the answer, which the `cache` stage applies before it reads anything: the
  conversation's first turn (no history, no page events shown, no trigger), no reading context, no dropped field, an
  input stage that did not fall open, and a question that does not ask to be remembered (AD-43);
- `key_parts`: everything the model saw that can differ between two such first turns: the normalised question, the
  page's language, path and title, the memory token, the model the router chose, and the prompt's and the
  guardrail's versions and hashes. The date the prompt carries is not a part: the entries' lifetime bounds it (NFR37).
  The parts are never stored or logged: `AnswerCache.key` hashes them with a secret (AD-51);
- `not_storable`: the rules known only after the last stage, which the runner applies to a miss: the turn ended
  `answered` with stop reason `end_turn`, made no memory offer, called no tool but `get_case_study` and `get_stack`,
  each with outcome `ok` (an allow-list: a tool added later is not cacheable until it is named here), was answered
  from the index (not degraded), and no cache operation failed, the embedding cache's included.

A rule's name is what a message records after `not_cacheable:` or `not_stored:`.
"""

import re
import unicodedata

from assistant.core.memory import asks_to_be_remembered
from assistant.core.ports import CachedEntry
from assistant.core.stages.generate import render_memory
from assistant.core.tools import GET_CASE_STUDY, GET_STACK, Outcome
from assistant.core.turn import Reason, Turn

# The lookup's outcomes (AD-8, AD-52)
HIT = 'hit'
MISS = 'miss'
NOT_CACHEABLE = 'not_cacheable'
READ_FAILED = 'read_failed'
# The write's outcomes
STORED = 'stored'
NOT_STORED = 'not_stored'
WRITE_FAILED = 'write_failed'
# The rules, by the name a message records
TRIGGER = 'trigger'
HISTORY = 'history'
PAGE_EVENTS = 'page_events'
READING_CONTEXT = 'reading_context'
DROPPED_FIELD = 'dropped_field'
FELL_OPEN = 'fell_open'
REMEMBER = 'remember'
REASON = 'reason'
STOP_REASON = 'stop_reason'
MEMORY_OFFER = 'memory_offer'
TOOL = 'tool'
DEGRADED = 'degraded'
CACHE_FAILED = 'cache_failed'
# The model's normal end of turn: anything else (cut off, a refusal) is never stored
END_TURN = 'end_turn'
# The tools whose answers may be stored: they only read the published index
CACHEABLE_TOOLS = frozenset({GET_CASE_STUDY, GET_STACK})
# The embedding cache's outcome when it failed (persistence/embedding_cache)
EMBEDDING_FAILED = 'failed'

_WHITESPACE = re.compile(r'\s+')
_TRAILING_RUN = re.compile(r'([?!])\1+$')


def normalise(question: str) -> str:
    """The question as the key reads it (AD-50)."""
    text = unicodedata.normalize('NFC', question).casefold()
    text = _WHITESPACE.sub(' ', text).strip()
    text = text.lstrip('¿¡').strip()
    return _TRAILING_RUN.sub(r'\1', text)


def lookup_outcome(rule: str) -> str:
    return f'{NOT_CACHEABLE}:{rule}'


def write_outcome(rule: str) -> str:
    return f'{NOT_STORED}:{rule}'


def not_cacheable(turn: Turn) -> str | None:
    """The first rule known before the answer that `turn` fails, None when it may be served from the cache."""
    if turn.trigger is not None:
        return TRIGGER
    if turn.history:
        return HISTORY
    if turn.history_events:
        return PAGE_EVENTS
    if turn.reading_context():
        return READING_CONTEXT
    if turn.dropped_fields:
        return DROPPED_FIELD
    if turn.guard_fell_open:
        return FELL_OPEN
    if asks_to_be_remembered(turn.question):
        return REMEMBER
    return None


def key_parts(turn: Turn, prompt: tuple[str, str], guard: tuple[str, str]) -> tuple[str, ...]:
    """The key's parts for a cacheable turn: positional, a missing page field as the empty string (the prompt shows
    both as not given). `prompt` and `guard` are each a version and a hash, from the composition."""
    page = turn.page_fields()
    return (
        normalise(turn.question),
        turn.page_language,
        turn.page_path or '',
        page.title or '',
        render_memory(turn.memory),
        turn.routed_model or '',
        *prompt,
        *guard,
    )


def not_storable(turn: Turn, reason: Reason) -> str | None:
    """The first rule known after the last stage that a miss fails, None when its answer may be stored."""
    if reason != Reason.ANSWERED or not turn.answer:
        return REASON
    if turn.cut_off or not turn.usages or turn.usages[-1].stop_reason != END_TURN:
        return STOP_REASON
    if turn.memory_offer:
        return MEMORY_OFFER
    if any(call.name not in CACHEABLE_TOOLS or call.outcome != Outcome.OK for call in turn.tool_calls):
        return TOOL
    knowledge = turn.knowledge
    if knowledge is None or knowledge.degraded or not knowledge.index_version:
        return DEGRADED
    if knowledge.embedding_cache == EMBEDDING_FAILED:
        return CACHE_FAILED
    return None


def entry_for(turn: Turn) -> CachedEntry:
    """What is stored for a storable turn: the answer, its cited ids, its prompt and its index; never the question."""
    return CachedEntry(
        answer=turn.answer or '',
        cited_ids=tuple(turn.cited_source_ids),
        prompt_version=turn.prompt_version or '',
        prompt_hash=turn.prompt_hash or '',
        index_version=turn.knowledge.index_version if turn.knowledge is not None else '',
    )


def answer_key(turn: Turn) -> str | None:
    """The answer entry's key a message records (AD-40, AD-51): the one the turn was served from or stored, so a forget
    deletes it; None when the turn neither read nor wrote an entry."""
    if turn.cache_key and (turn.cache_lookup == HIT or turn.cache_write == STORED):
        return turn.cache_key
    return None
