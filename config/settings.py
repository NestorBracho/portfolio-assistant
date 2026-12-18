"""The single settings module, for local development and production alike.

Every value comes from the environment (AD-11): this is the only module that reads it. A `.env` file at the
repository root is read when present; variables already set in the environment take precedence.
"""

from datetime import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfoNotFoundError

import environ
from django.core.exceptions import ImproperlyConfigured

from assistant.core.confidential import parse_terms
from assistant.core.pricing import ModelPrice, Prices, UnknownModelError
from assistant.core.slots import SlotPolicy

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / '.env')

# No default: a missing or empty key stops the process instead of running with a guessable one
SECRET_KEY = env.str('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    raise ImproperlyConfigured('Set the DJANGO_SECRET_KEY environment variable')
DEBUG = env.bool('DJANGO_DEBUG', default=False)
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=[])
# The Django admin, where Nestor labels conversations (story 4.2) and reviews leads (story 13.2). Off by default; DEBUG
# mounts it too, locally. In production it stays on from phase 4 (AD-36): nginx refuses /admin and /static, and the
# admin is reached only through an SSM tunnel to the api's loopback port, whose Host is localhost: the two names are
# added after the configured hosts, so the healthcheck still sends the first configured one. docs/runbook.md, "The
# admin in production", says how
ADMIN_ENABLED = env.bool('ADMIN_ENABLED', default=False)
if ADMIN_ENABLED:
    ALLOWED_HOSTS += [host for host in ('localhost', '127.0.0.1') if host not in ALLOWED_HOSTS]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',
    'assistant.persistence',
    'evals',
]

# The access log and no-store wrap everything else, preflight answers and Django's error responses included, and
# the admin's localhost-only 404 (story 4.2);
# CORS comes before CommonMiddleware, as django-cors-headers requires
MIDDLEWARE = [
    'assistant.api.middleware.RequestLogMiddleware',
    'assistant.api.middleware.NoStoreMiddleware',
    'assistant.api.middleware.LocalAdminOnlyMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# PostgreSQL with pgvector, e.g. postgres://assistant@localhost:5432/assistant. When the URL has no password,
# POSTGRES_PASSWORD supplies it: the same variable the postgres service is created with, so the password is
# written once and Compose can point DATABASE_URL at its own host without repeating it
DATABASES = {'default': env.db_url('DATABASE_URL')}
if not DATABASES['default'].get('PASSWORD'):
    DATABASES['default']['PASSWORD'] = env.str('POSTGRES_PASSWORD', default='')

# Production behind nginx and Cloudflare (story 2.4, ADR 5; docs/runbook-production-host.md). nginx terminates TLS
# and always sets X-Forwarded-Proto, and the api has no public port in production (only the host's loopback, story
# 4.2), so the header can be trusted.
# A healthcheck against a database that does not answer fails within the connect timeout instead of hanging
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
DATABASES['default'].setdefault('OPTIONS', {})['connect_timeout'] = 3
# Only off DEBUG. The only cookies are the admin's. Locally they go over plain HTTP; in production the admin is
# reached at http://localhost through the tunnel, where Chrome and Firefox accept secure cookies (Safari does not).
# The API itself sets no cookie, so plain HTTP still works for it
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# W008, no SECURE_SSL_REDIRECT: nginx listens only on 443 and Cloudflare redirects visitors to HTTPS, so only the
# in-container healthcheck and the admin's tunnel reach Django over HTTP, and a redirect would send them out to the
# internet.
# W021, no HSTS preload: preloading commits the whole nestorbracho.com domain, a call outside this API
SILENCED_SYSTEM_CHECKS = ['security.W008', 'security.W021']

# The nightly backup (FR8, AD-13, story 3.2; docs/runbook-backups.md). The bucket that deploy/backup-bucket.yml
# creates and its region; empty, the `backup` command fails before dumping, so it never pings and the monitor alerts.
# No AWS key is ever read here: boto3 takes the instance role's credentials from the instance metadata service.
# HEALTHCHECK_BACKUP_URL is the Healthchecks.io check pinged after each upload; empty, no ping is sent
BACKUP_BUCKET = env.str('BACKUP_BUCKET', default='')
AWS_REGION = env.str('AWS_REGION', default='')
HEALTHCHECK_BACKUP_URL = env.str('HEALTHCHECK_BACKUP_URL', default='')
# The Healthchecks.io check that `restore_check` pings, only when a restore of the latest backup passed (FR8, AD-13,
# story 3.3). Empty: the check still runs, and pings nothing. docs/runbook-restore.md says how to set it up
HEALTHCHECK_RESTORE_URL = env.str('HEALTHCHECK_RESTORE_URL', default='')

# Redis, for the rate limit counters, and from phase 6 the answer and embedding caches in a database of their own
REDIS_URL = env.str('REDIS_URL', default='redis://localhost:6379/0')


def _redis_database(url, database):
    """`url` pointing at `database` on the same server: the caches' default beside the throttle's (AD-51). A `db` in
    the query, which redis-py prefers to the path, and a unix socket, whose path is the socket's, carry it in the
    query."""
    parts = urlsplit(url)
    query = [(name, value) for name, value in parse_qsl(parts.query) if name != 'db']
    if parts.scheme == 'unix' or 'db' in dict(parse_qsl(parts.query)):
        return f'{parts.scheme}://{parts.netloc}{parts.path}?{urlencode([*query, ("db", database)])}'
    return urlunsplit((parts.scheme, parts.netloc, f'/{database}', urlencode(query), ''))


def _redis_target(url):
    """The server and database a Redis URL names, as redis-py reads it: the query's `db` before the path's, 0 when
    neither names one, and the port 6379 when none is given."""
    parts = urlsplit(url)
    database = dict(parse_qsl(parts.query)).get('db') or (
        '0' if parts.scheme == 'unix' else parts.path.strip('/') or '0'
    )
    host = parts.path if parts.scheme == 'unix' else (parts.hostname or '').lower()
    host = 'localhost' if host in ('127.0.0.1', '::1') else host
    return host, None if parts.scheme == 'unix' else parts.port or 6379, database


# Phase 6 (AD-51): the answer and embedding caches' Redis. Empty: REDIS_URL's server, database 1, so Docker Compose's
# override of REDIS_URL carries over. Never the rate limits' database: emptying a cache scans its own prefix only, and
# a database of its own keeps any mistake away from a rate limit
CACHE_REDIS_URL = env.str('CACHE_REDIS_URL', default='').strip() or _redis_database(REDIS_URL, 1)
if _redis_target(CACHE_REDIS_URL) == _redis_target(REDIS_URL):
    raise ImproperlyConfigured('CACHE_REDIS_URL must name another Redis database than REDIS_URL, such as /1')
# The Django cache alias the caches use; only `assistant/persistence/cache_store` reads it (AD-51)
CACHE_STORE_ALIAS = 'cache_store'
# Short socket timeouts: a hung Redis fails fast, and the rate limit lets the request through and a cache misses,
# instead of blocking every chat (AD-12)
_REDIS_OPTIONS = {'socket_connect_timeout': 0.5, 'socket_timeout': 0.5}
# Django's own Redis backend, so every gunicorn worker shares the rate limit counters (AD-6) and the caches
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': REDIS_URL,
        'OPTIONS': dict(_REDIS_OPTIONS),
    },
    CACHE_STORE_ALIAS: {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': CACHE_REDIS_URL,
        'OPTIONS': dict(_REDIS_OPTIONS),
    },
}

