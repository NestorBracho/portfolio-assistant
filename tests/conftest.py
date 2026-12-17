import importlib

import pytest
from django.core.cache import caches
from django.urls import clear_url_caches

import config.urls

# The caches' alias too (story 20.1, AD-51): a local-memory cache of its own, apart from the throttle's
LOCMEM_CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests'},
    'cache_store': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'tests-cache-store'},
}


@pytest.fixture(autouse=True)
def cache(settings):
    """Tests run without Redis: one in-process cache, empty for every test.

    LocMem is one store per process, shared by every `caches['default']` handle and every throttle in it, as Redis
    is shared by the API's workers.
    """
    settings.CACHES = LOCMEM_CACHES
    caches['default'].clear()
    caches['cache_store'].clear()
    yield caches['default']
    caches['default'].clear()
    caches['cache_store'].clear()


@pytest.fixture(autouse=True)
def cache_breaker_closed(monkeypatch):
    """Each test starts with the caches' process breaker closed (AD-52): a failure one test provokes never opens it
    for the next."""
    from assistant.persistence import cache_store

    monkeypatch.setattr(cache_store, '_shared_breaker', None)


@pytest.fixture(autouse=True)
def blog_feeds_off(settings):
    """No test reaches the blog's real feeds: both are off unless a test points them at a fake one."""
    settings.BLOG_FEED_URL_ES = ''
    settings.BLOG_FEED_URL_EN = ''


@pytest.fixture(autouse=True)
def classifier_scripted(monkeypatch):
    """No test calls the Claude API through the input classifier (story 17.3): the production composition gets a
    fake one that passes every question without a usage, so no message's cost changes, kept in the list the fixture
    returns for a test to read. A test of the adapter builds it directly, or puts the real class back."""
    from assistant.core.ports import Classification
    from config import wiring
    from tests.fakes import FakeInputClassifier

    built = []

    def fake(*args, **kwargs):
        classifier = FakeInputClassifier(Classification(verdict='pass'))
        classifier.built_with = (args, kwargs)
        built.append(classifier)
        return classifier

    monkeypatch.setattr(wiring, 'AnthropicClassifier', fake)
    return built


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
