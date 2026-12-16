"""A Claude API response's usage as a `Usage` (AD-15, FR114), read the same way by the model and classifier adapters
and by the judge.

`input_tokens` stays the uncached input only, as the provider reports it; the tokens written to and read from the
provider's prompt cache come from `cache_creation_input_tokens` and `cache_read_input_tokens`, a missing or null value
read as zero (a response from before caching, or one that used none). The model id is the one that answered, else the
one asked for; the stop reason is empty when none came.
"""

from assistant.core.ports import Usage


def usage_of(response, model: str) -> Usage:
    """The `Usage` of one `messages.create` response; raises when the response has no usage."""
    usage = response.usage
    return Usage(
        model_id=response.model or model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        stop_reason=response.stop_reason or '',
        cache_write_tokens=getattr(usage, 'cache_creation_input_tokens', None) or 0,
        cache_read_tokens=getattr(usage, 'cache_read_input_tokens', None) or 0,
    )
