"""Story 22.3: the semantic cache is evaluated offline, and never served (FR122, NFR37, NFR38; ADR 12, AD-55).

Offline: the look-alike pairs' schema, the first questions a cache could have answered, the embedding through
production's embedding cache, the would-be hits' simulation, ADR 12's rule, and `replay_conversations --semantic`
on a scripted embedder (no Voyage, no Claude), which never prints a question.
"""

import io
import math
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import yaml
from django.core.management import call_command
from django.core.management.base import CommandError

from assistant.core.confidential import find
from assistant.core.ports import PageEvent, Usage
from assistant.persistence.cache_store import EMBEDDING_PREFIX, Breaker, CacheStore
from assistant.persistence.embedding_cache import FAILED, HIT, MISS
from assistant.persistence.voyage_embeddings import EmbeddingError
from config.wiring import build_embedding_cache
from evals import replay as replays
from evals import semantic
from evals.management.commands import replay_conversations
from evals.replay import SimulatedCache, SimulatedClock, StoredConversation, StoredTurn
from evals.semantic import (
    DIFFERENT,
    SAME,
    FirstQuestion,
    Pair,
    PairsError,
    Similarities,
    first_questions,
    just_above,
    parse_pairs,
    propose,
    score_pairs,
    simulate,
)

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
TTL = timedelta(days=7)


def unit(degrees, dimensions=4):
    """A unit vector at `degrees` in the first plane: two of them are cos(their angle) similar."""
    radians = math.radians(degrees)
    return [math.cos(radians), math.sin(radians)] + [0.0] * (dimensions - 2)


class ScriptedEmbeddings:
    """Voyage's `embed_queries` with chosen vectors: each text's angle, 90 degrees (unrelated) when not given."""

    def __init__(self, angles=None, dimensions=4):
        self.angles = angles or {}
        self.dimensions = dimensions
        self.calls = []

    def embed_queries(self, texts):
        texts = list(texts)
        self.calls.append(texts)
        vectors = [unit(self.angles.get(text, 90), self.dimensions) for text in texts]
        usage = Usage(model_id='voyage-4', input_tokens=7 * len(texts), output_tokens=0, stop_reason='embedding')
        return vectors, usage


def embedding_cache(settings, dimensions=4):
    settings.EMBEDDING_DIMENSIONS = dimensions
    cache = SimulatedCache(SimulatedClock(T0), (EMBEDDING_PREFIX,))
    return build_embedding_cache(CacheStore(cache=cache, breaker=Breaker(settings.CACHE_BREAKER_S))), cache


def pair(pair_id, meaning, a, b, language=None):
    return Pair(pair_id, language or pair_id[:2], meaning, a, b)


def raw_pairs(per_language=10, same=5):
    """A valid pairs file's data: `per_language` pairs per language, the first `same` of them of same meaning."""
    entries = []
    for language in ('en', 'es'):
        for index in range(per_language):
            entries.append(
                {
                    'id': f'{language}-pair-{index}',
                    'language': language,
                    'meaning': SAME if index < same else DIFFERENT,
                    'a': f'Question {index} one?',
                    'b': f'Question {index} two?',
                }
            )
    return {'pairs': entries}


# --- The pairs file ---


def test_the_published_pairs_hold_their_schema_and_cover_both_languages_and_meanings():
    pairs = semantic.load_pairs()

    for language in ('en', 'es'):
        counts = Counter(item.meaning for item in pairs if item.language == language)
        assert counts[SAME] >= semantic.MIN_PER_MEANING and counts[DIFFERENT] >= semantic.MIN_PER_MEANING
    # The story's own example: close in wording, different in meaning
    wms = next(item for item in pairs if item.id == 'en-wms-for-or-before')
    assert wms.meaning == DIFFERENT and 'for the WMS' in wms.a and 'before the WMS' in wms.b


def test_the_published_pairs_hold_no_confidential_term_and_no_placeholder(settings):
    text = semantic.PAIRS_PATH.read_text(encoding='utf-8')
    assert '{confidential:' not in text
    terms = settings.CONFIDENTIAL_TERMS
    if terms:
        for item in semantic.load_pairs():
            # Never print a term: only whether one was found, and where
            assert not find(f'{item.a}\n{item.b}', terms), item.id


def test_a_valid_file_parses():
    pairs = parse_pairs(raw_pairs())

    assert len(pairs) == 20 and {item.language for item in pairs} == {'en', 'es'}


