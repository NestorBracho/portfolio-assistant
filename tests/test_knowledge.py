"""The `knowledge` stage and the `file_knowledge` adapter (FR3, AD-8, AD-17), and the core's size and content (FR14)."""

import ast
import dataclasses
import math
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from assistant.adapters.file_knowledge import FileKnowledge
from assistant.core.ports import Exchange, Knowledge, KnowledgeSource
from assistant.core.stages.generate import Generate
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.turn import Continue, Turn
from assistant.prompts.versions import LOG_PATH, TEMPLATE_PATH, load_current, prompt_hash, read_log, read_text
from tests.fakes import FakeClock, FakeKnowledgeSource, FakeLanguageModel

REPO = Path(__file__).resolve().parent.parent
LOG_SOURCE_ID = 'knowledge/log.md'
HISTORY = (Exchange(question='Who is Nestor?', answer='A developer.'),)

# FR14: the log is the core, always in the prompt, and stays under about 1,500 tokens (phase 1 allowed 5,000).
LOG_TOKEN_LIMIT = 1_500
CORE_SECTIONS = ['Quién es', 'Disponibilidad', 'Qué ofrece', 'Secciones del sitio', 'Sobre Clio']
BYTES_PER_TOKEN = 3


def estimate_tokens(text):
    """An offline estimate of Claude's token count that errs high: ceil(UTF-8 bytes / 3).

    Claude's tokenizer averages roughly 3.5 to 4 characters per token on English and somewhat fewer on Spanish
    Markdown. Counting UTF-8 bytes (an accented letter is two) and dividing by 3 overestimates both, with no tokenizer
    package, network access or API key.
    """
    return math.ceil(len(text.encode('utf-8')) / BYTES_PER_TOKEN)


def _turn(question='What does Nestor do?', history=HISTORY, **page):
    return Turn(
        conversation_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        started_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        question=question,
        page_language='en',
        history=history,
        **page,
    )


# The stage


def test_the_stage_writes_the_sources_knowledge_and_nothing_else():
    source = FakeKnowledgeSource()
    turn = _turn()

    outcome = LookUpKnowledge(source)(turn)

    assert isinstance(outcome, Continue)
    assert outcome.turn.knowledge == source.knowledge
    assert dataclasses.replace(outcome.turn, knowledge=None) == turn
    assert source.calls == [(turn.question, turn.history)]


def test_the_stage_passes_the_page_title_to_the_source():
    source = FakeKnowledgeSource()

    LookUpKnowledge(source)(_turn(page_path='/en/cases/wms/', page_title='Rebuilding a WMS'))
    LookUpKnowledge(source)(_turn())

    assert source.page_titles == ['Rebuilding a WMS', None]


def test_a_source_error_propagates():
    class BrokenSource:
        def knowledge_for(self, question, history, *, page_title=None):
            raise OSError('the disk is gone')

    with pytest.raises(OSError):
        LookUpKnowledge(BrokenSource())(_turn())


def test_the_turn_field_names_the_knowledge_stage_as_its_writer():
    field = next(f for f in dataclasses.fields(Turn) if f.name == 'knowledge')
    assert field.metadata['writer'] == 'knowledge'


def test_only_the_knowledge_stage_writes_turn_knowledge():
    """AD-17: no other module sets `knowledge=` (or passes `**` arguments) when it builds or replaces a turn."""
    writers = []
    paths = sorted(path for package in ('assistant', 'config') for path in (REPO / package).rglob('*.py'))
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in ('Turn', 'replace') and any(kw.arg in ('knowledge', None) for kw in node.keywords):
                writers.append(path.relative_to(REPO).as_posix())
    # From story 20.2 the stage writes it twice: from the source, and from an answer cache hit
    assert set(writers) == {'assistant/core/stages/knowledge.py'}


# The adapter


def test_the_adapter_returns_the_log_and_its_source_id_whatever_the_question():
    adapter = FileKnowledge()

    assert isinstance(adapter, KnowledgeSource)
    for question, history in [('What does Nestor do?', ()), ('¿Qué stack usa?', HISTORY), ('', ())]:
        assert adapter.knowledge_for(question, history) == Knowledge(text=read_log(), source_ids=(LOG_SOURCE_ID,))


def test_the_adapter_reads_the_path_the_hash_covers():
    knowledge = FileKnowledge().knowledge_for('q', ())
    assert load_current().hash == prompt_hash(read_text(TEMPLATE_PATH), knowledge.text)
    assert LOG_PATH.relative_to(REPO).as_posix() == LOG_SOURCE_ID


