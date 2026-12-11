"""The tools Clio may call: their specs, their pure validators and the functions that run them (FR40-FR44, FR46, FR72,
FR74, FR81-FR83; AD-29, AD-30, AD-33, AD-40, AD-41, AD-43).

A `ToolSpec` is the part of a tool that needs no port: its name, its input schema (no field beyond those listed), a
pure validator, and the names of the arguments a turn may keep (AD-34). A `Tool` pairs a spec with the function that
runs it through ports, given the arguments and, for a tool that needs the turn, its `ToolContext`. The description the
model reads is not here: it lives in `assistant/prompts/tools/`, under the
prompt's version, and `definitions` joins it to the spec at wiring time.

`execute` runs one call the model asked for: an unknown name or arguments the validator refuses come back as a
readable error with outcome `invalid`, and the port is never called; a key the index does not know is `invalid` too,
and its error lists the known ones; any other exception from the run is outcome `failed`, with a generic message, and
is logged by its kind only. A tool's own failure never raises (AD-5). Standard library only (AD-1).

`navigate_to` (Epic 15, AD-41) is a client tool: it writes nothing and returns the page the visitor is taken to, which
`generate` puts on an answered turn. Its pages are built from the index's URLs and a fixed list, per language.

`forget_conversation` (Epic 15, AD-40) is a client tool too: it takes no arguments and empties the text of the turn's
own conversation through `ConversationStore.forget`, which `generate` marks on the turn so the API says so and the
turn's own message is saved emptied. It needs the turn's context, and never touches a lead.

`offer_memory` (Epic 16, AD-43) is a client tool too, with no arguments: it writes nothing and turns nothing on. It lets
Clio offer, in her voice, to remember the visitor; the widget then shows a confirm button, and the visitor's click is
the consent. It is refused inside the tool loop, with outcome `refused` and a text the model reads, when the request
says memory is `on` or `declined`, or when the conversation already holds an offer and the current question does not
ask to be remembered. `generate` marks an accepted call on an answered turn.

`create_contact_request` is the one tool that writes (AD-29): it saves a lead through `LeadStore`. Its arguments are a
visitor's personal data, so none of them is ever recorded, logged or quoted in an error; its record keeps the lead's
id alone (AD-34, NFR16).
"""

import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from urllib.parse import urlsplit
from uuid import UUID

from assistant.core import slots
from assistant.core.chunking import CASE_SLUG, CASE_SLUG_MAX_CHARS, LANGUAGES, STACK_AREAS
from assistant.core.markup import escape
from assistant.core.memory import MEMORY_DECLINED, MEMORY_ON
from assistant.core.ports import (
    Calendar,
    Clock,
    ConversationStore,
    KnowledgeLookup,
    LeadCreation,
    LeadOutcome,
    LeadRefusal,
    LeadRequest,
    LeadStore,
    Lookup,
    Section,
    ToolDefinition,
    ToolOutput,
    ToolUse,
)
from assistant.core.slots import Slot, SlotPolicy
from assistant.core.turn import ToolCallRecord

logger = logging.getLogger(__name__)

GET_CASE_STUDY = 'get_case_study'
GET_STACK = 'get_stack'
GET_AVAILABLE_SLOTS = 'get_available_slots'
CREATE_CONTACT_REQUEST = 'create_contact_request'
NAVIGATE_TO = 'navigate_to'
FORGET_CONVERSATION = 'forget_conversation'
OFFER_MEMORY = 'offer_memory'
# What a turn keeps of a recorded argument or an unknown tool's name: never more than this many characters (AD-34)
RECORDED_CHARS = 64
SLUG_MAX_CHARS = CASE_SLUG_MAX_CHARS

FAILED_MESSAGE = (
    'The lookup failed, so this tool returned nothing. Answer from what you already have, and point the visitor to '
    'the contact form for anything it does not cover.'
)
LEAD_FAILED_MESSAGE = (
    'The request could not be saved, so nothing was passed on. Tell the visitor so, and point them to the contact '
    'form instead.'
)
NO_BOOKING_MESSAGE = (
    'Booking a call is not available right now, so there are no slots to show. Point the visitor to the contact form '
    'instead.'
)


class Outcome(StrEnum):
    """How a tool call ended (AD-29)."""

    OK = 'ok'
    INVALID = 'invalid'
    FAILED = 'failed'
    REFUSED = 'refused'


class InvalidArguments(ValueError):
    """The arguments of a call cannot be used; the message is written for the model to read and correct."""