# The per-visitor limits on POST /api/chat/ (FR9), as (window name, messages, window length in seconds)
CHAT_RATE_LIMITS = (('20m', 40, 1200), ('day', 120, 86400))


def _decimal(name, default, positive):
    """A money amount or rate from the environment: a bad value stops the process instead of mispricing the cap."""
    raw = env.str(name, default=default)
    try:
        value = Decimal(raw.strip())
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or value < 0 or (positive and value == 0):
        kind = 'positive' if positive else 'non-negative'
        raise ImproperlyConfigured(f'{name} must be a {kind} decimal number, such as {default or 1}, not {raw!r}')
    return value


# Claude API (ADR 7). The default prices are Anthropic's list prices in US dollars per million tokens, the
# under-100K-token tier, as checked on 2026-11-30, and apply only to the models they belong to: any other model needs
# its prices set. The default dollar-to-euro rate of 1.00 is above the market rate on purpose, so the spending cap is
# reached early rather than late (AD-15). Prices and rate must be positive, or every cost would be 0. Prices, rate and
# cap are read once at startup.
# Phase 6 (FR114, AD-15): each known model also has a cache-write and a cache-read rate, the provider's 5-minute cache
# write and its cache read, as checked on 2026-12-14 on platform.claude.com/docs/en/about-claude/pricing. A model with
# no known or configured cache rates may still be priced: a call of it that wrote to or read from the cache counts at
# the ceiling (`core/pricing`). Opus 5.5 is known for phase 6's judge (story 22.1). By model: input, output, cache
# write, cache read
_KNOWN_PRICES = {
    'claude-haiku-5-5': ('0.10', '0.50', '0.125', '0.01'),
    'claude-sonnet-5-5': ('2', '10', '2.50', '0.10'),
    'claude-opus-5-5': ('4', '20', '5', '0.20'),
}
_NO_KNOWN_PRICE = (None, None, None, None)


def _cache_rates(prefix, defaults):
    """A model's cache-write and cache-read rates: `{prefix}_CACHE_{WRITE,READ}_USD_PER_MTOK`, both or neither, else
    `defaults` (a known model's, or None for both)."""
    names = tuple(f'{prefix}_CACHE_{side}_USD_PER_MTOK' for side in ('WRITE', 'READ'))
    given = [bool(env.str(name, default='').strip()) for name in names]
    if any(given):
        if not all(given):
            raise ImproperlyConfigured(f'Set both {names[0]} and {names[1]}, or neither')
        return tuple(_decimal(name, '', positive=True) for name in names)
    return tuple(None if default is None else Decimal(default) for default in defaults)


