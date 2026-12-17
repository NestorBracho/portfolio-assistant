import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command

SETTINGS_FILE = Path(__file__).resolve().parent.parent / 'config' / 'settings.py'


def _load_settings(monkeypatch, **variables):
    """Run config/settings.py afresh with exactly these settings variables, ignoring any local .env."""
    for name in (
        'DJANGO_SECRET_KEY',
        'DATABASE_URL',
        'POSTGRES_PASSWORD',
        'ADMIN_ENABLED',
        'CONFIDENTIAL_TERMS',
        'REQUIRE_CONFIDENTIAL_TERMS',
        'EVAL_JUDGE_MODEL',
        'EVAL_JUDGE_PRICE_INPUT_USD_PER_MTOK',
        'EVAL_JUDGE_PRICE_OUTPUT_USD_PER_MTOK',
        'EVAL_JUDGE_MODEL_STRONG',
        'EVAL_JUDGE_STRONG_PRICE_INPUT_USD_PER_MTOK',
        'EVAL_JUDGE_STRONG_PRICE_OUTPUT_USD_PER_MTOK',
        'EVAL_RUN_BUDGET_EUR',
        'CI',
        'MCP_RATE_LIMIT_PER_MINUTE',
        'MCP_RATE_LIMIT_PER_DAY',
        'GUARDRAIL_MODEL',
        'GUARDRAIL_TIMEOUT_S',
        'ANTHROPIC_PRICE_GUARDRAIL_INPUT_USD_PER_MTOK',
        'ANTHROPIC_PRICE_GUARDRAIL_OUTPUT_USD_PER_MTOK',
        'MODEL_THINKING',
        'MODEL_MAX_TOKENS',
        'ROUTER_ENABLED',
        'ROUTER_MAX_STRONG_TURNS',
        'BUDGET_DEGRADE_SHARE',
    ):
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


