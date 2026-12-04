"""The public MCP server: POST /mcp (FR47, NFR18, NFR20, NFR21; AD-29, AD-31; ADR 10).

Anyone's MCP client can list and call exactly two tools, `get_case_study` and `get_stack`: the same `core/tools`
specs, validators and functions Clio runs, over the same `KnowledgeLookup`, through `tools.execute`. It is anonymous
and read-only, takes no cookie, and calls no model and no paid provider.

The protocol is the official `mcp` SDK's, never our own: a low-level `Server` with two handlers, served by the SDK's
`StreamableHTTPSessionManager` in stateless JSON mode. A request that names MCP revision 2026-07-28 (or a later one
the SDK knows) is one self-contained POST; an older client's `initialize` and calls are served by the SDK's stateless
path for handshake-era revisions, with no session kept. The SDK is ASGI and gunicorn's `gthread` workers are not, so
`McpView` hands the request to it as an ASGI exchange: `async_to_sync` runs it on an event loop while the request
thread waits, a fresh manager per request (a manager runs once), and the tool itself runs back in the request thread
through `sync_to_async(thread_sensitive=True)`, where Django's database connection for that thread lives.

The view keeps the API's own guarantees: DRF's throttle with the MCP server's limits (AD-6), 405 for any method but
POST, the access line and `no-store` from the middleware. Each call logs the tool and its outcome, never its
arguments.
"""

import json
import logging
import uuid
from collections.abc import Mapping

from asgiref.sync import async_to_sync, sync_to_async
from django.http import HttpResponse
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import MCPError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from assistant.api.throttling import McpRateThrottle
from assistant.core import tools
from assistant.core.ports import ToolUse

logger = logging.getLogger(__name__)

SERVER_NAME = 'nestor-bracho-portfolio'
SERVER_TITLE = "Nestor Bracho's portfolio"
INSTRUCTIONS = (
    "Read-only lookups into Nestor Bracho's published portfolio: his case studies and the technologies he works with, "
    'in Spanish and English. Each result is a list of sections with their ids, titles and public URLs.'
)
# The same as nginx's own limit, so a body Django receives some other way is held to it too; a tools call is a few
# hundred bytes
MAX_BODY_BYTES = 64 * 1024

# What an MCP client's model reads. Not Clio's descriptions (`assistant/prompts/tools/`), which speak of the visitor
# and of the chat's log and are hashed with her prompt; the specs, validation and lookup are the same
DESCRIPTIONS = {
    tools.GET_CASE_STUDY: (
        "Returns every published section of one of Nestor Bracho's case studies, as "
        '`<section id="..." title="..." url="...">` blocks: the problem, what he did, the stack and the outcome. '
        "`slug` is the case's slug: `local-development-portal` (local development portal), "
        '`participatory-monitoring-app` (participatory monitoring mobile app), `e3-django-dynamic-forms`, '
        '`mid-term-rental-crm` (mid-term rental CRM) or `this-site` (his site and its assistant). An unknown slug '
        'returns an error listing the published ones. `language` is `es` or `en`; leave it out to get both.'
    ),
    tools.GET_STACK: (
        "Returns every published section about one area of Nestor Bracho's technical stack, with the projects behind "
        'it, as `<section id="..." title="..." url="...">` blocks. `area` is one of `backend`, `frontend`, `infra` '
        '(infrastructure, cloud, deployment and tooling) or `ai` (generative AI, language models and agents). '
        '`language` is `es` or `en`; leave it out to get both.'
    ),
}
# Hints for clients: nothing is written, the same call gives the same answer, and nothing outside the index is read
_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