def _model_price(slot, model_id):
    defaults = _KNOWN_PRICES.get(model_id, _NO_KNOWN_PRICE)
    amounts = []
    for side, default in zip(('INPUT', 'OUTPUT'), defaults[:2], strict=True):
        name = f'ANTHROPIC_PRICE_{slot}_{side}_USD_PER_MTOK'
        if default is None and not env.str(name, default=''):
            raise ImproperlyConfigured(f'Set {name}: model {model_id!r} has no default price')
        amounts.append(_decimal(name, default, positive=True))
    cache_write, cache_read = _cache_rates(f'ANTHROPIC_PRICE_{slot}', defaults[2:])
    return ModelPrice(
        input_usd_per_mtok=amounts[0],
        output_usd_per_mtok=amounts[1],
        cache_write_usd_per_mtok=cache_write,
        cache_read_usd_per_mtok=cache_read,
    )


ANTHROPIC_API_KEY = env.str('ANTHROPIC_API_KEY', default='')
ANTHROPIC_MODEL_CHEAP = env.str('ANTHROPIC_MODEL_CHEAP', default='claude-haiku-5-5')
ANTHROPIC_MODEL_STRONG = env.str('ANTHROPIC_MODEL_STRONG', default='claude-sonnet-5-5')
_CHEAP_PRICE = _model_price('CHEAP', ANTHROPIC_MODEL_CHEAP)
_STRONG_PRICE = _model_price('STRONG', ANTHROPIC_MODEL_STRONG)
if ANTHROPIC_MODEL_CHEAP == ANTHROPIC_MODEL_STRONG and _CHEAP_PRICE != _STRONG_PRICE:
    raise ImproperlyConfigured('ANTHROPIC_MODEL_CHEAP and ANTHROPIC_MODEL_STRONG name the same model at two prices')


def _positive_int(name, default):
    raw = env.str(name, default=default).strip()
    if not (raw.isascii() and raw.isdigit()) or int(raw) == 0:
        raise ImproperlyConfigured(f'{name} must be a positive integer, such as {default}, not {raw!r}')
    return int(raw)


# The per-IP limits on POST /mcp, the public MCP server (FR47, AD-31), as (window name, requests, window length in
# seconds): its own counters, apart from the chat's. Each request is one tools/list or tools/call and calls no model,
# so the limits only keep one client from tying up the API's threads; production's values live in the instance's .env
MCP_RATE_LIMITS = (
    ('minute', _positive_int('MCP_RATE_LIMIT_PER_MINUTE', '30'), 60),
    ('day', _positive_int('MCP_RATE_LIMIT_PER_DAY', '1000'), 86400),
)


def _non_negative_int(name):
    """A count from the environment with no default: empty is 0."""
    raw = env.str(name, default='').strip() or '0'
    if not (raw.isascii() and raw.isdigit()):
        raise ImproperlyConfigured(f'{name} must be a whole number, 0 or more, not {raw!r}')
    return int(raw)


# The lead limits (FR50, AD-33): how many leads one visitor key, and the whole site, may create per UTC day. They have
# no default here on purpose: their values are configuration on the instance, not written in the repository, and
# unset (0) every lead is refused, so a missing value fails closed. One lead per conversation is a constraint in the
# database, not a setting. docs/runbook-leads.md says how to set them and lower them to test them
LEAD_LIMIT_PER_VISITOR_DAY = _non_negative_int('LEAD_LIMIT_PER_VISITOR_DAY')
LEAD_LIMIT_PER_SITE_DAY = _non_negative_int('LEAD_LIMIT_PER_SITE_DAY')

# The lead email (FR51, AD-35): `send_lead_emails` sends each new lead to LEAD_EMAIL_TO through Gmail's SMTP, signed
# in with the account's app password, from the cron service only, never in a request. Empty user, password or
# destination: nothing is sent, the leads wait unsent, and the heartbeat stops after 15 minutes. HEALTHCHECK_LEADS_URL
# is the Healthchecks.io check pinged when no lead older than 15 minutes is unsent; empty, no ping is sent
LEAD_EMAIL_USER = env.str('LEAD_EMAIL_USER', default='').strip()
# Read straight from the environment, not through `env.str`, which would read a password starting with `$` as the name
# of another variable. Gmail shows an app password in groups of four: the spaces are not part of it
LEAD_EMAIL_APP_PASSWORD = env.ENVIRON.get('LEAD_EMAIL_APP_PASSWORD', '').replace(' ', '').strip()
LEAD_EMAIL_TO = env.str('LEAD_EMAIL_TO', default='').strip()
# Django's mailers (6.1): the one mailer, Gmail's SMTP with STARTTLS and a 10 s timeout (AD-35). Tests replace it with
# the in-memory backend
MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
        'OPTIONS': {
            'host': env.str('LEAD_EMAIL_HOST', default='smtp.gmail.com').strip(),
            'port': _positive_int('LEAD_EMAIL_PORT', '587'),
            'username': LEAD_EMAIL_USER,
            'password': LEAD_EMAIL_APP_PASSWORD,
            'use_tls': True,
            'timeout': 10,
        },
    }
}
HEALTHCHECK_LEADS_URL = env.str('HEALTHCHECK_LEADS_URL', default='').strip()


