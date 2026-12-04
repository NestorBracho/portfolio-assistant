"""Counts the messages a test produced, as JSON, without reading any text (story 2.6).

    python manage.py count_messages --conversation <uuid>
    python manage.py count_messages --since 2026-11-30T10:00:00Z
    python manage.py count_messages --conversation <uuid> --since 2026-11-30T10:00:00Z

It prints how many messages match, how many of them by reason, how many name a model and how many have a cost
above zero: a static reply has neither, so a `disabled` test that shows a model or a cost called it. So does a
`budget_reached` test whose turn the `budget` stage stopped; from phase 4, a turn the cap stops mid-way through the
tool loop keeps the calls it already made, so its message names a model and has a cost. Read-only: it selects no
text field (no question, answer or error) and changes no row.
"""

import json
import uuid
from datetime import UTC, datetime

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from assistant.persistence.models import Message


def _conversation_id(value):
    try:
        return uuid.UUID(value)
    except ValueError:
        raise CommandError('--conversation must be a UUID') from None


def _since(value):
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise CommandError('--since must be an ISO 8601 timestamp, such as 2026-11-30T10:00:00Z') from None
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise CommandError('--since needs a time zone, such as 2026-11-30T10:00:00Z (UTC)')
    return moment.astimezone(UTC)


class Command(BaseCommand):
    help = 'Count messages by conversation and/or since a moment, as JSON, without reading any text.'

    def add_arguments(self, parser):
        parser.add_argument('--conversation', help='a conversation id: only its messages')
        parser.add_argument('--since', help='an ISO 8601 timestamp with its zone: only messages created since then')

    def handle(self, *args, conversation=None, since=None, **options):
        if conversation is None and since is None:
            raise CommandError('Give --conversation, --since or both')
        messages = Message.objects.all()
        conversation_id = None if conversation is None else _conversation_id(conversation)
        moment = None if since is None else _since(since)
        if conversation_id is not None:
            messages = messages.filter(conversation_id=conversation_id)
        if moment is not None:
            messages = messages.filter(created_at__gte=moment)
        totals = messages.aggregate(
            messages=Count('id'),
            with_model=Count('id', filter=Q(model_id__isnull=False)),
            with_cost=Count('id', filter=Q(cost_eur__gt=0)),
        )
        by_reason = {
            row['reason']: row['count']
            for row in messages.order_by().values('reason').annotate(count=Count('id')).order_by('reason')
        }
        report = {
            'conversation': None if conversation_id is None else str(conversation_id),
            'since': None if moment is None else moment.isoformat().replace('+00:00', 'Z'),
            'messages': totals['messages'],
            'by_reason': by_reason,
            'with_model': totals['with_model'],
            'with_cost': totals['with_cost'],
        }
        self.stdout.write(json.dumps(report, sort_keys=False))