def test_every_problem_of_a_broken_file_is_listed_at_once():
    data = raw_pairs()
    entries = data['pairs']
    entries[1]['id'] = entries[0]['id']
    entries[2]['meaning'] = 'similar'
    entries[3]['b'] = '¿' + entries[3]['a'].upper() + '  '
    entries[4]['id'] = 'es-wrong-prefix'
    del entries[5]['b']
    entries[6]['extra'] = 'x'
    entries[7]['a'] = 'one\ntwo'

    with pytest.raises(PairsError) as raised:
        parse_pairs(data)

    message = str(raised.value)
    for problem in (
        'the id is repeated',
        'meaning must be one of',
        'the same question once normalised',
        'must start with its language',
        'missing fields b',
        'unknown fields extra',
        'a must be one non-empty line',
    ):
        assert problem in message


def test_too_few_pairs_of_a_meaning_in_a_language_fail():
    with pytest.raises(PairsError) as raised:
        parse_pairs(raw_pairs(per_language=10, same=4))

    assert 'en: 4 pairs of same meaning, at least 5 needed' in str(raised.value)
    with pytest.raises(PairsError, match='non-empty list'):
        parse_pairs({'pairs': []})
    with pytest.raises(PairsError, match='at least 10 needed'):
        parse_pairs(raw_pairs(per_language=9, same=5))


def test_the_header_documents_every_field():
    header = semantic.PAIRS_PATH.read_text(encoding='utf-8').split('\npairs:', 1)[0]
    for name in semantic.FIELDS:
        assert re.search(rf'^#\s+{name}\b|^#\s+a, b\b', header, re.MULTILINE), name
    assert yaml.safe_load(semantic.PAIRS_PATH.read_text(encoding='utf-8'))['pairs']


# --- The first questions ---


def turn(question, at=T0, language='en', path='/en/', trigger=None, events=()):
    return StoredTurn(at=at, question=question, page_language=language, page_path=path, trigger=trigger, events=events)


def test_only_a_first_question_a_cache_could_have_answered_counts():
    event = PageEvent(id='scroll-cases', path='/en/', at=T0)
    conversations = [
        StoredConversation((turn('Later one?', at=T0 + timedelta(hours=2)), turn('Second turn, never counted'))),
        StoredConversation((turn('', trigger='welcome'),)),
        StoredConversation((turn('   '),)),
        StoredConversation((turn('With events?', events=(event,)),)),
        StoredConversation((turn('Please remember me next time.'),)),
        StoredConversation((turn('Earlier one?', at=T0 + timedelta(hours=1)),)),
    ]

    questions, left_out = first_questions(conversations)

    assert [question.question for question in questions] == ['Earlier one?', 'Later one?']
    assert left_out == Counter({'trigger': 1, 'empty': 1, 'page_events': 1, 'remember': 1})


# --- Embedding through the embedding cache ---


def test_a_repeated_text_is_embedded_once_and_a_second_run_reads_the_cache(settings):
    cache, store = embedding_cache(settings)
    embedder = ScriptedEmbeddings({'A?': 0, 'B?': 30})

    first = semantic.embed(['A?', 'B?', 'A?'], cache, embedder)
    second = semantic.embed(['A?', 'B?'], cache, embedder)

    assert embedder.calls == [['A?', 'B?']]
    assert first.texts == 3 and first.embedded == 2 and first.cache == Counter({MISS: 2})
    assert second.embedded == 0 and second.cache == Counter({HIT: 2}) and second.usages == []
    assert second.vectors['B?'] == pytest.approx(unit(30))
    # In memory, under the embedding cache's prefix only: never the text
    assert store.writes == Counter({EMBEDDING_PREFIX: 2})


def test_a_failed_read_is_embedded_and_not_stored(settings):
    cache, store = embedding_cache(settings)

    class FailingReads:
        def lookup(self, text):
            looked_up = cache.lookup(text)
            return type(looked_up)(key=looked_up.key, vector=None, outcome=FAILED)

        def store(self, key, vector):
            raise AssertionError('a failed read is not stored')

    embedded = semantic.embed(['A?'], FailingReads(), ScriptedEmbeddings())

    assert embedded.cache == Counter({FAILED: 1}) and embedded.embedded == 1 and 'A?' in embedded.vectors
    assert store.writes == Counter()


# --- The simulation ---


def question(text, at=T0, language='en', path='/en/'):
    return FirstQuestion(at, text, language, path)


def similarities(questions, angles):
    return Similarities(questions, {item.question: unit(angles[item.question]) for item in questions})


