"""Story 12.1: anyone's MCP client can ask about Nestor (FR47, NFR18, NFR20, NFR21; AD-6, AD-29, AD-31; ADR 10).

The SDK's own `Client` talks to `/mcp` over HTTP, through Django's live server: the stateless revision first, then an
older client's handshake. The checks that need no database run the same server in process, over a fake lookup.
"""

import json
import logging
import re
from pathlib import Path

import anyio
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import Client as DjangoClient
from mcp import Client
from mcp.shared.exceptions import MCPError

from assistant.adapters.anthropic_model import AnthropicModel
from assistant.api import mcp
from assistant.core import tools
from assistant.persistence.ingestion import sync
from assistant.persistence.knowledge_files import load_chunks
from assistant.persistence.voyage_embeddings import VoyageEmbeddings
from config import wiring
from tests.fakes import FakeEmbeddings, FakeKnowledgeLookup
from tests.test_project import _load_settings
from tests.test_tool_keys import PUBLISHED_SLUGS

MCP = '/mcp'
VISITOR = '203.0.113.7'
OTHER_VISITOR = '198.51.100.23'
MODERN = '2026-07-28'
EXCLUDED_OR_DRAFT = ('payments-and-b2b', 'warehouse-management-system', 'pagos-y-b2b')


def _run(coroutine_function, *args):
    return anyio.run(coroutine_function, *args)


@pytest.fixture
def server_url(live_server, settings, monkeypatch):
    """The live server's /mcp over the real index, with a fresh MCP server built by the wiring."""
    sync(load_chunks(), FakeEmbeddings(dimensions=settings.EMBEDDING_DIMENSIONS), 'voyage-4')
    monkeypatch.setattr(wiring, '_mcp_server', None)
    return f'{live_server.url}{MCP}'


@pytest.fixture
def no_paid_provider(monkeypatch):
    """Any model or embedding call fails the test: the MCP server spends nothing (NFR18)."""

    def refuse(*args, **kwargs):
        raise AssertionError('the MCP server called a paid provider')

    monkeypatch.setattr(AnthropicModel, 'complete', refuse)
    for method in ('embed_query', 'embed_queries', 'embed_documents'):
        monkeypatch.setattr(VoyageEmbeddings, method, refuse)
    monkeypatch.setattr(wiring, 'get_runner', refuse)


def _text(result):
    return '\n'.join(block.text for block in result.content)


# --- A real client, over HTTP ---


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures('no_paid_provider')
@pytest.mark.parametrize('mode', ['auto', MODERN, 'legacy'])
def test_a_client_lists_exactly_the_two_tools_and_reads_a_case_and_the_stack(server_url, mode):
    async def session():
        async with Client(server_url, mode=mode) as client:
            listed = await client.list_tools()
            case = await client.call_tool('get_case_study', {'slug': 'this-site', 'language': 'en'})
            stack = await client.call_tool('get_stack', {'area': 'backend'})
            return listed, case, stack

    listed, case, stack = _run(session)

    assert [tool.name for tool in listed.tools] == ['get_case_study', 'get_stack']
    for tool in listed.tools:
        assert tool.input_schema == dict(tools.SPECS[tool.name].input_schema)
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
    assert case.is_error is False
    assert '<section id="' in _text(case)
    assert stack.is_error is False
    assert '<section id="' in _text(stack)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures('no_paid_provider')
def test_an_excluded_or_draft_case_is_unknown_over_mcp_too(server_url):
    async def session():
        async with Client(server_url) as client:
            return [await client.call_tool('get_case_study', {'slug': slug}) for slug in EXCLUDED_OR_DRAFT]

    for result in _run(session):
        assert result.is_error is True
        known = re.search(r'Known: (.*)\.$', _text(result)).group(1)
        assert set(known.split(', ')) == PUBLISHED_SLUGS


# --- The tools, in process ---


@pytest.fixture
def lookup():
    return FakeKnowledgeLookup(
        cases={'portal': [('a/portal/en', 'Portal', '/en/cases/portal/', 'en', 'The portal.')]},
        areas={'backend': [('a/skills/en', 'Skills', None, 'en', 'Django.')]},
    )


def _in_process(lookup, calls):
    server = wiring.build_mcp_server(lookup)

    async def session():
        async with Client(server) as client:
            results = []
            for name, arguments in calls:
                try:
                    results.append(await client.call_tool(name, arguments))
                except MCPError as error:
                    results.append(error)
            return results

    return _run(session)


def test_the_tool_list_is_exactly_the_two_read_only_tools():
    assert wiring.MCP_TOOLS == (tools.GET_CASE_STUDY, tools.GET_STACK)

    async def session():
        async with Client(wiring.build_mcp_server(FakeKnowledgeLookup())) as client:
            return await client.list_tools()

    assert [tool.name for tool in _run(session).tools] == ['get_case_study', 'get_stack']