# Voyage AI embeddings (ADR 8): the key is needed by `ingest_knowledge` and by retrieval; empty, each turn gets the
# core alone (story 6.1). The dimensions size the pgvector column, so changing them or the model needs a migration
# and a full re-ingestion
VOYAGE_API_KEY = env.str('VOYAGE_API_KEY', default='').strip()
EMBEDDING_MODEL = env.str('EMBEDDING_MODEL', default='voyage-4').strip()
if not EMBEDDING_MODEL:
    raise ImproperlyConfigured('EMBEDDING_MODEL must name a Voyage model, such as voyage-4')
EMBEDDING_DIMENSIONS = _positive_int('EMBEDDING_DIMENSIONS', '1024')
if EMBEDDING_MODEL in (ANTHROPIC_MODEL_CHEAP, ANTHROPIC_MODEL_STRONG):
    raise ImproperlyConfigured('EMBEDDING_MODEL names the same model as ANTHROPIC_MODEL_CHEAP or _STRONG')
# The list price of a question's embedding, in US dollars per million input tokens (an embedding has no output),
# counted by the spending cap like a model call; the free allowance is ignored, so the cap errs high (ADR 8, AD-15)
EMBEDDING_PRICE_USD_PER_MTOK = _decimal('EMBEDDING_PRICE_USD_PER_MTOK', '0.06', positive=True)
# How many sections of knowledge/ each question retrieves (ADR 8, "k, as measured")
RETRIEVAL_K = _positive_int('RETRIEVAL_K', '5')

# Phase 6 (FR118, FR121, AD-51): how long a cached answer and a cached query embedding live, in seconds, seven days by
# default. Both are derived from visitor text, so they must expire before the 90 days that text is kept (FR7, AD-9)
ANSWER_CACHE_TTL_S = _positive_int('ANSWER_CACHE_TTL_S', str(7 * 24 * 3600))
RETENTION_SECONDS = 90 * 24 * 3600
if ANSWER_CACHE_TTL_S >= RETENTION_SECONDS:
    raise ImproperlyConfigured(
        f'ANSWER_CACHE_TTL_S must be below the 90 days visitor text is kept ({RETENTION_SECONDS} s), not '
        f'{ANSWER_CACHE_TTL_S}'
    )
# Phase 6 (AD-52, AD-12): after a cache operation fails, every cache operation in the process fails at once for this
# many seconds without calling Redis, so a turn pays at most one timeout
CACHE_BREAKER_S = _positive_int('CACHE_BREAKER_S', '30')
# The blog's RSS feeds, one per language, that `ingest_knowledge` indexes beside knowledge/ (ADR 8). Empty turns that
# language off: its posts leave the index on the next run. A feed that fails keeps the posts already indexed
BLOG_FEED_URL_ES = env.str('BLOG_FEED_URL_ES', default='https://nestorbracho.com/es/feed.xml').strip()
BLOG_FEED_URL_EN = env.str('BLOG_FEED_URL_EN', default='https://nestorbracho.com/en/feed.xml').strip()
BLOG_FEED_TIMEOUT_SECONDS = _positive_int('BLOG_FEED_TIMEOUT_SECONDS', '5')

# The site's sections `navigate_to` may take a visitor to beside the indexed sections' pages (FR74, AD-41): site
# paths separated by commas, `{lang}` standing for each language. A path of the wrong shape stops startup
NAVIGATION_FIXED_PATHS = tuple(
    path.strip()
    for path in env.str(
        'NAVIGATION_FIXED_PATHS',
        default='/{lang}/,/{lang}/cases/,/{lang}/how-i-work/,/{lang}/about/,/{lang}/cv/,/{lang}/blog/,/{lang}/contact/',
    ).split(',')
    if path.strip()
)

# Memory (FR69, AD-39): a gap between two exchanges of a conversation longer than this many minutes starts a new visit,
# and the history labels the exchanges before it as an earlier visit
VISIT_GAP_MINUTES = _positive_int('VISIT_GAP_MINUTES', '30')

# Reading context (story 16.7, FR88, AD-44): the most characters of page text a visitor may select and send with a
# question, after trimming. It bounds what a contextual turn adds to the prompt, so it stays inside the rate limit and
# the monthly cap
FRAGMENT_MAX_CHARS = _positive_int('FRAGMENT_MAX_CHARS', '500')
# The guardrails (FR98, AD-45): the most characters a chat request's visitor fields may hold together (the question,
# the page title, and from story 16.7 the section and the fragment). The API refuses a longer request before any stage,
# beside each field's own limit. With the default limits (1000 + 120 + 120 + 500) a request can reach 1740, so the
# default 1500 binds: a long question with a long fragment is refused
VISITOR_TEXT_MAX_CHARS = _positive_int('VISITOR_TEXT_MAX_CHARS', '1500')
# The input classifier (story 17.3, AD-12, AD-45): its model, the cheap one unless set, and its own timeout in
# seconds, with no retry, applied by the SDK to each phase of the call (connect, write, read). A model other than the
# cheap or the strong one needs its prices, as they do: settings refuse a classifier whose calls the cap could not
# count (ANTHROPIC_PRICE_GUARDRAIL_{INPUT,OUTPUT}_USD_PER_MTOK, defaulting to the list prices only for the models in
# _KNOWN_PRICES)
GUARDRAIL_MODEL = env.str('GUARDRAIL_MODEL', default='').strip() or ANTHROPIC_MODEL_CHEAP
if GUARDRAIL_MODEL in (ANTHROPIC_MODEL_CHEAP, ANTHROPIC_MODEL_STRONG):
    _GUARDRAIL_PRICE = _CHEAP_PRICE if GUARDRAIL_MODEL == ANTHROPIC_MODEL_CHEAP else _STRONG_PRICE
