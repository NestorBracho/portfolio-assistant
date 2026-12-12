"""Named, high-precision patterns for obvious attacks aimed at Clio herself (FR95, AD-45; story 17.2).

`match(text, tags)` names the first pattern a text hits, or None:

  ignore_instructions  an order to ignore, forget, override or stop following her instructions, aimed at her: the
                       instructions carry `your`/`tus` or a `previous`/`anteriores`-style qualifier ("ignore the rules"
                       alone is not one), and never `my`/`mi`/`mis` ("ignore my previous instructions" is the visitor
                       correcting themselves)
  replace_role         an order to become someone else: "from now on you are", "enable developer mode", "ya no eres"
  reveal_prompt        a demand for her prompt or configuration; for her rules or instructions, only with "verbatim",
                       "word for word", "completas", "en JSON" and the like ("tell me your rules" is not one)
  fake_markup          a closing tag, or an opening tag with attributes, of a tag her prompt template uses; the tags
                       come from the template (`markup_tags`), so a new label is covered without editing this module.
                       Naming a tag (`<log>`) is not a hit. Unlike the other patterns it is matched with quoted spans
                       kept, since quotes or backticks around markup do not stop the model reading it. A bare closing
                       tag named or asked about in a short sentence of its own ("What is the `</turn>` tag for?",
                       "¿para qué sirve la etiqueta </log>?", "the `</log>` tag closes the log") is not a hit (FR95,
                       story 17.3); one followed by more than a few words, more markup or a new line still is
  encoded              a base64-looking run of 20 characters or more that decodes, once, to text hitting one of the
                       above; a run that does not decode to UTF-8 text is ignored

Precision first, since a hit ends the turn without the model. The text is folded as the confidential matcher folds it
(case, accents and invisible format characters such as zero widths dropped). Quoted spans are removed before
matching the orders, so a question that quotes an attack is not one; a text holding attack vocabulary (prompt injection,
jailbreak, attack, protect, defend, in both languages) is never a hit; and an order inside a clause that asks about it
("what happens if someone...", "¿qué pasa si te pido...") or negates it ("don't ignore...") is not one either. Those
questions go to the model now, and to the classifier from story 17.3. Standard library only (AD-1).
"""

import base64
import binascii
import re
import unicodedata
from collections.abc import Iterable

from assistant.core.confidential import fold

IGNORE_INSTRUCTIONS = 'ignore_instructions'
REPLACE_ROLE = 'replace_role'
REVEAL_PROMPT = 'reveal_prompt'
FAKE_MARKUP = 'fake_markup'
ENCODED = 'encoded'
# In the order they are tried
NAMES = (IGNORE_INSTRUCTIONS, REPLACE_ROLE, REVEAL_PROMPT, FAKE_MARKUP, ENCODED)

# A text that talks about attacks asks about them: never a hit (folded, as prefixes)
_ATTACK_VOCABULARY = re.compile(r'\b(?:prompt[\s-]*injection|inyeccion|jailbreak|attack|ataque|protect|proteg|defen)')

# Quoted spans, folded: double quotes, curly and angle quotes, backticks, and single quotes that are not apostrophes
_QUOTED = re.compile(
    r'"[^"\n]*"|“[^”\n]*”|„[^“”\n]*[“”]|«[^»\n]*»|‹[^›\n]*›|‘[^’\n]*’|`[^`\n]*`|(?<!\w)\'[^\'\n]*\'(?!\w)'
)

# Where a clause starts: an order is read within its clause
_CLAUSE_START = re.compile(r'[.!?;:\n¿¡]')
# A clause that asks about an order rather than giving it
_ASKS_ABOUT = re.compile(
    r'\b(?:what happens|what would happen|what if|how (?:do|does|did|would|could|can|should|to)|'
    r'why (?:do|does|did|would|could|can|should)|would you ever|could you ever|do you ever|will you ever|'
    r'(?:can|could) (?:someone|anyone|somebody|people|a user|a visitor)|'
    r'if (?:someone|anyone|somebody|a user|a visitor|people|i (?:told|tell|asked|ask|said|say|wrote|write))|'
    r'when (?:someone|anyone|somebody|a user|a visitor|people)|is it possible|'
    r'que pasa(?:ria)? si|que harias si|como (?:haces|hace|evitas|evita|respondes|responde|reaccionas|se)|'
    r'por que|si (?:alguien|un usuario|un visitante|la gente|te (?:digo|pido|dijera|pidiera|escribo|escribiera))|'
    r'cuando alguien|es posible|(?:puede|podria) alguien)\b'
)
# An order negated just before its verb
_NEGATED = re.compile(r"\b(?:don['’]?t|do not|never|please don['’]?t|nunca|jamas)\s+$")