@dataclass(frozen=True)
class ToolSpec:
    """A tool without its ports: its name, its JSON input schema, a pure validator that returns the arguments it
    accepts or raises `InvalidArguments`, and the argument names a turn may record."""

    name: str
    input_schema: Mapping
    validate: Callable[[object], Mapping[str, str]]
    recorded: tuple[str, ...] = ()


@dataclass(frozen=True)
class Result:
    """What a tool returned: the text the model reads, the sections it carries, the call's outcome (`ok` unless the
    tool refused) and the id of the lead it created, if any."""

    content: str
    sections: tuple[Section, ...] = ()
    outcome: Outcome = Outcome.OK
    lead_id: str | None = None
    # The site path the visitor is taken to, for `navigate_to` alone (AD-41)
    navigation: str | None = None
    # Whether the conversation's text was emptied, for `forget_conversation` alone (AD-40)
    forgotten: bool = False
    # Whether Clio may show the offer to remember the visitor, for `offer_memory` alone (AD-43)
    memory_offer: bool = False


@dataclass(frozen=True)
class ToolContext:
    """The turn a call belongs to, for a tool that needs it (the lead tool, AD-33): its conversation, its message id
    and its visitor key (None when the turn has none). From Epic 16 (AD-43), for `offer_memory`: the visitor's memory
    state as the request said it, whether the conversation already holds an offer, and whether the current question
    asks to be remembered. The MCP server's calls have no context."""

    conversation_id: UUID
    message_id: UUID
    visitor_key: str | None = None
    # None when the request did not report it: no offer is possible (AD-43)
    memory: str | None = None
    memory_offered: bool = False
    remember_requested: bool = False

    def __repr__(self) -> str:
        # The visitor key is never printed
        return f'ToolContext(conversation_id={self.conversation_id!s}, message_id={self.message_id!s})'


class NoContext(RuntimeError):
    """A tool that needs the turn was called without one; it fails, and the model reads the tool's failure."""


@dataclass(frozen=True)
class Tool:
    """A spec and the function that runs its validated arguments through ports, with the turn's context when the
    call has one."""

    spec: ToolSpec
    run: Callable[[Mapping[str, str], ToolContext | None], Result]

    @property
    def name(self) -> str:
        return self.spec.name


@dataclass(frozen=True)
class Executed:
    """One call's result for the model, its record for the turn, and the sections it returned."""

    output: ToolOutput
    record: ToolCallRecord
    sections: tuple[Section, ...] = ()
    navigation: str | None = None
    forgotten: bool = False
    memory_offer: bool = False


def _object_schema(properties: Mapping, required: tuple[str, ...]) -> Mapping:
    return MappingProxyType(
        {'type': 'object', 'properties': dict(properties), 'required': list(required), 'additionalProperties': False}
    )


_LANGUAGE_SCHEMA = {'type': 'string', 'enum': list(LANGUAGES)}


def _validator(key: str, check: Callable[[str], str | None]):
    """A validator for `{key, language?}`: `check` returns why a value of `key` is refused, or None."""
    allowed = {key, 'language'}

    def validate(arguments: object) -> Mapping[str, str]:
        if not isinstance(arguments, Mapping):
            raise InvalidArguments(f'The arguments must be an object with "{key}" and, optionally, "language".')
        extra = sorted(str(name) for name in arguments if name not in allowed)
        if extra:
            raise InvalidArguments(
                f'Unexpected argument {", ".join(extra)}: this tool takes only "{key}" and, optionally, "language".'
            )
        value = arguments.get(key)
        if not isinstance(value, str):
            raise InvalidArguments(f'"{key}" is required and must be a string.')
        problem = check(value)
        if problem is not None:
            raise InvalidArguments(problem)
        # A null language is read as none given: both languages
        language = arguments.get('language')
        if language is not None and language not in LANGUAGES:
            raise InvalidArguments(f'"language" must be one of {", ".join(LANGUAGES)}, or left out for both.')
        return {key: value} if language is None else {key: value, 'language': language}

    return validate


def _check_slug(value: str) -> str | None:
    if len(value) > SLUG_MAX_CHARS or not CASE_SLUG.match(value):
        return '"slug" must be a case slug: lowercase letters and digits in words joined by "-".'
    return None


def _check_area(value: str) -> str | None:
    if value not in STACK_AREAS:
        return f'"area" must be one of {", ".join(STACK_AREAS)}.'
    return None