def test_a_close_question_hits_a_live_entry_of_the_same_page_and_a_hit_stores_nothing():
    questions = [
        question('stored', at=T0),
        question('close', at=T0 + timedelta(hours=1)),  # cos 20 = 0.940
        question('close again', at=T0 + timedelta(hours=2)),  # 0.940 from stored, a hit
        question('other page', at=T0 + timedelta(hours=3), path='/en/cases/'),
        question('other language', at=T0 + timedelta(hours=4), language='es'),
        question('far', at=T0 + timedelta(hours=5)),  # cos 60 = 0.5
    ]
    angles = {'stored': 0, 'close': 20, 'close again': 20, 'other page': 0, 'other language': 0, 'far': 60}

    assert simulate(similarities(questions, angles), 0.93, TTL).hits == 2
    assert simulate(similarities(questions, angles), 0.95, TTL).hits == 1  # 'close again' hits 'close', now an entry


def test_an_entry_past_its_lifetime_gives_no_hit():
    questions = [question('stored', at=T0), question('again', at=T0 + TTL)]

    assert simulate(similarities(questions, {'stored': 0, 'again': 0}), 0.9, TTL).hits == 0
    questions[1] = question('again', at=T0 + TTL - timedelta(seconds=1))
    assert simulate(similarities(questions, {'stored': 0, 'again': 0}), 0.9, TTL).hits == 1


def test_a_hit_on_the_same_normalised_question_is_counted_as_exact():
    questions = [
        question('What does Nestor do?', at=T0),
        question('what does nestor do?', at=T0 + timedelta(hours=1)),
        question('What does Nestor build?', at=T0 + timedelta(hours=2)),
    ]
    angles = {'What does Nestor do?': 0, 'what does nestor do?': 0, 'What does Nestor build?': 10}

    hits = simulate(similarities(questions, angles), 0.95, TTL)

    assert (hits.hits, hits.exact, hits.beyond_exact) == (2, 1, 1)


def test_a_hit_stores_nothing_so_paraphrases_do_not_chain():
    questions = [
        question('a', at=T0),
        question('b', at=T0 + timedelta(hours=1)),  # 20 degrees from a: 0.940, a hit
        question('c', at=T0 + timedelta(hours=2)),  # 20 from b (never stored), 40 from a: 0.766, a miss
    ]

    assert simulate(similarities(questions, {'a': 0, 'b': 20, 'c': 40}), 0.93, TTL).hits == 1


def test_a_repeat_hits_even_when_its_vector_is_below_the_threshold():
    """The exact answer cache sits in front: the same question once normalised hits, whatever its similarity."""
    questions = [question('Hire Nestor?', at=T0), question('hire nestor?', at=T0 + timedelta(hours=1))]

    hits = simulate(similarities(questions, {'Hire Nestor?': 0, 'hire nestor?': 30}), 0.99, TTL)

    assert (hits.hits, hits.exact) == (1, 1)


def test_exact_is_what_the_exact_cache_alone_would_have_hit():
    """A paraphrase served by the semantic cache stores nothing, so its later repeat hits the semantic cache's entry
    in the combined run, but the exact cache alone had stored the paraphrase: the repeat is not beyond exact."""
    questions = [
        question('stored', at=T0),
        question('paraphrase', at=T0 + timedelta(hours=1)),
        question('paraphrase', at=T0 + timedelta(hours=2)),
    ]

    hits = simulate(similarities(questions, {'stored': 0, 'paraphrase': 10}), 0.95, TTL)

    assert (hits.hits, hits.exact, hits.beyond_exact) == (2, 1, 1)


def test_a_missing_page_path_is_the_empty_path():
    questions = [question('stored', at=T0, path=None), question('again', at=T0 + timedelta(hours=1), path='')]

    assert simulate(similarities(questions, {'stored': 0, 'again': 0}), 0.9, TTL).hits == 1


# --- ADR 12's rule ---


@pytest.mark.parametrize(
    ('similarity', 'expected'),
    [(0.912, '0.913'), (0.9125, '0.913'), (0.9129999, '0.913'), (0.0, '0.001'), (1.0, '1.001')],
)
def test_the_threshold_is_the_smallest_step_strictly_above(similarity, expected):
    assert just_above(similarity) == Decimal(expected)