def test_a_crlf_or_bom_log_is_returned_as_lf_without_bom(tmp_path):
    log = tmp_path / 'log.md'
    log.write_bytes('﻿# Log\r\n\r\nNestor écrit.\r\n'.encode())

    knowledge = FileKnowledge(log).knowledge_for('q', ())

    assert knowledge.text == '# Log\n\nNestor écrit.\n'
    assert prompt_hash('t', knowledge.text) == prompt_hash('t', read_text(log))


def test_the_text_is_otherwise_unchanged(tmp_path):
    text = '  # Log\n\nTrailing spaces stay.   \n\n\n'
    log = tmp_path / 'log.md'
    log.write_bytes(text.encode())
    assert FileKnowledge(log).knowledge_for('q', ()).text == text


def test_an_edit_after_startup_is_not_picked_up(tmp_path):
    log = tmp_path / 'log.md'
    log.write_text('first', encoding='utf-8')
    adapter = FileKnowledge(log)

    log.write_text('second', encoding='utf-8')

    assert adapter.knowledge_for('q', ()).text == 'first'


def test_a_missing_log_fails_at_construction(tmp_path):
    path = tmp_path / 'missing.md'
    with pytest.raises(FileNotFoundError, match='missing.md'):
        FileKnowledge(path)


@pytest.mark.parametrize('text', ['', '   \r\n\t\n'], ids=['empty', 'whitespace'])
def test_a_blank_log_fails_at_construction(tmp_path, text):
    path = tmp_path / 'blank.md'
    path.write_bytes(text.encode())
    with pytest.raises(ValueError, match='blank.md'):
        FileKnowledge(path)


def test_read_log_is_none_without_a_log(tmp_path):
    assert read_log(tmp_path / 'missing.md') is None


# The pipeline, end to end without the model


def test_the_real_log_lands_inside_the_log_tags_of_the_prompt():
    turn = LookUpKnowledge(FileKnowledge())(_turn()).turn
    prompt = load_current()
    generate = Generate(FakeLanguageModel(), FakeClock(), prompt)

    rendered = generate.render(turn).text

    assert f'<log>\n{read_log()}\n</log>' in rendered
    assert turn.knowledge.source_ids == (LOG_SOURCE_ID,)


# The core: its size budget and what it holds (FR14)


def _budget_error(text):
    """The failure message when the log's estimate is over the budget, else None."""
    estimate = estimate_tokens(text)
    if estimate <= LOG_TOKEN_LIMIT:
        return None
    return (
        f'the log is estimated at {estimate} tokens, over the limit of about {LOG_TOKEN_LIMIT} (FR14). '
        f'Estimator: ceil(UTF-8 bytes / {BYTES_PER_TOKEN}), which errs high. Move detail from {LOG_SOURCE_ID} to an '
        'indexed file in knowledge/.'
    )


def test_the_log_stays_under_the_token_budget():
    text = read_log()
    assert text is not None, f'the log {LOG_PATH} does not exist'
    error = _budget_error(text)
    assert error is None, error


def _core():
    text = read_log()
    assert text is not None, f'the log {LOG_PATH} does not exist'
    return text


def test_the_core_holds_who_nestor_is_his_availability_offer_the_site_and_clio():
    headings = [line.removeprefix('## ') for line in _core().splitlines() if line.startswith('## ')]
    assert headings == CORE_SECTIONS


CURRENT_PHASE = 4


def test_the_core_says_clio_is_in_the_current_phase():
    core = ' '.join(_core().split())
    assert [int(n) for n in re.findall(r'fase (\d+) de siete', core)] == [CURRENT_PHASE]


def test_clio_md_marks_only_the_core_s_phase_as_in_progress():
    """The core and knowledge/clio.md's "Las siete fases" list must agree on the current phase."""
    text = (LOG_PATH.parent / 'clio.md').read_text(encoding='utf-8')
    section = text.split('## Las siete fases', 1)[1].split('\n## ', 1)[0]
    in_progress = re.findall(r'^(\d+)\. [^\n]*: en curso\.?$', section, flags=re.MULTILINE)
    assert [int(n) for n in in_progress] == [CURRENT_PHASE]


@pytest.mark.parametrize(('text', 'tokens'), [('', 0), ('abc', 1), ('abcd', 2), ('é', 1), ('ééé', 2)])
def test_the_estimate_counts_utf8_bytes_over_three_rounded_up(text, tokens):
    assert estimate_tokens(text) == tokens


def test_a_log_over_the_budget_fails_with_the_estimate_limit_and_estimator():
    at_limit = 'a' * (LOG_TOKEN_LIMIT * BYTES_PER_TOKEN)
    assert _budget_error(at_limit) is None

    error = _budget_error(at_limit + 'a')

    assert error is not None
    assert f'estimated at {LOG_TOKEN_LIMIT + 1} tokens' in error
    assert f'limit of about {LOG_TOKEN_LIMIT}' in error
    assert f'ceil(UTF-8 bytes / {BYTES_PER_TOKEN})' in error
