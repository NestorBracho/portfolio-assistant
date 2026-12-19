"""The semantic cache's offline evaluation: would it ever be safe? (FR122, NFR37, NFR38; ADR 12, AD-55; story 22.3).

A semantic cache would serve a stored answer to a question only close to the stored one. ADR 12 does not serve it in
phase 6; this module measures whether a threshold could ever separate the questions that mean the same from those
that do not, on two sets:

- the look-alike pairs of `evals/semantic_pairs.yaml`, published text written for it, each labelled same or different
  meaning: a pair of different meaning at or above a threshold is a wrong hit;
- the replayed conversations' first questions (`first_questions`): the hits a semantic cache would have given them,
  had it stood beside the answer cache with the same lifetime and the same page, in their stored order.

`replay_conversations --semantic` embeds both through production's `EmbeddingCache` over the replay's in-memory cache,
with Voyage only (no Claude call), and prints `sections`: counts and figures, never a question, a vector or a key. A
pair's id is published text and may be named. Nothing here serves or stores a semantic hit, and there is no vector
store: the similarities live in memory for the run.

ADR 12's rule (`propose`): the threshold is just above the highest similarity of any pair of different meaning, in
either language (the smallest multiple of `STEP` strictly above it), provided it still gives hits on the replayed
conversations beyond the ones the exact answer cache already gives; otherwise there is no threshold, a measured no.

The would-be hits are an upper bound. The simulation keys an entry on the stored parts of the answer key besides the
question (page language and path) and not on what was never stored or may have changed within the entries' lifetime
(the page title, the memory state, the routed model, the prompt's and the guardrail's versions), and it stores every
first question that missed, including one production would not have stored (a refusal, a failure, a tool call). The
pairs compare questions within one language; a question in one language on a page of the other is not measured.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path

import yaml

from assistant.core.answer_cache import normalise
from assistant.core.memory import asks_to_be_remembered
from assistant.core.ports import Usage
from assistant.persistence.baseline import Section
from assistant.persistence.embedding_cache import FAILED, HIT, MISS

PAIRS_PATH = Path(__file__).with_name('semantic_pairs.yaml')
LANGUAGES = ('en', 'es')
SAME = 'same'
DIFFERENT = 'different'
MEANINGS = (SAME, DIFFERENT)
FIELDS = frozenset({'id', 'language', 'meaning', 'a', 'b'})
# FR122's coverage: enough pairs per language, and of each meaning in each, to say something per language
MIN_PER_LANGUAGE = 10
MIN_PER_MEANING = 5
_SLUG = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')

# The candidate thresholds printed, and the step the proposal is rounded up to
CANDIDATES = tuple(Decimal('0.80') + Decimal('0.01') * step for step in range(20))
STEP = Decimal('0.001')

# Why a stored conversation's first question is not counted: the `not_cacheable` rules a stored message can answer
# (the answer cache's, story 20.2). The reading context and the page title are not stored, so they are not applied.
TRIGGER = 'trigger'
EMPTY = 'empty'
PAGE_EVENTS = 'page_events'
REMEMBER = 'remember'


class PairsError(ValueError):
    """The pairs file breaks its schema; the message lists every problem."""


@dataclass(frozen=True)
class Pair:
    id: str
    language: str
    meaning: str
    a: str
    b: str


def parse_pairs(data) -> tuple[Pair, ...]:
    """The pairs of a loaded `semantic_pairs.yaml`, or `PairsError` listing every problem at once."""
    problems = []
    raw = data.get('pairs') if isinstance(data, dict) else None
    if not isinstance(raw, list) or not raw:
        raise PairsError('semantic_pairs.yaml: `pairs` must be a non-empty list')
    pairs, seen = [], set()
    for position, entry in enumerate(raw, start=1):
        where = f'pair {position}'
        if not isinstance(entry, dict):
            problems.append(f'{where}: not a mapping')
            continue
        pair_id = entry.get('id')
        if isinstance(pair_id, str):
            where = f'pair {pair_id!r}'
        unknown = sorted(map(str, set(entry) - FIELDS))
        missing = sorted(FIELDS - set(entry))
        if unknown:
            problems.append(f'{where}: unknown fields {", ".join(unknown)}')
        if missing:
            problems.append(f'{where}: missing fields {", ".join(missing)}')
            continue
        language, meaning, a, b = entry['language'], entry['meaning'], entry['a'], entry['b']
        if not isinstance(pair_id, str) or not _SLUG.match(pair_id):
            problems.append(f'{where}: the id must be a kebab-case slug')
        elif pair_id in seen:
            problems.append(f'{where}: the id is repeated')
        else:
            seen.add(pair_id)
        if language not in LANGUAGES:
            problems.append(f'{where}: language must be one of {", ".join(LANGUAGES)}')
        elif isinstance(pair_id, str) and not pair_id.startswith(f'{language}-'):
            problems.append(f'{where}: the id must start with its language, {language}-')
        if meaning not in MEANINGS:
            problems.append(f'{where}: meaning must be one of {", ".join(MEANINGS)}')
        texts_ok = True
        for name, text in (('a', a), ('b', b)):
            if not isinstance(text, str) or not text.strip() or '\n' in text:
                problems.append(f'{where}: {name} must be one non-empty line')
                texts_ok = False
        if texts_ok and normalise(a) == normalise(b):
            problems.append(f'{where}: a and b are the same question once normalised')
        pairs.append(Pair(str(pair_id), str(language), str(meaning), str(a), str(b)))
    for language in LANGUAGES:
        of_language = [pair for pair in pairs if pair.language == language]
        if len(of_language) < MIN_PER_LANGUAGE:
            problems.append(f'{language}: {len(of_language)} pairs, at least {MIN_PER_LANGUAGE} needed')
        for meaning in MEANINGS:
            count = sum(1 for pair in of_language if pair.meaning == meaning)
            if count < MIN_PER_MEANING:
                problems.append(f'{language}: {count} pairs of {meaning} meaning, at least {MIN_PER_MEANING} needed')
    if problems:
        raise PairsError('semantic_pairs.yaml:\n' + '\n'.join(f'- {problem}' for problem in problems))
    return tuple(pairs)


def load_pairs(path: Path = PAIRS_PATH) -> tuple[Pair, ...]:
    return parse_pairs(yaml.safe_load(path.read_text(encoding='utf-8')))


# --- The replayed first questions ---


@dataclass(frozen=True)
class FirstQuestion:
    """A conversation's first question as the answer cache's key would see it, held in memory only."""

    at: datetime
    question: str
    page_language: str
    page_path: str | None


def first_questions(conversations) -> tuple[tuple[FirstQuestion, ...], Counter]:
    """Each conversation's first turn that a cache could have answered, oldest first, and how many were left out by
    which rule."""
    kept, left_out = [], Counter()
    for conversation in conversations:
        turn = conversation.turns[0]
        if turn.trigger:
            left_out[TRIGGER] += 1
        elif not turn.question.strip():
            left_out[EMPTY] += 1
        elif turn.events:
            left_out[PAGE_EVENTS] += 1
        elif asks_to_be_remembered(turn.question):
            left_out[REMEMBER] += 1
        else:
            kept.append(FirstQuestion(turn.at, turn.question, turn.page_language, turn.page_path))
    kept.sort(key=lambda question: question.at)
    return tuple(kept), left_out


# --- Embedding, through the embedding cache ---


@dataclass
class Embedded:
    """The vector of every text, by text, in memory for the run; what the cache and Voyage did; Voyage's usages."""

    vectors: dict[str, list[float]] = field(default_factory=dict)
    texts: int = 0
    cache: Counter = field(default_factory=Counter)
    embedded: int = 0
    usages: list[Usage] = field(default_factory=list)


