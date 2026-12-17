"""The one way a prompt is marked for the provider's cache (AD-49), shared by the model and the classifier adapters."""


def cached_block(text: str) -> dict:
    """A system text block carrying the cache breakpoint, at the provider's default five-minute lifetime."""
    return {'type': 'text', 'text': text, 'cache_control': {'type': 'ephemeral'}}
