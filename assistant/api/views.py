"""The HTTP adapter: POST /api/chat/, GET /api/catalog/ and GET /healthz (FR1, FR9, FR61, AD-4, AD-5, AD-6, AD-37)."""

import logging

from django.db import DatabaseError, connection
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from assistant.api.serializers import PAGE_LANGUAGES, ChatRequestSerializer, StringUUIDField
from assistant.api.throttling import ChatRateThrottle, client_key
from assistant.core.messages import FALLBACK_LANGUAGE, message_for
from assistant.core.ports import PageEvent
from assistant.core.runner import UnknownTrigger
from assistant.core.turn import Reason

logger = logging.getLogger(__name__)


class ChatUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = 'Clio is unavailable right now. Please try again later.'
    default_code = 'unavailable'


class DatabaseUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = 'The database is unreachable.'
    default_code = 'database_unavailable'


class _PublicView(APIView):
    # Anonymous visitors, no session and therefore no CSRF check; JSON only
    authentication_classes = ()
    permission_classes = (AllowAny,)
    parser_classes = (JSONParser,)


class RateLimited(APIException):
    """Raised by `ChatView.throttled`; carries the static reply that `ChatView.handle_exception` answers with."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS

    def __init__(self, reply, wait):
        super().__init__()
        self.reply = reply
        self.wait = wait


class ChatView(_PublicView):
    """One chat turn. `get_runner` returns the runner wired in `config`, which this layer cannot import (AD-1).

    The rate limit runs before the body is read, so malformed requests count too, and a refused request never
    reaches the runner: nothing is stored (AD-6).
    """

    get_runner = None
    throttle_classes = (ChatRateThrottle,)

    def throttled(self, request, wait):
        # A static answer is a reply (AD-4): the API's reply shape, the catalog's text, never DRF's error body
        data = _body_or_empty(request)
        reply = {
            'conversation_id': _valid_conversation_id(data.get('conversation_id')),
            'answer': message_for(Reason.RATE_LIMITED, _valid_page_language(data.get('page_language'))),
            'reason': str(Reason.RATE_LIMITED),
            'sources': [],
            'absence_line': None,
            'navigation': None,
            'forgotten': False,
            'memory_offer': False,
            'memory_offer_line': None,
        }
        raise RateLimited(reply, wait)

    def handle_exception(self, exc):
        if isinstance(exc, RateLimited):
            headers = {} if exc.wait is None else {'Retry-After': str(int(exc.wait))}
            return Response(exc.reply, status=exc.status_code, headers=headers)
        return super().handle_exception(exc)

    def post(self, request):
        serializer = ChatRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Outside the try: a runner that cannot be built is a misconfiguration, a 500 with its stack in the access line
        runner = self.get_runner()
        try:
            result = runner.run(
                data['message'],
                data['page_language'],
                data['conversation_id'],
                page_path=data['page_path'],
                page_title=data['page_title'],
                # Story 16.7 (AD-44): what the visitor is reading, validated above; visitor data, never stored
                section=data['section'],
                fragment=data['fragment'],
                # The throttle's keyed hash of the IP, for the lead limits; the turn holds it, no record stores it
                # (AD-33)
                visitor_key=client_key(request),
                # Catalog ids the serializer shaped, never text: the runner drops those the catalog does not know
                events=tuple(PageEvent(id=event['id'], path=event['path'], at=event['at']) for event in data['events']),
                # A catalog id, never text: the runner refuses one that is not a trigger before it opens anything
                trigger=data['trigger'],
                # One of the serializer's choices, or None when not reported; a hint for the prompt and the server's
                # offer, never consent (AD-43)
                memory=data.get('memory'),
            )
        except UnknownTrigger:
            # Nothing was opened or stored: a refusal in DRF's error format, like any other invalid field (AD-38)
            raise ValidationError({'trigger': ['Enter a trigger from the catalog.']}) from None
        except Exception as error:
            # The runner records the turn with reason `error` if it got as far as building one (AD-5).
            # No exc_info: the exception's message can quote the visitor
            logger.error(
                'chat turn failed',
                extra={'error_kind': type(error).__name__, 'conversation_id': _id_or_none(data['conversation_id'])},
            )
            response = Response({'detail': ChatUnavailable.default_detail}, status=ChatUnavailable.status_code)
            # For the access line: the runner opened the conversation, so this is only the id the visitor sent
            response.conversation_id = data['conversation_id']
            return response
        return Response(
            {
                'conversation_id': str(result.conversation_id),
                'answer': result.answer,
                'reason': str(result.reason),
                # Built from the retrieved chunks the answer cites, never from model text (story 6.5, AD-20)
                'sources': [{'id': source.id, 'title': source.title, 'url': source.url} for source in result.sources],
                # The tab title's line, built by the core without the model; null on static replies (FR64, AD-42)
                'absence_line': result.absence_line,
                # A page `navigate_to` validated against the site's real pages, never model text (AD-41, NFR25)
                'navigation': None if result.navigation is None else {'path': result.navigation},
                # Whether this turn emptied the conversation's text at the visitor's request (AD-40)
                'forgotten': result.forgotten,
                # Whether the answer offers to remember the visitor, as the server decided it: the widget then shows the
                # line, from the catalog and never model text, and a confirm button; the visitor's click is the consent
                # (AD-43)
                'memory_offer': result.memory_offer,
                'memory_offer_line': result.memory_offer_line,
            }
        )


def _id_or_none(conversation_id):
    return None if conversation_id is None else str(conversation_id)


def _body_or_empty(request):
    # The body only picks the reply's language and id: invalid JSON, a wrong content type or a body over Django's
    # size limit (RequestDataTooBig) must not turn the 429 into a 400 or a 415, so any failure reading it is ignored
    try:
        data = request.data
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _valid_page_language(value):
    return value if isinstance(value, str) and value in PAGE_LANGUAGES else FALLBACK_LANGUAGE


def _valid_conversation_id(value):
    try:
        return _id_or_none(StringUUIDField().run_validation(value))
    except ValidationError:
        return None


# The widget may keep the catalog an hour; a new catalog version reaches it within that
CATALOG_MAX_AGE_SECONDS = 3600


class CatalogView(_PublicView):
    """The page-event catalog, read-only and cacheable (FR61, AD-37): its version and each entry's id, kind,
    significance and phrases. `get_catalog` returns it as wired in `config`. No visitor data, no model, no database,
    and no throttle: it is the same public text for everyone."""

    get_catalog = None
    throttle_classes = ()

    def get(self, request):
        response = Response(self.get_catalog())
        # The one response NoStoreMiddleware lets through cacheable; nginx does the same for this path's 200s
        response['Cache-Control'] = f'public, max-age={CATALOG_MAX_AGE_SECONDS}'
        response.public_cache = True
        return response


class HealthView(_PublicView):
    """200 when Django reaches PostgreSQL, else 503. It never calls the model or the core."""

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
        except DatabaseError as error:
            raise DatabaseUnavailable() from error
        return Response({'status': 'ok'})
