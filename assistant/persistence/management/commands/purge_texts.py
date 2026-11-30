"""Empties the question and answer of every message older than 90 days, and keeps the rest (FR7, AD-9, story 3.1).

    python manage.py purge_texts

The `cron` service runs it nightly (deploy/crontab, AD-13). A message is purged when it was created strictly before
now minus 90 days: its question becomes '' and its answer '' (a null answer, an error before any reply, stays null).
The row and every other field stay, tokens, latency, cost, model, prompt and reason included, and so does its
conversation. One UPDATE touches only rows that still hold text, so a second run changes nothing and counts 0.

It logs one JSON line, `texts purged`, with how many messages it emptied and the cutoff; never a text or an id. On a
database error it logs one JSON line, `texts not purged`, with the error's class only, and exits with status 1.
"""

import logging
import sys
from datetime import UTC, timedelta

from django.core.management.base import BaseCommand
from django.db import DatabaseError
from django.db.models import Case, Q, TextField, Value, When
from django.utils import timezone

from assistant.persistence.models import Message

# Fixed by FR7 and stated in the privacy notice: changing it is a code review, not an option
RETENTION_DAYS = 90

logger = logging.getLogger('assistant.persistence.purge_texts')


class Command(BaseCommand):
    help = f'Empty the question and answer of messages older than {RETENTION_DAYS} days, keeping every row.'

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=RETENTION_DAYS)
        still_holds_text = ~Q(question='') | (Q(answer__isnull=False) & ~Q(answer=''))
        try:
            emptied = Message.objects.filter(Q(created_at__lt=cutoff) & still_holds_text).update(
                question='',
                answer=Case(When(answer__isnull=True, then=Value(None)), default=Value(''), output_field=TextField()),
            )
        except DatabaseError as error:
            # One JSON line instead of a traceback; the error's message is left out, as it can quote a row
            logger.error('texts not purged', extra={'event': 'texts_purge_failed', 'error_kind': type(error).__name__})
            sys.exit(1)
        logger.info(
            'texts purged',
            extra={
                'event': 'texts_purged',
                'emptied': emptied,
                'cutoff': cutoff.astimezone(UTC).isoformat().replace('+00:00', 'Z'),
            },
        )
