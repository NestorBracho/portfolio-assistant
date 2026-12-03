"""In-memory fakes for every port in `assistant.core.ports` (AD-2), for the Voyage embeddings client and for the
blog's RSS feeds."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx2

from assistant.core.ports import Completion, Exchange, Knowledge, TurnRecord, Usage
from assistant.core.turn import Reason

DEFAULT_USAGE = Usage(model_id='fake-model', input_tokens=10, output_tokens=5, stop_reason='end_turn')


class FakeLanguageModel:
    """Answers every call with the same text and usage, and keeps the calls it received."""

    def __init__(self, text='A fake answer.', usage=DEFAULT_USAGE):
        self.completion = Completion(text=text, usage=usage)
        self.calls = []

    def complete(self, system_prompt, history, question):
        self.calls.append((system_prompt, history, question))
        return self.completion


@dataclass(frozen=True)
class StoredMessage:
    conversation_id: uuid.UUID
    question: str
    answer: str | None
    reason: Reason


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

    def add_conversation(self):
        conversation_id = uuid.uuid4()
        self.conversations.add(conversation_id)
        return conversation_id

    def add_spend(self, created_at, cost_eur):
        """A message's cost in euros, already priced, created at `created_at`."""
        self.spends.append((created_at, Decimal(cost_eur)))

    def add_message(self, conversation_id, question, answer, reason=Reason.ANSWERED):
        self.messages.append(StoredMessage(conversation_id, question, answer, reason))

    def open(self, conversation_id):
        self.open_calls.append(conversation_id)
        if conversation_id in self.conversations:
            return conversation_id
        return self.add_conversation()

    def recent_exchanges(self, conversation_id, limit):
        self.recent_exchanges_calls.append((conversation_id, limit))
        exchanges = [
            Exchange(question=message.question, answer=message.answer)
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
        self.add_message(record.turn.conversation_id, record.turn.question, record.answer, record.reason)

    def spend_eur(self, start, end):
        self.spend_eur_calls.append((start, end))
        return sum((cost for created_at, cost in self.spends if start <= created_at < end), Decimal(0))


class FakeKnowledgeSource:
    def __init__(self, knowledge=None):
        self.knowledge = knowledge or Knowledge(text='Some fake knowledge.', source_ids=('fake-log',))
        self.calls = []
        self.page_titles = []

    def knowledge_for(self, question, history, *, page_title=None):
        self.calls.append((question, history))
        self.page_titles.append(page_title)
        return self.knowledge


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
