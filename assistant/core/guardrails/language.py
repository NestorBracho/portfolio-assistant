"""The question's language, told by a pure heuristic, so a guardrail's reply answers in it (AD-4, AD-45).

`question_language(text)` is `es`, `en`, or None when it cannot tell: an empty text (a trigger turn), a text with no
word of either list, or a tie. Each frequent function word or greeting of a language scores one for it (compared folded,
so accents do not matter), and each `¿`, `¡` or `ñ` one for Spanish. URLs and paths are left out first, since
`/en/contact/` says nothing about the visitor's language. Words both languages write (`a`, `no`, `me`, `he`, `son`,
`has`, `as`) are in neither list, and the two lists share no word. From story 17.3 the classifier's answer comes first;
this is its fallback. Standard library only (AD-1).
"""

import re

from assistant.core.confidential import fold

ES = 'es'
EN = 'en'

_WORDS = {
    ES: frozenset(
        'el la los las lo de del que y en un una unos unas por para con es esta estan se su sus al como mas pero '
        'ya o este esto ese eso porque cuando muy sin sobre tambien hasta hay donde quien quienes desde todo todos '
        'nos les ni otro otra otros cual cuales cuanto cuantos mi mis tu tus te ti yo eres puedes tiene tienen hace '
        'hizo sabes dime cuentame algo nada ha han hola gracias buenas buenos adios soy estoy fue'.split()
    ),
    EN: frozenset(
        'the an of to and in is it you that was for on are with his they at be this have from or had by but not '
        'what all were we when your can there which she do does did how their if will up about out then them these '
        'so some her would make like him into more could who its now my than been should tell show give any '
        'hi hello hey thanks thank please i am im youre whats where why'.split()
    ),
}
_SPANISH_MARKS = ('¿', '¡', 'ñ', 'Ñ')
_URL = re.compile(r'https?://\S+|www\.\S+|(?<!\w)/[\w/.-]*')
_WORD = re.compile(r'[a-z]+')


def question_language(text: str) -> str | None:
    """`es` or `en` when the text's words tell, else None."""
    if not text or not text.strip():
        return None
    text = _URL.sub(' ', text)
    scores = {ES: sum(text.count(mark) for mark in _SPANISH_MARKS), EN: 0}
    for word in _WORD.findall(fold(text).replace("'", '').replace('’', '')):
        for language, words in _WORDS.items():
            if word in words:
                scores[language] += 1
    if scores[ES] == scores[EN]:
        return None
    return ES if scores[ES] > scores[EN] else EN