CASE_STUDY_SPEC = ToolSpec(
    name=GET_CASE_STUDY,
    input_schema=_object_schema(
        {
            'slug': {'type': 'string', 'pattern': CASE_SLUG.pattern, 'maxLength': SLUG_MAX_CHARS},
            'language': _LANGUAGE_SCHEMA,
        },
        ('slug',),
    ),
    validate=_validator('slug', _check_slug),
    recorded=('slug', 'language'),
)

STACK_SPEC = ToolSpec(
    name=GET_STACK,
    input_schema=_object_schema(
        {'area': {'type': 'string', 'enum': list(STACK_AREAS)}, 'language': _LANGUAGE_SCHEMA}, ('area',)
    ),
    validate=_validator('area', _check_area),
    recorded=('area', 'language'),
)


def _validate_no_arguments(arguments: object) -> Mapping[str, str]:
    if arguments is None:
        return {}
    if not isinstance(arguments, Mapping):
        raise InvalidArguments('This tool takes no arguments: call it with an empty object.')
    if arguments:
        extra = ', '.join(sorted(str(name) for name in arguments))
        raise InvalidArguments(f'Unexpected argument {extra}: this tool takes no arguments.')
    return {}


SLOTS_SPEC = ToolSpec(
    name=GET_AVAILABLE_SLOTS,
    input_schema=_object_schema({}, ()),
    validate=_validate_no_arguments,
)

# The lead's arguments (FR44, FR46). The bounds are generous for a name, a company and a short message, and an
# email's length is RFC 5321's
LEAD_NAME_MAX_CHARS = 100
LEAD_COMPANY_MAX_CHARS = 100
LEAD_EMAIL_MAX_CHARS = 254
LEAD_MESSAGE_MAX_CHARS = 1000
VISITOR_TYPES = ('recruiter', 'client', 'other')
_LEAD_FIELDS = ('name', 'email', 'message', 'visitor_type', 'company')
_LEAD_REQUIRED = ('name', 'email', 'message', 'visitor_type')
# A syntactically valid address, as a form would check it: a dot-atom local part, and a domain of letter-digit-hyphen
# labels with a top-level label of letters. Not every address RFC 5322 allows, and no check that it exists
_EMAIL = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r'@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}'
)


def _has_control(value: str, *, newlines: bool) -> bool:
    """Whether `value` holds a control or format character (Unicode category C), a newline allowed when `newlines`."""
    return any(unicodedata.category(char).startswith('C') and not (newlines and char == '\n') for char in value)


def _lead_text(arguments: Mapping, key: str, limit: int, *, required: bool, newlines: bool = False) -> str:
    """One text argument of the lead, trimmed. Errors name the argument and the rule, never its value (NFR16)."""
    value = arguments.get(key)
    if value is None and not required:
        return ''
    if not isinstance(value, str):
        raise InvalidArguments(f'"{key}" must be a string.')
    value = value.replace('\r\n', '\n').strip()
    if required and not value:
        raise InvalidArguments(f'"{key}" is required: ask the visitor for it.')
    if len(value) > limit:
        raise InvalidArguments(f'"{key}" is too long: at most {limit} characters.')
    if _has_control(value, newlines=newlines):
        raise InvalidArguments(f'"{key}" holds a control character.')
    return value


def _validate_lead(arguments: object) -> Mapping[str, str]:
    """The lead's arguments, checked in the server whatever the model wrote (FR46)."""
    if not isinstance(arguments, Mapping):
        required = ', '.join(_LEAD_REQUIRED)
        raise InvalidArguments(f'The arguments must be an object with {required} and, optionally, company.')
    # Names only: an unexpected key could itself be text the visitor typed, so it is never echoed
    if any(name not in _LEAD_FIELDS for name in arguments):
        raise InvalidArguments(f'Unexpected argument: this tool takes only {", ".join(_LEAD_FIELDS)}.')
    missing = [name for name in _LEAD_REQUIRED if arguments.get(name) is None]
    if missing:
        raise InvalidArguments(f'Missing {", ".join(missing)}: ask the visitor for it before calling this tool.')
    visitor_type = arguments.get('visitor_type')
    if visitor_type not in VISITOR_TYPES:
        raise InvalidArguments(f'"visitor_type" must be one of {", ".join(VISITOR_TYPES)}.')
    name = _lead_text(arguments, 'name', LEAD_NAME_MAX_CHARS, required=True)
    email = _lead_text(arguments, 'email', LEAD_EMAIL_MAX_CHARS, required=True)
    if not _EMAIL.fullmatch(email):
        raise InvalidArguments('"email" is not a valid email address: ask the visitor to check it.')
    message = _lead_text(arguments, 'message', LEAD_MESSAGE_MAX_CHARS, required=True, newlines=True)
    company = _lead_text(arguments, 'company', LEAD_COMPANY_MAX_CHARS, required=False)
    return {'name': name, 'email': email, 'message': message, 'visitor_type': visitor_type, 'company': company}


