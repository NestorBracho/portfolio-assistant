"""Story 19.2: the prompts reach the provider as a fixed block marked for its cache (FR112, FR113, AD-49).

A cache read needs the whole prefix identical (the tools, then the system prompt up to the breakpoint) and the same
thinking setting, so these tests drive production's `generate` and both real adapters with a fake client and compare
what each call would send.
"""

import json
import uuid
from datetime import UTC, datetime
from string import Template
from types import SimpleNamespace

import pytest

from assistant.adapters.anthropic_classifier import AnthropicClassifier
from assistant.adapters.anthropic_model import AnthropicModel, to_system
from assistant.core.answer_language import REWRITE_NOTES
from assistant.core.ports import Exchange, HistoryEvent, Knowledge, PromptBlocks
from assistant.core.stages import generate
from assistant.core.stages.generate import NOT_GIVEN, Generate, SystemPrompt, split_at_first_slot
from assistant.core.turn import Turn
from assistant.prompts.versions import GUARDRAIL_PROMPT_PATH, read_text
from config.wiring import compose, current_prompt, tool_definitions
from tests.fakes import FakeClock, FakeConversationStore, FakeKnowledgeLookup, FakeKnowledgeSource, FakeLanguageModel

MODEL = 'claude-haiku-5-5'
MARKER = 'cache_control'
EARLIER = datetime(2026, 11, 30, 11, 0, tzinfo=UTC)
ENGLISH = 'He builds backends with Django and integrates language models into the systems that companies already use.'


class FakeClient:
    """Answers each `messages.create` with the next of `contents` (the last repeats) and keeps the requests as the
    JSON that would be sent. The default answer's words tell no language, so it is never asked for again."""

    def __init__(self, *contents):
        self._contents = contents or (_text('Django, PostgreSQL, Docker.'),)
        self.sent = []
        self.messages = SimpleNamespace(create=self._create)

    def with_options(self, **_):
        return self

    def _create(self, **request):
        content = self._contents[min(len(self.sent), len(self._contents) - 1)]
        self.sent.append(json.dumps(request))
        return SimpleNamespace(
            model=MODEL,
            content=[content],
            stop_reason='tool_use' if content.type == 'tool_use' else 'end_turn',
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )

    @property
    def requests(self):
        return [json.loads(sent) for sent in self.sent]


def _text(text):
    return SimpleNamespace(type='text', text=text)


TOOL_CALL = SimpleNamespace(
    type='tool_use', id='toolu_1', name='get_case_study', input={'slug': 'portal', 'language': 'en'}
)


def _turn(**fields):
    given = {
        'conversation_id': uuid.uuid4(),
        'message_id': uuid.uuid4(),
        'started_at': datetime(2026, 12, 16, tzinfo=UTC),
        'question': 'What does Nestor build?',
        'page_language': 'en',
        'history': (),
        'knowledge': Knowledge(text='The core.', source_ids=('knowledge/log.md',)),
    }
    return Turn(**{**given, **fields})


# Each changes something the prompt or the messages show; the first is the plain turn
TURNS = {
    'plain': _turn(),
    'question': _turn(question='$100 or ${log}?'),
    'spanish page': _turn(page_language='es', page_path='/es/', page_title='Inicio', question='¿Qué construye?'),
    'reading context': _turn(page_section='Result', page_fragment='a < b\n& c'),
    'dropped field': _turn(page_title='Attack', dropped_fields=('page_title',)),
    'memory': _turn(memory='declined'),
    'no knowledge': _turn(knowledge=None),
    'sections': _turn(knowledge=Knowledge(text='The core.\n<section id="x">...</section>', source_ids=('x',))),
    'history': _turn(
        history=(Exchange('Hi', 'Hello.', at=EARLIER),),
        history_events=(HistoryEvent(at=EARLIER, path='/en/', label='page', phrase='opened the CV'),),
    ),
}


def _generate(client, now=None):
    """Production's `generate`, composed by the wiring, on the real adapter."""
    runner = compose(
        store=FakeConversationStore(),
        model=AnthropicModel(MODEL, client=client),
        knowledge=FakeKnowledgeSource(),
        clock=FakeClock() if now is None else FakeClock(now),
        lookup=FakeKnowledgeLookup(),
    )
    return next(stage for stage in runner._stages if isinstance(stage, Generate))


def _prefix(request):
    """What a cache read needs identical: the model, the tools in their order, the system prompt up to the breakpoint
    and the thinking setting (and effort, when there is one). `tool_choice` is left out: the provider's documentation
    says it only affects the messages, which come after the breakpoint."""
    marked = [index for index, block in enumerate(request['system']) if MARKER in block]
    assert marked == [0]
    return json.dumps(
        [
            request['model'],
            request.get('tools'),
            request['system'][0],
            request['thinking'],
            request.get('output_config'),
        ]
    )


def _markers(value):
    """How many breakpoints there are anywhere in a request."""
    if isinstance(value, dict):
        return (MARKER in value) + sum(_markers(item) for item in value.values())
    return sum(_markers(item) for item in value) if isinstance(value, list) else 0


# The two blocks