def build_server(served: Mapping[str, tools.Tool]) -> Server:
    """The low-level SDK server for `served`, the tools keyed by name, in the order they are listed."""
    listed = types.ListToolsResult(
        tools=[
            types.Tool(
                name=name,
                description=DESCRIPTIONS[name],
                input_schema=dict(tool.spec.input_schema),
                annotations=_ANNOTATIONS,
            )
            for name, tool in served.items()
        ]
    )

    async def list_tools(context, params) -> types.ListToolsResult:
        return listed

    async def call_tool(context, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in served:
            # A protocol error, not a tool's: the spec's answer to a tool the server does not have. Never logged with
            # the name, which the client chose
            logger.info('mcp tool call', extra={'event': 'mcp_tool_call', 'tool': None, 'outcome': 'unknown_tool'})
            raise MCPError(types.INVALID_PARAMS, f'Unknown tool. Tools: {", ".join(served)}.')
        use = ToolUse(id=uuid.uuid4().hex, name=params.name, input=params.arguments or {})
        # Back in the request thread: the lookup reads the database through Django's connection for that thread
        executed = await sync_to_async(tools.execute, thread_sensitive=True)(served, use)
        logger.info(
            'mcp tool call',
            extra={'event': 'mcp_tool_call', 'tool': params.name, 'outcome': str(executed.record.outcome)},
        )
        return types.CallToolResult(
            content=[types.TextContent(text=executed.output.content)], is_error=executed.output.is_error
        )

    return Server(
        SERVER_NAME,
        title=SERVER_TITLE,
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


class McpRateLimited(APIException):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_detail = 'Too many requests to the MCP server. Please wait and try again.'
    default_code = 'rate_limited'

    def __init__(self, wait):
        super().__init__()
        self.wait = wait


class McpView(APIView):
    """POST /mcp. `get_server` returns the SDK server wired in `config`, which this layer cannot import (AD-1)."""

    get_server = None
    # Anonymous: no authentication, so DRF never checks CSRF, and nothing here reads or sets a cookie
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (McpRateThrottle,)
    # Any other method is answered 405 by DRF, before the SDK sees it
    http_method_names = ['post']

    def throttled(self, request, wait):
        raise McpRateLimited(wait=wait)

    def handle_exception(self, exc):
        if isinstance(exc, McpRateLimited):
            response = _json_rpc_error(exc.status_code, -32000, 'Too many requests.')
            if exc.wait is not None:
                response['Retry-After'] = str(int(exc.wait))
            return response
        return super().handle_exception(exc)

    def post(self, request):
        # The raw body, never DRF's parsers: the SDK reads and validates the JSON-RPC message itself
        try:
            status_code, headers, body = async_to_sync(_serve)(self.get_server(), _scope(request), request.body)
        except Exception as error:
            # The SDK's own failure, not a tool's (those come back as results): a JSON-RPC error a client can read.
            # The kind only, as in the chat: an exception's message can quote the request
            logger.error('mcp request failed', extra={'event': 'mcp_failed', 'error_kind': type(error).__name__})
            return _json_rpc_error(500, -32603, 'Internal error.')
        if status_code is None:
            logger.error('mcp request failed', extra={'event': 'mcp_failed', 'error_kind': 'NoResponse'})
            return _json_rpc_error(500, -32603, 'Internal error.')
        response = HttpResponse(body, status=status_code)
        # The SDK's headers, not Django's defaults: a 202 or a bare 406 from it has no content type, and stays so
        del response['Content-Type']
        for name, value in headers:
            if name.lower() not in ('content-length', 'cache-control'):
                response[name] = value
        return response


def _json_rpc_error(status_code, code, message):
    """A JSON-RPC error with no request id, the shape an MCP client reads, for an answer the SDK did not give."""
    return HttpResponse(
        json.dumps({'jsonrpc': '2.0', 'id': None, 'error': {'code': code, 'message': message}}),
        status=status_code,
        content_type='application/json',
    )


def _scope(request):
    """The ASGI scope of a Django request: what the SDK reads, its method, path and headers."""
    headers = [(name.lower().encode('latin-1'), value.encode('latin-1')) for name, value in request.headers.items()]
    return {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': request.method,
        'scheme': request.scheme,
        'path': request.path,
        'raw_path': request.path.encode(),
        'root_path': '',
        'query_string': request.META.get('QUERY_STRING', '').encode('latin-1'),
        'headers': headers,
        # No address: the SDK has no use for it, and the API never handles the raw one (ADR 5)
        'client': None,
        'server': None,
    }


async def _serve(server, scope, body):
    """One request through the SDK, as an ASGI exchange: (status, headers, body) of its response."""
    manager = StreamableHTTPSessionManager(
        app=server, json_response=True, stateless=True, max_request_body_size=MAX_BODY_BYTES
    )
    received = False
    started = {}
    chunks = []

    async def receive():
        nonlocal received
        if received:
            # The body was sent whole; anything that listens after it sees the request end
            return {'type': 'http.disconnect'}
        received = True
        return {'type': 'http.request', 'body': body, 'more_body': False}

    async def send(message):
        if message['type'] == 'http.response.start':
            started['status'] = message['status']
            started['headers'] = [
                (name.decode('latin-1'), value.decode('latin-1')) for name, value in message.get('headers', [])
            ]
        elif message['type'] == 'http.response.body':
            chunks.append(message.get('body', b''))

    async with manager.run():
        await manager.handle_request(scope, receive, send)
    return started.get('status'), started.get('headers', []), b''.join(chunks)
