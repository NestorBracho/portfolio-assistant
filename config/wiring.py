"""The one place the core's ports meet their adapters, and the pipeline composition (AD-2, AD-3, AD-11).

The runner is built once per process: `config/wsgi.py` builds it at startup, so a missing API key or log stops
gunicorn from booting. Anything else (tests, management commands) builds it on first use, if at all.
"""

import functools
import threading
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import caches

from assistant.adapters.anthropic_classifier import AnthropicClassifier
from assistant.adapters.anthropic_model import AnthropicModel
from assistant.adapters.django_leads import DjangoLeadStore, LeadLimits
from assistant.adapters.django_store import DjangoConversationStore
from assistant.adapters.google_calendar import GoogleCalendar
from assistant.adapters.pgvector_knowledge import PgvectorKnowledge
from assistant.adapters.pgvector_lookup import PgvectorLookup
from assistant.adapters.redis_answer_cache import RedisAnswerCache
from assistant.adapters.system_clock import SystemClock
from assistant.api import mcp
from assistant.core import guardrails, tools
from assistant.core.catalog import Catalog, CatalogEntry, EntryKind
from assistant.core.guardrails.patterns import markup_tags
from assistant.core.messages import GUARDRAIL_MESSAGES
from assistant.core.ports import (
    AnswerCache,
    Calendar,
    Clock,
    ConversationStore,
    InputClassifier,
    KnowledgeLookup,
    KnowledgeSource,
    LanguageModel,
    LeadStore,
    ToolDefinition,
)
from assistant.core.runner import Runner
from assistant.core.stages.budget import Budget
from assistant.core.stages.cache import Cache
from assistant.core.stages.generate import Generate, SystemPrompt
from assistant.core.stages.input_guardrail import InputGuardrail
from assistant.core.stages.kill_switch import KillSwitch
from assistant.core.stages.knowledge import LookUpKnowledge
from assistant.core.stages.output_guardrail import OutputGuardrail
from assistant.core.stages.router import Router
from assistant.persistence.cache_store import CacheStore
from assistant.persistence.embedding_cache import EmbeddingCache
from assistant.persistence.voyage_embeddings import VoyageEmbeddings
from assistant.prompts.catalog import load_catalog, public_catalog
from assistant.prompts.versions import (
    GUARD_VERSION,
    GUARDRAIL_PROMPT_PATH,
    CurrentPrompt,
    guard_hash,
    load_current,
    read_text,
    read_tool_descriptions,
)

# Clio's tools, fixed here (AD-29): the order they are sent in, and in which the prompt hash covers them
CLIO_TOOLS = (
    tools.GET_CASE_STUDY,
    tools.GET_STACK,
    tools.GET_AVAILABLE_SLOTS,
    tools.CREATE_CONTACT_REQUEST,
    tools.NAVIGATE_TO,
    tools.FORGET_CONVERSATION,
)
# The tools that read the index, built from the lookup alone
_TOOL_FACTORIES = {tools.GET_CASE_STUDY: tools.get_case_study, tools.GET_STACK: tools.get_stack}
# The public MCP server's tools (AD-31): exactly these two, read-only, never the calendar's, the lead's, navigation or
# forgetting
MCP_TOOLS = (tools.GET_CASE_STUDY, tools.GET_STACK)


def site_hosts() -> tuple[str, ...]:
    """The site's hosts, as the blog's feeds name them: an indexed post's URL is absolute on one of them (AD-41)."""
    hosts = (urlsplit(url).hostname for url in (settings.BLOG_FEED_URL_ES, settings.BLOG_FEED_URL_EN) if url)
    return tuple(dict.fromkeys(host.lower() for host in hosts if host))


def tool_definitions() -> tuple[ToolDefinition, ...]:
    """Clio's tools as the model receives them: each spec with its description from `assistant/prompts/tools/`."""
    return tools.definitions((tools.SPECS[name] for name in CLIO_TOOLS), read_tool_descriptions(CLIO_TOOLS))


@functools.cache
def catalog_data() -> dict:
    """The committed page-event catalog, read and checked once per process (AD-37)."""
    return load_catalog()