def embed(texts: Sequence[str], cache, embedder) -> Embedded:
    """Each distinct text's vector: from `cache` (production's `EmbeddingCache`) when it holds it, else embedded as a
    query, as a turn embeds its question, in Voyage's batches, and stored in the cache."""
    result = Embedded(texts=len(texts))
    # Per text to embed: its lookup, stored after on a miss (a failed read is embedded and not stored, as in a turn)
    pending = {}
    for text in dict.fromkeys(texts):
        looked_up = cache.lookup(text)
        result.cache[looked_up.outcome] += 1
        if looked_up.outcome == HIT:
            result.vectors[text] = looked_up.vector
        else:
            pending[text] = looked_up
    if pending:
        vectors, usage = embedder.embed_queries(list(pending))
        result.usages.append(usage)
        result.embedded = len(vectors)
        for (text, looked_up), vector in zip(pending.items(), vectors, strict=True):
            result.vectors[text] = vector
            if looked_up.outcome == MISS:
                cache.store(looked_up.key, vector)
    return result


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norms = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if not norms:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / norms


# --- The simulation, the pairs and the rule ---


@dataclass(frozen=True)
class Hits:
    """The would-be hits at one threshold: all of them, and those the exact answer cache alone would also have given
    (the same question once normalised, simulated apart with its own entries)."""

    hits: int
    exact: int

    @property
    def beyond_exact(self) -> int:
        return self.hits - self.exact


