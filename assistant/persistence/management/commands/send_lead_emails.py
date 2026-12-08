"""Emails each unsent lead to Nestor, then pings the outbox heartbeat when none is stuck (FR51, AD-13, AD-35).

    python manage.py send_lead_emails

The `cron` service runs it every minute (deploy/crontab). The turn only saves a lead, unsent; this command is the one
path that sends it. For each lead with no `emailed_at`, oldest first, it locks the row (`SELECT ... FOR UPDATE SKIP
LOCKED`, so a run started by hand beside the cron's never sends one twice), sends one email through Django's default
mailer (Gmail's SMTP, signed in with an app password, a 10 s timeout; `MAILERS`) to `LEAD_EMAIL_TO`, with the visitor
type, name, company, email, message and the conversation's id, its Reply-To the visitor's address, and marks it sent.
A send that fails leaves the lead unsent for the next run. A lead whose details the 90-day purge already emptied is
not sent.

With the SMTP account or the destination unset, nothing is sent and the leads wait. Then the heartbeat: it pings
`HEALTHCHECK_LEADS_URL` only when no lead created more than 15 minutes ago is still unsent, so a stuck email, a wrong
password or a missing setting stops the pings and the monitor alerts, as the backup's does (AD-13).

It logs one JSON line, `lead emails`, with how many were sent, failed and still wait; a failed send logs the lead's id
and the error's class, never the lead's details or the error's message, which can quote an address (NFR16). On a
database error it logs `lead emails not sent` with the error's class and exits with status 1, without a ping.
"""

import logging
import sys
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, mailers
from django.core.management.base import BaseCommand
from django.db import DatabaseError, transaction
from django.utils import timezone

from assistant.persistence import heartbeat
from assistant.persistence.models import Lead

# A lead unsent for longer than this stops the heartbeat (AD-35)
STUCK_AFTER = timedelta(minutes=15)

logger = logging.getLogger('assistant.persistence.send_lead_emails')


def configured():
    """Whether the SMTP account and the destination are all set."""
    return bool(settings.LEAD_EMAIL_USER and settings.LEAD_EMAIL_APP_PASSWORD and settings.LEAD_EMAIL_TO)


def lead_email(lead):
    """The email for `lead`: what Nestor needs to reply, and the conversation to read in the admin."""
    body = '\n'.join(
        (
            "Clio passed on a new lead, with the visitor's consent.",
            '',
            f'Visitor type: {lead.visitor_type}',
            f'Name: {lead.name}',
            f'Company: {lead.company or "-"}',
            f'Email: {lead.email}',
            f'Conversation: {lead.conversation_id}',
            f'Lead: {lead.id}',
            f'Created: {lead.created_at.isoformat()}',
            '',
            'Message:',
            lead.message,
            '',
            'The system empties these details after 90 days; this email is outside that purge.',
        )
    )
    return EmailMessage(
        subject=f'New lead from Clio ({lead.visitor_type})',
        body=body,
        from_email=settings.LEAD_EMAIL_USER,
        to=[settings.LEAD_EMAIL_TO],
        reply_to=[lead.email],
    )


def unsent():
    """The leads still to send: no `emailed_at`, and details the purge has not emptied."""
    return Lead.objects.filter(emailed_at__isnull=True).exclude(email='')


class Command(BaseCommand):
    help = 'Email each unsent lead to Nestor, and ping the outbox heartbeat when none is stuck.'

    def handle(self, *args, **options):
        try:
            sent, failed = self._send() if configured() else (0, 0)
            waiting = unsent().count()
            stuck = unsent().filter(created_at__lt=timezone.now() - STUCK_AFTER).exists()
        except DatabaseError as error:
            logger.error(
                'lead emails not sent', extra={'event': 'lead_emails_failed', 'error_kind': type(error).__name__}
            )
            sys.exit(1)
        logger.info(
            'lead emails',
            extra={
                'event': 'lead_emails',
                'configured': configured(),
                'sent': sent,
                'failed': failed,
                'waiting': waiting,
                'stuck': stuck,
            },
        )
        if not stuck:
            heartbeat.ping(settings.HEALTHCHECK_LEADS_URL)

    def _send(self):
        sent = failed = 0
        ids = list(unsent().order_by('created_at').values_list('id', flat=True))
        if not ids:
            return sent, failed
        mailer = mailers.default
        for lead_id in ids:
            with transaction.atomic():
                lead = unsent().select_for_update(skip_locked=True).filter(pk=lead_id).first()
                if lead is None:
                    continue
                try:
                    mailer.send_messages([lead_email(lead)])
                except Exception as error:  # The lead waits for the next run
                    failed += 1
                    logger.warning(
                        'lead email failed',
                        extra={
                            'event': 'lead_email_failed',
                            'lead_id': str(lead.id),
                            'error_kind': type(error).__name__,
                        },
                    )
                    continue
                lead.emailed_at = timezone.now()
                lead.save(update_fields=['emailed_at'])
                sent += 1
                logger.info('lead emailed', extra={'event': 'lead_emailed', 'lead_id': str(lead.id)})
        try:
            mailer.close()
        except Exception:  # Closing a connection that failed is not a failure of the run
            pass
        return sent, failed