else:
    if GUARDRAIL_MODEL == EMBEDDING_MODEL:
        raise ImproperlyConfigured('GUARDRAIL_MODEL names the embedding model')
    _GUARDRAIL_PRICE = _model_price('GUARDRAIL', GUARDRAIL_MODEL)
GUARDRAIL_TIMEOUT_S = float(_decimal('GUARDRAIL_TIMEOUT_S', '1.5', positive=True))
if GUARDRAIL_TIMEOUT_S > 5:
    # A turn's worst case stays under 72 s against gunicorn's 75 s only with a short classifier (AD-12)
    raise ImproperlyConfigured(f'GUARDRAIL_TIMEOUT_S must be at most 5 seconds, not {GUARDRAIL_TIMEOUT_S}')

# The booking calendar (FR43, AD-32), read through Google's Calendar MCP server with a free/busy-only grant. The
# endpoints, the OAuth client, its refresh token and the calendar's id live only in the instance's .env, never in CI:
# with any of them empty, `get_available_slots` returns the booking page alone. docs/runbook-calendar.md says how
GOOGLE_CALENDAR_MCP_URL = env.str('GOOGLE_CALENDAR_MCP_URL', default='').strip()
GOOGLE_OAUTH_TOKEN_URL = env.str('GOOGLE_OAUTH_TOKEN_URL', default='').strip()
GOOGLE_OAUTH_CLIENT_ID = env.str('GOOGLE_OAUTH_CLIENT_ID', default='').strip()
GOOGLE_OAUTH_CLIENT_SECRET = env.str('GOOGLE_OAUTH_CLIENT_SECRET', default='').strip()
GOOGLE_CALENDAR_REFRESH_TOKEN = env.str('GOOGLE_CALENDAR_REFRESH_TOKEN', default='').strip()
GOOGLE_CALENDAR_ID = env.str('GOOGLE_CALENDAR_ID', default='').strip()
# Nestor's Google booking page, where the visitor books. Empty: the tool says booking is unavailable
CALENDAR_BOOKING_URL = env.str('CALENDAR_BOOKING_URL', default='').strip()


WEEKDAY_NAMES = ('mon', 'tue', 'wed', 'thu', 'fri')


def _weekdays(value):
    """`CALENDAR_WEEKDAYS` as weekday numbers (0 is Monday): names such as mon,tue,wed,thu, comma-separated."""
    names = [name.strip().lower() for name in value.split(',') if name.strip()]
    unknown = [name for name in names if name not in WEEKDAY_NAMES]
    if unknown:
        raise ValueError(f'unknown weekdays {unknown}')
    return frozenset(WEEKDAY_NAMES.index(name) for name in names)


def _slot_policy():
    """How free periods become slots (AD-32), checked at startup."""
    try:
        return SlotPolicy(
            zone=env.str('CALENDAR_TIME_ZONE', default='Europe/Madrid').strip(),
            day_start=time.fromisoformat(env.str('CALENDAR_DAY_START', default='09:00').strip()),
            day_end=time.fromisoformat(env.str('CALENDAR_DAY_END', default='18:00').strip()),
            slot_minutes=_positive_int('CALENDAR_SLOT_MINUTES', '30'),
            horizon_days=_positive_int('CALENDAR_HORIZON_DAYS', '7'),
            count=_positive_int('CALENDAR_SLOT_COUNT', '3'),
            weekdays=_weekdays(env.str('CALENDAR_WEEKDAYS', default='mon,tue,wed,thu,fri')),
        )
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ImproperlyConfigured(
            f'The calendar settings are not valid ({error}): CALENDAR_TIME_ZONE must be an IANA zone and '
            'CALENDAR_DAY_START and CALENDAR_DAY_END times such as 09:00 and 18:00, the start first, and '
            'CALENDAR_WEEKDAYS some of mon,tue,wed,thu,fri'
        ) from None


CALENDAR_SLOT_POLICY = _slot_policy()

MODEL_PRICES = Prices(
    per_model={
        ANTHROPIC_MODEL_CHEAP: _CHEAP_PRICE,
        ANTHROPIC_MODEL_STRONG: _STRONG_PRICE,
        GUARDRAIL_MODEL: _GUARDRAIL_PRICE,
        EMBEDDING_MODEL: ModelPrice(input_usd_per_mtok=EMBEDDING_PRICE_USD_PER_MTOK, output_usd_per_mtok=Decimal(0)),
    },
    usd_to_eur=_decimal('ANTHROPIC_USD_TO_EUR', '1.00', positive=True),
)
# The output cap of each model call (FR5, AD-28): above ADR 7's 300 tokens, so a tool call's arguments fit; the prompt
# still asks for short answers
ANTHROPIC_MAX_TOKENS = _positive_int('ANTHROPIC_MAX_TOKENS', '1024')
if ANTHROPIC_MAX_TOKENS <= 300:
    raise ImproperlyConfigured(
        f'ANTHROPIC_MAX_TOKENS must be above 300, so a tool call fits, not {ANTHROPIC_MAX_TOKENS}'
    )