def build_catalog(data: dict | None = None) -> Catalog:
    """The catalog as the core reads it."""
    data = catalog_data() if data is None else data
    entries = {
        entry['id']: CatalogEntry(
            id=entry['id'],
            kind=EntryKind(entry['kind']),
            significant=entry['significant'],
            label=entry['label'],
            phrases=dict(entry['phrases']),
        )
        for entry in data['entries']
    }
    return Catalog(version=data['version'], entries=entries)


def get_catalog() -> dict:
    """What GET /api/catalog/ serves: the catalog without the labels the model reads (FR61)."""
    return public_catalog(catalog_data())


def current_prompt(definitions: tuple[ToolDefinition, ...] | None = None) -> CurrentPrompt:
    """The committed prompt, its hash covering the tools exactly as the model receives them and the page-event
    catalog, whose labels and phrases reach it through the history (AD-8, AD-37)."""
    definitions = tool_definitions() if definitions is None else definitions
    return load_current(tools=[definition.as_sent() for definition in definitions], catalog=catalog_data())


def guardrail_modules() -> dict[str, str]:
    """The core code that decides the input guardrail's verdicts, as its hash covers it (AD-45), keyed by path under
    `assistant/core` so names never collide: every module of `core/guardrails`, the stage `input_guardrail`, and
    `confidential`, whose `fold` the patterns use."""
    core = Path(guardrails.__file__).resolve().parent.parent
    paths = [
        *sorted((core / 'guardrails').glob('*.py')),
        core / 'stages' / 'input_guardrail.py',
        core / 'confidential.py',
    ]
    return {path.relative_to(core).as_posix(): path.read_bytes().decode('utf-8') for path in paths}


def guardrail_texts(messages=GUARDRAIL_MESSAGES) -> dict:
    """The guardrails' catalog texts as JSON-ready data, by reason and language, variants in order (AD-4, AD-45)."""
    texts: dict = {}
    for (reason, language), variants in messages.items():
        texts.setdefault(str(reason), {})[language] = list(variants)
    return texts


def current_guard() -> tuple[str, str]:
    """The input guardrail's manual version and its hash over the core code that decides its verdicts
    (`guardrail_modules`), the classifier's prompt when it exists and the guardrails' catalog texts, computed here from
    data so neither the core nor the prompts import the other (AD-1, AD-8, AD-45)."""
    return GUARD_VERSION, guard_hash(guardrail_modules(), read_text(GUARDRAIL_PROMPT_PATH), guardrail_texts())


def build_classifier(timeout: float | None = None) -> AnthropicClassifier:
    """The input classifier (story 17.3, AD-45): `GUARDRAIL_MODEL` on its own client, with `GUARDRAIL_TIMEOUT_S` and
    no retry, prompted with the committed `prompts/guardrail.md`, which the guardrail's hash covers. Raises when the API
    key is empty, as the model does, or when the prompt is missing. `timeout` replaces `GUARDRAIL_TIMEOUT_S` for a call
    no visitor waits on, such as the deploy's warm-up, whose cold first call may take longer."""
    instructions = read_text(GUARDRAIL_PROMPT_PATH)
    if instructions is None:
        raise FileNotFoundError(f'the input classifier prompt {GUARDRAIL_PROMPT_PATH} does not exist')
    return AnthropicClassifier(
        settings.GUARDRAIL_MODEL,
        instructions.replace('\r\n', '\n'),
        settings.ANTHROPIC_API_KEY,
        timeout=settings.GUARDRAIL_TIMEOUT_S if timeout is None else timeout,
    )


def build_embedding_cache(store: CacheStore | None = None) -> EmbeddingCache:
    """The query-embedding cache (story 20.1, AD-51) over `store`, the caches' Redis alias unless given, with the
    answer cache's lifetime."""
    return EmbeddingCache(
        CacheStore() if store is None else store,
        model=settings.EMBEDDING_MODEL,
        dimensions=settings.EMBEDDING_DIMENSIONS,
        ttl_s=settings.ANSWER_CACHE_TTL_S,
    )


def build_knowledge(cache_store: CacheStore | None = None) -> PgvectorKnowledge:
    """Retrieval over the index (stories 6.1 and 6.2), each query's vector cached (story 20.1). Without a Voyage key
    there is no embedder: startup logs it once and every turn gets the core alone, degraded as `no_key`, instead of
    stopping startup."""
    embedder = None
    if settings.VOYAGE_API_KEY:
        embedder = VoyageEmbeddings(settings.EMBEDDING_MODEL, settings.EMBEDDING_DIMENSIONS, settings.VOYAGE_API_KEY)
    return PgvectorKnowledge(
        embedder,
        settings.RETRIEVAL_K,
        model=settings.EMBEDDING_MODEL,
        embedding_cache=build_embedding_cache(cache_store),
    )