@pytest.mark.parametrize(
    ('value', 'enabled'),
    [
        (None, True),
        ('true', True),
        ('True', True),
        ('yes', True),
        ('on', True),
        ('1', True),
        ('false', False),
        ('0', False),
        ('', False),
        ('maybe', False),
    ],
)
def test_assistant_enabled_defaults_to_true_and_anything_unrecognised_is_false(monkeypatch, value, enabled):
    # Story 2.1: the kill switch flag, read once by the settings (AD-11)
    monkeypatch.delenv('ASSISTANT_ENABLED', raising=False)
    variables = {'DJANGO_SECRET_KEY': 'test-only', 'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}
    if value is not None:
        variables['ASSISTANT_ENABLED'] = value
    assert _load_settings(monkeypatch, **variables).ASSISTANT_ENABLED is enabled


# Story 8.2: the evaluation settings (AD-24, AD-27). Every name here is made up
BASE = {'DJANGO_SECRET_KEY': 'test-only', 'DATABASE_URL': 'postgres://assistant@localhost:5432/assistant'}


def test_evaluation_settings_default(monkeypatch):
    module = _load_settings(monkeypatch, **BASE)

    assert module.CONFIDENTIAL_TERMS == ()
    assert module.EVAL_JUDGE_MODEL == 'claude-sonnet-5-5'
    assert module.EVAL_RUN_BUDGET_EUR == Decimal('1')
    assert module.EVAL_IN_CI is False


def test_confidential_terms_are_semicolon_separated_stripped_and_without_empties(monkeypatch):
    module = _load_settings(monkeypatch, **BASE, CONFIDENTIAL_TERMS=' Acme Logistica, S.A. ;; Nimbus Freight ; ')
    assert module.CONFIDENTIAL_TERMS == ('Acme Logistica, S.A.', 'Nimbus Freight')


def test_a_term_starting_with_a_dollar_sign_is_read_as_written(monkeypatch):
    # django-environ would read `$Name` as the name of another variable, and print it in its error
    module = _load_settings(monkeypatch, **BASE, CONFIDENTIAL_TERMS='$Zorvex Dollar Ltd;Acme')
    assert module.CONFIDENTIAL_TERMS == ('$Zorvex Dollar Ltd', 'Acme')


@pytest.mark.parametrize(
    ('raw', 'position'),
    [
        ('Acme Logistica;Zq', 2),
        ('Zq ; Acme', 1),
        ('Acme;Nimbus Freight; x ', 3),
        ('Acme;...', 2),
        ('a b;Acme', 1),
        ('Acme;\u0301\u0301\u0301', 2),
        ('Acme;Z\u00adq', 2),
    ],
)
def test_a_short_term_stops_startup_naming_its_position_never_a_term(monkeypatch, raw, position):
    with pytest.raises(ImproperlyConfigured) as error:
        _load_settings(monkeypatch, **BASE, CONFIDENTIAL_TERMS=raw)

    message = str(error.value)
    assert 'CONFIDENTIAL_TERMS' in message
    assert f'term {position} has fewer than 3 letters or digits' in message
    terms = [term.strip() for term in raw.split(';') if term.strip()]
    assert not any(term.lower() in message.lower() for term in terms)
    assert error.value.__cause__ is None and error.value.__context__ is None


def test_terms_are_not_required_by_default(monkeypatch):
    # CI's tests job and smoke deploy have no terms: they load with the requirement off
    module = _load_settings(monkeypatch, **BASE)
    assert module.REQUIRE_CONFIDENTIAL_TERMS is False
    assert module.CONFIDENTIAL_TERMS == ()


@pytest.mark.parametrize('raw', ['', '  ', ' ; ;'])
def test_required_terms_refuse_an_empty_list(monkeypatch, raw):
    with pytest.raises(ImproperlyConfigured, match='CONFIDENTIAL_TERMS is empty and REQUIRE_CONFIDENTIAL_TERMS is on'):
        _load_settings(monkeypatch, **BASE, REQUIRE_CONFIDENTIAL_TERMS='true', CONFIDENTIAL_TERMS=raw)


def test_required_terms_load_with_a_list(monkeypatch):
    module = _load_settings(
        monkeypatch, **BASE, REQUIRE_CONFIDENTIAL_TERMS='on', CONFIDENTIAL_TERMS='Zorvex Placeholder'
    )
    assert module.REQUIRE_CONFIDENTIAL_TERMS is True
    assert module.CONFIDENTIAL_TERMS == ('Zorvex Placeholder',)


def test_the_example_env_keeps_the_requirement_off():
    example = (SETTINGS_FILE.parent.parent / '.env.example').read_text(encoding='utf-8').splitlines()
    assert 'REQUIRE_CONFIDENTIAL_TERMS=false' in example
    assert 'CONFIDENTIAL_TERMS=' in example


@pytest.mark.parametrize('value', ['abc', '0', '-1', 'nan'])
def test_a_bad_run_budget_stops_startup_naming_the_variable(monkeypatch, value):
    with pytest.raises(ImproperlyConfigured, match='EVAL_RUN_BUDGET_EUR must be a positive decimal number'):
        _load_settings(monkeypatch, **BASE, EVAL_RUN_BUDGET_EUR=value)


def test_evaluation_settings_read_from_the_environment(monkeypatch):
    module = _load_settings(
        monkeypatch, **BASE, EVAL_JUDGE_MODEL=' claude-haiku-5-5 ', EVAL_RUN_BUDGET_EUR='2.50', CI='true'
    )

    assert module.EVAL_JUDGE_MODEL == 'claude-haiku-5-5'
    assert module.EVAL_RUN_BUDGET_EUR == Decimal('2.50')
    assert module.EVAL_IN_CI is True


def test_a_blank_judge_model_stops_startup(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match='EVAL_JUDGE_MODEL must name a Claude model'):
        _load_settings(monkeypatch, **BASE, EVAL_JUDGE_MODEL=' ')