def test_the_descriptions_name_every_published_case_and_nothing_confidential(settings):
    slugs = set(re.findall(r'`([a-z0-9]+(?:-[a-z0-9]+)+)`', mcp.DESCRIPTIONS[tools.GET_CASE_STUDY]))
    assert slugs == PUBLISHED_SLUGS
    for description in mcp.DESCRIPTIONS.values():
        for term in settings.CONFIDENTIAL_TERMS:
            assert term.lower() not in description.lower()


def test_invalid_arguments_are_a_readable_error_and_reach_no_port(lookup):
    results = _in_process(
        lookup,
        [
            ('get_stack', {'area': 'cooking'}),
            ('get_case_study', {'slug': 'portal', 'extra': 'x'}),
            ('get_case_study', {}),
        ],
    )

    assert all(result.is_error for result in results)
    assert '"area" must be one of backend, frontend, infra, ai.' in _text(results[0])
    assert 'Unexpected argument extra' in _text(results[1])
    assert lookup.calls == []


def test_a_call_runs_the_same_core_function_as_clio(lookup):
    [result] = _in_process(lookup, [('get_case_study', {'slug': 'portal'})])

    assert result.is_error is False
    assert _text(result) == '<section id="a/portal/en" title="Portal" url="/en/cases/portal/">\nThe portal.\n</section>'
    assert lookup.calls == [('case_study', 'portal', None)]


@pytest.mark.parametrize('name', ['create_contact_request', 'get_available_slots', 'anything'])
def test_any_other_tool_is_a_protocol_error_and_never_runs(lookup, name):
    [error] = _in_process(lookup, [(name, {})])

    assert isinstance(error, MCPError)
    assert error.message == 'Unknown tool. Tools: get_case_study, get_stack.'
    assert lookup.calls == []


def test_a_failing_lookup_is_the_tool_s_error_not_the_server_s(caplog):
    caplog.set_level(logging.INFO, logger='assistant.api.mcp')
    [result] = _in_process(FakeKnowledgeLookup(error=ConnectionError('db')), [('get_stack', {'area': 'ai'})])

    assert result.is_error is True
    assert _text(result) == tools.FAILED_MESSAGE
    [line] = [record for record in caplog.records if record.name == 'assistant.api.mcp']
    assert (line.tool, line.outcome) == ('get_stack', 'failed')


def test_each_call_logs_the_tool_and_outcome_never_the_arguments(lookup, caplog):
    caplog.set_level(logging.INFO, logger='assistant.api.mcp')
    _in_process(
        lookup,
        [
            ('get_case_study', {'slug': 'a-secret-slug'}),
            ('get_stack', {'area': 'backend'}),
            ('a_secret_tool', {'slug': 'portal'}),
        ],
    )

    lines = [record for record in caplog.records if record.name == 'assistant.api.mcp']
    assert [(record.tool, record.outcome) for record in lines] == [
        ('get_case_study', 'invalid'),
        ('get_stack', 'ok'),
        (None, 'unknown_tool'),
    ]
    for secret in ('a-secret-slug', 'a_secret_tool'):
        assert secret not in caplog.text
        assert all(secret not in json.dumps(record.__dict__, default=str) for record in lines)


# --- The view ---


def _post(client, body, ip=VISITOR, **headers):
    headers = {
        'Accept': 'application/json, text/event-stream',
        'MCP-Protocol-Version': MODERN,
        'Mcp-Method': body['method'],
        **headers,
    }
    if ip is not None:
        headers['CF-Connecting-IP'] = ip
    return client.post(MCP, json.dumps(body), content_type='application/json', headers=headers)


def _list_request(request_id=1):
    meta = {
        'io.modelcontextprotocol/protocolVersion': MODERN,
        'io.modelcontextprotocol/clientCapabilities': {},
    }
    return {'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/list', 'params': {'_meta': meta}}


@pytest.fixture
def fake_server(monkeypatch, lookup):
    server = wiring.build_mcp_server(lookup)
    monkeypatch.setattr(wiring, '_mcp_server', server)
    return server


@pytest.mark.usefixtures('fake_server')
def test_a_post_is_answered_through_the_sdk_without_csrf_cookie_or_cache():
    response = _post(DjangoClient(enforce_csrf_checks=True), _list_request())

    assert response.status_code == 200
    assert response['Content-Type'].startswith('application/json')
    assert response['Cache-Control'] == 'no-store'
    assert not response.cookies
    assert 'Mcp-Session-Id' not in response
    body = response.json()
    assert body['id'] == 1
    assert [tool['name'] for tool in body['result']['tools']] == ['get_case_study', 'get_stack']


@pytest.mark.usefixtures('fake_server')
@pytest.mark.parametrize('method', ['get', 'put', 'patch', 'delete', 'options', 'head'])
def test_any_other_method_gets_405(client, method):
    response = getattr(client, method)(MCP, headers={'CF-Connecting-IP': VISITOR})

    assert response.status_code == 405
    assert response['Allow'] == 'POST'