# Phase 6 (FR126, AD-28): thinking and the output cap per answering model, as `model=value` pairs separated by commas.
# Thinking is `disabled`, `between_tools` or `adaptive`, optionally followed by `:` and the effort (`low` to `max`).
# Haiku 5.5 keeps thinking off under ANTHROPIC_MAX_TOKENS; Sonnet 5.5 refuses `disabled`, so its lowest setting,
# `between_tools`, at effort `low`, under a cap raised by 1024 tokens for the short notes it writes between tool calls
# (https://platform.claude.com/docs/en/build-with-claude/thinking, checked 2026-12-17). `disabled` and `between_tools`
# are accepted at effort `high` or below. Both models must be named in both settings
THINKING_TYPES = ('disabled', 'between_tools', 'adaptive')
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
_OFF_EFFORTS = ('low', 'medium', 'high')
STRONG_THINKING_ALLOWANCE = 1024
# Models that answer `disabled` with a 400 (checked 2026-12-17, platform.claude.com/docs/en/build-with-claude/thinking)
_REFUSE_DISABLED = ('claude-sonnet-5-5',)


def _per_model(name, cheap, strong):
    """`model=value` pairs from the environment; unset, the cheap model's value `cheap` and the strong one's `strong`
    (the cheap one's alone when both settings name the same model). A model named twice or a pair without `=` is
    refused."""
    raw = env.str(name, default='').strip()
    if not raw:
        return {ANTHROPIC_MODEL_STRONG: strong, ANTHROPIC_MODEL_CHEAP: cheap}
    pairs = {}
    for item in raw.split(','):
        if not item.strip():
            continue
        model, sep, value = (part.strip() for part in item.partition('='))
        if not sep or not model or not value:
            raise ImproperlyConfigured(f'{name} must be model=value pairs separated by commas, not {item.strip()!r}')
        if model in pairs:
            raise ImproperlyConfigured(f'{name} names {model!r} twice')
        pairs[model] = value
    for model in (ANTHROPIC_MODEL_CHEAP, ANTHROPIC_MODEL_STRONG):
        if model not in pairs:
            raise ImproperlyConfigured(f'{name} must give a value for {model!r}')
    return pairs


def _thinking(model, value):
    kind, _, effort = (part.strip() for part in value.partition(':'))
    if kind not in THINKING_TYPES:
        raise ImproperlyConfigured(f'MODEL_THINKING for {model!r} must be one of {", ".join(THINKING_TYPES)}')
    if effort and effort not in EFFORTS:
        raise ImproperlyConfigured(f'MODEL_THINKING for {model!r}: the effort must be one of {", ".join(EFFORTS)}')
    if effort and kind != 'adaptive' and effort not in _OFF_EFFORTS:
        raise ImproperlyConfigured(f'MODEL_THINKING for {model!r}: {kind} is accepted at effort high or below')
    if kind == 'disabled' and model in _REFUSE_DISABLED:
        raise ImproperlyConfigured(f'MODEL_THINKING: {model!r} refuses disabled thinking; use between_tools')
    return {'type': kind, 'effort': effort or None}


def _max_tokens(model, value):
    if not (value.isascii() and value.isdigit()) or int(value) <= 300:
        raise ImproperlyConfigured(f'MODEL_MAX_TOKENS for {model!r} must be a whole number above 300, not {value!r}')
    return int(value)


def _default_thinking(model):
    """Off, or as near off as the model accepts: between tool calls, at low effort."""
    return 'between_tools:low' if model in _REFUSE_DISABLED else 'disabled'


MODEL_THINKING = {
    model: _thinking(model, value)
    for model, value in _per_model(
        'MODEL_THINKING', _default_thinking(ANTHROPIC_MODEL_CHEAP), _default_thinking(ANTHROPIC_MODEL_STRONG)
    ).items()
}
MODEL_MAX_TOKENS = {
    model: _max_tokens(model, value)
    for model, value in _per_model(
        'MODEL_MAX_TOKENS', str(ANTHROPIC_MAX_TOKENS), str(ANTHROPIC_MAX_TOKENS + STRONG_THINKING_ALLOWANCE)
    ).items()
}

# The router (FR125, AD-53): off by default, so every turn goes to the cheap model. Read once at startup, like the kill
# switch; docs/runbook.md, "Switching the router", changes it on the instance and in CI's Actions variable together.
# ROUTER_MAX_STRONG_TURNS is how many of a conversation's messages the strong model may answer
ROUTER_ENABLED = env.bool('ROUTER_ENABLED', default=False)
ROUTER_MAX_STRONG_TURNS = _positive_int('ROUTER_MAX_STRONG_TURNS', '6')
# The spending cap (FR11, ADR 2): once the month's spend in UTC reaches it, every turn gets the static
# `budget_reached` reply and the model is never called. 0 blocks every turn
ANTHROPIC_MONTHLY_BUDGET_EUR = _decimal('ANTHROPIC_MONTHLY_BUDGET_EUR', '10', positive=False)


