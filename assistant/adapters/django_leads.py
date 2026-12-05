"""The `LeadStore` port backed by PostgreSQL through the Django ORM, with its daily limits in Redis (FR49, FR50,
AD-10, AD-33).

`create` saves a lead or refuses it, in one call, inside one transaction:

1. A transaction-level advisory lock on the email, lowercased, so two parallel requests for one address are decided
   one after the other and only the first can create.
2. Refused when the conversation already has its lead; `duplicate`, changing nothing, when the same email (ignoring
   case) made a lead within the last day.
3. The visitor key's and the site's counts for the UTC day are raised in the `default` cache (Redis), with `add` and
   `incr`, which are atomic there, so parallel requests never pass a limit together, whichever gunicorn worker serves
   them. Past either limit the increments are taken back and the lead is refused. Unlike the chat's throttle, when the
   cache cannot be reached the lead is refused too: the limits fail closed.
4. The insert; the unique constraint on the conversation still refuses a second lead that got this far. Any refusal
   or failure after the counts were raised takes them back.

The limits are settings (AD-11), given at wiring time; a limit of 0 refuses every lead. The visitor key is counted,
never stored. Nothing here logs or raises with a lead's details: logs name the outcome and the error's class (NFR16).
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from redis.exceptions import RedisError

from assistant.core.ports import LeadCreation, LeadOutcome, LeadRefusal, LeadRequest
from assistant.persistence.models import Lead

logger = logging.getLogger(__name__)

# The advisory lock's first key, apart from any other lock the application takes
LOCK_NAMESPACE = 0x1EAD
# A visitor key the API did not give shares this bucket, as the throttle's `unknown`
UNKNOWN_VISITOR = 'unknown'
DUPLICATE_WINDOW = timedelta(days=1)
# Counters outlive their day by this much, so one is never dropped while it still counts
_EXPIRY_MARGIN_SECONDS = 60
# What a cache call raises when Redis is unreachable or a counter is gone (Django's `incr` on a missing key raises
# ValueError)
_CACHE_ERRORS = (RedisError, OSError, ValueError)


@dataclass(frozen=True)
class LeadLimits:
    """How many leads one visitor key and the whole site may create per UTC day (FR50)."""

    per_visitor_day: int
    per_site_day: int


class LimitsUnavailable(Exception):
    """The cache could not count a lead: it is refused."""


class DjangoLeadStore:
    def __init__(self, cache, limits: LeadLimits, now=timezone.now):
        self._cache = cache
        self._limits = limits
        self._now = now

    def create(self, request: LeadRequest) -> LeadCreation:
        now = self._now()
        counted: list[str] = []
        try:
            with transaction.atomic():
                self._lock(request.email)
                if Lead.objects.filter(conversation_id=request.conversation_id).exists():
                    return self._refused(LeadRefusal.CONVERSATION)
                since = now - DUPLICATE_WINDOW
                if Lead.objects.filter(email__iexact=request.email, created_at__gte=since).exists():
                    logger.info('lead duplicate', extra={'event': 'lead_duplicate'})
                    return LeadCreation(LeadOutcome.DUPLICATE)
                try:
                    within = self._count(request.visitor_key, now, counted)
                except LimitsUnavailable:
                    return self._refused(LeadRefusal.UNAVAILABLE)
                if not within:
                    self._take_back(counted)
                    return self._refused(LeadRefusal.LIMIT)
                with transaction.atomic():
                    lead = Lead.objects.create(
                        conversation_id=request.conversation_id,
                        message_id=request.message_id,
                        visitor_type=request.visitor_type,
                        name=request.name,
                        company=request.company,
                        email=request.email,
                        message=request.message,
                        created_at=now,
                    )
        except IntegrityError:
            # The conversation's lead was saved by a parallel turn after the check
            self._take_back(counted)
            return self._refused(LeadRefusal.CONVERSATION)
        except BaseException:
            self._take_back(counted)
            raise
        logger.info('lead created', extra={'event': 'lead_created', 'lead_id': str(lead.id)})
        return LeadCreation(LeadOutcome.CREATED, lead_id=lead.id)

    @staticmethod
    def _lock(email: str) -> None:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, hashtext(%s))', [LOCK_NAMESPACE, email.lower()])

    @staticmethod
    def _refused(refusal: LeadRefusal) -> LeadCreation:
        logger.info('lead refused', extra={'event': 'lead_refused', 'refusal': str(refusal)})
        return LeadCreation(LeadOutcome.REFUSED, refusal=refusal)

    def _count(self, visitor_key: str | None, now: datetime, counted: list[str]) -> bool:
        """Raises the day's counts, appending each raised key to `counted`; whether both are within their limits.
        Raises `LimitsUnavailable`, with the counts already raised taken back, when the cache fails."""
        day = now.astimezone(UTC).date()
        day_ends = datetime.combine(day + timedelta(days=1), datetime.min.time(), UTC)
        timeout = max(1, int((day_ends - now).total_seconds())) + _EXPIRY_MARGIN_SECONDS
        visitor = visitor_key or UNKNOWN_VISITOR
        windows = (
            (f'lead-limit:visitor:{day.isoformat()}:{visitor}', self._limits.per_visitor_day),
            (f'lead-limit:site:{day.isoformat()}', self._limits.per_site_day),
        )
        within = True
        try:
            for key, limit in windows:
                self._cache.add(key, 0, timeout=timeout)
                count = self._cache.incr(key)
                counted.append(key)
                if count > limit:
                    within = False
        except _CACHE_ERRORS as error:
            logger.error(
                'lead limits unavailable',
                extra={'event': 'lead_limits_unavailable', 'error_kind': type(error).__name__},
            )
            self._take_back(counted)
            raise LimitsUnavailable from None
        return within

    def _take_back(self, keys: list[str]) -> None:
        # A refused lead does not count; a take-back that fails leaves its count until the day ends
        while keys:
            key = keys.pop()
            try:
                self._cache.decr(key)
            except _CACHE_ERRORS as error:
                logger.error(
                    'lead limits unavailable',
                    extra={'event': 'lead_limits_unavailable', 'error_kind': type(error).__name__},
                )
