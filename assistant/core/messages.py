"""The one catalog of static texts, keyed by reason and page language (AD-4).

A stage that ends a turn without the model takes its text from here, and so will the `api` adapter's 429
(story 2.3). Each text is in Clio's voice, in the first person, and points to the contact form of its language; none
gives rates, dates or promises. `answered` has no text (the model writes it) and neither has `error`, which is never a
reply (AD-5).
"""

from collections.abc import Mapping
from types import MappingProxyType

from assistant.core.turn import Reason

FALLBACK_LANGUAGE = 'en'

STATIC_MESSAGES: Mapping[tuple[Reason, str], str] = MappingProxyType(
    {
        (Reason.DISABLED, 'es'): (
            'Soy Clío y ahora mismo estoy en pausa, así que no puedo responder. Si quieres hablar con Nestor, '
            'escríbele desde el formulario de contacto: /es/contact/'
        ),
        (Reason.DISABLED, 'en'): (
            "I'm Clio, and I'm paused right now, so I can't answer. If you'd like to talk to Nestor, "
            'write to him through the contact form: /en/contact/'
        ),
        (Reason.BUDGET_REACHED, 'es'): (
            'Por ahora no puedo responder más preguntas. Si quieres hablar con Nestor, '
            'escríbele desde el formulario de contacto: /es/contact/'
        ),
        (Reason.BUDGET_REACHED, 'en'): (
            "I can't answer more questions for now. If you'd like to talk to Nestor, "
            'write to him through the contact form: /en/contact/'
        ),
        (Reason.RATE_LIMITED, 'es'): (
            'Vas más rápido que mi archivo. Espera un momento antes de volver a preguntar, o escríbele a Nestor '
            'desde el formulario de contacto: /es/contact/'
        ),
        (Reason.RATE_LIMITED, 'en'): (
            "You're faster than my archive. Wait a moment before asking again, or write to Nestor "
            'through the contact form: /en/contact/'
        ),
        # The turn used up its lookups before an answer was ready (AD-28)
        (Reason.TOOL_LIMIT, 'es'): (
            'He consultado mi archivo y no he llegado a una respuesta a tiempo. Prueba a preguntarlo de forma más '
            'concreta, o escríbele a Nestor desde el formulario de contacto: /es/contact/'
        ),
        (Reason.TOOL_LIMIT, 'en'): (
            "I searched my archive but couldn't put an answer together in time. Try asking more specifically, or "
            'write to Nestor through the contact form: /en/contact/'
        ),
    }
)


def message_for(reason: Reason, page_language: str) -> str:
    """The static text for `reason` in `page_language`, or in English for a language the catalog lacks.

    A reason without a text (`answered`, `error`) raises `KeyError`, and a value that is not a reason raises
    `ValueError`: either is a caller bug, not a reply.
    """
    reason = Reason(reason)
    if (reason, page_language) in STATIC_MESSAGES:
        return STATIC_MESSAGES[reason, page_language]
    return STATIC_MESSAGES[reason, FALLBACK_LANGUAGE]