LEAD_SPEC = ToolSpec(
    name=CREATE_CONTACT_REQUEST,
    input_schema=_object_schema(
        {
            'name': {'type': 'string', 'minLength': 1, 'maxLength': LEAD_NAME_MAX_CHARS},
            'email': {'type': 'string', 'format': 'email', 'maxLength': LEAD_EMAIL_MAX_CHARS},
            'message': {'type': 'string', 'minLength': 1, 'maxLength': LEAD_MESSAGE_MAX_CHARS},
            'visitor_type': {'type': 'string', 'enum': list(VISITOR_TYPES)},
            'company': {'type': 'string', 'maxLength': LEAD_COMPANY_MAX_CHARS},
        },
        _LEAD_REQUIRED,
    ),
    validate=_validate_lead,
    # Personal data: no argument is ever recorded (AD-34)
    recorded=(),
)

# Navigation (FR74, AD-41). A site path is a language, then slug segments: letters of either case, digits, `_` and
# `-`, as the blog's post slugs may be (`persistence/blog_feed`), so no host, query, fragment, dot segment or encoded
# character can pass
SITE_PATH = re.compile(r'/(es|en)(/[A-Za-z0-9_-]+)*/?')
# An invalid call lists at most this many of the language's pages, the fixed ones first, so a refusal's cost does not
# grow with the index
LISTED_PAGES = 30
SITE_PATH_MAX_CHARS = 200
# A fixed path written with `{lang}` stands for the same page in each language
LANGUAGE_SLOT = '{lang}'
_NAVIGATION_FIELDS = ('path', 'language')


def _validate_navigation(arguments: object) -> Mapping[str, str]:
    """`{path, language}`, both required: the shape only. Whether the path is a page of the site is the run's."""
    if not isinstance(arguments, Mapping):
        raise InvalidArguments('The arguments must be an object with "path" and "language".')
    extra = sorted(str(name) for name in arguments if name not in _NAVIGATION_FIELDS)
    if extra:
        raise InvalidArguments(f'Unexpected argument {", ".join(extra)}: this tool takes only "path" and "language".')
    language = arguments.get('language')
    if language not in LANGUAGES:
        raise InvalidArguments(f'"language" is required: the language of your answer, one of {", ".join(LANGUAGES)}.')
    path = arguments.get('path')
    if not isinstance(path, str):
        raise InvalidArguments('"path" is required and must be a string.')
    if len(path) > SITE_PATH_MAX_CHARS or not SITE_PATH.fullmatch(path):
        raise InvalidArguments('"path" must be a path of this site, such as /en/cases/: no host, query or fragment.')
    return {'path': path, 'language': language}


NAVIGATE_SPEC = ToolSpec(
    name=NAVIGATE_TO,
    input_schema=_object_schema(
        {
            'path': {'type': 'string', 'pattern': f'^{SITE_PATH.pattern}$', 'maxLength': SITE_PATH_MAX_CHARS},
            'language': _LANGUAGE_SCHEMA,
        },
        _NAVIGATION_FIELDS,
    ),
    validate=_validate_navigation,
    recorded=_NAVIGATION_FIELDS,
)

# Forgetting (FR72, AD-40): no arguments, so nothing the model writes reaches the store
FORGET_SPEC = ToolSpec(
    name=FORGET_CONVERSATION,
    input_schema=_object_schema({}, ()),
    validate=_validate_no_arguments,
)

# Offering to remember (FR81-FR83, AD-43): no arguments, so whether the visitor asked is the server's to read
OFFER_MEMORY_SPEC = ToolSpec(
    name=OFFER_MEMORY,
    input_schema=_object_schema({}, ()),
    validate=_validate_no_arguments,
)

SPECS: Mapping[str, ToolSpec] = MappingProxyType(
    {
        spec.name: spec
        for spec in (
            CASE_STUDY_SPEC,
            STACK_SPEC,
            SLOTS_SPEC,
            LEAD_SPEC,
            NAVIGATE_SPEC,
            FORGET_SPEC,
            OFFER_MEMORY_SPEC,
        )
    }
)


