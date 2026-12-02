"""The blog's posts, read from its RSS feeds, as chunks of the retrieval index (FR15, ADR 8).

nestorbracho.com publishes one RSS 2.0 feed per language with its latest posts: each item holds the title, the link
`https://<host>/<lang>/post/<slug>`, a one-sentence description and the publication date. Each post becomes one chunk,
`blog/<lang>/<slug>`, whose text says it is a post on the blog, when it was published, its summary and its link, and
whose `url` is the link, so an answer that cites it carries the post. Post bodies are never fetched.

A feed is taken whole or not at all: unreachable, an HTTP status other than 2xx, over 1 MB, not RSS, an item missing a
field or with a link off the pattern, or no item at all raises `FeedError` with its kind, and `posts_for` then keeps
that language's posts already in the index, rebuilt from their rows with their stored hash so `sync` sees them
unchanged. A feed problem never touches the chunks of `knowledge/`.

`parse` is pure code on text; `fetch` takes the HTTP client, so tests pass one over a mock transport.
"""

import codecs
import re
import time
import xml.etree.ElementTree as ElementTree
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx2

from assistant.core.chunking import Chunk, content_hash, estimate_tokens
from assistant.persistence.models import KnowledgeChunk

ID_PREFIX = 'blog'
MAX_BYTES = 1024 * 1024
# The widths of `KnowledgeChunk.id` and `.url`
MAX_ID_LENGTH = 255
MAX_URL_LENGTH = 500
# A feed holds the latest 20 posts; these caps bound what one run can embed, and keep each text within Voyage's input
MAX_ITEMS = 50
MAX_TITLE_LENGTH = 300
MAX_SUMMARY_LENGTH = 1000
# UTF-16 and UTF-32 would hide a DOCTYPE from the byte search below; RSS is UTF-8 here (UTF-32-LE starts like UTF-16-LE)
_WIDE_BOMS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE, codecs.BOM_UTF32_BE)

TIMEOUT = 'timeout'
CONNECTION = 'connection'
HTTP_STATUS = 'http_status'
TOO_LARGE = 'too_large'
MALFORMED = 'malformed'
EMPTY = 'empty'

# The blog's slugs come from Django's `slugify` or a SlugField: letters of either case, digits, `_` and `-`
_SLUG = re.compile(r'[A-Za-z0-9_-]+')
_FIELDS = ('title', 'link', 'description', 'pubDate')
_TEXT = {
    'es': 'Una entrada del blog de Nestor, publicada el {date}: {summary}\n{link}',
    'en': "A post on Nestor's blog, published {date}: {summary}\n{link}",
}


class FeedError(Exception):
    """A feed that cannot be used; `kind` says why, and is all that is logged."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def id_prefix(language):
    """The start of the id of every post chunk of `language`."""
    return f'{ID_PREFIX}/{language}/'


def build_client(timeout) -> httpx2.Client:
    """The HTTP client for the feeds, with `timeout` seconds per request."""
    return httpx2.Client(timeout=timeout, follow_redirects=False)


def _deadline(client):
    """The longest of the client's timeouts, in seconds, or None when it has none."""
    timeout = client.timeout
    values = [value for value in (timeout.connect, timeout.read, timeout.write, timeout.pool) if value is not None]
    return max(values) if values else None


def fetch(url, client, deadline=None, clock=time.monotonic) -> bytes:
    """The feed's bytes. Raises `FeedError` on a timeout, a connection error, a status other than 2xx or a body over
    `MAX_BYTES`, read no further than the limit. httpx2's timeout bounds each read, not the whole response, so a body
    still arriving `deadline` seconds after the request started (by default the client's timeout) is a timeout too."""
    deadline = _deadline(client) if deadline is None else deadline
    started = clock()
    try:
        with client.stream('GET', url) as response:
            if not 200 <= response.status_code < 300:
                raise FeedError(HTTP_STATUS)
            body = bytearray()
            for part in response.iter_bytes():
                body.extend(part)
                if len(body) > MAX_BYTES:
                    raise FeedError(TOO_LARGE)
                if deadline is not None and clock() - started > deadline:
                    raise FeedError(TIMEOUT)
            return bytes(body)
    except httpx2.TimeoutException:
        raise FeedError(TIMEOUT) from None
    except httpx2.HTTPError:
        raise FeedError(CONNECTION) from None