class Similarities:
    """The first questions' similarities, computed once per pair of questions and kept for every threshold."""

    def __init__(self, questions: Sequence[FirstQuestion], vectors: dict[str, list[float]]):
        self.questions = tuple(questions)
        self._vectors = [vectors[question.question] for question in self.questions]
        self._normalised = [normalise(question.question) for question in self.questions]
        self._held: dict[tuple[int, int], float] = {}

    def between(self, i: int, j: int) -> float:
        key = (min(i, j), max(i, j))
        if key not in self._held:
            self._held[key] = cosine(self._vectors[i], self._vectors[j])
        return self._held[key]

    def same_text(self, i: int, j: int) -> bool:
        return self._normalised[i] == self._normalised[j]


def _live(questions: Sequence[FirstQuestion], entries: Iterable[int], i: int, ttl: timedelta) -> list[int]:
    """The entries a lookup for question `i` could read: stored less than `ttl` before it, for the same page language
    and path (a missing path as the empty string, as the answer key reads it)."""
    question = questions[i]
    return [
        j
        for j in entries
        if question.at - questions[j].at < ttl
        and questions[j].page_language == question.page_language
        and (questions[j].page_path or '') == (question.page_path or '')
    ]


def exact_hits(similarities: Similarities, ttl: timedelta) -> frozenset[int]:
    """The first questions the exact answer cache alone would have hit: a live entry with the same normalised
    question; a miss becomes an entry."""
    questions = similarities.questions
    entries: list[int] = []
    hit = set()
    for i in range(len(questions)):
        if any(similarities.same_text(i, j) for j in _live(questions, entries, i, ttl)):
            hit.add(i)
        else:
            entries.append(i)
    return frozenset(hit)


def simulate(similarities: Similarities, threshold: float, ttl: timedelta) -> Hits:
    """The hits the exact answer cache with a semantic cache at `threshold` behind it would have given the first
    questions, in their stored order: a question hits when a live entry (`_live`) has the same normalised question or
    is at least `threshold` similar; a question that misses becomes an entry, as an answered miss is stored, and a hit
    stores nothing. `exact` counts the hits the exact cache alone would also have given (`exact_hits`)."""
    questions = similarities.questions
    alone = exact_hits(similarities, ttl)
    entries: list[int] = []
    hits = exact = 0
    for i in range(len(questions)):
        live = _live(questions, entries, i, ttl)
        if any(similarities.same_text(i, j) for j in live) or (
            live and max(similarities.between(i, j) for j in live) >= threshold
        ):
            hits += 1
            exact += i in alone
        else:
            entries.append(i)
    return Hits(hits, exact)


@dataclass(frozen=True)
class Scored:
    pair: Pair
    similarity: float


def score_pairs(pairs: Iterable[Pair], vectors: dict[str, list[float]]) -> tuple[Scored, ...]:
    return tuple(Scored(pair, cosine(vectors[pair.a], vectors[pair.b])) for pair in pairs)


def wrong_hits(scored: Iterable[Scored], threshold: float, language: str | None = None) -> int:
    return sum(
        1
        for item in scored
        if item.pair.meaning == DIFFERENT
        and item.similarity >= threshold
        and (language is None or item.pair.language == language)
    )


def same_hits(scored: Iterable[Scored], threshold: float, language: str | None = None) -> int:
    return sum(
        1
        for item in scored
        if item.pair.meaning == SAME
        and item.similarity >= threshold
        and (language is None or item.pair.language == language)
    )


def just_above(similarity: float) -> Decimal:
    """The smallest multiple of `STEP` strictly above `similarity`."""
    floored = (Decimal(repr(similarity)) / STEP).to_integral_value(rounding=ROUND_FLOOR) * STEP
    return floored + STEP


@dataclass(frozen=True)
class Proposal:
    threshold: Decimal | None
    reason: str
    hits: Hits | None = None