def build_calendar() -> GoogleCalendar:
    """Nestor's booking calendar through Google's Calendar MCP server (AD-32). It reads nothing until the tool runs, and
    with a setting missing it reads nothing at all."""
    return GoogleCalendar(
        mcp_url=settings.GOOGLE_CALENDAR_MCP_URL,
        token_url=settings.GOOGLE_OAUTH_TOKEN_URL,
        client_id=settings.GOOGLE_OAUTH_CLIENT_ID,
        client_secret=settings.GOOGLE_OAUTH_CLIENT_SECRET,
        refresh_token=settings.GOOGLE_CALENDAR_REFRESH_TOKEN,
        calendar_id=settings.GOOGLE_CALENDAR_ID,
        cache=caches['default'],
    )


def build_leads() -> DjangoLeadStore:
    """The leads in PostgreSQL, their daily limits counted in Redis (AD-33). It touches neither until a lead is asked
    for."""
    return DjangoLeadStore(
        caches['default'], LeadLimits(settings.LEAD_LIMIT_PER_VISITOR_DAY, settings.LEAD_LIMIT_PER_SITE_DAY)
    )


def compose(
    *,
    store: ConversationStore | None = None,
    model: LanguageModel | None = None,
    knowledge: KnowledgeSource | None = None,
    clock: Clock | None = None,
    lookup: KnowledgeLookup | None = None,
    calendar: Calendar | None = None,
    booking_url: str | None = None,
    leads: LeadStore | None = None,
    classifier: InputClassifier | None = None,
    cache_store: CacheStore | None = None,
    answer_cache: AnswerCache | None = None,
    router_enabled: bool | None = None,
) -> Runner:
    """The pipeline composition, written once (AD-3, AD-22): each adapter left as None is production's. The
    evaluations pass their own store, calendar with its booking page and lead store (so no run reads Nestor's
    calendar, writes a lead or sends an email), and offline also their own model, knowledge and lookup; the stages,
    their order, the prompt and the tools are always these. The input classifier is production's only when the model is
    too: a caller that scripts the model scripts the classifier as well (the offline tier) or runs the guardrail's
    patterns alone, so no test calls the Claude API. `cache_store` holds the caches, the Redis alias unless given: the
    live tier passes an in-memory one (AD-22), which production's knowledge and the forget then use. `answer_cache` is
    production's over `cache_store` unless given: the evaluations pass one that never hits and never stores, so every
    case reaches the answering model (FR123, AD-22). `router_enabled` is the router's switch, `ROUTER_ENABLED` unless
    given: `replay_conversations` replays the same traffic with it off and as configured (story 22.2, AD-55)."""
    clock = SystemClock() if clock is None else clock
    if classifier is None and model is None:
        classifier = build_classifier()
    definitions = tool_definitions()
    prompt = current_prompt(definitions)
    if model is None:
        model = AnthropicModel(
            settings.ANTHROPIC_MODEL_CHEAP,
            settings.ANTHROPIC_API_KEY,
            max_tokens=settings.ANTHROPIC_MAX_TOKENS,
            # Phase 6 (AD-28): thinking, effort and the cap of each model the router may choose
            thinking=settings.MODEL_THINKING,
            max_tokens_by_model=settings.MODEL_MAX_TOKENS,
        )
    # One store: the runner saves the messages whose costs `budget` adds up
    if store is None:
        store = DjangoConversationStore(settings.MODEL_PRICES)
    if cache_store is None:
        cache_store = CacheStore()
    # Phase 6 (AD-40, AD-50, AD-51): the `cache` stage reads it, the runner writes it, and a forget deletes the entries
    # its conversation recorded through it
    if answer_cache is None:
        answer_cache = RedisAnswerCache(cache_store)
    if knowledge is None:
        knowledge = build_knowledge(cache_store)
    if lookup is None:
        # Touches no database until a tool runs
        lookup = PgvectorLookup()
    if calendar is None:
        calendar = build_calendar()
    if booking_url is None:
        booking_url = settings.CALENDAR_BOOKING_URL
    if leads is None:
        leads = build_leads()
    built = {name: factory(lookup) for name, factory in _TOOL_FACTORIES.items()}
    built[tools.GET_AVAILABLE_SLOTS] = tools.get_available_slots(
        calendar, clock, settings.CALENDAR_SLOT_POLICY, booking_url
    )
    built[tools.CREATE_CONTACT_REQUEST] = tools.create_contact_request(leads)
    built[tools.NAVIGATE_TO] = tools.navigate_to(lookup, settings.NAVIGATION_FIXED_PATHS, site_hosts())
    # The same store the runner saves to: forgetting empties the conversation it holds (AD-40)
    built[tools.FORGET_CONVERSATION] = tools.forget_conversation(store, answer_cache)
    guard = current_guard()
    # The pipeline composition: `kill_switch` first, so a disabled turn spends nothing, not even a query; `budget`
    # next, so a turn over the cap reaches neither knowledge nor the model; `input_guardrail` then, so an obvious
    # attack ends before knowledge and the model, and a page field carrying one is dropped, then the classifier judges
    # what the patterns let through, checking the cap before its call (AD-7, AD-45); `router` then chooses the model
    # from the classifier's label and the conversation's route history, spending nothing, and the cheap one past the
    # cap's first step (AD-53, AD-54); `cache` then serves a context-free first question from the answer cache, its key
    # holding the routed model, and on a hit `knowledge` and `generate` copy the entry without retrieval or a model call
    # (AD-50); `generate` renders the core and sections that `knowledge` writes to the turn, then runs the tool loop,
    # checking the cap before every call; `output_guardrail` last, so an answer naming a confidential term is withheld
    # whole before it is stored or sent, on trigger turns and cache hits too (AD-46). The fake-markup pattern covers
    # every tag the prompt template uses
    stages = (
        KillSwitch(settings.ASSISTANT_ENABLED),
        Budget(store, settings.ANTHROPIC_MONTHLY_BUDGET_EUR),
        InputGuardrail(
            markup_tags(prompt.template),
            classifier,
            prices=settings.MODEL_PRICES,
            cap_eur=settings.ANTHROPIC_MONTHLY_BUDGET_EUR,
        ),
        Router(
            settings.ROUTER_ENABLED if router_enabled is None else router_enabled,
            settings.ANTHROPIC_MODEL_CHEAP,
            settings.ANTHROPIC_MODEL_STRONG,
            max_strong_turns=settings.ROUTER_MAX_STRONG_TURNS,
            cap_eur=settings.ANTHROPIC_MONTHLY_BUDGET_EUR,
            degrade_share=settings.BUDGET_DEGRADE_SHARE,
        ),
        Cache(answer_cache, lookup, prompt=(prompt.version, prompt.hash), guard=guard),
        LookUpKnowledge(knowledge),
        Generate(
            model,
            clock,
            SystemPrompt(prompt.version, prompt.hash, prompt.template),
            tools=tuple(built[name] for name in CLIO_TOOLS),
            definitions=definitions,
            prices=settings.MODEL_PRICES,
            cap_eur=settings.ANTHROPIC_MONTHLY_BUDGET_EUR,
        ),
        OutputGuardrail(settings.CONFIDENTIAL_TERMS),
    )
    return Runner(
        store,
        clock,
        stages,
        build_catalog(),
        visit_gap=timedelta(minutes=settings.VISIT_GAP_MINUTES),
        guard=guard,
        answer_cache=answer_cache,
    )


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


def build_mcp_server(lookup: KnowledgeLookup | None = None):
    """The public MCP server: `MCP_TOOLS` built from the same factories and lookup as Clio's (AD-29, AD-31)."""
    lookup = PgvectorLookup() if lookup is None else lookup
    return mcp.build_server({name: _TOOL_FACTORIES[name](lookup) for name in MCP_TOOLS})


_mcp_server = None


def get_mcp_server():
    """The process's MCP server, built on first call; it touches no database until a tool runs."""
    global _mcp_server
    if _mcp_server is None:
        with _lock:
            if _mcp_server is None:
                _mcp_server = build_mcp_server()
    return _mcp_server