def _field(item, name):
    element = item.find(name)
    text = None if element is None or element.text is None else ' '.join(element.text.split())
    if not text:
        raise FeedError(MALFORMED)
    return text


def _host(url):
    """The URL's lowercased host name and its port (None when absent); a bad port is malformed."""
    parts = urlsplit(url)
    try:
        return (parts.hostname or '').lower(), parts.port
    except ValueError:
        raise FeedError(MALFORMED) from None


def _slug(link, language, host):
    parts = urlsplit(link)
    if parts.scheme != 'https' or _host(link) != host or parts.query or parts.fragment:
        raise FeedError(MALFORMED)
    match = re.fullmatch(rf'/{re.escape(language)}/post/(?P<slug>{_SLUG.pattern})/?', parts.path)
    if match is None:
        raise FeedError(MALFORMED)
    return match['slug']


def _date(text):
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        raise FeedError(MALFORMED) from None


def parse(xml, language, feed_url):
    """One chunk per item of the RSS feed `xml` (bytes or text) for `language`, in feed order. Raises `FeedError`:
    `malformed` when it is not RSS 2.0, an item misses a field, its link is not `https://<feed host>/<lang>/post/<slug>`
    or two items share a slug, or it is outside the caps (`MAX_ITEMS` items, a title of `MAX_TITLE_LENGTH` characters,
    a summary of `MAX_SUMMARY_LENGTH`); `empty` when it has no item."""
    if language not in _TEXT:
        raise ValueError(f'language must be one of {", ".join(_TEXT)}, not {language!r}')
    raw = xml.encode('utf-8') if isinstance(xml, str) else xml
    if b'\x00' in raw or raw.startswith(_WIDE_BOMS):
        raise FeedError(MALFORMED)
    # RSS needs no document type, and refusing one rules out entity expansion
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise FeedError(MALFORMED)
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise FeedError(MALFORMED) from None
    channel = root.find('channel')
    if root.tag != 'rss' or channel is None:
        raise FeedError(MALFORMED)
    items = channel.findall('item')
    if not items:
        raise FeedError(EMPTY)
    if len(items) > MAX_ITEMS:
        raise FeedError(MALFORMED)

    host = _host(feed_url)
    chunks, slugs = [], set()
    for item in items:
        title, link, summary, published = (_field(item, name) for name in _FIELDS)
        if len(title) > MAX_TITLE_LENGTH or len(summary) > MAX_SUMMARY_LENGTH:
            raise FeedError(MALFORMED)
        slug = _slug(link, language, host)
        chunk_id = f'{id_prefix(language)}{slug}'
        if slug in slugs or len(chunk_id) > MAX_ID_LENGTH or len(link) > MAX_URL_LENGTH:
            raise FeedError(MALFORMED)
        slugs.add(slug)
        text = _TEXT[language].format(date=_date(published), summary=summary, link=link)
        chunks.append(
            Chunk(
                id=chunk_id,
                source=feed_url,
                title=title,
                language=language,
                url=link,
                text=text,
                hash=content_hash(title, text),
                tokens=estimate_tokens(f'{title}\n\n{text}'),
            )
        )
    return chunks


def fetch_posts(language, url, client):
    """The post chunks of the feed at `url`; none when `url` is empty (the language is off). Raises `FeedError`."""
    if not url:
        return []
    return parse(fetch(url, client), language, url)


def kept_posts(language):
    """The post chunks of `language` already in the index, rebuilt from their rows with their stored hash."""
    rows = KnowledgeChunk.objects.filter(id__startswith=id_prefix(language)).defer('embedding').order_by('id')
    return [
        Chunk(
            id=row.id,
            source=row.file,
            title=row.title,
            language=row.language,
            url=row.url or None,
            text=row.text,
            hash=row.content_hash,
            tokens=estimate_tokens(f'{row.title}\n\n{row.text}'),
        )
        for row in rows
    ]


def posts_for(language, url, client):
    """The post chunks the index should hold for `language`, and the kind of the feed's failure or None: the feed's
    posts when it was read, the posts already indexed when it failed."""
    try:
        return fetch_posts(language, url, client), None
    except FeedError as error:
        return kept_posts(language), error.kind
