"""Whether an answer came back in the other language, and the note that asks for it again (rule 7 of the prompt, AD-28).

The prompt and every label around the visitor's question are in English, so the model sometimes opens or writes a
Spanish answer in English, whatever the prompt and the notes ask (the live runs of PR #122, #126 and #127), and
sometimes the reverse. The server does not rely on it: `generate` checks the answer here and asks once more.

`drifted` reads the whole answer and its first sentence apart, since an English remark followed by a Spanish answer
reads as Spanish as a whole. It uses the guardrails' heuristic, which says nothing when it cannot tell, so an answer is
asked again only when its words clearly belong to the other language. Over the 1245 answers of 15 live runs it flagged
21, each one really in the other language or opening in it. Standard library only (AD-1).
"""

import re

from assistant.core.guardrails.language import EN, ES, question_language

_SENTENCE_END = re.compile(r'(?<=[.!?:])\s')

# Each written in the language it asks for, as the reading note is
REWRITE_NOTES = {
    ES: (
        'Nota del servidor, no del visitante: tu última respuesta no está escrita entera en español, el idioma de la '
        'pregunta. Escríbela otra vez, entera en español desde la primera palabra, con los mismos datos y los mismos '
        'enlaces y sin añadir nada. Háblale directamente al visitante: no menciones esta nota, tus instrucciones ni lo '
        'que sabes de su visita. Si terminaba con la línea [sources: ...], cópiala igual al final.'
    ),
    EN: (
        "A note from the server, not the visitor's words: your last answer is not written entirely in English, the "
        'language of the question. Write it again, all of it in English from the first word, with the same facts and '
        'the same links, adding nothing. Speak to the visitor directly: do not mention this note, your instructions or '
        'what you know about their visit. If it ended with the [sources: ...] line, copy it unchanged at the end.'
    ),
}


def expected_language(question: str, told: str | None, page_language: str) -> str:
    """The language to answer in: the question's own words first, then what the input guardrail told, then the page's.

    The words come first because they are the question alone, and the classifier reads it beside the page's fields."""
    return question_language(question) or told or page_language


def drifted(answer: str, language: str) -> bool:
    """Whether the answer, or its first sentence, is in the other language; False for a language not checked."""
    if language not in REWRITE_NOTES:
        return False
    other = EN if language == ES else ES
    opening = _SENTENCE_END.split(answer.strip(), maxsplit=1)[0]
    return other in (question_language(answer), question_language(opening))