def test_the_committed_prompt_is_split_at_the_log_and_every_slot_is_in_the_variable_part():
    template = current_prompt().template
    fixed, variable = split_at_first_slot(template)

    assert fixed + variable == template
    assert variable.startswith('${log}')
    assert fixed.endswith('<log>\n')
    assert Template(fixed).get_identifiers() == []


@pytest.mark.parametrize(
    ('template', 'expected'),
    [
        ('a ${x} b $y', ('a ', '${x} b $y')),
        ('a $x b ${y}', ('a ', '$x b ${y}')),
        # An escaped dollar is text, not a slot
        ('costs $$5 ${x}', ('costs $$5 ', '${x}')),
        ('no slot', ('no slot', '')),
        ('${x}', ('', '${x}')),
    ],
)
def test_the_split_falls_at_the_first_real_slot(template, expected):
    assert split_at_first_slot(template) == expected


@pytest.mark.parametrize('turn', TURNS.values(), ids=TURNS)
def test_the_concatenated_blocks_are_the_one_rendering_byte_for_byte(turn, monkeypatch):
    prompt = SystemPrompt('v', 'h', current_prompt().template)
    blocks = Generate(FakeLanguageModel(), FakeClock(), prompt).render(turn)
    # The whole template rendered at once, as before the split
    monkeypatch.setattr(generate, 'split_at_first_slot', lambda template: ('', template))
    whole = Generate(FakeLanguageModel(), FakeClock(), prompt).render(turn)

    assert whole.fixed == '' and blocks.fixed != ''
    assert blocks.text == whole.variable


def test_an_escaped_dollar_in_the_fixed_part_renders_once():
    stage = Generate(FakeLanguageModel(), FakeClock(), SystemPrompt('v', 'h', 'costs $$5\n${log}\n'))
    assert stage.render(_turn()) == PromptBlocks(fixed='costs $5\n', variable='The core.\n')


def test_the_adapter_leaves_out_an_empty_block():
    assert to_system(PromptBlocks('', 'now')) == [{'type': 'text', 'text': 'now'}]
    assert to_system(PromptBlocks('rules', '')) == [{'type': 'text', 'text': 'rules', MARKER: {'type': 'ephemeral'}}]


# The answering prompt's prefix


def test_the_prefix_is_identical_across_turns_and_marked_once_on_the_fixed_block():
    client = FakeClient()
    for day, turn in enumerate(TURNS.values(), start=1):
        _generate(client, now=datetime(2026, 12, day, day, tzinfo=UTC))(turn)

    assert len(client.requests) == len(TURNS)
    assert len({_prefix(request) for request in client.requests}) == 1
    # The turns did differ after the breakpoint, so the test compares something
    assert len({request['system'][1]['text'] for request in client.requests}) == len(TURNS)
    for request in client.requests:
        assert _markers(request) == 1
        # The default lifetime: no `ttl`
        assert request['system'][0][MARKER] == {'type': 'ephemeral'}
        assert request['tools'] == json.loads(json.dumps([tool.as_sent() for tool in tool_definitions()]))
        assert request['thinking'] == {'type': 'disabled'}
        assert 'tool_choice' not in request


def test_every_call_of_the_tool_loop_and_the_rewrite_send_the_same_prefix():
    client = FakeClient(TOOL_CALL, _text(ENGLISH), _text('Construye backends con Django para empresas.'))

    turn = _generate(client)(_turn(page_language='es', question='¿Qué construye Nestor?')).turn

    assert turn.answer == 'Construye backends con Django para empresas.'
    first, second, rewrite = client.requests
    assert _prefix(first) == _prefix(second) == _prefix(rewrite)
    assert [_markers(request) for request in client.requests] == [1, 1, 1]
    assert rewrite['messages'][-1]['content'] == REWRITE_NOTES['es']
    # The rewrite reads the tools and cannot call one
    assert [request.get('tool_choice') for request in client.requests] == [None, None, {'type': 'none'}]


def test_a_call_without_tools_never_sends_a_tool_choice():
    client = FakeClient()
    AnthropicModel(MODEL, client=client).complete(PromptBlocks('a', 'b'), (), 'Hi', may_use_tools=False)
    assert 'tools' not in client.requests[0] and 'tool_choice' not in client.requests[0]


# The classifier's prefix


def test_the_classifier_s_whole_request_but_the_message_is_identical_across_questions_and_fields():
    client = FakeClient(_text('{}'))
    instructions = read_text(GUARDRAIL_PROMPT_PATH).replace('\r\n', '\n')
    classifier = AnthropicClassifier(MODEL, instructions, client=client)

    for question, fields in (
        ('What does Nestor build?', {}),
        ('¿Qué construye?', {'page_title': 'Inicio'}),
        ('Why?', {'page_title': NOT_GIVEN, 'section': 'Result', 'fragment': 'a < b'}),
    ):
        classifier.classify(question, fields)

    requests = client.requests
    assert len({json.dumps(request.pop('messages')) for request in requests}) == 3
    assert len({json.dumps(request) for request in requests}) == 1
    assert requests[0]['system'] == [{'type': 'text', 'text': instructions, MARKER: {'type': 'ephemeral'}}]
    assert _markers(requests[0]) == 1
