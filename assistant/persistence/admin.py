"""A read-only view of conversations and messages, for browsing them locally (story 1.6).

Nothing can be added, changed or deleted here: messages are written only by the runner, through the store.
"""

from django.contrib import admin

from assistant.persistence.models import Conversation, Message


class ReadOnlyMixin:
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MessageInline(ReadOnlyMixin, admin.TabularInline):
    model = Message
    fields = ('created_at', 'reason', 'question', 'answer', 'latency_ms', 'cost_eur', 'cut_off')
    readonly_fields = fields
    show_change_link = True
    extra = 0


@admin.register(Conversation)
class ConversationAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ('id', 'created_at')
    inlines = (MessageInline,)


@admin.register(Message)
class MessageAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ('created_at', 'conversation', 'reason', 'model_id', 'latency_ms', 'cost_eur', 'cut_off')
    list_filter = ('reason', 'page_language', 'cut_off', 'prompt_version')
    list_select_related = ('conversation',)
