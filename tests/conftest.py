import importlib

import pytest
from django.core.cache import caches
from django.urls import clear_url_caches

import config.urls

LOCMEM_CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests'}}


@pytest.fixture(autouse=True)
def cache(settings):
    """Tests run without Redis: one in-process cache, empty for every test.

    LocMem is one store per process, shared by every `caches['default']` handle and every throttle in it, as Redis
    is shared by the API's workers.
    """
    settings.CACHES = LOCMEM_CACHES
    caches['default'].clear()
    yield caches['default']
    caches['default'].clear()


@pytest.fixture(autouse=True)
def blog_feeds_off(settings):
    """No test reaches the blog's real feeds: both are off unless a test points them at a fake one."""
    settings.BLOG_FEED_URL_ES = ''
    settings.BLOG_FEED_URL_EN = ''


def _reload_urls():
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.fixture
def mount(settings, request):
    """Reload the URLs with the given DEBUG and ADMIN_ENABLED, and put them back as they were afterwards.

    The test clients send Host: localhost, as the tunnel does; with DEBUG off, the admin answers no other host.
    """
    original = (settings.DEBUG, settings.ADMIN_ENABLED)
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, 'localhost', '127.0.0.1', 'clio.nestorbracho.com']
    for name in ('client', 'admin_client'):
        if name in request.fixturenames:
            request.getfixturevalue(name).defaults['HTTP_HOST'] = 'localhost'

    def apply(debug=False, admin_enabled=True):
        settings.DEBUG, settings.ADMIN_ENABLED = debug, admin_enabled
        _reload_urls()

    yield apply
    settings.DEBUG, settings.ADMIN_ENABLED = original
    _reload_urls()
