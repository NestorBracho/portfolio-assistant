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
# Story 16.7 (FR88, AD-44): the heading of the part of the page the visitor is reading, one line capped like the title.
# The fragment's cap is the setting `FRAGMENT_MAX_CHARS`, read when a request is validated
MAX_SECTION_LENGTH = MAX_PAGE_TITLE_LENGTH
# Page events per request (AD-37): the widget buffers them between messages; more is a malformed request
MAX_EVENTS = 20
# FR98 (AD-45): the visitor fields whose lengths, together, are held to `VISITOR_TEXT_MAX_CHARS`
VISITOR_TEXT_FIELDS = ('message', 'page_title', 'section', 'fragment')
# A catalog id's shape: a lowercase slug of at most 64 characters. A well-formed id the catalog does not know reaches
# the runner, which drops it; anything else is refused here
EVENT_ID = ID_PATTERN
# A site-relative path under one of the site's languages: lowercase slug segments only, so no host, query, fragment,
# dot segment or encoded character
PAGE_PATH = re.compile(r'/(es|en)(/[a-z0-9-]+)*/?')
# C0 and C1 controls, DEL, the Unicode line and paragraph separators, and the invisible format characters (zero
# widths, directional marks, embeddings, overrides and isolates, the BOM): a title stays one visible line
CONTROL_CHARACTERS = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]')
# The same characters but the tab and the line breaks (`\t`, `\n`, `\r`): text selected on a page may span lines
FRAGMENT_CONTROL_CHARACTERS = re.compile(
    r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]'
)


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


class FragmentField(StrictCharField):
    """Text the visitor selected on the page (story 16.7, FR88, AD-44): trimmed, then at most `FRAGMENT_MAX_CHARS`
    characters, read from settings when a request is validated. It may span lines and hold tabs, but no other control
    or invisible format character, checked before trimming as `SingleLineField` does."""

    default_error_messages = {
        'control': 'Enter text without control characters other than line breaks and tabs.',
        'fragment_length': 'Ensure this field has no more than {max_length} characters.',
    }

    def run_validation(self, data=serializers.empty):
        if isinstance(data, str) and FRAGMENT_CONTROL_CHARACTERS.search(data):
            self.fail('control')
        return super().run_validation(data)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if len(value) > settings.FRAGMENT_MAX_CHARS:
            self.fail('fragment_length', max_length=settings.FRAGMENT_MAX_CHARS)
        return value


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
    # Story 16.7 (FR88, AD-44): what the visitor is reading, for a question about it. The heading of the section, one
    # line trimmed to at most 120 characters, and the text they selected, trimmed to at most `FRAGMENT_MAX_CHARS`.
    # Absent, null or blank means not given (None). Both are visitor data: the input guardrail reads them, the prompt
    # shows them escaped inside labels, and neither is ever stored. Never sent with a trigger (AD-38)
    section = SingleLineField(
        required=False, allow_null=True, allow_blank=True, default=None, max_length=MAX_SECTION_LENGTH
    )
    fragment = FragmentField(required=False, allow_null=True, allow_blank=True, default=None)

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
        # A trigger turn reads only the page it happened on: reading context rides on a question (AD-38, AD-45)
        if has_trigger:
            refused = {
                name: 'A trigger cannot carry reading context.' for name in ('section', 'fragment') if attrs.get(name)
            }
            if refused:
                raise serializers.ValidationError(refused)
        # FR98 (AD-45): the visitor's text, all fields together, is capped too, before any stage reads it
        total = sum(len(attrs.get(name) or '') for name in VISITOR_TEXT_FIELDS)
        if total > settings.VISITOR_TEXT_MAX_CHARS:
            raise serializers.ValidationError(
                f"Ensure the visitor's fields together have no more than {settings.VISITOR_TEXT_MAX_CHARS} characters."
            )
        attrs.setdefault('message', '')
        attrs.setdefault('trigger', None)
        return attrs

    def validate_page_path(self, value):
        return value or None

    def validate_page_title(self, value):
        return value or None

    def validate_section(self, value):
        return value or None

    def validate_fragment(self, value):
        return value or None
