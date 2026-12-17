import inspect
from typing import Protocol

import pytest

from assistant.core import ports
from tests.fakes import (
    FakeAnswerCache,
    FakeCalendar,
    FakeClock,
    FakeConversationStore,
    FakeInputClassifier,
    FakeKnowledgeLookup,
    FakeKnowledgeSource,
    FakeLanguageModel,
    FakeLeadStore,
)

FAKES = {
    ports.LanguageModel: FakeLanguageModel,
    ports.ConversationStore: FakeConversationStore,
    ports.KnowledgeSource: FakeKnowledgeSource,
    ports.Clock: FakeClock,
    ports.KnowledgeLookup: FakeKnowledgeLookup,
    ports.Calendar: FakeCalendar,
    ports.LeadStore: FakeLeadStore,
    # Phase 5 (story 17.3, AD-2): the input classifier
    ports.InputClassifier: FakeInputClassifier,
    # Phase 6 (story 20.1, AD-51): the caches' entries
    ports.AnswerCache: FakeAnswerCache,
}


def _protocols():
    return {
        value
        for value in vars(ports).values()
        if inspect.isclass(value) and Protocol in getattr(value, '__mro__', ()) and value is not Protocol
    }


def test_phase_6_story_20_1_has_exactly_nine_ports():
    assert _protocols() == set(FAKES)


@pytest.mark.parametrize('port', list(FAKES), ids=lambda port: port.__name__)
def test_each_port_has_a_fake_that_satisfies_it(port):
    fake = FAKES[port]()
    assert isinstance(fake, port)
    for name, member in vars(port).items():
        if inspect.isfunction(member) and not name.startswith('_'):
            expected = list(inspect.signature(member).parameters)[1:]
            assert list(inspect.signature(getattr(fake, name)).parameters) == expected, f'{name} differs from the port'


def test_knowledge_grows_only_defaulted_fields():
    knowledge = ports.Knowledge(text='The log.', source_ids=('log',))
    assert (knowledge.usages, knowledge.index_version, knowledge.sections) == ((), None, ())
    assert (knowledge.degraded, knowledge.degraded_kind) == (False, None)
    assert (knowledge.embedding_cache, knowledge.embedding_cache_key) == (None, None)


def test_a_section_is_frozen_and_its_url_may_be_none():
    section = ports.Section(id='cv/a', title='CV › A', url=None)
    with pytest.raises(AttributeError):
        section.url = '/es/cv/'


def test_a_completion_asks_for_no_tool_unless_told():
    completion = ports.Completion(text='Hi.', usage=ports.Usage('m', 1, 1, 'end_turn'))
    assert completion.tool_uses == ()


def test_a_tool_definition_is_sent_as_plain_json_values():
    definition = ports.ToolDefinition('t', 'Does t.', {'type': 'object', 'required': ('a',)})
    assert definition.as_sent() == {
        'name': 't',
        'description': 'Does t.',
        'input_schema': {'type': 'object', 'required': ['a']},
    }
