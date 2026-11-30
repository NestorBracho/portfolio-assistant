import importlib.util
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command

SETTINGS_FILE = Path(__file__).resolve().parent.parent / 'config' / 'settings.py'


def _load_settings(monkeypatch, **variables):
    """Run config/settings.py afresh with exactly these settings variables, ignoring any local .env."""
    for name in ('DJANGO_SECRET_KEY', 'DATABASE_URL', 'POSTGRES_PASSWORD'):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr('environ.Env.read_env', staticmethod(lambda *args, **kwargs: None))
    spec = importlib.util.spec_from_file_location('settings_under_test', SETTINGS_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_load():
    assert settings.SECRET_KEY
    assert settings.ROOT_URLCONF == 'config.urls'
    assert 'rest_framework' in settings.INSTALLED_APPS
    assert 'assistant.persistence' in settings.INSTALLED_APPS
    assert settings.DATABASES['default']['ENGINE'] == 'django.db.backends.postgresql'


def test_system_check_passes():
    # Raises SystemCheckError on any error-level issue
    call_command('check')


@pytest.mark.parametrize('secret_key', [None, ''], ids=['unset', 'empty'])
def test_settings_refuse_to_load_without_a_secret_key(monkeypatch, secret_key):
    variables = {'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}
    if secret_key is not None:
        variables['DJANGO_SECRET_KEY'] = secret_key
    with pytest.raises(ImproperlyConfigured, match='DJANGO_SECRET_KEY'):
        _load_settings(monkeypatch, **variables)


def test_postgres_password_fills_a_url_without_one(monkeypatch):
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant@localhost:5432/assistant',
        POSTGRES_PASSWORD='pw',
    )
    assert module.DATABASES['default']['PASSWORD'] == 'pw'


def test_a_password_in_the_url_is_kept(monkeypatch):
    module = _load_settings(
        monkeypatch,
        DJANGO_SECRET_KEY='test-only',
        DATABASE_URL='postgres://assistant:from-url@localhost:5432/assistant',
        POSTGRES_PASSWORD='pw',
    )
    assert module.DATABASES['default']['PASSWORD'] == 'from-url'
