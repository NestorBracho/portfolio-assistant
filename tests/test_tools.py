"""Story 11.1: the core's tools, `get_case_study` and `get_stack`: schemas that admit nothing else, pure validators,
and a run through `KnowledgeLookup` whose own failure never ends the turn (FR40-FR42, FR46; AD-5, AD-29, AD-30)."""

import logging

import pytest

from assistant.core import tools
from assistant.core.chunking import CASE_SLUG_MAX_CHARS
from assistant.core.ports import Section, ToolUse
from assistant.core.tools import CASE_STUDY_SPEC, STACK_SPEC, InvalidArguments, Outcome
from assistant.core.turn import ToolCallRecord
from tests.fakes import FakeKnowledgeLookup

CASE_ROWS = [
    ('home-cases/caso-1/es', 'Caso 1 › ES', '/es/cases/portal/', 'es', 'El portal.'),
    ('home-cases/caso-1/en', 'Caso 1 › EN', '/en/cases/portal/', 'en', 'The <portal> & more.'),
]
STACK_ROWS = [('cv/en/skills', 'EN › Technical skills', None, 'en', 'Python, Django.')]


class PortDownError(Exception):
    pass


def _tools(lookup):
    return {tool.name: tool for tool in (tools.get_case_study(lookup), tools.get_stack(lookup))}


def _lookup(**kwargs):
    return FakeKnowledgeLookup(cases={'portal': CASE_ROWS}, areas={'backend': STACK_ROWS}, **kwargs)


# Schemas and validators


@pytest.mark.parametrize('spec', [CASE_STUDY_SPEC, STACK_SPEC], ids=lambda spec: spec.name)
def test_a_schema_admits_its_key_and_an_optional_language_and_nothing_else(spec):
    schema = spec.input_schema
    assert schema['type'] == 'object'
    assert schema['additionalProperties'] is False
    assert schema['properties']['language'] == {'type': 'string', 'enum': ['es', 'en']}
    assert set(schema['properties']) == {*schema['required'], 'language'}
    assert len(schema['required']) == 1


def test_the_stack_schema_lists_the_four_areas():
    assert STACK_SPEC.input_schema['properties']['area']['enum'] == ['backend', 'frontend', 'infra', 'ai']


@pytest.mark.parametrize(
    ('arguments', 'cleaned'),
    [
        ({'slug': 'this-site'}, {'slug': 'this-site'}),
        ({'slug': 'e3-django-dynamic-forms', 'language': 'en'}, {'slug': 'e3-django-dynamic-forms', 'language': 'en'}),
        ({'slug': 'this-site', 'language': None}, {'slug': 'this-site'}),
    ],
)
def test_the_case_validator_accepts_a_slug_and_a_language(arguments, cleaned):
    assert CASE_STUDY_SPEC.validate(arguments) == cleaned


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ('this-site', 'must be an object'),
        ({}, '"slug" is required'),
        ({'slug': 3}, '"slug" is required and must be a string'),
        ({'slug': 'This Site'}, 'must be a case slug'),
        ({'slug': '-site'}, 'must be a case slug'),
        ({'slug': 'a' * 65}, 'must be a case slug'),
        ({'slug': 'this-site', 'language': 'fr'}, '"language" must be one of es, en'),
        ({'slug': 'this-site', 'client': 'x'}, 'Unexpected argument client'),
    ],
    ids=['not-an-object', 'missing', 'not-a-string', 'bad-shape', 'leading-dash', 'too-long', 'language', 'extra'],
)
def test_the_case_validator_refuses_anything_else_readably(arguments, message):
    with pytest.raises(InvalidArguments, match=message):
        CASE_STUDY_SPEC.validate(arguments)


@pytest.mark.parametrize(
    ('arguments', 'message'),
    [
        ({'area': 'devops'}, '"area" must be one of backend, frontend, infra, ai'),
        ({'area': 'ai', 'x': 1}, 'Unexpected'),
    ],
)
def test_the_stack_validator_refuses_an_area_outside_the_four(arguments, message):
    with pytest.raises(InvalidArguments, match=message):
        STACK_SPEC.validate(arguments)


def test_definitions_join_each_spec_to_its_description_in_order():
    definitions = tools.definitions([STACK_SPEC, CASE_STUDY_SPEC], {'get_stack': 'S.', 'get_case_study': 'C.'})
    assert [(d.name, d.description) for d in definitions] == [('get_stack', 'S.'), ('get_case_study', 'C.')]
    assert definitions[0].input_schema is STACK_SPEC.input_schema


def test_a_spec_without_a_description_raises():
    with pytest.raises(KeyError):
        tools.definitions([STACK_SPEC], {})


# Execution


