"""Conversations, messages and leads, where Nestor labels visitors, flags bad answers (stories 1.6 and 4.2) and
follows up leads (story 13.2, FR54, AD-36).

Only the labels can be changed: a conversation's `visitor_type`, a message's `bad_answer` and `bad_answer_note`, and a
lead's `status`. Every other field is read-only, and a save writes only those columns (`update_fields`), so the admin
can never rewrite a question, an answer, a metric or a lead's details, nor bring back a text or a lead's details that
`purge_texts` emptied while the page was open. Nothing can be added or deleted: messages are written only by the
runner, through the store, and leads only by the `django_leads` adapter.

A message shows the tools its turn called and their outcomes, from `tool_calls`, which holds no lead's details
(AD-34), and the cost of the turn's model calls, `cost_eur`, fixed when it was saved (AD-15). From phase 5 the message
list shows the guardrail's deciding check and filters by it, beside the reasons `injection`, `off_topic` and
`withheld` (FR109, AD-45). From phase 6 a message's page also shows, read-only like every metric, the answering
model's cache tokens written and read and the cost by component (answering, classifier, embedding) (FR114, FR134), and
the classifier's label of the question, `simple` or `complex` (FR124).
"""

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from assistant.persistence.models import Conversation, Lead, Message

CONVERSATION_LABELS = ('visitor_type',)
MESSAGE_LABELS = ('bad_answer', 'bad_answer_note')
LEAD_LABELS = ('status',)


def _read_only(model, labels):
    """Every field of `model` but its labels, in the model's order."""
    return tuple(field.name for field in model._meta.fields if field.name not in labels)


def _change_url(model, pk):
    return reverse(f'admin:persistence_{model._meta.model_name}_change', args=(pk,))


class NoAddNoDeleteMixin:
    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class TurnDisplayMixin:
    """How a message shows its tools and its cost, on its own page and in its conversation's."""

    @admin.display(description='tools')
    def tools(self, message):
        """One line per tool call, in call order: its name and outcome, and a link to the lead it created."""
        calls = message.tool_calls or ()
        if not calls:
            return '-'
        lines = []
        for call in calls:
            lead_id = call.get('lead_id')
            if lead_id:
                lead = format_html(' (<a href="{}">lead</a>)', _change_url(Lead, lead_id))
            else:
                lead = ''
            lines.append((call.get('name', '?'), call.get('outcome', '?'), lead))
        return format_html_join(mark_safe('<br>'), '{}: {}{}', lines)

    @admin.display(description="cost of the turn's model calls", ordering='cost_eur')
    def model_cost(self, message):
        return '-' if message.cost_eur is None else f'{message.cost_eur} EUR'


class MessageInline(NoAddNoDeleteMixin, TurnDisplayMixin, admin.TabularInline):
    model = Message
    fields = (
        'created_at',
        'reason',
        'question',
        'answer',
        'tools',
        'latency_ms',
        'model_cost',
        'cut_off',
        *MESSAGE_LABELS,
    )
    readonly_fields = tuple(field for field in fields if field not in MESSAGE_LABELS)
    show_change_link = True
    can_delete = False
    extra = 0


class LeadInline(NoAddNoDeleteMixin, admin.TabularInline):
    """The conversation's lead, if it has one, read-only here: its status is changed on its own page."""

    model = Lead
    fields = ('created_at', 'visitor_type', 'status', 'emailed_at')
    readonly_fields = fields
    show_change_link = True
    can_delete = False
    extra = 0


@admin.register(Conversation)
class ConversationAdmin(NoAddNoDeleteMixin, admin.ModelAdmin):
    list_display = ('id', 'created_at', 'visitor_type')
    # Oldest first, as the runbook asks: the purge empties the oldest texts first
    ordering = ('created_at',)
    date_hierarchy = 'created_at'
    list_editable = CONVERSATION_LABELS
    list_filter = ('visitor_type',)
    fields = ('id', 'created_at', *CONVERSATION_LABELS)
    readonly_fields = _read_only(Conversation, CONVERSATION_LABELS)
    inlines = (LeadInline, MessageInline)

    def save_model(self, request, obj, form, change):
        obj.save(update_fields=CONVERSATION_LABELS)

    def save_formset(self, request, form, formset, change):
        # Only changed rows come back; with no add and no delete, each one already exists. The lead inline has no
        # editable field, so only messages ever come back, and only their labels are written. Every formset is still
        # saved with commit=False, which records what changed for the admin's history message
        changed = formset.save(commit=False)
        if formset.model is Message:
            for message in changed:
                message.save(update_fields=MESSAGE_LABELS)


@admin.register(Message)
class MessageAdmin(NoAddNoDeleteMixin, TurnDisplayMixin, admin.ModelAdmin):
    list_display = (
        'created_at',
        'conversation',
        'reason',
        'guard_check',
        'model_id',
        'route',
        'tools',
        'latency_ms',
        'model_cost',
        'cut_off',
        'bad_answer',
    )
    list_filter = (
        'bad_answer',
        'reason',
        'guard_check',
        # Phase 6 (FR134): by the model that answered and why the router chose it
        'model_id',
        'route',
        # Story 20.2 (FR134): by the answer cache's lookup and write, and the embedding cache's outcome
        'cache_lookup',
        'cache_write',
        'embedding_cache',
        'page_language',
        'cut_off',
        'prompt_version',
        'knowledge_degraded',
        'knowledge_degraded_kind',
    )
    list_select_related = ('conversation',)
    fields = ('tools', 'model_cost', *_read_only(Message, MESSAGE_LABELS), *MESSAGE_LABELS)
    readonly_fields = ('tools', 'model_cost', *_read_only(Message, MESSAGE_LABELS))

    def save_model(self, request, obj, form, change):
        obj.save(update_fields=MESSAGE_LABELS)


@admin.register(Lead)
class LeadAdmin(NoAddNoDeleteMixin, admin.ModelAdmin):
    """Leads newest first, filtered by status and visitor type, each linked to its conversation (FR54).

    The details are shown to Nestor here and nowhere else in the system (NFR16); only the status can be changed.
    """

    list_display = ('created_at', 'status', 'visitor_type', 'name', 'company', 'conversation_link', 'emailed_at')
    list_display_links = ('created_at',)
    list_editable = LEAD_LABELS
    list_filter = ('status', 'visitor_type')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    list_select_related = ('conversation',)
    fields = (
        'id',
        'created_at',
        'conversation_link',
        'message_id',
        'visitor_type',
        'name',
        'company',
        'email',
        'message',
        'emailed_at',
        *LEAD_LABELS,
    )
    readonly_fields = ('conversation_link', *_read_only(Lead, LEAD_LABELS))

    @admin.display(description='conversation', ordering='conversation__created_at')
    def conversation_link(self, lead):
        return format_html('<a href="{}">{}</a>', _change_url(Conversation, lead.conversation_id), lead.conversation_id)

    def save_model(self, request, obj, form, change):
        obj.save(update_fields=LEAD_LABELS)