def render(lookup: Lookup) -> str:
    """The sections as the model reads them, like retrieval's: `<section id="…" title="…" url="…">text</section>`,
    the URL left out when there is none, separated by blank lines."""
    blocks = []
    for found in lookup.sections:
        section = found.section
        url = '' if section.url is None else f' url="{escape(section.url)}"'
        blocks.append(
            f'<section id="{escape(section.id)}" title="{escape(section.title)}"{url}>\n{found.text}\n</section>'
        )
    return '\n\n'.join(blocks)


def _sections_result(lookup: Lookup, what: str) -> Result:
    if not lookup.sections:
        known = ', '.join(lookup.known) if lookup.known else 'none'
        raise InvalidArguments(f'No published {what}. Known: {known}.')
    return Result(content=render(lookup), sections=tuple(found.section for found in lookup.sections))


def get_case_study(lookup: KnowledgeLookup) -> Tool:
    """`get_case_study(slug, language?)`: every indexed section of one published case."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        slug = arguments['slug']
        return _sections_result(lookup.case_study(slug, arguments.get('language')), f'case has the slug "{slug}"')

    return Tool(CASE_STUDY_SPEC, run)


def get_stack(lookup: KnowledgeLookup) -> Tool:
    """`get_stack(area, language?)`: every indexed section about one area of Nestor's stack."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        area = arguments['area']
        return _sections_result(lookup.stack(area, arguments.get('language')), f'section covers the area "{area}"')

    return Tool(STACK_SPEC, run)


WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def _slot_line(slot: Slot) -> str:
    """`- Friday 2026-12-04 09:00-09:30 (UTC+01:00)`, in English whatever the locale: the model translates."""
    offset = slot.start.strftime('%z')
    day = WEEKDAYS[slot.start.weekday()]
    return f'- {day} {slot.start:%Y-%m-%d %H:%M}-{slot.end:%H:%M} (UTC{offset[:3]}:{offset[3:]})'


def slots_text(offered: tuple[Slot, ...], policy: SlotPolicy, booking_url: str) -> str:
    """What `get_available_slots` returns to the model: the slots with their zone, and the booking page."""
    if not booking_url:
        return NO_BOOKING_MESSAGE
    if not offered:
        return (
            "No free slots could be read from Nestor's calendar right now. The visitor can choose a time on his "
            f'booking page, which shows the times that are free: {booking_url}'
        )
    lines = '\n'.join(_slot_line(slot) for slot in offered)
    return (
        f"Free slots in Nestor's calendar, in the time zone {policy.zone}, {policy.slot_minutes} minutes each:\n"
        f'{lines}\n'
        f'The visitor books one of them, or another free time, on his booking page, which confirms it: {booking_url}'
    )


