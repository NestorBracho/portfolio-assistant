"""What a visitor may send to POST /api/chat/, checked before anything reaches the core (FR1)."""

from rest_framework import serializers

MAX_MESSAGE_LENGTH = 1000
PAGE_LANGUAGES = ('es', 'en')


class StringUUIDField(serializers.UUIDField):
    """A UUID sent as text. DRF's own field also takes an integer, which no client of this API sends."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail('invalid', value=data)
        return super().to_internal_value(data)


class ChatRequestSerializer(serializers.Serializer):
    # Trimmed, then 1 to 1,000 characters. DRF's CharField also refuses NUL, which PostgreSQL cannot store
    message = serializers.CharField(max_length=MAX_MESSAGE_LENGTH)
    # Rendered verbatim into the system prompt, so only the two languages the site has
    page_language = serializers.ChoiceField(choices=PAGE_LANGUAGES)
    # Absent or null on a conversation's first message
    conversation_id = StringUUIDField(required=False, allow_null=True, default=None)
