import inspect
from typing import Protocol

import pytest

from assistant.core import ports
from tests.fakes import FakeClock, FakeConversationStore, FakeKnowledgeSource, FakeLanguageModel

FAKES = {
    ports.LanguageModel: FakeLanguageModel,
    ports.ConversationStore: FakeConversationStore,
    ports.KnowledgeSource: FakeKnowledgeSource,
    ports.Clock: FakeClock,
}


def _protocols():
    return {
        value
        for value in vars(ports).values()
        if inspect.isclass(value) and Protocol in getattr(value, '__mro__', ()) and value is not Protocol
    }


def test_phase_1_has_exactly_four_ports():
    assert _protocols() == set(FAKES)


@pytest.mark.parametrize('port', list(FAKES), ids=lambda port: port.__name__)
def test_each_port_has_a_fake_that_satisfies_it(port):
    fake = FAKES[port]()
    assert isinstance(fake, port)
    for name, member in vars(port).items():
        if inspect.isfunction(member) and not name.startswith('_'):
            expected = list(inspect.signature(member).parameters)[1:]
            assert list(inspect.signature(getattr(fake, name)).parameters) == expected, f'{name} differs from the port'
