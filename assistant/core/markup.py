"""Escaping text that the system prompt shows inside tag-like markup, so it reads as data and cannot close a tag."""

_ESCAPES = (('&', '&amp;'), ('"', '&quot;'), ('<', '&lt;'), ('>', '&gt;'))


def escape(value: str) -> str:
    """`value` with `&`, `"`, `<` and `>` replaced by their entities, `&` first so nothing is escaped twice."""
    for raw, escaped in _ESCAPES:
        value = value.replace(raw, escaped)
    return value
