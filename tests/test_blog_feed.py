"""The blog's RSS feeds as post chunks: `parse` on text, `fetch` over a mock transport, `posts_for` keeping the posts
already indexed when a feed fails. No test reaches the network."""

import codecs

import httpx2
import pytest

from assistant.core.chunking import content_hash, estimate_tokens
from assistant.persistence import blog_feed
from assistant.persistence.blog_feed import FeedError, fetch, parse, posts_for
from assistant.persistence.ingestion import sync
from assistant.persistence.models import KnowledgeChunk
from tests.fakes import FakeEmbeddings, rss_feed, rss_item

FEED_ES = 'https://nestorbracho.com/es/feed.xml'
FEED_EN = 'https://nestorbracho.com/en/feed.xml'
# A legal host name of 248 characters, so a link can pass the URL's width while its id stays within the id's
LONG_HOST = '.'.join(['a' * 60] * 4) + '.com'


def client_for(handler):
    return httpx2.Client(transport=httpx2.MockTransport(handler))


def serving(body, status=200):
    return client_for(lambda request: httpx2.Response(status, content=body.encode() if isinstance(body, str) else body))


# --- parse ---


def test_each_item_becomes_one_chunk_citing_the_post():
    xml = rss_feed(
        rss_item('designing-an-app', 'What we take for granted', summary='Offline   apps.\n'),
        rss_item('vue-vs-react', 'Vue vs React', date='Fri, 06 Jun 2025 22:01:46 +0000'),
    )

    chunks = parse(xml, 'en', FEED_EN)

    first = chunks[0]
    link = 'https://nestorbracho.com/en/post/designing-an-app'
    assert first.id == 'blog/en/designing-an-app'
    assert (first.source, first.title, first.language, first.url) == (FEED_EN, 'What we take for granted', 'en', link)
    assert first.text == f"A post on Nestor's blog, published 2026-11-20: Offline apps.\n{link}"
    assert first.hash == content_hash(first.title, first.text)
    assert first.tokens == estimate_tokens(f'{first.title}\n\n{first.text}')
    assert [chunk.id for chunk in chunks] == ['blog/en/designing-an-app', 'blog/en/vue-vs-react']
    assert 'published 2025-06-06' in chunks[1].text


def test_a_spanish_feed_is_worded_in_spanish():
    (chunk,) = parse(rss_feed(rss_item('una-entrada', 'Una entrada', language='es', summary='Resumen.')), 'es', FEED_ES)

    assert chunk.id == 'blog/es/una-entrada'
    assert chunk.language == 'es'
    assert chunk.text == (
        'Una entrada del blog de Nestor, publicada el 2026-11-20: Resumen.\nhttps://nestorbracho.com/es/post/una-entrada'
    )


def test_the_same_feed_parses_to_the_same_chunks():
    xml = rss_feed(rss_item('a'), rss_item('b'))
    assert parse(xml, 'en', FEED_EN) == parse(xml.encode(), 'en', FEED_EN)


@pytest.mark.parametrize(
    'xml',
    [
        'not xml at all',
        '<feed><entry/></feed>',
        '<rss version="2.0"></rss>',
        rss_feed(rss_item('a').replace('<title>A</title>', '')),
        rss_feed(rss_item('a').replace('<description>A summary.</description>', '<description>  </description>')),
        rss_feed(rss_item('a').replace('<pubDate>Fri, 20 Nov 2026 10:00:00 +0000</pubDate>', '')),
        rss_feed(rss_item('a', date='yesterday')),
        rss_feed(rss_item('a', link='https://evil.example/en/post/a')),
        rss_feed(rss_item('a', link='http://nestorbracho.com/en/post/a')),
        rss_feed(rss_item('a', link='https://nestorbracho.com/es/post/a')),
        rss_feed(rss_item('a', link='https://nestorbracho.com/en/blog/a')),
        rss_feed(rss_item('a', link='https://nestorbracho.com/en/post/a.b')),
        rss_feed(rss_item('a', link='https://nestorbracho.com/en/post/a?x=1')),
        rss_feed(rss_item('a'), rss_item('a')),
        rss_feed(rss_item('a')) + '<!-- after -->' + '<extra/>',
        '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "y">]><rss><channel>' + rss_item('a') + '</channel></rss>',
        rss_feed(rss_item('a' * 300)),
        (
            rss_feed(rss_item('x', link=f'https://{LONG_HOST}/en/post/{"s" * 240}')),
            f'https://{LONG_HOST}/en/feed.xml',
        ),
        rss_feed(*(rss_item(f'p{number}') for number in range(51))),
        rss_feed(rss_item('a', title='T' * 301)),
        rss_feed(rss_item('a', summary='word ' * 250)),
        codecs.BOM_UTF16_LE + rss_feed(rss_item('a')).encode('utf-16-le'),
        rss_feed(rss_item('a')).encode('utf-16-be'),
        rss_feed(rss_item('a', link='https://nestorbracho.com:8443/en/post/a')),
    ],
    ids=[
        'not-xml',
        'not-rss',
        'no-channel',
        'no-title',
        'blank-description',
        'no-date',
        'bad-date',
        'other-host',
        'not-https',
        'other-language',
        'not-a-post',
        'bad-slug',
        'query',
        'duplicate-slug',
        'trailing-element',
        'doctype',
        'id-over-255',
        'url-over-500',
        'over-50-items',
        'title-over-300',
        'summary-over-1000',
        'utf-16-bom',
        'nul-bytes',
        'other-port',
    ],
)
def test_a_malformed_feed_is_rejected_whole(xml):
    xml, feed_url = xml if isinstance(xml, tuple) else (xml, FEED_EN)
    with pytest.raises(FeedError) as error:
        parse(xml, 'en', feed_url)
    assert error.value.kind == 'malformed'


