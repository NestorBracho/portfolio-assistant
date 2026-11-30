"""Conversations and their messages, one message per chat turn (FR6, AD-8, AD-10).

Only the `django_store` adapter, the admin, migrations and management commands use these models; the core works with
its own dataclasses.
"""

import uuid

from django.core.exceptions import ValidationError
from django.db import models

from assistant.core.turn import Reason


class VisitorType(models.TextChoices):
    """Who Nestor judges a visitor was, labelled by hand in the admin (story 4.2, Epic 4 baseline)."""

    RECRUITER = 'recruiter'
    CLIENT = 'client'
    CURIOUS = 'curious'
    OTHER = 'other'
    UNLABELLED = 'unlabelled'


class Conversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # Set by Nestor in the admin, never by the runner. The database default as well, so an image that predates the
    # column keeps inserting conversations (AD-14)
    visitor_type = models.CharField(
        max_length=16, choices=VisitorType.choices, default=VisitorType.UNLABELLED, db_default=VisitorType.UNLABELLED
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return str(self.id)


class Message(models.Model):
    """One turn and everything that produced it. Fields a turn never filled are null (AD-8)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
    # When the turn started, in UTC
    created_at = models.DateTimeField()
    # Emptied after 90 days, never deleted (AD-9)
    question = models.TextField(blank=True)
    answer = models.TextField(null=True, blank=True)
    page_language = models.CharField(max_length=8)
    reason = models.CharField(max_length=32, choices=[(reason.value, reason.value) for reason in Reason])
    error_kind = models.CharField(max_length=128, null=True, blank=True)
    model_id = models.CharField(max_length=128, null=True, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField()
    # Fixed when the message is saved, never recomputed (AD-15)
    cost_eur = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    cut_off = models.BooleanField(default=False)
    prompt_version = models.CharField(max_length=64, null=True, blank=True)
    prompt_hash = models.CharField(max_length=128, null=True, blank=True)
    source_ids = models.JSONField(null=True, blank=True)
    # A bad or invented answer, flagged by Nestor in the admin with a short note (story 4.2). Kept when the purge
    # empties the texts (AD-9). Database defaults too, so an image that predates the columns keeps inserting (AD-14)
    bad_answer = models.BooleanField(default=False, db_default=False)
    bad_answer_note = models.CharField(
        max_length=280,
        blank=True,
        default='',
        db_default='',
        help_text=(
            'What was wrong with the answer. Kept after the 90-day purge empties the texts: never quote or name the '
            'visitor.'
        ),
    )

    class Meta:
        ordering = ['created_at']
        indexes = [models.Index(fields=['conversation', 'created_at'])]

    def __str__(self):
        return f'{self.created_at:%Y-%m-%d %H:%M:%S} {self.reason}'

    def clean(self):
        # A flag without a note is fine; a note on an answer that is not flagged is a mistake
        if self.bad_answer_note and not self.bad_answer:
            raise ValidationError({'bad_answer_note': 'A note needs the bad answer flag.'})