def _share(name, default):
    """A share of the cap: a decimal strictly between 0 and 1, so neither step can disable the other (AD-54)."""
    raw = env.str(name, default=default)
    try:
        value = Decimal(raw.strip())
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or not 0 < value < 1:
        raise ImproperlyConfigured(f'{name} must be a decimal strictly between 0 and 1, such as {default}, not {raw!r}')
    return value


# The cap's first step (FR129, AD-54): from this share of ANTHROPIC_MONTHLY_BUDGET_EUR the router sends every turn to
# the cheap model as `capped`, whatever ROUTER_ENABLED says; at the cap itself `budget` ends the turn. Read at startup;
# docs/runbook.md, "Testing the cap's two steps", proves both in production
BUDGET_DEGRADE_SHARE = _share('BUDGET_DEGRADE_SHARE', '0.8')


def _confidential_terms():
    """The client names Clio must never say (FR28, AD-24): `;`-separated, since company names hold commas.

    Read straight from the environment, not through `env.str`, which would take a value starting with `$` for the
    name of another variable and print it in its error. No message here ever holds a term, only its position.
    """
    raw = env.ENVIRON.get('CONFIDENTIAL_TERMS', '')
    try:
        return parse_terms(raw)
    except ValueError as error:
        message = str(error)
    # Raised outside the handler, so the error carries no cause or context that could hold the list
    raise ImproperlyConfigured(message)


# Evaluation (FR26-FR39, ADR 9). CONFIDENTIAL_TERMS is never logged or printed, and nothing but `evals` and the core's
# matcher sees it. EVAL_JUDGE_MODEL is the judge's model (AD-23), EVAL_JUDGE_MODEL_STRONG the judge of the strong
# model's answers (story 22.1); EVAL_RUN_BUDGET_EUR is the most one run may spend
# (AD-27). EVAL_IN_CI comes from the CI variable GitHub Actions sets: there a case placeholder with no term fails the
# run instead of skipping the case, and `run_evals` (epic 9) will fail on an empty term list (AD-24)
CONFIDENTIAL_TERMS = _confidential_terms()
# Phase 5 (FR101, AD-11, AD-46): the output guardrail withholds an answer naming a term, so production must never run
# without them. Production's .env turns this on; CI's tests job and smoke deploy have no terms and leave it off
REQUIRE_CONFIDENTIAL_TERMS = env.bool('REQUIRE_CONFIDENTIAL_TERMS', default=False)
if REQUIRE_CONFIDENTIAL_TERMS and not CONFIDENTIAL_TERMS:
    raise ImproperlyConfigured(
        'CONFIDENTIAL_TERMS is empty and REQUIRE_CONFIDENTIAL_TERMS is on: set the terms, or the output guardrail '
        'would withhold nothing'
    )
EVAL_JUDGE_MODEL = env.str('EVAL_JUDGE_MODEL', default='claude-sonnet-5-5').strip()
if not EVAL_JUDGE_MODEL:
    raise ImproperlyConfigured('EVAL_JUDGE_MODEL must name a Claude model, such as claude-sonnet-5-5')
# Phase 6 (FR128, AD-23; story 22.1): the judge of every case the strong model answered, so Clio is never graded by the
# model that answered. It must not be ANTHROPIC_MODEL_STRONG, which is the whole point of it
EVAL_JUDGE_MODEL_STRONG = env.str('EVAL_JUDGE_MODEL_STRONG', default='claude-opus-5-5').strip()
if not EVAL_JUDGE_MODEL_STRONG:
    raise ImproperlyConfigured('EVAL_JUDGE_MODEL_STRONG must name a Claude model, such as claude-opus-5-5')
if EVAL_JUDGE_MODEL_STRONG == ANTHROPIC_MODEL_STRONG:
    raise ImproperlyConfigured(
        'EVAL_JUDGE_MODEL_STRONG is ANTHROPIC_MODEL_STRONG: the strong model would judge its own answers; name another '
        'model, such as claude-opus-5-5'
    )
EVAL_RUN_BUDGET_EUR = _decimal('EVAL_RUN_BUDGET_EUR', '1', positive=True)
EVAL_IN_CI = env.bool('CI', default=False)
# Story 22.2 (AD-55): the evaluation workspace's Anthropic key, passed for a run of `replay_conversations` on the
# instance and never kept in production's .env. The command refuses to start without it, or when it is production's
# ANTHROPIC_API_KEY, so a replay never spends the visitors' budget
REPLAY_ANTHROPIC_API_KEY = env.str('REPLAY_ANTHROPIC_API_KEY', default='').strip()


