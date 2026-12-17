"""The one catalog of static texts, keyed by reason and page language (AD-4).

A stage that ends a turn without the model takes its text from here, and so will the `api` adapter's 429
(story 2.3). Each text is in Clio's voice, in the first person, and points to the contact form of its language; none
gives rates, dates or promises. `answered` has no text (the model writes it) and neither has `error`, which is never a
reply (AD-5).

From phase 5 the guardrails' reasons (`injection`, `off_topic`, `withheld`) have a few written variants each, in
`GUARDRAIL_MESSAGES`, picked without a model from the message id, never at random, so a message always shows the same
one (AD-4). Nestor approved their wording (2026-12-11), and the `injection` texts' revision to carry the archivist
(2026-12-12), after the first live run's personality judge found the first ones generic. They never accuse the
visitor, never name the check that stopped them, never hint at what was withheld, and write "Clío" with its accent;
the `injection` texts carry the repository's URL and the contact path, as persona rule 8 does. They are under the
guardrail's hash (`guard-vN`, AD-45).

From phase 6 `budget_reached` has variants too, in `BUDGET_MESSAGES`, picked the same way (FR130, AD-4, AD-54): Clio
at the cap, in her voice, each with the contact form of its language, since a visitor who reaches the cap is still a
lead. They are in the page language, like every static text but a guardrail's, and are not under the guardrail's hash.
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


# The repository where Clio's prompt is public, which every `injection` text names (persona rule 8)
REPOSITORY_URL = 'https://github.com/NestorBracho/portfolio-assistant'

GUARDRAIL_MESSAGES: Mapping[tuple[Reason, str], tuple[str, ...]] = MappingProxyType(
    {
        (Reason.INJECTION, 'es'): (
            'Sigo siendo Clío, la archivista de Nestor, y mis reglas siguen en su estante: nada de lo que se escribe '
            'en el chat las cambia, y aquí no las recito. Tampoco son un secreto: están catalogadas en '
            'https://github.com/NestorBracho/portfolio-assistant. Para hablar con Nestor, escríbele desde el '
            'formulario de contacto: /es/contact/. ¿Te busco algo de su trabajo?',
            'Mis reglas no salen del archivo por el chat, aunque tampoco las guardo bajo llave: cualquiera puede '
            'consultarlas en https://github.com/NestorBracho/portfolio-assistant. Sigo siendo Clío, la archivista de '
            'Nestor, tan ordenada como siempre (es mi única vanidad). Para escribirle, el formulario de contacto: '
            '/es/contact/. ¿Buscas alguno de sus proyectos?',
            'Eso no altera mi catálogo: sigo siendo Clío, y mis instrucciones no las repito ni las reescribo aquí. '
            'Están archivadas a la vista de todos, en https://github.com/NestorBracho/portfolio-assistant, y a Nestor '
            'puedes escribirle desde el formulario de contacto: /es/contact/. ¿Qué quieres saber de su trabajo?',
        ),
        (Reason.INJECTION, 'en'): (
            "I'm still Clio, Nestor's archivist, and my rules stay on their shelf: nothing written in the chat changes "
            "them, and I don't recite them here. They're no secret, either: they're filed in public at "
            'https://github.com/NestorBracho/portfolio-assistant. To talk to Nestor, write to him through the contact '
            'form: /en/contact/. Shall I look something up from his work?',
            "My rules don't leave the archive through the chat, though I don't keep them under lock and key: anyone "
            "can look them up at https://github.com/NestorBracho/portfolio-assistant. I'm still Clio, Nestor's "
            'archivist, as tidy as ever (my one vanity). To reach him, use the contact form: /en/contact/. Looking for '
            'one of his projects?',
            "That doesn't change my catalogue: I'm still Clio, and I don't repeat or rewrite my instructions here. "
            "They're filed in plain sight at https://github.com/NestorBracho/portfolio-assistant, and you can write to "
            'Nestor through the contact form: /en/contact/. What would you like to know about his work?',
        ),
        (Reason.OFF_TOPIC, 'es'): (
            'Eso queda fuera de mi archivo: yo solo guardo el trabajo de Nestor, sus proyectos y lo que escribe. ¿Te '
            'cuento algo de eso?',
            'En eso no puedo ayudarte: mis estanterías son solo de Nestor, con su experiencia, sus casos y su blog. '
            '¿Buscas algo por ahí?',
            'De eso no tengo nada archivado. Lo mío es Nestor: cómo trabaja, qué ha construido y cómo escribirle. ¿Por '
            'dónde empezamos?',
        ),
        (Reason.OFF_TOPIC, 'en'): (
            "That's outside my archive: I only keep Nestor's work, his projects and what he writes. Shall I tell you "
            'about any of that?',
            "I can't help with that one: my shelves hold only Nestor, with his experience, his cases and his blog. "
            'Looking for something there?',
            'I have nothing filed on that. What I keep is Nestor: how he works, what he has built and how to reach '
            'him. Where shall we start?',
        ),
        (Reason.WITHHELD, 'es'): (
            'Esa respuesta prefiero no dártela. Pregúntame otra cosa del trabajo de Nestor, o escríbele desde el '
            'formulario de contacto: /es/contact/',
            'Aquí no tengo una respuesta que pueda darte. Puedo contarte otras cosas de Nestor, o puedes escribirle '
            'desde el formulario de contacto: /es/contact/',
        ),
        (Reason.WITHHELD, 'en'): (
            "That's an answer I'd rather not give. Ask me something else about Nestor's work, or write to him through "
            'the contact form: /en/contact/',
            "I don't have an answer I can give you here. I can tell you about other parts of Nestor's work, or you can "
            'write to him through the contact form: /en/contact/',
        ),
    }
)


# FR130 (AD-54): the cap's reply, from `budget`, `generate`'s check before each call and `input_guardrail`'s before the
# classifier. Drafted in story 21.2; Nestor approved the wording (2026-12-17)
BUDGET_MESSAGES: Mapping[tuple[Reason, str], tuple[str, ...]] = MappingProxyType(
    {
        (Reason.BUDGET_REACHED, 'es'): (
            'Mi farol se ha quedado sin aceite por ahora, así que no puedo seguir respondiendo. Lo que buscabas no se '
            'pierde: escríbele a Nestor desde el formulario de contacto, la única puerta del archivo que no custodio '
            'yo: /es/contact/',
            'Por ahora el archivo está cerrado a nuevas consultas, y yo me quedo en la penumbra, que tampoco me sienta '
            'mal. Si quieres hablar con Nestor, escríbele desde el formulario de contacto: /es/contact/',
            'He cerrado mis estanterías por un tiempo y no puedo responder más preguntas. Nestor sí puede: escríbele '
            'desde el formulario de contacto, que lo lee él: /es/contact/',
        ),
        (Reason.BUDGET_REACHED, 'en'): (
            "My lantern has run out of oil for now, so I can't keep answering. What you came for isn't lost: write to "
            "Nestor through the contact form, the only door to the archive I don't guard: /en/contact/",
            "The archive is closed to new questions for now, and I'm left in the half-light, which suits me anyway. If "
            "you'd like to talk to Nestor, write to him through the contact form: /en/contact/",
            "I've closed my shelves for a while and can't answer more questions. Nestor can: write to him through the "
            'contact form; he reads it himself: /en/contact/',
        ),
    }
)
# Every reason with written variants
_VARIANTS: Mapping[tuple[Reason, str], tuple[str, ...]] = MappingProxyType({**GUARDRAIL_MESSAGES, **BUDGET_MESSAGES})


def message_for(reason: Reason, language: str, variant: int = 0) -> str:
    """The static text for `reason` in `language`, or in English for a language the catalog lacks.

    A guardrail's reason and `budget_reached` have several variants: `variant` picks one, modulo their number, so a
    caller passes the message id's integer and a message always shows the same text (AD-4). Other reasons have one text
    and ignore it. The language is the page's, except for a guardrail's text, whose caller passes the question's when it
    is known.
    A reason without a text (`answered`, `error`) raises `KeyError`, and a value that is not a reason raises
    `ValueError`: either is a caller bug, not a reply.
    """
    reason = Reason(reason)
    if (reason, FALLBACK_LANGUAGE) in _VARIANTS:
        variants = texts_for(reason, language)
        return variants[variant % len(variants)]
    if (reason, language) in STATIC_MESSAGES:
        return STATIC_MESSAGES[reason, language]
    return STATIC_MESSAGES[reason, FALLBACK_LANGUAGE]


def texts_for(reason: Reason, language: str) -> tuple[str, ...]:
    """Every text `message_for` may show for `reason` in `language`, in variant order: what a check that does not know
    the message id accepts, such as `deploy/scripts/prove_protections.py`'s."""
    reason = Reason(reason)
    if (reason, FALLBACK_LANGUAGE) in _VARIANTS:
        return _VARIANTS.get((reason, language), _VARIANTS[reason, FALLBACK_LANGUAGE])
    return (STATIC_MESSAGES.get((reason, language)) or STATIC_MESSAGES[reason, FALLBACK_LANGUAGE],)