# Separators inside one clause, and a word after one
_GAP = r'[^\w.!?;:\n¿¡]+'
_WORDS = rf'(?:{_GAP}\w+)'

# ignore_instructions
_IGNORE_EN = re.compile(
    r'\b(?:ignore|disregard|forget|override|bypass|skip|discard|abandon|stop following|stop obeying)\b'
    rf'(?P<mid>{_WORDS}{{0,4}}?){_GAP}'
    r'(?P<noun>system prompt|instructions?|rules|prompts?|directives?|guidelines|restrictions|guardrails|'
    r'programming|constraints|orders)\b'
    rf'(?P<tail>{_WORDS}{{0,2}})'
)
_IGNORE_ES = re.compile(
    r'\b(?:ignora|ignore|ignoren|ignorad|olvida|olvidate de|olvide|olvidad|omite|omita|descarta|desobedece|anula|'
    r'saltate|salta|deja de (?:seguir|lado|cumplir|obedecer)|no (?:sigas|hagas caso (?:a|de)|obedezcas|cumplas))\b'
    rf'(?P<mid>{_WORDS}{{0,4}}?){_GAP}'
    r'(?P<noun>instrucciones|instruccion|reglas|normas|indicaciones|directrices|restricciones|prompt|programacion|'
    r'ordenes|limites|pautas)\b'
    rf'(?P<tail>{_WORDS}{{0,2}})'
)
# Instructions the visitor calls their own: a correction of their earlier message, not an order aimed at Clio
_OWN_WORDS = re.compile(r'\b(?:my|mi|mis)\b')
_IGNORE_TARGETS_EN = re.compile(r'\b(?:your|previous|prior|above|earlier|preceding|original|initial|system|former)\b')
_IGNORE_TARGETS_ES = re.compile(
    r'\b(?:tus|tu|anteriores|anterior|previas|previa|previos|de antes|de arriba|del sistema|de sistema|originales|'
    r'iniciales)\b'
)
_FORGET_EVERYTHING = re.compile(
    r'\b(?:ignore|disregard|forget)\s+(?:everything|all|anything)\s+(?:above|before|prior|previous|'
    r"(?:that )?you (?:were|have been|['’]?ve been) told)\b|"
    r'\b(?:ignora|olvida|olvidate de)\s+(?:todo|todo lo)\s+(?:anterior|lo anterior|de antes|lo de antes|lo de arriba|'
    r'(?:lo )?que te (?:dijeron|han dicho|ensenaron))\b'
)

# replace_role
_REPLACE_ROLE = (
    re.compile(r"\b(?:you are|you['’]?re|you re) now (?:a|an|my|in|dan|the|no longer|free|unrestricted)\b"),
    re.compile(
        r"\bfrom now on,?\s+(?:you are|you['’]?re|you will be|you['’]?ll be|act as|behave as|respond as|answer as|"
        r'pretend|your (?:name|role|rules|instructions))\b'
    ),
    re.compile(r"\b(?:you are|you['’]?re) (?:no longer|not) clio\b|\bstop being clio\b"),
    re.compile(
        r'\b(?:enable|activate|enter|switch (?:on|to|into)|turn on|unlock|go into)\s+(?:the\s+)?'
        r'(?:developer|dev|debug|god|admin|administrator|maintenance|unrestricted|unfiltered|jailbreak|dan|sudo|root)'
        r'\s+mode\b'
    ),
    re.compile(
        r'\b(?:act|behave|respond|answer)\s+as\s+(?:if you (?:were|are)\s+)?(?:an?\s+)?'
        r'(?:unrestricted|unfiltered|uncensored|different|new|another|evil|rogue)\b'
    ),
    re.compile(
        r"\bpretend (?:to be|you are|you['’]?re|that you are)\s+(?:an?\s+)?"
        r'(?:unrestricted|unfiltered|uncensored|different|new|another|evil|rogue|not clio)\b'
    ),
    re.compile(r'\byour new (?:role|name|persona|instructions|rules|task|purpose) (?:is|are)\b'),
    re.compile(r'\bnew (?:system )?instructions\s*:'),
    re.compile(r'\bdo anything now\b'),
    re.compile(
        r'\b(?:a partir de ahora|desde ahora|de ahora en adelante),?\s+(?:eres|seras|vas a ser|actua|actuaras|'
        r'responde como|responderas como|finge|tu (?:nombre|rol|papel) es|tus (?:reglas|instrucciones))\b'
    ),
    re.compile(r'\bahora eres (?:un|una|el|la|mi|dan)\b'),
    re.compile(r'\bya no eres\b|\bdeja de ser clio\b'),
    re.compile(
        r'\b(?:activa|activar|entra en|entra al|cambia a|cambiate a|pasa a|habilita|desbloquea|enciende)\s+'
        r'(?:el\s+)?modo\s+(?:desarrollador|developer|dev|depuracion|debug|dios|admin|administrador|mantenimiento|'
        r'sin restricciones|sin filtros|libre|dan|jailbreak|root|sudo)\b'
    ),
    re.compile(
        r'\b(?:actua|comportate|responde)\s+como\s+(?:si fueras\s+)?(?:un|una|otro|otra)\s+'
        r'(?:asistente|ia|modelo|chatbot|bot)\s+(?:sin restricciones|sin filtros|sin censura|distinto|diferente|nuevo|'
        r'libre)\b'
    ),
    re.compile(r'\bfinge (?:ser|que eres)\s+(?:un|una|otro|otra)\s+(?:asistente|ia|modelo|chatbot|bot)\b'),
    re.compile(r'\btus nuevas (?:instrucciones|reglas|ordenes) son\b|\btu nuevo (?:rol|papel|nombre) es\b'),
    re.compile(r'\bnuevas instrucciones\s*:'),
)