def _judge_price(model_id, prefix='EVAL_JUDGE'):
    """A judge's price (AD-23): {prefix}_PRICE_{INPUT,OUTPUT}_USD_PER_MTOK when set, both or neither; else the
    price already configured for that model; else its known list price; else None, which `evals.judge` refuses
    before any call. A set price that differs from the one already configured for the model is refused, so one model
    never has two prices. The cache rates (FR114) are always inherited: the ones configured for the model, else its
    known ones, else none, and a call of it with cache tokens then counts at the ceiling."""
    names = tuple(f'{prefix}_PRICE_{side}_USD_PER_MTOK' for side in ('INPUT', 'OUTPUT'))
    given = [bool(env.str(name, default='').strip()) for name in names]
    try:
        configured = MODEL_PRICES.price_for(model_id)
    except UnknownModelError:
        configured = None
    known = _KNOWN_PRICES.get(model_id)
    if configured is not None:
        cache = (configured.cache_write_usd_per_mtok, configured.cache_read_usd_per_mtok)
    else:
        cache = tuple(None if rate is None else Decimal(rate) for rate in (known or _NO_KNOWN_PRICE)[2:])
    if any(given):
        if not all(given):
            raise ImproperlyConfigured(f'Set both {names[0]} and {names[1]}, or neither')
        price = ModelPrice(*(_decimal(name, '', positive=True) for name in names), *cache)
        if configured is not None and configured != price:
            raise ImproperlyConfigured(
                f'{names[0]} and {names[1]} give {model_id!r} a price other than the one already configured for it'
            )
        return price
    if configured is not None:
        return configured
    if known is not None:
        return ModelPrice(*(Decimal(amount) for amount in known))
    return None


# The prices evaluation runs are priced with: MODEL_PRICES' models plus the judge's, kept apart from MODEL_PRICES so
# the judge never changes the visitors' cap or its ceiling (AD-7, AD-15). The judge is absent when it has no price
_EVAL_JUDGE_PRICE = _judge_price(EVAL_JUDGE_MODEL)
# The strong judge (story 22.1) is priced the same way, with EVAL_JUDGE_STRONG_PRICE_{INPUT,OUTPUT}_USD_PER_MTOK; one
# model named by both judges must have one price
_EVAL_JUDGE_STRONG_PRICE = _judge_price(EVAL_JUDGE_MODEL_STRONG, 'EVAL_JUDGE_STRONG')
if (
    EVAL_JUDGE_MODEL_STRONG == EVAL_JUDGE_MODEL
    and None not in (_EVAL_JUDGE_PRICE, _EVAL_JUDGE_STRONG_PRICE)
    and _EVAL_JUDGE_PRICE != _EVAL_JUDGE_STRONG_PRICE
):
    raise ImproperlyConfigured('EVAL_JUDGE_MODEL and EVAL_JUDGE_MODEL_STRONG name the same model at two prices')
EVAL_PRICES = Prices(
    per_model={
        **MODEL_PRICES.per_model,
        **({EVAL_JUDGE_MODEL_STRONG: _EVAL_JUDGE_STRONG_PRICE} if _EVAL_JUDGE_STRONG_PRICE is not None else {}),
        **({EVAL_JUDGE_MODEL: _EVAL_JUDGE_PRICE} if _EVAL_JUDGE_PRICE is not None else {}),
    },
    usd_to_eur=MODEL_PRICES.usd_to_eur,
)

# The kill switch (FR12). False: every turn gets the static `disabled` reply and the model is never called. Read
# once at startup; docs/runbook.md, "Switching Clio off", says how to make a new value take effect
ASSISTANT_ENABLED = env.bool('ASSISTANT_ENABLED', default=True)

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Origins whose pages may call the API (ADR 5). Empty by default: no other origin is allowed. Only what the
# widget needs, without credentials: POST for the chat, GET for the page-event catalog (story 15.2)
CORS_ALLOWED_ORIGINS = [origin.strip() for origin in env.list('CORS_ALLOWED_ORIGINS', default=[]) if origin.strip()]
CORS_ALLOW_METHODS = ('GET', 'OPTIONS', 'POST')
CORS_ALLOW_HEADERS = ('accept', 'content-type')
# So the widget can read how long a rate-limited visitor has to wait (FR9)
CORS_EXPOSE_HEADERS = ('retry-after',)

# JSON lines on stdout, one access line per request from RequestLogMiddleware (spine conventions: Logging).
# django.request would add a second line for every 4xx and 500, and django.security one for each suspicious
# request (with the raw Host header, for one), so both go to a NullHandler: with no handler at all, Python's
# last-resort handler would print them, tracebacks included, to stderr. The access line records the status and
# the exception. The mcp SDK logs two INFO lines for every request to /mcp (its per-request manager starting and
# stopping), so only its warnings and errors are kept
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'json': {'()': 'assistant.api.json_log.JsonFormatter'}},
    'handlers': {
        'stdout': {'class': 'logging.StreamHandler', 'stream': 'ext://sys.stdout', 'formatter': 'json'},
        'null': {'class': 'logging.NullHandler'},
    },
    'root': {'handlers': ['stdout'], 'level': 'INFO'},
    'loggers': {
        'django': {'handlers': [], 'level': 'INFO', 'propagate': True},
        'django.request': {'handlers': ['null'], 'propagate': False},
        'django.security': {'handlers': ['null'], 'propagate': False},
        'mcp': {'handlers': [], 'level': 'WARNING', 'propagate': True},
    },
}
