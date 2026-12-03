"""What a visitor may send to POST /api/chat/, checked before anything reaches the core (FR1)."""

import re

from rest_framework import serializers

MAX_MESSAGE_LENGTH = 1000
PAGE_LANGUAGES = ('es', 'en')
MAX_PAGE_PATH_LENGTH = 200
MAX_PAGE_TITLE_LENGTH = 120
# A site-relative path under one of the site's languages: lowercase slug segments only, so no host, query, fragment,
# dot segment or encoded character
PAGE_PATH = re.compile(r'/(es|en)(/[a-z0-9-]+)*/?')
# C0 and C1 controls, DEL, the Unicode line and paragraph separators, and the invisible format characters (zero
# widths, directional marks, embeddings, overrides and isolates, the BOM): a title stays one visible line
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]')


class StringUUIDField(serializers.UUIDField):
    """A UUID sent as text. DRF's own field also takes an integer, which no client of this API sends."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail('invalid', value=data)
        return super().to_internal_value(data)


class StrictCharField(serializers.CharField):
    """Text sent as a JSON string. DRF's own field also turns a number or a boolean into text."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail('invalid')
        return super().to_internal_value(data)


class SingleLineField(StrictCharField):
    """A `StrictCharField` that refuses any control character, before trimming, so a line break at either end is
    refused too rather than trimmed away."""

    default_error_messages = {'control': 'Enter a single line without control characters.'}

    def run_validation(self, data=serializers.empty):
        if isinstance(data, str) and _CONTROL.search(data):
            self.fail('control')
        return super().run_validation(data)


def _page_path(value):
    if PAGE_PATH.fullmatch(value) is None:
        raise serializers.ValidationError('Enter a site-relative path such as /en/cases/wms/.')


class ChatRequestSerializer(serializers.Serializer):
    # Trimmed, then 1 to 1,000 characters. DRF's CharField also refuses NUL, which PostgreSQL cannot store
    message = serializers.CharField(max_length=MAX_MESSAGE_LENGTH)
    # Rendered verbatim into the system prompt, so only the two languages the site has
    page_language = serializers.ChoiceField(choices=PAGE_LANGUAGES)
    # Absent or null on a conversation's first message
    conversation_id = StringUUIDField(required=False, allow_null=True, default=None)
    # The page the visitor is reading, as the browser reports it; absent, null or "" means no page (None). Both reach
    # the system prompt as labels, so they are held to a strict shape; only the path is stored
    page_path = StrictCharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        default=None,
        trim_whitespace=False,
        max_length=MAX_PAGE_PATH_LENGTH,
        validators=[_page_path],
    )
    # Trimmed, then at most 120 characters
    page_title = SingleLineField(
        required=False, allow_null=True, allow_blank=True, default=None, max_length=MAX_PAGE_TITLE_LENGTH
    )

    def validate_page_path(self, value):
        return value or None

    def validate_page_title(self, value):
        return value or None
