"""In-memory fakes for every port in `assistant.core.ports` (AD-2), for the Voyage embeddings client and for the
blog's RSS feeds."""

import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx2

from assistant.core.answer_cache import answer_key
from assistant.core.ports import (
    AnswerCacheError,
    Classification,
    Completion,
    Exchange,
    Knowledge,
    LeadCreation,
    LeadOutcome,
    LookedUpSection,
    Lookup,
    RouteHistory,
    Section,
    TurnRecord,
    Usage,
)
from assistant.core.turn import COMPLEX, Reason

LEAD_ID = uuid.UUID('0e1ead00-0000-4000-8000-000000000001')
DEFAULT_USAGE = Usage(model_id='fake-model', input_tokens=10, output_tokens=5, stop_reason='end_turn')


GUARD_USAGE = Usage(model_id='fake-guard', input_tokens=400, output_tokens=20, stop_reason='end_turn')


class FakeInputClassifier:
    """Answers every call with `outcome` (a `Classification`, or an exception to raise); by default `pass`, its
    language unknown, billed as `GUARD_USAGE`. Keeps the question and the page fields of every call."""

    def __init__(self, outcome=None):
        self.outcome = Classification(verdict='pass', usage=GUARD_USAGE) if outcome is None else outcome
        self.calls = []

    def classify(self, question, page_fields):
        self.calls.append((question, dict(page_fields)))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class FakeLanguageModel:
    """Answers every call with the same text and usage, and keeps the calls it received as (system prompt, history,
    question); the tools, steps, timeout and model of each call go to `requests`. `script`, when given, is the
    completions (or exceptions to raise) of the calls in order, and the last one repeats."""

    def __init__(self, text='A fake answer.', usage=DEFAULT_USAGE, script=None):
        self.completion = Completion(text=text, usage=usage)
        self.script = list(script or ())
        self.calls = []
        self.requests = []

    def complete(
        self, system_prompt, history, question, *, tools=(), steps=(), timeout=None, may_use_tools=True, model=None
    ):
        self.calls.append((system_prompt.text, history, question))
        self.requests.append(
            {'tools': tools, 'steps': steps, 'timeout': timeout, 'may_use_tools': may_use_tools, 'model': model}
        )
        if not self.script:
            return self.completion
        answer = self.script[min(len(self.requests), len(self.script)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


@dataclass(frozen=True)
class StoredMessage:
    conversation_id: uuid.UUID
    question: str
    answer: str | None
    reason: Reason
    at: datetime | None = None
    page_path: str | None = None


class SaveFailedError(Exception):
    pass


class FakeConversationStore:
    """Keeps conversations, messages and spend in memory and applies the history rule of AD-16."""

    def __init__(self):
        self.conversations = set()
        self.messages = []
        self.saved = []
        self.fail_on_save = False
        self.open_calls = []
        self.recent_exchanges_calls = []
        self.spends = []
        self.spend_eur_calls = []
        # (conversation id, PageEvent) in the order saved
        self.events = []
        self.fail_on_events = False
        # The conversations `forget` emptied, in order; `fail_on_forget` makes it raise instead
        self.forgotten = []
        self.fail_on_forget = False
        # The conversations holding an answer that showed the memory offer (AD-43); `memory_offered_calls` records
        # each query, and `fail_on_memory_offered` makes it raise
        self.offered = set()
        self.memory_offered_calls = []
        self.fail_on_memory_offered = False
        # Phase 6 (AD-40, AD-51): the cache keys each conversation's messages recorded, as the real store keeps them
        self.keys = {}
        # Phase 6 (AD-16, AD-53): the route history each conversation reports beyond its saved records, and each query
        self.route_histories = {}
        self.route_history_calls = []

    def add_conversation(self):
        conversation_id = uuid.uuid4()
        self.conversations.add(conversation_id)
        return conversation_id

    def add_spend(self, created_at, cost_eur):
        """A message's cost in euros, already priced, created at `created_at`."""
        self.spends.append((created_at, Decimal(cost_eur)))

    def add_message(self, conversation_id, question, answer, reason=Reason.ANSWERED, at=None, page_path=None):
        self.messages.append(StoredMessage(conversation_id, question, answer, reason, at, page_path))

    def open(self, conversation_id):
        self.open_calls.append(conversation_id)
        if conversation_id in self.conversations:
            return conversation_id
        return self.add_conversation()

    def recent_exchanges(self, conversation_id, limit):
        self.recent_exchanges_calls.append((conversation_id, limit))
        exchanges = [
            Exchange(question=message.question, answer=message.answer, at=message.at, page_path=message.page_path)
            for message in self.messages
            if message.conversation_id == conversation_id
            and message.reason is Reason.ANSWERED
            and message.question
            and message.answer
        ]
        return tuple(exchanges[-limit:])

    def save(self, record: TurnRecord):
        if self.fail_on_save:
            raise SaveFailedError('the database is down')
        self.saved.append(record)
        turn = record.turn
        # As the real store: the turn that forgot the conversation is saved with its text emptied (AD-40)
        question, answer = turn.question, record.answer
        if turn.forgotten:
            question, answer = '', None if answer is None else ''
        self.add_message(turn.conversation_id, question, answer, record.reason, turn.started_at, turn.page_path)
        # As the real store: the turn's embedding key, none on the turn that forgot (AD-40)
        knowledge = turn.knowledge
        if knowledge is not None and knowledge.embedding_cache_key and not turn.forgotten:
            self.keys.setdefault(turn.conversation_id, []).append(knowledge.embedding_cache_key)
        # As the real store: the answer entry the turn was served from or stored (story 20.2)
        if answer_key(turn) and not turn.forgotten:
            self.keys.setdefault(turn.conversation_id, []).append(answer_key(turn))
        # As the real store: only an answered turn showed the offer's button (AD-43)
        if record.reason is Reason.ANSWERED and turn.memory_offer:
            self.offered.add(turn.conversation_id)

    def route_history(self, conversation_id):
        """As the real store: any message labelled `complex`, and the messages with route `complex` and a model call,
        counted over the saved records, plus whatever `route_histories` sets for the conversation."""
        self.route_history_calls.append(conversation_id)
        base = self.route_histories.get(conversation_id, RouteHistory())
        turns = [record.turn for record in self.saved if record.turn.conversation_id == conversation_id]
        return RouteHistory(
            complex_before=base.complex_before or any(turn.guard_complexity == COMPLEX for turn in turns),
            strong_turns=base.strong_turns + sum(1 for turn in turns if turn.route == COMPLEX and turn.usages),
        )

    def memory_offered(self, conversation_id):
        self.memory_offered_calls.append(conversation_id)
        if self.fail_on_memory_offered:
            raise SaveFailedError('the database is down')
        return conversation_id in self.offered

    def forget(self, conversation_id):
        if self.fail_on_forget:
            raise SaveFailedError('the database is down')
        self.forgotten.append(conversation_id)
        self.keys.pop(conversation_id, None)
        self.messages = [
            message
            if message.conversation_id != conversation_id
            else replace(message, question='', answer=None if message.answer is None else '')
            for message in self.messages
        ]
        self.events = [
            (owner, event if owner != conversation_id else replace(event, path='')) for owner, event in self.events
        ]

    def cache_keys(self, conversation_id):
        return tuple(dict.fromkeys(self.keys.get(conversation_id, ())))

    def save_events(self, conversation_id, events):
        if self.fail_on_events:
            raise SaveFailedError('the database is down')
        for event in events:
            if (conversation_id, event) not in self.events:
                self.events.append((conversation_id, event))

    def recent_events(self, conversation_id, limit):
        if self.fail_on_events:
            raise SaveFailedError('the database is down')
        kept = sorted(
            (event for owner, event in self.events if owner == conversation_id and event.path), key=lambda e: e.at
        )
        return tuple(kept[-limit:]) if limit > 0 else ()

    def spend_eur(self, start, end):
        self.spend_eur_calls.append((start, end))
        return sum((cost for created_at, cost in self.spends if start <= created_at < end), Decimal(0))


class FakeAnswerCache:
    """The caches' entries in memory (phase 6, AD-50, AD-51). `key` joins the parts behind a fixed prefix (only the
    real adapter hashes them); `get` and `put` read and write `entries`, each call recorded, and raise
    `AnswerCacheError(read_fails)` or `(write_fails)` when set; an entry past `expires[key]` on `clock` is gone, as the
    real lifetime does. `delete` removes entries and records each call; `raises`, when set, is raised instead, though
    the real port never raises."""

    def __init__(self, entries=None, *, clock=None, ttl=None):
        self.entries = dict(entries or {})
        self.deleted = []
        self.raises = None
        self.keys = []
        self.gets = []
        self.puts = []
        self.read_fails = None
        self.write_fails = None
        self.clock = clock
        self.ttl = ttl
        self.expires = {}

    def key(self, parts):
        self.keys.append(tuple(parts))
        return 'answer:' + '|'.join(parts)

    def get(self, key):
        self.gets.append(key)
        if self.read_fails is not None:
            raise AnswerCacheError(self.read_fails)
        if key in self.expires and self.clock is not None and self.clock.now() >= self.expires[key]:
            self.entries.pop(key, None)
        return self.entries.get(key)

    def put(self, key, entry):
        if self.write_fails is not None:
            raise AnswerCacheError(self.write_fails)
        self.puts.append((key, entry))
        self.entries[key] = entry
        if self.clock is not None and self.ttl is not None:
            self.expires[key] = self.clock.now() + self.ttl

    def delete(self, keys):
        if self.raises is not None:
            raise self.raises
        self.deleted.append(tuple(keys))
        for key in keys:
            self.entries.pop(key, None)


class FakeKnowledgeSource:
    def __init__(self, knowledge=None):
        self.knowledge = knowledge or Knowledge(text='Some fake knowledge.', source_ids=('fake-log',))
        self.calls = []
        self.page_titles = []

    def knowledge_for(self, question, history, *, page_title=None):
        self.calls.append((question, history))
        self.page_titles.append(page_title)
        return self.knowledge


class FakeKnowledgeLookup:
    """The published cases and stack areas in memory: `cases[slug]` and `areas[area]` are lists of
    (id, title, url, language, text), and `urls` any further indexed URLs. Keeps every call; `error`, when set, is
    raised instead of answering."""

    def __init__(self, cases=None, areas=None, error=None, urls=(), *, index_version='index-v1', chunks=None):
        self.cases = dict(cases or {})
        self.areas = dict(areas or {})
        self.urls = tuple(urls)
        self.error = error
        self.calls = []
        # Story 20.2: the index's version and its chunks by id, (title, url, language, text), beside the tool keys'
        self.index_version = index_version
        self.chunks = dict(chunks or {})

    def _lookup(self, table, key, language):
        if self.error is not None:
            raise self.error
        rows = table.get(key, [])
        if language is not None and any(row[3] == language for row in rows):
            rows = [row for row in rows if row[3] == language]
        if not rows:
            return Lookup(sections=(), known=tuple(sorted(key for key, rows in table.items() if rows)))
        return Lookup(
            sections=tuple(
                LookedUpSection(section=Section(id=row_id, title=title, url=url), language=row_language, text=text)
                for row_id, title, url, row_language, text in sorted(rows, key=lambda row: (row[3], row[0]))
            )
        )

    def case_study(self, slug, language=None):
        self.calls.append(('case_study', slug, language))
        return self._lookup(self.cases, slug, language)

    def stack(self, area, language=None):
        self.calls.append(('stack', area, language))
        return self._lookup(self.areas, area, language)

    def sections(self, ids):
        self.calls.append(('sections', tuple(ids)))
        if self.error is not None:
            raise self.error
        rows = {row[0]: row for table in (self.cases, self.areas) for rows in table.values() for row in rows}
        rows.update({chunk_id: (chunk_id, *chunk) for chunk_id, chunk in self.chunks.items()})
        return self.index_version, tuple(
            LookedUpSection(section=Section(id=row[0], title=row[1], url=row[2]), language=row[3], text=row[4])
            for row in (rows[chunk_id] for chunk_id in dict.fromkeys(ids) if chunk_id in rows)
        )

    def page_urls(self):
        self.calls.append(('page_urls',))
        if self.error is not None:
            raise self.error
        rows = (row for table in (self.cases, self.areas) for rows in table.values() for row in rows)
        return tuple(sorted({*(row[2] for row in rows if row[2]), *self.urls}))


class FakeClock:
    """A UTC clock that only moves when a test sets or advances it."""

    def __init__(self, now=datetime(2026, 11, 30, 12, 0, tzinfo=UTC)):
        self.current = now

    def now(self):
        return self.current

    def set(self, now):
        self.current = now

    def advance(self, **kwargs):
        self.current += timedelta(**kwargs)


class FakeEmbeddings:
    """`VoyageEmbeddings` without the network: each text's vector derives from a SHA-256 of it, so equal texts get
    equal vectors. Records every call; `error`, when set, is raised instead of answering."""

    def __init__(self, dimensions=1024, model='fake-embedding-model', tokens_per_text=7, error=None):
        self.dimensions = dimensions
        self.model = model
        self.tokens_per_text = tokens_per_text
        self.error = error
        self.calls = []

    def vector(self, text):
        digest = hashlib.sha256(text.encode()).digest()
        return [(digest[i % len(digest)] - 128) / 128 for i in range(self.dimensions)]

    def _embed(self, texts, input_type):
        self.calls.append((input_type, list(texts)))
        if self.error is not None:
            raise self.error
        usage = Usage(
            model_id=self.model,
            input_tokens=self.tokens_per_text * len(texts),
            output_tokens=0,
            stop_reason='embedding',
        )
        return [self.vector(text) for text in texts], usage

    def embed_documents(self, texts):
        return self._embed(texts, 'document')

    def embed_query(self, text):
        vectors, usage = self._embed([text], 'query')
        return vectors[0], usage

    def embed_queries(self, texts):
        return self._embed(texts, 'query')


def rss_item(slug, title=None, language='en', summary='A summary.', date='Fri, 20 Nov 2026 10:00:00 +0000', link=None):
    """One item of the blog's RSS feed, as nestorbracho.com writes it."""
    link = link or f'https://nestorbracho.com/{language}/post/{slug}'
    return (
        f'<item><title>{title or slug.title()}</title><link>{link}</link><description>{summary}</description>'
        f'<pubDate>{date}</pubDate><guid>{link}</guid></item>'
    )


def rss_feed(*items):
    """The blog's RSS 2.0 feed holding `items`."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        '<title>Nestor Bracho</title><link>https://nestorbracho.com/en/</link><description>Blog</description>'
        f'{"".join(items)}</channel></rss>'
    )


class FakeFeeds:
    """The blog's feeds over an `httpx2.MockTransport`, without the network: `served[url]` is the body, an HTTP status
    or an exception to raise. Records every URL requested."""

    def __init__(self):
        self.served = {}
        self.requests = []

    def handler(self, request):
        url = str(request.url)
        self.requests.append(url)
        served = self.served[url]
        if isinstance(served, Exception):
            raise served
        if isinstance(served, int):
            return httpx2.Response(served)
        return httpx2.Response(200, content=served.encode() if isinstance(served, str) else served)

    def client(self):
        return httpx2.Client(transport=httpx2.MockTransport(self.handler))


class FakeLeadStore:
    """The `LeadStore` port: answers `creation` to every request, or raises `error`, and keeps the requests it got."""

    def __init__(self, creation=None, error=None):
        self.creation = LeadCreation(LeadOutcome.CREATED, lead_id=LEAD_ID) if creation is None else creation
        self.error = error
        self.requests = []

    def create(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.creation


class FakeCalendar:
    """The `Calendar` port: returns `periods` for every query, or raises `error`, and keeps the queries it got."""

    def __init__(self, periods=(), error=None):
        self.periods = tuple(periods)
        self.error = error
        self.queries = []

    def free_periods(self, query):
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.periods
