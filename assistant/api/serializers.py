"""What a visitor may send to POST /api/chat/, checked before anything reaches the core (FR1)."""

import re

from django.conf import settings
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from assistant.core.catalog import ID_PATTERN
from assistant.core.memory import MEMORY_STATES

MAX_MESSAGE_LENGTH = 1000
PAGE_LANGUAGES = ('es', 'en')
MAX_PAGE_PATH_LENGTH = 200
MAX_PAGE_TITLE_LENGTH = 120
# Page events per request (AD-37): the widget buffers them between messages; more is a malformed request
MAX_EVENTS = 20
# FR98 (AD-45): the visitor fields whose lengths, together, are held to `VISITOR_TEXT_MAX_CHARS`
VISITOR_TEXT_FIELDS = ('message', 'page_title')
# A catalog id's shape: a lowercase slug of at most 64 characters. A well-formed id the catalog does not know reaches
# the runner, which drops it; anything else is refused here
EVENT_ID = ID_PATTERN
# A site-relative path under one of the site's languages: lowercase slug segments only, so no host, query, fragment,
# dot segment or encoded character
PAGE_PATH = re.compile(r'/(es|en)(/[a-z0-9-]+)*/?')
# C0 and C1 controls, DEL, the Unicode line and paragraph separators, and the invisible format characters (zero
# widths, directional marks, embeddings, overrides and isolates, the BOM): a title stays one visible line
CONTROL_CHARACTERS = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]')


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
        if isinstance(data, str) and CONTROL_CHARACTERS.search(data):
            self.fail('control')
        return super().run_validation(data)


def _page_path(value):
    if PAGE_PATH.fullmatch(value) is None:
        raise serializers.ValidationError('Enter a site-relative path such as /en/cases/wms/.')


def _event_id(value):
    if EVENT_ID.fullmatch(value) is None:
        raise serializers.ValidationError('Enter a catalog id: a lowercase slug of at most 64 characters.')


class StrictDateTimeField(serializers.DateTimeField):
    """A time sent as ISO 8601 text, with its offset. DRF's own field also takes a number or a naive time."""

    default_error_messages = {'offset': 'Enter a time with its offset, such as 2026-12-09T10:00:00Z.'}

    def to_internal_value(self, value):
        if not isinstance(value, str):
            self.fail('invalid', format='ISO 8601')
        try:
            parsed = parse_datetime(value)
        except ValueError:
            # Well formed but impossible, such as the 32nd of a month
            self.fail('invalid', format='ISO 8601')
        if parsed is not None and (parsed.tzinfo is None or parsed.utcoffset() is None):
            self.fail('offset')
        return super().to_internal_value(value)


class PageEventSerializer(serializers.Serializer):
    """One page event (FR62, AD-37): a catalog id, the page it happened on and when. Never text."""

    id = StrictCharField(trim_whitespace=False, validators=[_event_id])
    path = StrictCharField(trim_whitespace=False, max_length=MAX_PAGE_PATH_LENGTH, validators=[_page_path])
    at = StrictDateTimeField()


class ChatRequestSerializer(serializers.Serializer):
    """A chat request carries a `message` or, from Epic 15, a `trigger`: never both, never neither (AD-38). Whether the
    trigger is one the catalog knows as a trigger is the runner's to say, before it opens anything."""

    # Trimmed, then 1 to 1,000 characters. DRF's CharField also refuses NUL, which PostgreSQL cannot store. Absent on a
    # trigger turn
    message = serializers.CharField(max_length=MAX_MESSAGE_LENGTH, required=False)
    # Epic 15 (AD-38): a catalog id of kind `trigger` in place of the message, such as the first owl click on a page
    trigger = StrictCharField(required=False, trim_whitespace=False, validators=[_event_id])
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

    # Epic 15 (AD-37): the page events since the last request, as catalog ids; absent means none
    events = serializers.ListField(child=PageEventSerializer(), required=False, default=list, max_length=MAX_EVENTS)
    # Epic 16 (AD-43): the visitor's memory state as the widget keeps it; absent means not reported (None), and then
    # no offer is possible. A hint for the prompt, never consent: the server never turns memory on and never stores it
    memory = serializers.ChoiceField(choices=MEMORY_STATES, required=False)

    def validate(self, attrs):
        has_message, has_trigger = 'message' in attrs, 'trigger' in attrs
        if has_message == has_trigger:
            raise serializers.ValidationError(
                'Send a message or a trigger, not both.' if has_message else 'Send a message or a trigger.'
            )
        # A trigger turn is about the page the visitor is on, so it needs the page
        if has_trigger and not attrs['page_path']:
            raise serializers.ValidationError({'page_path': 'A trigger needs the page it happened on.'})
        # FR98 (AD-45): the visitor's text, all fields together, is capped too, before any stage reads it
        total = sum(len(attrs.get(name) or '') for name in VISITOR_TEXT_FIELDS)
        if total > settings.VISITOR_TEXT_MAX_CHARS:
            raise serializers.ValidationError(
                f'Ensure the message and the page title together have no more than {settings.VISITOR_TEXT_MAX_CHARS} '
                'characters.'
            )
        attrs.setdefault('message', '')
        attrs.setdefault('trigger', None)
        return attrs

    def validate_page_path(self, value):
        return value or None

    def validate_page_title(self, value):
        return value or None
