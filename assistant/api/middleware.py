"""The two guarantees every response of the API keeps, whatever produced it (FR10, ADR 5, spine conventions).

`RequestLogMiddleware` is the outermost middleware and `NoStoreMiddleware` the next one, so both also see the
preflight answers of the CORS middleware and the error responses Django builds for 400, 404 and 500.
"""

import logging
import sys
import time
import traceback
import uuid

from django.conf import settings
from django.core.signals import got_request_exception
from django.http import HttpResponseNotFound
from django.http.request import split_domain_port

logger = logging.getLogger('assistant.api.requests')


class NoStoreMiddleware:
    """Personal answers are never cached, by Cloudflare or a browser: `Cache-Control: no-store` on every response.

    The one exception is a 200 whose view marked it `public_cache`: the page-event catalog (story 15.2), the same
    public text for everyone, keeps the Cache-Control its view set."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not (getattr(response, 'public_cache', False) and response.status_code == 200):
            response['Cache-Control'] = 'no-store'
        return response


class LocalAdminOnlyMiddleware:
    """With DEBUG off, the admin and its static files answer only to localhost: the SSM tunnel's Host (story 4.2).

    nginx already refuses /admin and /static; this keeps a request that reaches Django under the public host from
    being served, whatever nginx does. It comes after the access log and no-store, so its 404 gets both.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.DEBUG and _is_admin_path(request.path):
            host, _ = split_domain_port(request.get_host())
            if host not in ('localhost', '127.0.0.1'):
                return HttpResponseNotFound()
        return self.get_response(request)


def _is_admin_path(path):
    # STATIC_URL is normalized by Django to a path such as /static/, the same prefix config/urls.py mounts
    return path == '/admin' or path.startswith(('/admin/', settings.STATIC_URL))


def _conversation_id(response):
    """The id a view set on the response, else the `conversation_id` of its DRF data. Never any other field."""
    conversation_id = getattr(response, 'conversation_id', None)
    if conversation_id is None:
        data = getattr(response, 'data', None)
        if isinstance(data, dict):
            conversation_id = data.get('conversation_id')
    # Only an id: a DRF error on a `conversation_id` field holds the validation messages instead
    return str(conversation_id) if isinstance(conversation_id, str | uuid.UUID) else None


class RequestLogMiddleware:
    """One access line per request, without visitor text, IP address, user agent or query string.

    An unhandled exception adds its class (`error`) and its frames (`stack`), never its message or locals.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.perf_counter()
        response = self.get_response(request)
        line = {
            'method': request.method,
            'path': request.path,
            'status': response.status_code,
            'duration_ms': round((time.perf_counter() - started) * 1000),
            'conversation_id': _conversation_id(response),
            'error': None,
        }
        exception = getattr(request, '_logged_exception', None)
        if exception is not None:
            line['error'] = type(exception).__name__
            line['stack'] = [
                {'file': frame.filename, 'line': frame.lineno, 'function': frame.name}
                for frame in traceback.extract_tb(exception.__traceback__)
            ]
        logger.info('request', extra=line)
        return response


def _record_exception(sender, request=None, **kwargs):
    # Django sends this for every unhandled exception, raised in a view or in a middleware, while it builds the 500
    if request is not None:
        request._logged_exception = sys.exc_info()[1]


got_request_exception.connect(_record_exception, dispatch_uid='assistant.api.middleware.record_exception')
