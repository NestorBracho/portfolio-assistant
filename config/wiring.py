"""The one place the core's ports meet their adapters, and the pipeline composition (AD-2, AD-3, AD-11).

The runner is built once per process: `config/wsgi.py` builds it at startup, so a missing API key or log stops
gunicorn from booting. Anything else (tests, management commands) builds it on first use, if at all.
"""

import threading

from django.conf import settings

from assistant.adapters.anthropic_model import AnthropicModel
from assistant.adapters.django_store import DjangoConversationStore
from assistant.adapters.file_knowledge import FileKnowledge
from assistant.adapters.system_clock import SystemClock
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.prompts.versions import load_current


def build_runner() -> Runner:
    clock = SystemClock()
    prompt = load_current()
    model = AnthropicModel(settings.ANTHROPIC_MODEL_CHEAP, settings.ANTHROPIC_API_KEY)
    # One store: the runner saves the messages whose costs `budget` adds up
    store = DjangoConversationStore(settings.MODEL_PRICES)
    # The pipeline composition: `kill_switch` first, so a disabled turn spends nothing, not even a query; `budget`
    # next, so a turn over the cap reaches neither knowledge nor the model; `generate` renders the log that
    # `knowledge` writes to the turn
    stages = (
        KillSwitch(settings.ASSISTANT_ENABLED),
        Budget(store, settings.ANTHROPIC_MONTHLY_BUDGET_EUR),
        LookUpKnowledge(FileKnowledge()),
        Generate(model, clock, SystemPrompt(prompt.version, prompt.hash, prompt.template)),
    )
    return Runner(store, clock, stages)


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
