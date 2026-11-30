"""The HTTP adapter: POST /api/chat/ and GET /healthz (FR1, AD-5)."""

import logging

from django.db import DatabaseError, connection
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from assistant.api.serializers import ChatRequestSerializer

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


class ChatView(_PublicView):
    """One chat turn. `get_runner` returns the runner wired in `config`, which this layer cannot import (AD-1)."""

    get_runner = None

    def post(self, request):
        serializer = ChatRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Outside the try: a runner that cannot be built is a misconfiguration, a 500 with its stack in the access line
        runner = self.get_runner()
        try:
            result = runner.run(data['message'], data['page_language'], data['conversation_id'])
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
            {'conversation_id': str(result.conversation_id), 'answer': result.answer, 'reason': str(result.reason)}
        )


def _id_or_none(conversation_id):
    return None if conversation_id is None else str(conversation_id)


class HealthView(_PublicView):
    """200 when Django reaches PostgreSQL, else 503. It never calls the model or the core."""

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
        except DatabaseError as error:
            raise DatabaseUnavailable() from error
        return Response({'status': 'ok'})
