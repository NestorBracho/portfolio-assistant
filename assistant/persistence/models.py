"""Conversations and their messages, one message per chat turn (FR6, AD-8, AD-10), the knowledge chunks the
retrieval index holds (FR15, ADR 8), the leads Clio passes on to Nestor (FR49, AD-33) and the page events the site
reports (FR62, AD-37).

Only the `django_store` adapter, the admin, migrations and management commands use these models; the core works with
its own dataclasses.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from pgvector.django import VectorField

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
    # The version of the knowledge index the turn found (searched unless degraded) (story 6.1); null when none was
    # read. Nullable, so an image that predates the column keeps inserting (AD-14)
    index_version = models.CharField(max_length=64, null=True, blank=True)
    # Whether retrieval failed and the turn got the core alone, and why: `no_key`, `empty_index`, `model_mismatch` or
    # an exception's class name (story 6.2). Null when the turn never looked for knowledge or the
    # message predates story 6.2. Nullable (AD-14)
    knowledge_degraded = models.BooleanField(null=True, blank=True)
    knowledge_degraded_kind = models.CharField(max_length=64, null=True, blank=True)
    # The retrieved sections the answer cites, from its marker, in cited order (story 6.5). Null unless the reason is
    # `answered` (static replies, errors) or the message predates story 6.5. Nullable (AD-14)
    cited_source_ids = models.JSONField(null=True, blank=True)
    # The site-relative path of the page the visitor was reading, as the API validated it; null when the request gave
    # none. The page's title is never stored. Nullable (AD-14)
    page_path = models.CharField(max_length=200, null=True, blank=True)
    # The tools the turn called, one entry per call: its name, outcome, the ids of the sections it returned, the
    # read-only tools' arguments and a lead's id (AD-34). Null when the turn called none or the message predates
    # phase 4. Nullable (AD-14)
    tool_calls = models.JSONField(null=True, blank=True)
    # The version of the page-event catalog the turn ran with (Epic 15, AD-8, AD-37). Null when the message predates
    # it. Nullable (AD-14)
    catalog_version = models.CharField(max_length=32, null=True, blank=True)
    # The catalog id of the trigger that started a turn without a question (Epic 15, AD-38); the question is then
    # empty. Null for a typed question or a message that predates it. Nullable (AD-14)
    trigger = models.CharField(max_length=64, null=True, blank=True)
    # Whether the answer showed the offer to remember the visitor, as the server decided it (Epic 16, AD-43): the
    # conversation then holds an offer. Never the memory state itself. Database default too, so an image that predates
    # the column keeps inserting (AD-14)
    memory_offer = models.BooleanField(default=False, db_default=False)
    # Phase 5 (FR109, AD-8, AD-45): the check that ended or changed the turn (`pattern:<name>`, from story 17.3
    # `classifier`), null when none did; the page fields the input guardrail dropped, by name (null when the stage never
    # ran); whether it fell open (null when it never ran); and the guardrail's manual version (`guard-vN`) and hash.
    # Never the text judged. Nullable, so an image that predates the columns keeps inserting (AD-14)
    guard_check = models.CharField(max_length=64, null=True, blank=True)
    dropped_fields = models.JSONField(null=True, blank=True)
    guard_fell_open = models.BooleanField(null=True, blank=True)
    guard_version = models.CharField(max_length=32, null=True, blank=True)
    guard_hash = models.CharField(max_length=128, null=True, blank=True)
    # Story 16.7 (NFR29, AD-44): which reading-context fields the turn carried (`section`, `fragment`), by name, an
    # empty list when none; never their text, which is not stored. Null when the message predates it. Nullable, so an
    # image that predates the column keeps inserting (AD-14)
    reading_context = models.JSONField(null=True, blank=True)
    # Phase 6 (FR114, FR134, AD-8, AD-15): the answering model's tokens written to and read from the provider's prompt
    # cache, beside its uncached `input_tokens` (null when the turn made no answering call), and the turn's cost by
    # component, each fixed when saved like `cost_eur`: the answering calls, the input classifier's and the question's
    # embedding. A component is null when the turn made no such call or its price was unknown. Null when the message
    # predates them. Nullable, so an image that predates the columns keeps inserting (AD-14)
    cache_write_tokens = models.PositiveIntegerField(null=True, blank=True)
    cache_read_tokens = models.PositiveIntegerField(null=True, blank=True)
    cost_answering_eur = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    cost_classifier_eur = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    cost_embedding_eur = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    # Phase 6 (FR124, FR134, AD-8, AD-45): the input classifier's label of a question that passed, `simple` or
    # `complex`. Null on a trigger turn, a blocked one, when the classifier fell open, failed or did not run, and when
    # the message predates it. Nullable, so an image that predates the column keeps inserting (AD-14)
    guard_complexity = models.CharField(max_length=16, null=True, blank=True)
    # Phase 6 (FR121, FR134, AD-8, AD-52): the query-embedding cache's outcome, `hit`, `miss` or `failed`; null when no
    # cache was consulted (a static reply, no Voyage key, an unreadable index) or the message predates it. Nullable, so
    # an image that predates the column keeps inserting (AD-14)
    embedding_cache = models.CharField(max_length=16, null=True, blank=True)
    # Phase 6 (FR119, AD-8, AD-40, AD-51): the keyed hashes of the cache entries the turn read or wrote, exactly as
    # `persistence/cache_store` stores them, never their text: what a forget deletes. Null when there were none, on
    # the turn that forgot its conversation, and once the purge or a forget emptied them with the text (AD-9). Nullable
    # (AD-14)
    cache_keys = models.JSONField(null=True, blank=True)
    # Phase 6 (FR125, FR134, AD-8, AD-53): why the router chose the model (`simple`, `complex`, `router_off`,
    # `strong_limit`, from story 21.2 `capped`); the model that answered is `model_id`. Null on a turn that ended before
    # the router and on a message that predates it. Nullable, so an image that predates the column keeps inserting
    # (AD-14)
    route = models.CharField(max_length=16, null=True, blank=True)
    # Phase 6 (FR116, FR117, FR134, AD-8, AD-50, AD-52; story 20.2): the answer cache's lookup (`hit`, `miss`,
    # `not_cacheable:<rule>`, `read_failed`) and write (`stored`, `not_stored:<rule>`, `write_failed`). The lookup is
    # null on a turn that ended before the cache stage, the write whenever the lookup was not a miss, both on a message
    # that predates them. Nullable, so an image that predates the columns keeps inserting (AD-14)
    cache_lookup = models.CharField(max_length=48, null=True, blank=True)
    cache_write = models.CharField(max_length=48, null=True, blank=True)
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


class KnowledgeChunk(models.Model):
    """One section of `knowledge/` and its embedding (FR15, FR16, ADR 8). Only `ingest_knowledge` writes these rows."""

    # The chunk's id from the chunking: file stem and heading-path slug, stable while the headings are. Messages cite
    # it in `source_ids`, without a foreign key
    id = models.CharField(primary_key=True, max_length=255)
    # The knowledge file's name, such as cv-content.md
    file = models.CharField(max_length=255)
    # The heading path, joined by " › "
    title = models.TextField()
    language = models.CharField(max_length=8)
    # The site page for the section; empty when the file names none
    url = models.CharField(max_length=500, blank=True)
    text = models.TextField()
    # SHA-256 of the normalised title and text: a new hash, or a new model, re-embeds the chunk
    content_hash = models.CharField(max_length=64)
    embedding_model = models.CharField(max_length=128)
    embedding = VectorField(dimensions=settings.EMBEDDING_DIMENSIONS)
    # The tool keys from the file's front matter (AD-18, AD-30): the slug of the case the chunk belongs to, empty when
    # none, and the stack areas it describes. Database defaults too, so an image that predates the columns keeps
    # inserting (AD-14)
    case_slug = models.CharField(max_length=100, blank=True, default='', db_default='', db_index=True)
    stack_areas = models.JSONField(default=list, db_default=[], blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.id


class LeadStatus(models.TextChoices):
    """Where Nestor is with a lead, set by him in the admin (FR49, FR54)."""

    NEW = 'new'
    HANDLED = 'handled'
    SPAM = 'spam'


class LeadVisitorType(models.TextChoices):
    """Who the visitor said they are, as `create_contact_request` takes it (FR44)."""

    RECRUITER = 'recruiter'
    CLIENT = 'client'
    OTHER = 'other'


class Lead(models.Model):
    """A visitor's details, passed on with their consent (FR49, AD-33). Only the `django_leads` adapter creates one,
    for `create_contact_request`; `send_lead_emails` emails it to Nestor once and sets `emailed_at` (AD-35);
    `purge_texts` empties its name, company, email and message after 90 days, keeping the row (FR52, AD-9).

    The details are personal data: they live here and in Nestor's email only, never in a log line, a message record or
    an exception (NFR16). `__str__` is the id alone. The visitor key that counted it is never stored.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='leads')
    # The turn that created it: its message is saved only when the turn ends (AD-5), so this is a plain UUID, no key
    message_id = models.UUIDField()
    visitor_type = models.CharField(max_length=16, choices=LeadVisitorType.choices)
    name = models.CharField(max_length=100, blank=True)
    company = models.CharField(max_length=100, blank=True)
    email = models.CharField(max_length=254, blank=True)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=LeadStatus.choices, default=LeadStatus.NEW)
    created_at = models.DateTimeField(default=timezone.now)
    # When Nestor was emailed; null until the outbox sends it (AD-35)
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['conversation'], name='one_lead_per_conversation')]
        indexes = [
            # The duplicate check: the same email within a day
            models.Index(fields=['email', 'created_at'], name='lead_email_created'),
            # The outbox: unsent leads, oldest first
            models.Index(fields=['created_at'], name='lead_unsent', condition=models.Q(emailed_at__isnull=True)),
        ]

    def __str__(self):
        return str(self.id)


class PageEvent(models.Model):
    """A significant page event the visitor's browser reported with a chat request (FR62, AD-37): the catalog's id,
    the page it happened on and when. Only the `django_store` adapter creates one; the runner shows the last few in the
    history. `purge_texts` empties its page path after 90 days, keeping the row (AD-9); an emptied event leaves the
    history. It holds no text the browser wrote: the id is the catalog's and the path is validated by the API.
    """

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='page_events')
    event_id = models.CharField(max_length=64)
    # The site-relative path, as the API validated it; '' once purged
    page_path = models.CharField(max_length=200, blank=True)
    # When it happened, as the browser reported it, never later than the request it rode on
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['occurred_at']
        indexes = [models.Index(fields=['conversation', 'occurred_at'], name='page_event_history')]
        # A widget retrying a failed request sends the same events again: they are stored once
        constraints = [
            models.UniqueConstraint(fields=['conversation', 'event_id', 'occurred_at'], name='one_page_event_per_time')
        ]

    def __str__(self):
        return f'{self.occurred_at:%Y-%m-%d %H:%M:%S} {self.event_id}'
