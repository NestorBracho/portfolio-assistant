"""A test-only URLconf that exercises the API's middleware with every kind of response, apart from the real views."""

from django.urls import path
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

CONVERSATION_ID = '6f1c2b8e-3a5d-4e7f-9b0a-1c2d3e4f5a6b'


class Unavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = 'The assistant is unavailable.'


@api_view(['POST'])
def echo(request):
    # Answers with the visitor's own text, so a test can tell whether the answer reaches a log line
    return Response({'conversation_id': CONVERSATION_ID, 'answer': f'You asked: {request.data["question"]}'})


@api_view(['POST'])
def invalid(request):
    raise ValidationError({'question': ['This field is required.']})


@api_view(['POST'])
def invalid_conversation_id(request):
    raise ValidationError({'conversation_id': ['Must be a valid UUID.']})


@api_view(['POST'])
def unavailable(request):
    raise Unavailable()


@api_view(['POST'])
def unavailable_after_turn(request):
    # As story 1.7 may answer after a runner failure: DRF's error body, with the id only on the response
    response = Response({'detail': Unavailable.default_detail}, status=Unavailable.status_code)
    response.conversation_id = CONVERSATION_ID
    return response


@api_view(['GET'])
def cached(request):
    return Response({}, headers={'Cache-Control': 'public, max-age=3600'})


@api_view(['POST'])
def broken(request):
    raise RuntimeError(f'failed on {request.data["question"]}')


class BrokenMiddleware:
    """A middleware that fails before any view runs, for the tests of the access line on such a 500."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        raise RuntimeError('the middleware failed')


urlpatterns = [
    path('api/echo', echo),
    path('api/invalid', invalid),
    path('api/invalid-conversation-id', invalid_conversation_id),
    path('api/unavailable', unavailable),
    path('api/unavailable-after-turn', unavailable_after_turn),
    path('api/broken', broken),
    path('api/cached', cached),
]
