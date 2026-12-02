"""The one place the core's ports meet their adapters, and the pipeline composition (AD-2, AD-3, AD-11).

The runner is built once per process: `config/wsgi.py` builds it at startup, so a missing API key or log stops
gunicorn from booting. Anything else (tests, management commands) builds it on first use, if at all.
"""

import threading

from django.conf import settings

from assistant.adapters.anthropic_model import AnthropicModel
from assistant.adapters.django_store import DjangoConversationStore
from assistant.adapters.pgvector_knowledge import PgvectorKnowledge
from assistant.adapters.system_clock import SystemClock
from assistant.core.ports import Clock, ConversationStore, KnowledgeSource, LanguageModel
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.persistence.voyage_embeddings import VoyageEmbeddings
from assistant.prompts.versions import load_current


def build_knowledge() -> PgvectorKnowledge:
    """Retrieval over the index (stories 6.1 and 6.2). Without a Voyage key there is no embedder: startup logs it once
    and every turn gets the core alone, degraded as `no_key`, instead of stopping startup."""
    embedder = None
    if settings.VOYAGE_API_KEY:
        embedder = VoyageEmbeddings(settings.EMBEDDING_MODEL, settings.EMBEDDING_DIMENSIONS, settings.VOYAGE_API_KEY)
    return PgvectorKnowledge(embedder, settings.RETRIEVAL_K, model=settings.EMBEDDING_MODEL)


def compose(
    *,
    store: ConversationStore | None = None,
    model: LanguageModel | None = None,
    knowledge: KnowledgeSource | None = None,
    clock: Clock | None = None,
) -> Runner:
    """The pipeline composition, written once (AD-3, AD-22): each adapter left as None is production's. The
    evaluations pass their own store, and offline also their own model and knowledge; the stages, their order and
    the prompt are always these."""
    clock = SystemClock() if clock is None else clock
    prompt = load_current()
    if model is None:
        model = AnthropicModel(settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_API_KEY)
    # One store: the runner saves the messages whose costs `budget` adds up
    if store is None:
        store = DjangoConversationStore(settings.MODEL_PRICES)
    if knowledge is None:
        knowledge = build_knowledge()
    # The pipeline composition: `kill_switch` first, so a disabled turn spends nothing, not even a query; `budget`
    # next, so a turn over the cap reaches neither knowledge nor the model; `generate` renders the core and
    # sections that `knowledge` writes to the turn
    stages = (
        KillSwitch(settings.ASSISTANT_ENABLED),
        Budget(store, settings.ANTHROPIC_MONTHLY_BUDGET_EUR),
        LookUpKnowledge(knowledge),
        Generate(model, clock, SystemPrompt(prompt.version, prompt.hash, prompt.template)),
    )
    return Runner(store, clock, stages)


def build_runner() -> Runner:
    """The runner visitors reach: every adapter production's."""
    return compose()


_runner = None
_lock = threading.Lock()


def get_runner() -> Runner:
    """The process's runner, built on first call. gthread workers may call this concurrently."""
    global _runner
    if _runner is None:
        with _lock:
            if _runner is None:
                _runner = build_runner()
    return _runner
