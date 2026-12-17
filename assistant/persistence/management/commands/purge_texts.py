"""Empties the question and answer of every message older than 90 days, the name, company, email and message of every
lead older than 90 days, and the page path of every page event older than 90 days, and keeps the rest (FR7, FR52,
AD-9, story 3.1, story 13.1, story 15.2).

    python manage.py purge_texts

The `cron` service runs it nightly (deploy/crontab, AD-13). A message is purged when it was created strictly before
now minus 90 days: its question becomes '' and its answer '' (a null answer, an error before any reply, stays null).
From phase 6 its cache keys become null too, since they are hashes of the question (AD-9, AD-51); the entries
themselves expire with their lifetime, well inside the 90 days. The row and every other field stay, tokens, latency,
cost, model, prompt and reason included, and so does its conversation. A lead is purged by the same cutoff on its
creation time: its name, company, email and message become '' and the row keeps its dates, visitor type, status and
conversation (FR52). A page event is purged by the same cutoff
on when it happened: its page path becomes '' and the row keeps its catalog id and time, and leaves the history
(AD-37). Each UPDATE touches only rows that still hold text, so a second run changes nothing and counts 0. All run
in one transaction.

It logs one JSON line, `texts purged`, with how many messages, leads and page events it emptied and the cutoff; never
a text or an id. On a database error it logs one JSON line, `texts not purged`, with the error's class only, and
exits with status 1.
"""

import logging
import sys
from datetime import UTC, timedelta

from django.core.management.base import BaseCommand
from django.db import DatabaseError, transaction
from django.db.models import Case, Q, TextField, Value, When
from django.utils import timezone

from assistant.persistence.models import Lead, Message, PageEvent

# Fixed by FR7 and stated in the privacy notice: changing it is a code review, not an option
RETENTION_DAYS = 90

logger = logging.getLogger('assistant.persistence.purge_texts')


class Command(BaseCommand):
    help = (
        f'Empty the question and answer of messages, the details of leads and the page of page events, older than '
        f'{RETENTION_DAYS} days, '
        'keeping every row.'
    )

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=RETENTION_DAYS)
        # From phase 6 a message's cache keys count as its text: they are hashes of the question (AD-9, AD-51)
        still_holds_text = ~Q(question='') | (Q(answer__isnull=False) & ~Q(answer='')) | Q(cache_keys__isnull=False)
        lead_holds_text = ~Q(name='') | ~Q(company='') | ~Q(email='') | ~Q(message='')
        try:
            with transaction.atomic():
                emptied = Message.objects.filter(Q(created_at__lt=cutoff) & still_holds_text).update(
                    question='',
                    answer=Case(
                        When(answer__isnull=True, then=Value(None)), default=Value(''), output_field=TextField()
                    ),
                    cache_keys=None,
                )
                leads_emptied = Lead.objects.filter(Q(created_at__lt=cutoff) & lead_holds_text).update(
                    name='', company='', email='', message=''
                )
                events_emptied = (
                    PageEvent.objects.filter(occurred_at__lt=cutoff).exclude(page_path='').update(page_path='')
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
                'leads_emptied': leads_emptied,
                'events_emptied': events_emptied,
                'cutoff': cutoff.astimezone(UTC).isoformat().replace('+00:00', 'Z'),
            },
        )