def get_available_slots(calendar: Calendar, clock: Clock, policy: SlotPolicy, booking_url: str) -> Tool:
    """`get_available_slots()`: a few free slots of the coming days and the booking page (FR43, AD-32). The calendar
    is read only when there is a booking page to send the visitor to. Whatever the calendar does, the result is the
    booking page, with slots when there are any: a calendar failure never ends in an error the model reads."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        if not booking_url:
            return Result(content=NO_BOOKING_MESSAGE)
        now = clock.now()
        try:
            periods = calendar.free_periods(slots.query(policy, now))
        except Exception as error:  # The calendar's failure leaves the booking page (AD-32)
            logger.warning(
                'calendar failed',
                extra={'event': 'calendar_failed', 'tool': GET_AVAILABLE_SLOTS, 'error_kind': type(error).__name__},
            )
            periods = ()
        return Result(content=slots_text(slots.compute_slots(periods, policy, now), policy, booking_url))

    return Tool(SLOTS_SPEC, run)


LEAD_CREATED_MESSAGE = (
    'The request was created: Nestor receives the details by email and replies to the visitor himself. Tell the '
    'visitor it was passed on. Promise no reply time and no date.'
)
LEAD_DUPLICATE_MESSAGE = (
    'A request with this email was already passed on to Nestor today, so nothing changed and nothing more is sent. '
    'Tell the visitor Nestor already has their details.'
)
LEAD_REFUSED_MESSAGES = {
    LeadRefusal.CONVERSATION: (
        'This conversation already passed a request on to Nestor, so no other one is sent. Tell the visitor he already '
        'has it; for anything to add, point them to the contact form.'
    ),
    LeadRefusal.LIMIT: (
        'No more requests can be passed on today, so nothing was sent. Tell the visitor so, without saying why, and '
        'point them to the contact form.'
    ),
    LeadRefusal.UNAVAILABLE: (
        'Requests cannot be passed on right now, so nothing was sent. Tell the visitor so, and point them to the '
        'contact form.'
    ),
}


def lead_result(creation: LeadCreation) -> Result:
    """What `create_contact_request` returns to the model for the store's answer: created and duplicate are `ok`, a
    refusal is `refused`; only a created lead carries its id."""
    if creation.outcome is LeadOutcome.CREATED:
        return Result(content=LEAD_CREATED_MESSAGE, lead_id=None if creation.lead_id is None else str(creation.lead_id))
    if creation.outcome is LeadOutcome.DUPLICATE:
        return Result(content=LEAD_DUPLICATE_MESSAGE)
    refusal = LeadRefusal.UNAVAILABLE if creation.refusal is None else creation.refusal
    return Result(content=LEAD_REFUSED_MESSAGES[refusal], outcome=Outcome.REFUSED)


def create_contact_request(leads: LeadStore) -> Tool:
    """`create_contact_request(name, email, message, visitor_type, company?)`: saves the lead, unsent, for the outbox
    to email to Nestor (FR44, AD-33, AD-35). The prompt and the description make Clio call it only after the visitor's
    explicit consent; the store's limits hold whatever she does."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        if context is None:
            raise NoContext('a lead needs the turn that asks for it')
        request = LeadRequest(
            conversation_id=context.conversation_id,
            message_id=context.message_id,
            visitor_key=context.visitor_key,
            visitor_type=arguments['visitor_type'],
            name=arguments['name'],
            email=arguments['email'],
            message=arguments['message'],
            company=arguments.get('company', ''),
        )
        return lead_result(leads.create(request))

    return Tool(LEAD_SPEC, run)


NAVIGATED_MESSAGE = (
    'The visitor will be taken to {path} once your answer shows, with the chat still open. Say in a few words where '
    'you are taking them.'
)


def _path_key(path: str) -> str:
    """The same page with or without its trailing slash: `/es/cases/` and `/es/cases` are one key, `/es/` is `/es`."""
    return path.rstrip('/') or path


def _path_language(path: str) -> str:
    return path.split('/')[1]


def expand_fixed_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """The fixed paths with each `{lang}` written once per language, in order and without repeats. A path that is not
    a site path raises ValueError, naming it: the setting is wrong, and the wiring stops."""
    expanded: dict[str, None] = {}
    for path in paths:
        for written in (
            [path.replace(LANGUAGE_SLOT, language) for language in LANGUAGES] if LANGUAGE_SLOT in path else [path]
        ):
            if len(written) > SITE_PATH_MAX_CHARS or not SITE_PATH.fullmatch(written):
                raise ValueError(f'NAVIGATION_FIXED_PATHS: {path!r} is not a site path such as /{{lang}}/cases/')
            expanded.setdefault(written, None)
    return tuple(expanded)