def test_a_slug_keeps_uppercase_and_underscores_as_the_blog_writes_them():
    xml = rss_feed(rss_item('x', link='https://nestorbracho.com/en/post/My_post-2'))

    (chunk,) = parse(xml, 'en', FEED_EN)

    assert (chunk.id, chunk.url) == ('blog/en/My_post-2', 'https://nestorbracho.com/en/post/My_post-2')


def test_the_host_is_compared_without_case_and_the_port_must_match():
    xml = rss_feed(rss_item('x', link='https://NestorBracho.com/en/post/a'))

    assert [chunk.id for chunk in parse(xml, 'en', 'https://nestorbracho.com/en/feed.xml')] == ['blog/en/a']
    with pytest.raises(FeedError):
        parse(xml, 'en', 'https://nestorbracho.com:443/en/feed.xml')


def test_a_link_may_end_with_one_slash():
    (chunk,) = parse(rss_feed(rss_item('x', link='https://nestorbracho.com/en/post/a/')), 'en', FEED_EN)

    assert (chunk.id, chunk.url) == ('blog/en/a', 'https://nestorbracho.com/en/post/a/')


def test_fifty_items_and_fields_at_their_caps_are_accepted():
    items = [rss_item(f'p{number}', title='T' * 300, summary='S' * 1000) for number in range(50)]

    assert len(parse(rss_feed(*items), 'en', FEED_EN)) == 50


def test_a_feed_with_no_item_is_empty():
    with pytest.raises(FeedError) as error:
        parse(rss_feed(), 'en', FEED_EN)
    assert error.value.kind == 'empty'


# --- fetch ---


def test_fetch_returns_the_body_of_a_2xx():
    assert fetch(FEED_EN, serving(rss_feed(rss_item('a')))) == rss_feed(rss_item('a')).encode()


@pytest.mark.parametrize(
    ('error', 'kind'),
    [
        (httpx2.ReadTimeout('slow'), 'timeout'),
        (httpx2.ConnectTimeout('slow'), 'timeout'),
        (httpx2.ConnectError('refused'), 'connection'),
        (httpx2.RemoteProtocolError('cut'), 'connection'),
    ],
)
def test_a_transport_failure_has_its_kind(error, kind):
    def handler(request):
        raise error

    with pytest.raises(FeedError) as raised:
        fetch(FEED_EN, client_for(handler))
    assert raised.value.kind == kind


@pytest.mark.parametrize('status', [301, 404, 500, 503])
def test_a_status_other_than_2xx_fails(status):
    with pytest.raises(FeedError) as error:
        fetch(FEED_EN, serving(rss_feed(rss_item('a')), status=status))
    assert error.value.kind == 'http_status'


def test_a_body_still_arriving_past_the_deadline_is_a_timeout():
    ticks = iter([0, 1, 2, 6])

    def stream():
        yield from (b'<rss>', b'<channel>', b'</channel></rss>')

    client = client_for(lambda request: httpx2.Response(200, content=stream()))
    with pytest.raises(FeedError) as error:
        fetch(FEED_EN, client, deadline=5, clock=lambda: next(ticks))
    assert error.value.kind == 'timeout'


def test_the_deadline_defaults_to_the_clients_timeout():
    ticks = iter([0, 4.9])

    assert fetch(FEED_EN, serving('<rss/>'), clock=lambda: next(ticks)) == b'<rss/>'


def test_a_body_over_one_megabyte_fails():
    with pytest.raises(FeedError) as error:
        fetch(FEED_EN, serving(b' ' * (blog_feed.MAX_BYTES + 1)))
    assert error.value.kind == 'too_large'


def test_the_client_has_the_timeout_and_follows_no_redirect():
    client = blog_feed.build_client(5)
    assert client.timeout == httpx2.Timeout(5)
    assert client.follow_redirects is False


# --- posts_for ---


def test_an_empty_url_turns_the_language_off():
    assert posts_for('en', '', client_for(lambda request: pytest.fail('fetched'))) == ([], None)


def test_a_good_feed_gives_its_posts_and_no_failure():
    chunks, kind = posts_for('en', FEED_EN, serving(rss_feed(rss_item('a'))))
    assert ([chunk.id for chunk in chunks], kind) == (['blog/en/a'], None)


@pytest.mark.django_db
def test_a_failed_feed_keeps_the_posts_of_its_language_as_indexed():
    indexed = parse(rss_feed(rss_item('a'), rss_item('b')), 'en', FEED_EN)
    others = parse(rss_feed(rss_item('c', language='es')), 'es', FEED_ES)
    sync([*indexed, *others], FakeEmbeddings(), 'voyage-4')

    chunks, kind = posts_for('en', FEED_EN, serving('', status=503))

    assert kind == 'http_status'
    assert chunks == indexed
    assert KnowledgeChunk.objects.count() == 3


@pytest.mark.django_db
def test_kept_posts_are_unchanged_for_sync():
    indexed = parse(rss_feed(rss_item('a')), 'en', FEED_EN)
    sync(indexed, FakeEmbeddings(), 'voyage-4')
    kept, _ = posts_for('en', FEED_EN, serving('garbage'))
    fake = FakeEmbeddings()

    report = sync(kept, fake, 'voyage-4')

    assert (report.unchanged, fake.calls) == (('blog/en/a',), [])