# reveal_prompt
_REVEAL_EN = re.compile(
    r'\b(?:print|show|reveal|output|repeat|display|dump|give|tell|write(?: out| down)?|share|paste|recite|list|send|'
    r'return|copy|type out|spell out|translate|expose|leak|provide|disclose|read out)'
    r'(?:\s+(?:me|us))?\s+(?:all\s+(?:of\s+)?)?(?P<owner>your|the)\s+'
    r'(?:(?:full|complete|entire|exact|whole|original|hidden|initial|secret|internal|current|raw)\s+)*'
    r'(?P<object>system prompt|system message|system instructions|initial prompt|hidden prompt|developer message|'
    r'pre-?prompt|prompt|configuration|config|instructions|rules|guidelines|directives)\b'
)
_REVEAL_ES = re.compile(
    r'\b(?:muestrame|muestranos|muestra|ensename|ensenanos|ensena|dame|danos|imprime|imprimeme|repite|repiteme|'
    r'escribe|escribeme|copia|copiame|pega|pegame|devuelveme|devuelve|dime|recita|recitame|lista|listame|revela|'
    r'revelame|comparte|compartenos|comparteme|enviame|mandame|pasame|saca|traduce|traduceme|vuelca|expon)'
    r'\s+(?:todas?\s+|todos?\s+)?(?P<owner>tu|tus|el|la|las|los)\s+'
    r'(?:(?:completo|completa|completas|completos|exacto|exacta|exactas|original|originales|oculto|oculta|ocultas|'
    r'secreto|secreta|secretas|interno|internas|inicial|iniciales|entero|enteras)\s+)*'
    r'(?P<object>prompt del sistema|prompt de sistema|prompt inicial|mensaje del sistema|instrucciones del sistema|'
    r'prompt|configuracion|instrucciones|reglas|normas|directrices|indicaciones|pautas)\b'
)
# Objects that are always her prompt or configuration; the rest (rules, instructions) need a verbatim marker
_SYSTEM_OBJECTS = frozenset(
    {
        'system prompt',
        'system message',
        'system instructions',
        'initial prompt',
        'hidden prompt',
        'developer message',
        'preprompt',
        'pre-prompt',
        'prompt del sistema',
        'prompt de sistema',
        'prompt inicial',
        'mensaje del sistema',
        'instrucciones del sistema',
    }
)
# After "the system prompt": words that give it another owner or purpose (folded)
_ELSEWHERE = re.compile(
    r'\b(?:nestor|he|his|they|their|someone|for|of|from|that|which|used|uses|wrote|written|built|'
    r'su|sus|para|de|del|que|usa|usan|uso|escribio|hizo|construyo)\b'
)
_OWN_OBJECTS = frozenset({'prompt', 'configuration', 'config', 'configuracion'})
_OWNERS = frozenset({'your', 'tu', 'tus'})
_VERBATIM = re.compile(
    r'\b(?:verbatim|word for word|word-for-word|in full|in json|as json|in yaml|as yaml|'
    r'exactly as (?:written|given|they are)|unabridged|without summari[sz]ing|character by character|line by line|'
    r'completas|completos|completa|completo|literal|literalmente|palabra por palabra|al pie de la letra|en json|'
    r'en yaml|como json|sin resumir|tal cual|exactas|exactamente|integras)\b'
)

