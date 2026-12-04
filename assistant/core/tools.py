"""The tools Clio may call: their specs, their pure validators and the functions that run them (FR40-FR42, FR46;
AD-29, AD-30).

A `ToolSpec` is the part of a tool that needs no port: its name, its input schema (no field beyond those listed), a
pure validator, and the names of the arguments a turn may keep (AD-34). A `Tool` pairs a spec with the function that
runs it through ports. The description the model reads is not here: it lives in `assistant/prompts/tools/`, under the
prompt's version, and `definitions` joins it to the spec at wiring time.

`execute` runs one call the model asked for: an unknown name or arguments the validator refuses come back as a
readable error with outcome `invalid`, and the port is never called; a key the index does not know is `invalid` too,
and its error lists the known ones; any other exception from the run is outcome `failed`, with a generic message, and
is logged by its kind only. A tool's own failure never raises (AD-5). Standard library only (AD-1).
"""

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from assistant.core.chunking import CASE_SLUG, CASE_SLUG_MAX_CHARS, LANGUAGES, STACK_AREAS
from assistant.core.markup import escape
from assistant.core.ports import KnowledgeLookup, Lookup, Section, ToolDefinition, ToolOutput, ToolUse
from assistant.core.turn import ToolCallRecord

logger = logging.getLogger(__name__)

GET_CASE_STUDY = 'get_case_study'
GET_STACK = 'get_stack'
# What a turn keeps of a recorded argument or an unknown tool's name: never more than this many characters (AD-34)
RECORDED_CHARS = 64
SLUG_MAX_CHARS = CASE_SLUG_MAX_CHARS

FAILED_MESSAGE = (
    'The lookup failed, so this tool returned nothing. Answer from what you already have, and point the visitor to '
    'the contact form for anything it does not cover.'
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
    """What a tool returned: the text the model reads and the sections it carries."""

    content: str
    sections: tuple[Section, ...] = ()


@dataclass(frozen=True)
class Tool:
    """A spec and the function that runs its validated arguments through ports."""

    spec: ToolSpec
    run: Callable[[Mapping[str, str]], Result]

    @property
    def name(self) -> str:
        return self.spec.name


@dataclass(frozen=True)
class Executed:
    """One call's result for the model, its record for the turn, and the sections it returned."""

    output: ToolOutput
    record: ToolCallRecord
    sections: tuple[Section, ...] = ()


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

SPECS: Mapping[str, ToolSpec] = MappingProxyType({spec.name: spec for spec in (CASE_STUDY_SPEC, STACK_SPEC)})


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

    def run(arguments: Mapping[str, str]) -> Result:
        slug = arguments['slug']
        return _sections_result(lookup.case_study(slug, arguments.get('language')), f'case has the slug "{slug}"')

    return Tool(CASE_STUDY_SPEC, run)


def get_stack(lookup: KnowledgeLookup) -> Tool:
    """`get_stack(area, language?)`: every indexed section about one area of Nestor's stack."""

    def run(arguments: Mapping[str, str]) -> Result:
        area = arguments['area']
        return _sections_result(lookup.stack(area, arguments.get('language')), f'section covers the area "{area}"')

    return Tool(STACK_SPEC, run)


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


def execute(tools: Mapping[str, Tool], use: ToolUse) -> Executed:
    """Validates and runs one call. Never raises for the tool's own failure (AD-5, AD-29)."""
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
    record_arguments = _recorded(tool.spec, arguments)
    try:
        result = tool.run(arguments)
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
            output=ToolOutput(use.id, FAILED_MESSAGE, is_error=True),
            record=ToolCallRecord(name=tool.name, outcome=Outcome.FAILED, arguments=record_arguments),
        )
    return Executed(
        output=ToolOutput(use.id, result.content),
        record=ToolCallRecord(
            name=tool.name,
            outcome=Outcome.OK,
            section_ids=tuple(section.id for section in result.sections),
            arguments=record_arguments,
        ),
        sections=result.sections,
    )