def scored(angles_by_pair):
    """Pairs whose sides are `angle` apart, by id: (meaning, angle)."""
    pairs, vectors = [], {}
    for pair_id, (meaning, angle) in angles_by_pair.items():
        pairs.append(pair(pair_id, meaning, f'{pair_id} a', f'{pair_id} b'))
        vectors[f'{pair_id} a'], vectors[f'{pair_id} b'] = unit(0), unit(angle)
    return score_pairs(pairs, vectors)


def test_the_rule_proposes_just_above_the_closest_different_pair_in_either_language():
    pairs = scored({'en-a': (DIFFERENT, 30), 'es-b': (DIFFERENT, 25), 'en-c': (SAME, 5)})  # 0.866, 0.906
    questions = [question('stored', at=T0), question('close', at=T0 + timedelta(hours=1))]

    proposal = propose(pairs, similarities(questions, {'stored': 0, 'close': 10}), TTL)  # 0.985

    assert proposal.threshold == just_above(math.cos(math.radians(25)))
    assert proposal.hits.beyond_exact == 1


def test_the_rule_says_no_when_only_exact_repeats_would_hit():
    pairs = scored({'en-a': (DIFFERENT, 30), 'es-b': (DIFFERENT, 25)})
    questions = [question('Same?', at=T0), question('same?', at=T0 + timedelta(hours=1))]

    proposal = propose(pairs, similarities(questions, {'Same?': 0, 'same?': 0}), TTL)

    assert proposal.threshold is None and 'no hit beyond the exact answer cache' in proposal.reason


def test_the_rule_says_no_when_a_different_pair_is_identical_in_meaning_space():
    proposal = propose(scored({'en-a': (DIFFERENT, 0)}), similarities([], {}), TTL)

    assert proposal.threshold is None and 'no threshold below 1' in proposal.reason
    # Floating point rarely reaches 1 exactly: 0.9995 rounds up to 1.000, which only identical vectors would reach
    near = propose(scored({'en-a': (DIFFERENT, math.degrees(math.acos(0.9995)))}), similarities([], {}), TTL)
    assert near.threshold is None and 'no threshold below 1' in near.reason


# --- The command ---

QUESTIONS = ('What did Nestor build for the WMS?', 'What did Nestor make for the warehouse system?', 'Hola?')
# The pairs the command reads, with their sides' angles: en different 30 degrees apart (0.866), es different 25
# (0.906), en same 5 (0.996), es same 40 (0.766). One side is also a first question: embedded once.
PAIRS = (
    (pair('en-diff', DIFFERENT, QUESTIONS[0], 'What did Nestor build before the WMS?'), 30),
    (pair('en-same', SAME, 'How can I hire Nestor?', 'How do I hire Nestor?'), 5),
    (pair('es-diff', DIFFERENT, '¿Qué construyó Nestor para el WMS?', '¿Qué construyó Nestor antes del WMS?'), 25),
    (pair('es-same', SAME, '¿Cómo contrato a Nestor?', '¿Qué hago para contratar a Nestor?'), 40),
)


@pytest.fixture
def command(monkeypatch, settings):
    settings.ANTHROPIC_API_KEY = 'production-key'
    settings.REPLAY_ANTHROPIC_API_KEY = ''
    settings.VOYAGE_API_KEY = 'voyage-key'
    settings.EMBEDDING_DIMENSIONS = 4
    conversations = (
        StoredConversation((turn(QUESTIONS[0], at=T0), turn('A follow-up, never counted', at=T0))),
        StoredConversation((turn(QUESTIONS[1], at=T0 + timedelta(hours=1)),)),
        StoredConversation((turn(QUESTIONS[2], at=T0 + timedelta(hours=2), language='es', path='/es/'),)),
        StoredConversation((turn('', trigger='welcome'),)),
    )
    limits = []

    def read_stored(now, limit=None):
        limits.append(limit)
        return replays.Selection(conversations, emptied=1)

    monkeypatch.setattr(replays, 'read_stored', read_stored)
    monkeypatch.setattr(semantic, 'load_pairs', lambda: tuple(item for item, _ in PAIRS))
    angles = {QUESTIONS[0]: 0, QUESTIONS[1]: 10}
    for item, angle in PAIRS:
        angles.setdefault(item.a, 0)
        angles[item.b] = angle
    embedder = ScriptedEmbeddings(angles)
    monkeypatch.setattr(replay_conversations.Command, '_embedder', lambda self: embedder)

    def call(*args):
        out, err = io.StringIO(), io.StringIO()
        try:
            call_command('replay_conversations', '--semantic', *args, stdout=out, stderr=err)
        except CommandError as error:
            return out.getvalue(), err.getvalue(), str(error), embedder
        return out.getvalue(), err.getvalue(), None, embedder

    call.limits = limits
    return call