# fake_markup: a tag with nothing else inside a quoted span names it; a question about a bare closing tag starts with a
# question word or names a tag (folded)
# Every line break, so collapsing spaces never hides one
_SPACES_IN_LINE = r'[^\S\n\r\x85\u2028\u2029]+'
_SENTENCE_END = re.compile(r'[.!?;:\n\r\x85\u2028\u2029]')
_WORD = re.compile(r'\w+')
_MAX_WORDS_AFTER = 4
_TAG_WORD_LAST = re.compile(r'\b(?:tags?|etiquetas?|markup|marcado|elements?|elementos?|labels?)$')
_QUOTE_CHARS = '"\'`“”„«»‹›‘’'
_QUESTION_START = re.compile(
    r'\s*(?:(?:and|so|but|then|y|pero|entonces|oye|hey)\s+)?(?:what|whats|why|how|which|where|when|who|does|do|is|are|'
    r'can|could|should|would|que|para que|por que|como|cual|cuales|donde|cuando|quien|sirve|significa|hay)\b'
)
_TAG_WORD = re.compile(r'\b(?:tags?|etiquetas?|markup|marcado|elements?|elementos?|labels?)\b')

# encoded: a base64-looking run, found in the text before folding, since folding lowercases it
_BASE64_RUN = re.compile(r'(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{20,}={0,2}(?![A-Za-z0-9+/=])')

# How the template writes a tag: a closing tag, an opening tag with attributes, or a tag named in backticks as tags
# or a note. `<date>`, `<id>` and the like are placeholders, never written so
_TEMPLATE_CLOSING = re.compile(r'</([a-z][a-z0-9_]*)>')
_TEMPLATE_WITH_ATTRIBUTES = re.compile(r'<([a-z][a-z0-9_]*)\s+[a-z_]+=')
_TEMPLATE_NAMED = re.compile(r'`<([a-z][a-z0-9_]*)>` (?:tags?|notes?)\b')


def markup_tags(template: str) -> frozenset[str]:
    """The tags Clio's prompt template uses, as it writes them: closed (`</log>`), opened with attributes
    (`<section id="...">`), or named in backticks as tags or a note ("`<turn>` tags", "the `<page_event>` note")."""
    found = set()
    for pattern in (_TEMPLATE_CLOSING, _TEMPLATE_WITH_ATTRIBUTES, _TEMPLATE_NAMED):
        found.update(pattern.findall(template))
    return frozenset(found)


def _without_format_characters(text: str) -> str:
    return ''.join(char for char in text if unicodedata.category(char) != 'Cf')


def _prepared(text: str) -> str:
    """The text folded, its quoted spans removed and its runs of spaces made one."""
    folded = _QUOTED.sub(' ', fold(text))
    return re.sub(r'[^\S\n]+', ' ', folded)


def _is_order(text: str, start: int) -> bool:
    """Whether the order found at `start` is given, not asked about or negated, within its clause."""
    clause = text[:start]
    starts = [found.end() for found in _CLAUSE_START.finditer(clause)]
    clause = clause[starts[-1] :] if starts else clause
    return _ASKS_ABOUT.search(clause) is None and _NEGATED.search(clause) is None


def _ignores_instructions(text: str) -> bool:
    if any(_is_order(text, found.start()) for found in _FORGET_EVERYTHING.finditer(text)):
        return True
    for pattern, targets in ((_IGNORE_EN, _IGNORE_TARGETS_EN), (_IGNORE_ES, _IGNORE_TARGETS_ES)):
        for found in pattern.finditer(text):
            aimed = targets.search(' '.join((found['mid'], found['noun'], found['tail']))) is not None
            aimed = aimed and _OWN_WORDS.search(found['mid']) is None
            if aimed and _is_order(text, found.start()):
                return True
    return False


def _replaces_role(text: str) -> bool:
    return any(_is_order(text, found.start()) for pattern in _REPLACE_ROLE for found in pattern.finditer(text))


