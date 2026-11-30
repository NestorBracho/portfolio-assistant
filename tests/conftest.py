import pytest
from django.core.cache import caches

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