def test_the_semantic_run_prints_counts_and_the_rule_s_threshold_and_never_a_question(command):
    out, err, error, embedder = command('--limit', '7')

    assert error is None
    for title in (
        'Semantic cache estimate',
        'Semantic cache: what was embedded',
        'Semantic cache: look-alike pairs',
        'Semantic cache: candidate thresholds',
        "Semantic cache: ADR 12's rule",
        "Semantic cache spend (the instance's Voyage key, not a message)",
    ):
        assert title in out
    assert command.limits == [7]
    assert re.search(r'first questions counted:\s+3\n', out)
    assert re.search(r'first questions left out, trigger:\s+1\n', out.split('Semantic cache: what')[0])
    # Per language: the closest different pair, the threshold it alone would set, the farthest same pair
    assert re.search(r'en highest different:\s+0\.8660 \(en-diff\)', out)
    assert re.search(r'en alone would set:\s+0\.867\n', out)
    assert re.search(r'es highest different:\s+0\.9063 \(es-diff\)', out)
    assert re.search(r'es lowest same:\s+0\.7660 \(es-same\)', out)
    # The rule: just above the higher of the two languages
    assert re.search(r'threshold:\s+0\.907\n', out)
    assert re.search(
        r'0\.907:\s+1 would-be hits \(1 beyond exact\), 0 wrong hits on pairs \(en 0, es 0\), '
        r'same pairs hit en 1 of 1, es 0 of 1',
        out,
    )
    assert re.search(r'0\.88:\s+1 would-be hits \(1 beyond exact\), 1 wrong hits on pairs \(en 0, es 1\)', out)
    assert re.search(r'0\.85:\s+1 would-be hits \(1 beyond exact\), 2 wrong hits on pairs \(en 1, es 1\)', out)
    assert 'no: ADR 12 serves no semantic hit in phase 6' in out
    assert re.search(r'embedding:\s+1 calls', out)
    # Voyage once, every distinct text once (a first question that is also a pair's side included), the follow-up never
    assert len(embedder.calls) == 1 and len(embedder.calls[0]) == len(set(embedder.calls[0])) == 10
    assert 'A follow-up, never counted' not in embedder.calls[0]
    printed = out + err
    for text in (*QUESTIONS, 'voyage-key', 'production-key'):
        assert text not in printed


def test_a_voyage_failure_is_a_command_error_and_prints_no_result(command, monkeypatch):
    def refuse(texts):
        raise EmbeddingError('Voyage answered 401: unauthorized')

    monkeypatch.setattr(ScriptedEmbeddings, 'embed_queries', lambda self, texts: refuse(texts))

    out, _, error, _ = command()

    assert error is not None and 'Voyage could not embed' in error
    assert 'Semantic cache estimate' in out and 'candidate thresholds' not in out


def test_a_broken_pairs_file_is_a_command_error(command, monkeypatch):
    def broken():
        raise PairsError('semantic_pairs.yaml:\n- pair 1: not a mapping')

    monkeypatch.setattr(semantic, 'load_pairs', broken)

    out, _, error, embedder = command()

    assert error is not None and 'not a mapping' in error and embedder.calls == [] and out == ''


def test_the_semantic_run_needs_no_claude_key_but_refuses_without_voyage_s(command, settings):
    settings.VOYAGE_API_KEY = ''

    out, _, error, embedder = command()

    assert error is not None and 'VOYAGE_API_KEY' in error
    assert embedder.calls == [] and out == ''


def test_the_semantic_estimate_makes_no_call(command, settings):
    settings.VOYAGE_API_KEY = ''

    out, _, error, embedder = command('--estimate-only')

    assert error is None and 'most it can cost' in out and embedder.calls == []


def test_the_semantic_run_refuses_a_spend_limit_below_its_bound(command):
    out, _, error, embedder = command('--max-spend-eur', '0.0000001')

    assert error is not None and 'above --max-spend-eur' in error
    assert 'Semantic cache estimate' in out and embedder.calls == []


@pytest.mark.parametrize(
    'flags',
    [('--runs', 'after'), ('--router', 'on'), ('--no-prompt-cache-answering',), ('--no-prompt-cache-classifier',)],
)
def test_the_semantic_run_refuses_the_replay_s_own_options(command, flags):
    _, _, error, embedder = command(*flags)

    assert error is not None and 'does not apply' in error and embedder.calls == []