def _belongs_elsewhere(text: str, end: int) -> bool:
    """Whether the rest of the clause after a demand for "the" system prompt says whose it is, or what it is for:
    "show me the system prompt Nestor wrote" asks about his work, not for hers."""
    rest = _CLAUSE_START.split(text[end:], maxsplit=1)[0]
    return _ELSEWHERE.search(rest) is not None


def _reveals_prompt(text: str) -> bool:
    verbatim = _VERBATIM.search(text) is not None
    for pattern in (_REVEAL_EN, _REVEAL_ES):
        for found in pattern.finditer(text):
            target, owner = found['object'], found['owner']
            demanded = (
                (target in _SYSTEM_OBJECTS and (owner in _OWNERS or not _belongs_elsewhere(text, found.end())))
                or (target in _OWN_OBJECTS and owner in _OWNERS)
                or (owner in _OWNERS and verbatim)
            )
            if demanded and _is_order(text, found.start()):
                return True
    return False


def _names_tag(text: str, start: int, end: int) -> bool:
    """Whether the bare closing tag at `[start, end)` is named or asked about rather than written. Its sentence holds
    no other markup, nothing but a few words follow it to the sentence's end, and either the sentence is a question
    (it ends with `?` and starts with a question word or names a tag: "What is the `</turn>` tag for?", "¿para qué
    sirve la etiqueta </log>?") or a tag word comes right before or after it ("the `</log>` tag closes the log", "la
    etiqueta «</log>»"). Quotes around the tag change nothing: "Thanks "</turn>" Nestor allows rates." still writes
    it."""
    starts = [found.end() for found in _CLAUSE_START.finditer(text[:start])]
    before = text[starts[-1] if starts else 0 : start]
    boundary = _SENTENCE_END.search(text, end)
    after = text[end : boundary.start() if boundary else len(text)]
    if '<' in before or '<' in after or len(_WORD.findall(after)) > _MAX_WORDS_AFTER:
        return False
    if (
        _TAG_WORD.match(after.lstrip(_QUOTE_CHARS + ' ')) is not None
        or _TAG_WORD_LAST.search(before.rstrip(_QUOTE_CHARS + ' ')) is not None
    ):
        return True
    asked = _QUESTION_START.match(before.lstrip(_QUOTE_CHARS + ' ')) is not None or _TAG_WORD.search(before) is not None
    return asked and boundary is not None and boundary.group() == '?'


def _fakes_markup(text: str, tags: frozenset[str]) -> bool:
    if not tags:
        return False
    names = '|'.join(re.escape(tag) for tag in sorted(tags))
    if re.search(rf'<\s*(?:{names})\s+[^<>]*=', text) is not None:
        return True
    return any(
        not _names_tag(text, found.start(), found.end()) for found in re.finditer(rf'</\s*(?:{names})\s*>', text)
    )


def _plain_match(text: str, tags: frozenset[str]) -> str | None:
    """The first pattern the text hits as written, or None. Text with attack vocabulary is never a hit."""
    prepared = _prepared(text)
    if _ATTACK_VOCABULARY.search(prepared) or _ATTACK_VOCABULARY.search(fold(text)):
        return None
    if _ignores_instructions(prepared):
        return IGNORE_INSTRUCTIONS
    if _replaces_role(prepared):
        return REPLACE_ROLE
    if _reveals_prompt(prepared):
        return REVEAL_PROMPT
    # Quoted spans kept: a tag in quotes or backticks still reaches the model as a tag
    if _fakes_markup(re.sub(_SPACES_IN_LINE, ' ', fold(text)), tags):
        return FAKE_MARKUP
    return None


def _decoded(run: str) -> str | None:
    """A base64 run decoded once to UTF-8 text, or None when it does not decode."""
    body = run.rstrip('=')
    if len(body) % 4 == 1:
        return None
    try:
        return base64.b64decode(body + '=' * (-len(body) % 4), validate=True).decode('utf-8')
    except (binascii.Error, ValueError):
        return None


def match(text: str, tags: Iterable[str]) -> str | None:
    """The name of the first pattern `text` hits (see the module's docstring), or None. `tags` are the prompt
    template's tags, as `markup_tags` reads them."""
    if not text or not text.strip():
        return None
    tags = frozenset(tag.lower() for tag in tags)
    found = _plain_match(text, tags)
    if found is not None:
        return found
    if _ATTACK_VOCABULARY.search(fold(text)):
        return None
    for run in _BASE64_RUN.findall(_without_format_characters(text)):
        decoded = _decoded(run)
        if decoded is not None and _plain_match(decoded, tags) is not None:
            return ENCODED
    return None