def test_a_valid_call_returns_the_sections_rendered_and_records_their_ids():
    lookup = _lookup()

    executed = tools.execute(_tools(lookup), ToolUse('toolu_1', 'get_case_study', {'slug': 'portal', 'language': 'en'}))

    assert lookup.calls == [('case_study', 'portal', 'en')]
    assert executed.output.tool_use_id == 'toolu_1'
    assert executed.output.is_error is False
    assert executed.output.content == (
        '<section id="home-cases/caso-1/en" title="Caso 1 › EN" url="/en/cases/portal/">\n'
        'The <portal> & more.\n</section>'
    )
    assert executed.sections == (Section('home-cases/caso-1/en', 'Caso 1 › EN', '/en/cases/portal/'),)
    assert executed.record == ToolCallRecord(
        name='get_case_study',
        outcome=Outcome.OK,
        section_ids=('home-cases/caso-1/en',),
        arguments={'slug': 'portal', 'language': 'en'},
    )


def test_without_a_language_both_are_returned_and_a_section_without_url_has_no_url_attribute():
    executed = tools.execute(_tools(_lookup()), ToolUse('t', 'get_stack', {'area': 'backend'}))
    assert (
        executed.output.content
        == '<section id="cv/en/skills" title="EN › Technical skills">\nPython, Django.\n</section>'
    )

    both = tools.execute(_tools(_lookup()), ToolUse('t', 'get_case_study', {'slug': 'portal'}))
    assert [section.id for section in both.sections] == ['home-cases/caso-1/en', 'home-cases/caso-1/es']


@pytest.mark.parametrize(
    'use',
    [
        ToolUse('t', 'get_case_study', {'slug': 'portal', 'extra': 'x'}),
        ToolUse('t', 'get_case_study', {'slug': 'Not A Slug'}),
        ToolUse('t', 'get_stack', {'area': 'devops'}),
        ToolUse('t', 'get_stack', 'backend'),
    ],
    ids=['extra-key', 'bad-slug', 'area-not-in-enum', 'not-an-object'],
)
def test_an_invalid_argument_is_a_readable_error_and_the_port_is_never_called(use):
    lookup = _lookup()

    executed = tools.execute(_tools(lookup), use)

    assert lookup.calls == []
    assert executed.output.is_error is True
    assert executed.output.content.strip()
    assert executed.record.outcome is Outcome.INVALID
    # Nothing the model wrote is kept from a call that did not validate (AD-34)
    assert executed.record.arguments is None
    assert (executed.record.section_ids, executed.sections) == ((), ())


def test_an_unknown_tool_is_invalid_and_its_name_is_clipped():
    executed = tools.execute(_tools(_lookup()), ToolUse('t', 'x' * 100, {}))

    assert executed.output.is_error is True
    assert 'get_case_study, get_stack' in executed.output.content
    assert executed.record == ToolCallRecord(name='x' * 64, outcome=Outcome.INVALID)


@pytest.mark.parametrize(
    ('use', 'known'),
    [
        (ToolUse('t', 'get_case_study', {'slug': 'wms'}), 'Known: portal.'),
        (ToolUse('t', 'get_stack', {'area': 'frontend'}), 'Known: backend.'),
    ],
)
def test_a_valid_but_unknown_key_is_invalid_and_lists_the_known_ones(use, known):
    lookup = _lookup()

    executed = tools.execute(_tools(lookup), use)

    assert len(lookup.calls) == 1
    assert executed.output.is_error is True
    assert executed.output.content.endswith(known)
    assert executed.record.outcome is Outcome.INVALID
    # It validated, so its arguments are kept
    assert executed.record.arguments == dict(use.input)


def test_a_port_that_raises_is_failed_with_a_generic_message_logged_by_kind_only(caplog):
    lookup = _lookup(error=PortDownError('connection to secret-host refused'))

    with caplog.at_level(logging.WARNING, logger='assistant.core.tools'):
        executed = tools.execute(_tools(lookup), ToolUse('t', 'get_stack', {'area': 'backend'}))

    assert executed.output.is_error is True
    assert executed.output.content == tools.FAILED_MESSAGE
    assert executed.record == ToolCallRecord(name='get_stack', outcome=Outcome.FAILED, arguments={'area': 'backend'})
    [record] = caplog.records
    assert (record.event, record.tool, record.error_kind) == ('tool_failed', 'get_stack', 'PortDownError')
    assert 'secret-host' not in caplog.text


def test_a_refused_call_keeps_no_argument_even_a_valid_looking_one():
    use = ToolUse('t', 'get_case_study', {'slug': 'portal', 'note': 'the visitor wrote this'})

    executed = tools.execute(_tools(_lookup()), use)

    assert executed.record == ToolCallRecord(name='get_case_study', outcome=Outcome.INVALID)


def test_only_the_recorded_arguments_the_validator_accepted_are_kept():
    use = ToolUse('t', 'get_case_study', {'slug': 'portal', 'language': None})

    executed = tools.execute(_tools(_lookup()), use)

    assert executed.record.arguments == {'slug': 'portal'}


def test_the_slug_limit_is_the_chunkings():
    assert tools.SLUG_MAX_CHARS == CASE_SLUG_MAX_CHARS


def test_the_outcomes_are_the_four_of_ad_29():
    assert [outcome.value for outcome in Outcome] == ['ok', 'invalid', 'failed', 'refused']