@pytest.fixture
def mcp_limits(settings):
    def set_limits(per_minute, per_day=1000):
        settings.MCP_RATE_LIMITS = (('minute', per_minute, 60), ('day', per_day, 86400))

    return set_limits


@pytest.mark.usefixtures('fake_server')
def test_its_own_per_ip_limit_refuses_with_a_json_rpc_429(client, mcp_limits, cache, caplog):
    mcp_limits(per_minute=2)
    caplog.set_level(logging.INFO, logger='assistant.api.throttling')

    statuses = [_post(client, _list_request(n)).status_code for n in range(2)]
    refused = _post(client, _list_request(3))

    assert statuses == [200, 200]
    assert refused.status_code == 429
    assert refused.json()['error']['message'] == 'Too many requests.'
    assert 1 <= int(refused['Retry-After']) <= 60
    assert refused['Cache-Control'] == 'no-store'
    # The refused request took its count back
    [minute] = [key for key in cache._cache if ':mcp-rate:minute:' in key]
    assert cache.get(minute.split(':', 2)[2]) == 2
    # Another address has its own counters, and the chat's are untouched
    assert _post(client, _list_request(4), ip=OTHER_VISITOR).status_code == 200
    assert any(':mcp-rate:' in key for key in cache._cache)
    assert not any(':chat-rate:' in key for key in cache._cache)
    [counted] = [record for record in caplog.records if record.getMessage() == 'rate limited']
    assert (counted.throttle, counted.window, counted.bucket) == ('mcp-rate', 'minute', 'visitor')
    assert VISITOR not in caplog.text


def test_the_limits_are_settings_read_from_the_environment(monkeypatch):
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant@localhost:5432/assistant',
        MCP_RATE_LIMIT_PER_MINUTE='7',
        MCP_RATE_LIMIT_PER_DAY='70',
    )
    assert module.MCP_RATE_LIMITS == (('minute', 7, 60), ('day', 70, 86400))


@pytest.mark.parametrize('value', ['0', '-1', 'many'])
def test_a_limit_that_is_not_a_positive_integer_stops_startup(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='MCP_RATE_LIMIT_PER_MINUTE'):
        _load_settings(
            monkeypatch,
            DJANGO_SECRET_KEY='test-only',
            DATABASE_URL='postgres://assistant@localhost:5432/assistant',
            MCP_RATE_LIMIT_PER_MINUTE=value,
        )


def test_the_sdk_logs_only_its_warnings():
    from django.conf import settings

    assert settings.LOGGING['loggers']['mcp'] == {'handlers': [], 'level': 'WARNING', 'propagate': True}
    assert logging.getLogger('mcp.server.streamable_http_manager').getEffectiveLevel() == logging.WARNING


def test_the_readme_names_every_published_case():
    readme = (Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    section = readme[readme.index('## MCP server') : readme.index('## Content rules')]
    listed = re.search(r'`get_case_study\(slug, language\?\)`: .*?\((.*?)\)\.', section, re.DOTALL).group(1)
    assert set(re.findall(r'`([a-z0-9-]+)`', listed)) == PUBLISHED_SLUGS


# --- The transport's own answers, through the view ---


@pytest.mark.usefixtures('fake_server')
def test_a_body_that_is_not_json_is_a_json_rpc_parse_error(client):
    response = client.post(
        MCP,
        b'{not json',
        content_type='application/json',
        headers={'Accept': 'application/json', 'MCP-Protocol-Version': MODERN, 'Mcp-Method': 'tools/list'},
    )

    assert response.status_code == 400
    assert response.json()['error']['code'] == -32700


@pytest.mark.usefixtures('fake_server')
def test_a_client_that_accepts_no_json_gets_406_without_a_django_content_type(client):
    response = _post(client, _list_request(), Accept='text/html')

    assert response.status_code == 406
    assert 'text/html' not in response.get('Content-Type', '')


@pytest.mark.usefixtures('fake_server')
def test_a_modern_request_without_its_method_header_is_refused(client):
    response = client.post(
        MCP,
        json.dumps(_list_request()),
        content_type='application/json',
        headers={'Accept': 'application/json', 'MCP-Protocol-Version': MODERN},
    )

    assert response.status_code == 400
    assert response.json()['error']['message']


@pytest.mark.usefixtures('fake_server')
def test_a_body_over_the_limit_is_refused_by_the_sdk(client):
    request = _list_request()
    request['params']['padding'] = 'x' * mcp.MAX_BODY_BYTES

    assert _post(client, request).status_code == 413


def test_when_the_sdk_fails_the_client_reads_a_json_rpc_error(client, monkeypatch, caplog):
    def broken():
        raise RuntimeError('a message that may quote the request')

    monkeypatch.setattr(wiring, 'get_mcp_server', broken)
    response = _post(client, _list_request())

    assert response.status_code == 500
    assert response.json() == {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32603, 'message': 'Internal error.'}}
    [line] = [record for record in caplog.records if record.getMessage() == 'mcp request failed']
    assert line.error_kind == 'RuntimeError'
    assert 'may quote' not in caplog.text