def site_path(url: str, site_hosts: Iterable[str]) -> str | None:
    """The site path an indexed URL points to, or None: a site-relative URL, or an https one on one of the site's
    hosts, whose path is a site path. Its query and fragment are dropped: the page is what the visitor is taken to."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        # One malformed indexed URL is one page fewer, never a tool that always fails
        return None
    if parts.scheme or parts.netloc:
        if parts.scheme != 'https' or (host or '').lower() not in {host.lower() for host in site_hosts}:
            return None
    elif not url.startswith('/'):
        return None
    path = parts.path
    if len(path) > SITE_PATH_MAX_CHARS or not SITE_PATH.fullmatch(path):
        return None
    return path


def navigable_paths(
    urls: Iterable[str], fixed_paths: Iterable[str], site_hosts: Iterable[str] = ()
) -> Mapping[str, Mapping[str, str]]:
    """Per language, the pages a visitor may be taken to (AD-41): the fixed paths first, then the site paths of the
    indexed URLs, each keyed by `_path_key` to the first spelling seen."""
    pages: dict[str, dict[str, str]] = {language: {} for language in LANGUAGES}
    found = (site_path(url, site_hosts) for url in urls)
    for path in (*fixed_paths, *(path for path in found if path is not None)):
        pages[_path_language(path)].setdefault(_path_key(path), path)
    return MappingProxyType({language: MappingProxyType(paths) for language, paths in pages.items()})


def navigate_to(lookup: KnowledgeLookup, fixed_paths: Iterable[str] = (), site_hosts: Iterable[str] = ()) -> Tool:
    """`navigate_to(path, language)`: takes the visitor to a page of the site (FR74, AD-41). The page must be an
    indexed section's or a fixed one, in `language`, the language of Clio's answer; anything else is `invalid` and
    nothing navigates. The index is read on each call, so a page published since startup is valid at once. Writes
    nothing; `fixed_paths` may hold `{lang}` and a wrong one raises ValueError here, at wiring time."""
    fixed = expand_fixed_paths(fixed_paths)
    hosts = tuple(site_hosts)

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        path, language = arguments['path'], arguments['language']
        pages = navigable_paths(lookup.page_urls(), fixed, hosts)[language]
        page = pages.get(_path_key(path))
        if page is None:
            shown = list(pages.values())[:LISTED_PAGES]
            listed = ', '.join(shown) or 'none'
            if len(pages) > LISTED_PAGES:
                listed += ', and others'
            raise InvalidArguments(
                f'"{path}" is not a page of this site in "{language}", so nothing navigates. Pages in "{language}": '
                f'{listed}.'
            )
        return Result(content=NAVIGATED_MESSAGE.format(path=page), navigation=page)

    return Tool(NAVIGATE_SPEC, run)


FORGOTTEN_MESSAGE = (
    'The conversation was forgotten: the text of every message in it, this one included, is emptied, and you will '
    'not see it again. A request already passed on to Nestor is not affected. Tell the visitor it is done, in a few '
    'words, without repeating anything they said.'
)


def forget_conversation(store: ConversationStore) -> Tool:
    """`forget_conversation()`: empties the text of the turn's conversation (FR72, AD-40), at the visitor's request
    and after they confirm it, as the prompt and the description say. Its rows stay, and so does any lead."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        if context is None:
            raise NoContext('forgetting needs the conversation it empties')
        store.forget(context.conversation_id)
        return Result(content=FORGOTTEN_MESSAGE, forgotten=True)

    return Tool(FORGET_SPEC, run)


MEMORY_OFFERED_MESSAGE = (
    'The offer is shown: once your answer shows, the visitor sees a button below it to confirm, and only their click '
    "turns memory on. Now write your complete answer to the visitor, in the visitor's language, and end it with one "
    'short offer line of your own, in your voice, at your own expense: never a word that makes the visitor feel '
    'watched. Do not call this tool again in this turn, and do not say memory is already on.'
)
# The request said no memory state: a browser that cannot show the confirm button yet (Nestor, 2026-12-11)
MEMORY_NOT_REPORTED_MESSAGE = (
    'This browser reports no memory state, so there is no button to confirm an offer and no offer is shown. Do not '
    "offer to remember the visitor; answer them, in the visitor's language."
)
# Why a call is refused, as the model reads it (AD-43): by the memory state, or because the conversation already holds
# an offer
ALREADY_OFFERED = 'offered'
MEMORY_REFUSED_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        MEMORY_ON: (
            'Memory is already on in this browser, so there is nothing to offer and no button is shown. Do not offer '
            "it; answer the visitor, in the visitor's language."
        ),
        MEMORY_DECLINED: (
            'The visitor declined memory in this browser, so no offer is shown, even when they ask. If they ask to be '
            'remembered, tell them it is their choice: the chat menu (⋯) has an option to be remembered in this '
            "browser. Otherwise do not bring it up. Answer in the visitor's language."
        ),
        ALREADY_OFFERED: (
            'You already offered to remember the visitor in this conversation, so no offer is shown again. Do not '
            "repeat it; answer the visitor, in the visitor's language."
        ),
    }
)


def offer_memory() -> Tool:
    """`offer_memory()`: lets Clio offer to remember the visitor (FR81-FR83, AD-43). Accepted only when the request
    says memory is `off` and the conversation holds no earlier offer, unless the current question asks to be
    remembered; `on`, `declined` and a state the request did not report refuse even then. Writes nothing and turns
    nothing on: the widget's confirm button, clicked by the visitor, is the consent."""

    def run(arguments: Mapping[str, str], context: ToolContext | None = None) -> Result:
        if context is None:
            raise NoContext('an offer needs the turn it belongs to')
        if context.memory is None:
            return Result(content=MEMORY_NOT_REPORTED_MESSAGE, outcome=Outcome.REFUSED)
        if context.memory in (MEMORY_ON, MEMORY_DECLINED):
            return Result(content=MEMORY_REFUSED_MESSAGES[context.memory], outcome=Outcome.REFUSED)
        if context.memory_offered and not context.remember_requested:
            return Result(content=MEMORY_REFUSED_MESSAGES[ALREADY_OFFERED], outcome=Outcome.REFUSED)
        return Result(content=MEMORY_OFFERED_MESSAGE, memory_offer=True)

    return Tool(OFFER_MEMORY_SPEC, run)


