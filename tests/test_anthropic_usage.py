"""Story 19.1 (FR114, AD-15): a Claude API response's usage, cache tokens included, as one `Usage`."""

from types import SimpleNamespace

import pytest

from assistant.adapters.anthropic_usage import usage_of
from assistant.core.ports import Usage


def _response(usage, model='claude-haiku-5-5-20261001', stop_reason='end_turn'):
    return SimpleNamespace(model=model, stop_reason=stop_reason, usage=usage)


def test_the_cache_tokens_come_from_the_providers_cache_fields():
    usage = SimpleNamespace(
        input_tokens=50, output_tokens=40, cache_creation_input_tokens=3000, cache_read_input_tokens=9000
    )

    assert usage_of(_response(usage), 'claude-haiku-5-5') == Usage(
        model_id='claude-haiku-5-5-20261001',
        input_tokens=50,
        output_tokens=40,
        stop_reason='end_turn',
        cache_write_tokens=3000,
        cache_read_tokens=9000,
    )


@pytest.mark.parametrize(
    'usage',
    [
        SimpleNamespace(input_tokens=50, output_tokens=40),
        SimpleNamespace(
            input_tokens=50, output_tokens=40, cache_creation_input_tokens=None, cache_read_input_tokens=None
        ),
    ],
    ids=['absent', 'null'],
)
def test_an_older_response_without_cache_fields_has_no_cache_tokens(usage):
    read = usage_of(_response(usage), 'claude-haiku-5-5')
    assert (read.input_tokens, read.cache_write_tokens, read.cache_read_tokens) == (50, 0, 0)


def test_without_a_model_or_stop_reason_the_asked_model_and_an_empty_reason_are_used():
    read = usage_of(_response(SimpleNamespace(input_tokens=1, output_tokens=2), model=None, stop_reason=None), 'asked')
    assert (read.model_id, read.stop_reason) == ('asked', '')


def test_a_response_without_usage_raises():
    with pytest.raises(AttributeError):
        usage_of(SimpleNamespace(model='m', stop_reason='end_turn'), 'm')
