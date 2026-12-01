"""Conversations and messages, where Nestor labels visitors and flags bad answers (stories 1.6 and 4.2).

Only the labels can be changed: a conversation's `visitor_type`, and a message's `bad_answer` and `bad_answer_note`.
Every other field is read-only, and a save writes only the label columns (`update_fields`), so the admin can never
rewrite a question, an answer or a metric, nor bring back a text that `purge_texts` emptied while the page was open.
Nothing can be added or deleted: messages are written only by the runner, through the store.
"""

from django.contrib import admin

from assistant.persistence.models import Conversation, Message

CONVERSATION_LABELS = ('visitor_type',)
MESSAGE_LABELS = ('bad_answer', 'bad_answer_note')


def _read_only(model, labels):
    """Every field of `model` but its labels, in the model's order."""
    return tuple(field.name for field in model._meta.fields if field.name not in labels)


class NoAddNoDeleteMixin:
    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MessageInline(NoAddNoDeleteMixin, admin.TabularInline):
    model = Message
    fields = (
        'created_at',
        'reason',
        'question',
        'answer',
        'latency_ms',
        'cost_eur',
        'cut_off',
        *MESSAGE_LABELS,
    )
    readonly_fields = tuple(field for field in fields if field not in MESSAGE_LABELS)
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
    inlines = (MessageInline,)

    def save_model(self, request, obj, form, change):
        obj.save(update_fields=CONVERSATION_LABELS)

    def save_formset(self, request, form, formset, change):
        # Only changed messages come back; with no add and no delete, each one already exists
        for message in formset.save(commit=False):
            message.save(update_fields=MESSAGE_LABELS)


@admin.register(Message)
class MessageAdmin(NoAddNoDeleteMixin, admin.ModelAdmin):
    list_display = (
        'created_at',
        'conversation',
        'reason',
        'model_id',
        'latency_ms',
        'cost_eur',
        'cut_off',
        'bad_answer',
    )
    list_filter = (
        'bad_answer',
        'reason',
        'page_language',
        'cut_off',
        'prompt_version',
        'knowledge_degraded',
        'knowledge_degraded_kind',
    )
    list_select_related = ('conversation',)
    fields = (*_read_only(Message, MESSAGE_LABELS), *MESSAGE_LABELS)
    readonly_fields = _read_only(Message, MESSAGE_LABELS)

    def save_model(self, request, obj, form, change):
        obj.save(update_fields=MESSAGE_LABELS)