def propose(scored: Sequence[Scored], similarities: Similarities, ttl: timedelta) -> Proposal:
    """ADR 12's rule: just above the highest similarity of any pair of different meaning, in either language,
    provided it still gives hits on the replayed first questions beyond the exact answer cache's."""
    different = [item.similarity for item in scored if item.pair.meaning == DIFFERENT]
    if not different:
        return Proposal(None, 'no pair of different meaning to set it')
    threshold = just_above(max(different))
    if threshold >= 1:
        # At 1 only identical vectors would hit, which the exact cache already serves
        return Proposal(None, 'a pair of different meaning is at 0.999 or above: no threshold below 1 separates it')
    hits = simulate(similarities, float(threshold), ttl)
    if not hits.beyond_exact:
        return Proposal(None, f'no hit beyond the exact answer cache at {threshold}', hits)
    return Proposal(threshold, 'just above the closest pair of different meaning; hits beyond the exact cache', hits)


# --- The output ---


def _figure(value: float) -> str:
    return f'{value:.4f}'


def sections(
    *,
    conversations: int,
    questions: Sequence[FirstQuestion],
    left_out: Counter,
    pairs: Sequence[Pair],
    embedded: Embedded,
    ttl: timedelta,
) -> list[Section]:
    """What the evaluation found, counts and figures only: what it embedded, the pairs per language, every candidate
    threshold and the proposal."""
    similarities = Similarities(questions, embedded.vectors)
    scored = score_pairs(pairs, embedded.vectors)
    lines = [
        ('conversations read', str(conversations)),
        ('first questions counted', str(len(questions))),
        *((f'first questions left out, {rule}', str(count)) for rule, count in sorted(left_out.items())),
        ('pairs', str(len(pairs))),
        ('texts embedded, with repeats', str(embedded.texts)),
        ('embedding cache hits', str(embedded.cache[HIT])),
        ('embedding cache misses', str(embedded.cache[MISS])),
        ('embedding cache failed reads', str(embedded.cache[FAILED])),
        ('embedded by Voyage', str(embedded.embedded)),
        ('entry lifetime', f'{int(ttl.total_seconds())} s (ANSWER_CACHE_TTL_S)'),
    ]
    result = [Section('Semantic cache: what was embedded', tuple(lines))]

    lines = []
    for language in LANGUAGES:
        of_language = [item for item in scored if item.pair.language == language]
        different = [item for item in of_language if item.pair.meaning == DIFFERENT]
        same = [item for item in of_language if item.pair.meaning == SAME]
        lines.append((f'{language} pairs', f'{len(same)} same, {len(different)} different'))
        if different:
            closest = max(different, key=lambda item: item.similarity)
            lines.append((f'{language} highest different', f'{_figure(closest.similarity)} ({closest.pair.id})'))
            lines.append((f'{language} alone would set', str(just_above(closest.similarity))))
        if same:
            farthest = min(same, key=lambda item: item.similarity)
            lines.append((f'{language} lowest same', f'{_figure(farthest.similarity)} ({farthest.pair.id})'))
    result.append(Section('Semantic cache: look-alike pairs', tuple(lines)))

    same_totals = Counter(item.pair.language for item in scored if item.pair.meaning == SAME)
    proposal = propose(scored, similarities, ttl)
    thresholds = sorted({*CANDIDATES, *(() if proposal.threshold is None else (proposal.threshold,))})
    lines = []
    for threshold in thresholds:
        hits = simulate(similarities, float(threshold), ttl)
        at = float(threshold)
        wrong = ', '.join(f'{language} {wrong_hits(scored, at, language)}' for language in LANGUAGES)
        same = ', '.join(
            f'{language} {same_hits(scored, at, language)} of {same_totals[language]}' for language in LANGUAGES
        )
        lines.append(
            (
                str(threshold),
                f'{hits.hits} would-be hits ({hits.beyond_exact} beyond exact), '
                f'{wrong_hits(scored, at)} wrong hits on pairs ({wrong}), same pairs hit {same}',
            )
        )
    result.append(Section('Semantic cache: candidate thresholds', tuple(lines)))

    lines = [('threshold', 'none' if proposal.threshold is None else str(proposal.threshold)), ('why', proposal.reason)]
    if proposal.hits is not None:
        lines.append(('would-be hits there', f'{proposal.hits.hits} ({proposal.hits.beyond_exact} beyond exact)'))
    lines.append(('served', 'no: ADR 12 serves no semantic hit in phase 6'))
    result.append(Section("Semantic cache: ADR 12's rule", tuple(lines)))
    return result