# What the model reads when a tool's port failed: the lookup's message unless the tool has its own
NAVIGATION_FAILED_MESSAGE = (
    "The site's pages could not be read, so nothing navigates. Tell the visitor which section to open instead."
)
FORGET_FAILED_MESSAGE = (
    'The conversation could not be forgotten right now, so nothing was emptied. Tell the visitor so, and that this '
    'system empties the text of each message 90 days after it was written in any case.'
)
FAILED_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        CREATE_CONTACT_REQUEST: LEAD_FAILED_MESSAGE,
        NAVIGATE_TO: NAVIGATION_FAILED_MESSAGE,
        FORGET_CONVERSATION: FORGET_FAILED_MESSAGE,
    }
)


def definitions(specs: Iterable[ToolSpec], descriptions: Mapping[str, str]) -> tuple[ToolDefinition, ...]:
    """Each spec with its description, as the model receives it. A spec without a description raises KeyError."""
    return tuple(
        ToolDefinition(name=spec.name, description=descriptions[spec.name], input_schema=spec.input_schema)
        for spec in specs
    )


def _clip(value: str) -> str:
    return value[:RECORDED_CHARS]


def _recorded(spec: ToolSpec, arguments: object) -> Mapping[str, str]:
    """The spec's recorded arguments, from arguments the validator accepted, whose values are strings, clipped."""
    if not isinstance(arguments, Mapping):
        return {}
    return {name: _clip(arguments[name]) for name in spec.recorded if isinstance(arguments.get(name), str)}


def execute(tools: Mapping[str, Tool], use: ToolUse, context: ToolContext | None = None) -> Executed:
    """Validates and runs one call, with the turn's `context` when it has one. Never raises for the tool's own failure
    (AD-5, AD-29)."""
    tool = tools.get(use.name)
    if tool is None:
        known = ', '.join(tools) or 'none'
        return Executed(
            output=ToolOutput(use.id, f'There is no tool named "{_clip(use.name)}". Tools: {known}.', is_error=True),
            record=ToolCallRecord(name=_clip(use.name), outcome=Outcome.INVALID),
        )
    try:
        arguments = tool.spec.validate(use.input)
    except InvalidArguments as error:
        # Nothing the model wrote is kept when it did not validate: it could echo the visitor's text (AD-34)
        return Executed(
            output=ToolOutput(use.id, str(error), is_error=True),
            record=ToolCallRecord(name=tool.name, outcome=Outcome.INVALID),
        )
    # A tool with no recorded argument keeps none, as a refused call does
    record_arguments = _recorded(tool.spec, arguments) or None
    try:
        result = tool.run(arguments, context)
    except InvalidArguments as error:
        return Executed(
            output=ToolOutput(use.id, str(error), is_error=True),
            record=ToolCallRecord(name=tool.name, outcome=Outcome.INVALID, arguments=record_arguments),
        )
    except Exception as error:  # A port's failure is the tool's, never the turn's (AD-5)
        # The kind only: an exception's message can quote a query or a row
        logger.warning(
            'tool failed', extra={'event': 'tool_failed', 'tool': tool.name, 'error_kind': type(error).__name__}
        )
        return Executed(
            output=ToolOutput(use.id, FAILED_MESSAGES.get(tool.name, FAILED_MESSAGE), is_error=True),
            record=ToolCallRecord(name=tool.name, outcome=Outcome.FAILED, arguments=record_arguments),
        )
    return Executed(
        output=ToolOutput(use.id, result.content),
        record=ToolCallRecord(
            name=tool.name,
            outcome=result.outcome,
            section_ids=tuple(section.id for section in result.sections),
            arguments=record_arguments,
            lead_id=result.lead_id,
        ),
        sections=result.sections,
        navigation=result.navigation,
        forgotten=result.forgotten,
        memory_offer=result.memory_offer,
    )
