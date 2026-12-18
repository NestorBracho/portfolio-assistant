"""Replays the instance's stored conversations before and after phase 6 and prints counts and figures only (FR133,
FR134, NFR36, NFR38; AD-7, AD-22, AD-55; story 22.2).

    REPLAY_ANTHROPIC_API_KEY=<evaluation workspace key> \\
        python manage.py replay_conversations [--limit N] [--max-spend-eur 2] [--runs both|before|after]
                                              [--router on|off] [--no-prompt-cache-answering]
                                              [--no-prompt-cache-classifier] [--estimate-only]

It reads the conversations started within the last 90 days whose messages still hold their text (one with a message
a forget or the purge emptied is left out), the oldest `--limit` of them, and replays each `--runs` configuration
through the production stages, prompt and models (`config.wiring.compose`), with every store, cache and clock in
memory (`evals.replay`): "before" is Clio before phase 6 (no answer or embedding cache, no mark for the provider's
prompt cache, the router off); "after" is the configuration under test (both caches and the provider's prompt cache
on, a prompt's mark left off with `--no-prompt-cache-answering` or `--no-prompt-cache-classifier`, the router as
`--router` says, `ROUTER_ENABLED` by default). It writes no row, reads no calendar, creates no lead and sends no email;
it reads the index like a turn does.

Keys (AD-55): every Claude call uses `REPLAY_ANTHROPIC_API_KEY`, the evaluation workspace's key, passed for the run;
the command refuses to call anything without it or when it is production's `ANTHROPIC_API_KEY`. The embeddings use
`VOYAGE_API_KEY`, the processor that already embedded those questions. The questions go only to the processors that
already received them, within their retention.

Spend (AD-7, AD-27): before any call it prints how many conversations and turns it will replay, the stored cost of
those turns (what production paid for them, a turn it paid nothing for counted at the mean of the others, times the
runs, with a margin of half again: the expected spend), and the most one turn can cost (every call the tool loop may
make, at its cap, over the longest question and a full history). It refuses to start when the expected spend is
above `--max-spend-eur` (default `EVAL_RUN_BUDGET_EUR`): a replay stopped halfway has no comparable after. Then, before
each turn, it checks that what it has spent plus that turn's bound fits `--max-spend-eur`, and stops otherwise, with
the figures so far marked not comparable. It also stops when the provider refuses the key or three turns in a row fail
the same way. `--estimate-only` prints the estimate and stops before any call. At the end
it prints its own spend by kind: it is not a message, and the visitors' cap never counts it.

Output (NFR38): per run, what it replayed, the cost per conversation and by component, the provider's cache tokens,
and `baseline_report`'s caches-and-routes section over its turns (hit rates per cache, the share of turns per model
and route, mean cost and p95 by model and by answer cache outcome); then the before and after side by side. Never a
question, an answer, a key or an id. The pipeline's own INFO log lines are silenced while it runs, since they would
read as visitors' turns in the instance's logs.
"""

import argparse
import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from assistant.adapters import anthropic_classifier, anthropic_model
from assistant.adapters.pgvector_knowledge import render
from assistant.core.runner import HISTORY_LIMIT
from assistant.core.stages.generate import MAX_MODEL_CALLS, REWRITE_CALLS, split_at_first_slot
from assistant.persistence.baseline import render as render_sections
from assistant.persistence.voyage_embeddings import MAX_RETRIES as EMBEDDING_RETRIES
from assistant.prompts.versions import GUARDRAIL_PROMPT_PATH, canonical_tools, read_log, read_text
from config.wiring import current_prompt, tool_definitions
from evals import replay as replays
from evals.budget import RunBudget, estimate_eur

RUNS = ('both', replays.BEFORE_NAME, replays.AFTER_NAME)
# The expected spend is the stored cost times this: "before" pays the full prompt on every call, and an answer differs
MARGIN = Decimal('1.5')
# Room in a bound for what a stored turn does not say: the page fields, the history's labels and events
SLACK_CHARS = 512
# An answer's characters per token at most, for a history's bound: a capped answer is at most this many characters
CHARS_PER_TOKEN = 4


def _max_spend(value: str) -> Decimal:
    """`--max-spend-eur`: a finite number of euros above zero."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f'not a number of euros: {value!r}') from None
    if not amount.is_finite() or amount <= 0:
        raise argparse.ArgumentTypeError(f'must be a finite number of euros above zero, not {value!r}')
    return amount


def expected_eur(turns) -> tuple[Decimal, int]:
    """What production paid for `turns`, and how many of them it paid nothing for: a turn with no stored cost or a
    cost of zero (a static reply, an answer cache hit, an unpriced message) is counted at the mean of the priced ones,
    since a replay without the cache, or with a reply that differs, may pay a full answer for it."""
    paid = [turn.cost_eur for turn in turns if turn.cost_eur]
    mean = sum(paid, Decimal(0)) / len(paid) if paid else Decimal(0)
    unpaid = len(turns) - len(paid)
    return sum(paid, Decimal(0)) + unpaid * mean, unpaid


class Command(BaseCommand):
    help = 'Replay the stored conversations before and after phase 6 on an in-memory pipeline; prints counts only.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=None, help='replay at most the oldest N conversations')
        parser.add_argument(
            '--max-spend-eur',
            type=_max_spend,
            default=None,
            help='the most the replay may spend, in euros (default: EVAL_RUN_BUDGET_EUR)',
        )
        parser.add_argument('--runs', choices=RUNS, default='both', help='which runs to replay (default: both)')
        parser.add_argument(
            '--router',
            choices=('on', 'off'),
            default=None,
            help='the router in the after run (default: ROUTER_ENABLED)',
        )
        parser.add_argument('--no-prompt-cache-answering', action='store_true', help='after: no mark on the answer')
        parser.add_argument(
            '--no-prompt-cache-classifier', action='store_true', help='after: no mark on the classifier'
        )
        parser.add_argument('--estimate-only', action='store_true', help='print the estimate and make no call')

    def handle(self, *args, **options):
        limit = options['limit']
        if limit is not None and limit < 1:
            raise CommandError('--limit must be at least 1')
        max_spend = options['max_spend_eur']
        max_spend = settings.EVAL_RUN_BUDGET_EUR if max_spend is None else max_spend
        router = settings.ROUTER_ENABLED if options['router'] is None else options['router'] == 'on'
        configs = []
        if options['runs'] in ('both', replays.BEFORE_NAME):
            configs.append(replays.BEFORE)
        if options['runs'] in ('both', replays.AFTER_NAME):
            configs.append(
                replays.after(
                    router=router,
                    prompt_cache_answering=not options['no_prompt_cache_answering'],
                    prompt_cache_classifier=not options['no_prompt_cache_classifier'],
                )
            )
        estimate_only = options['estimate_only']
        if not estimate_only:
            key = self._preflight()

        selection = replays.read_stored(datetime.now(UTC), limit=limit)
        conversations = selection.conversations
        turns = [turn for conversation in conversations for turn in conversation.turns]
        stored, unpaid = expected_eur(turns)
        expected = stored * len(configs) * MARGIN
        prices = settings.EVAL_PRICES
        bound = self._bound(prices)
        # A turn's bound grows with its history: at most HISTORY_LIMIT exchanges, each a question and a capped answer
        history = HISTORY_LIMIT * (
            max((len(turn.question) for turn in turns), default=0) + CHARS_PER_TOKEN * settings.ANTHROPIC_MAX_TOKENS
        )
        largest = max((bound(turn, history, config) for turn in turns for config in configs), default=Decimal(0))
        self._print(
            'Replay estimate',
            [
                ('conversations to replay', str(len(conversations))),
                ('turns to replay, per run', str(len(turns))),
                ('left out, a message emptied', str(selection.emptied)),
                ('left out, beyond --limit', str(selection.beyond_limit)),
                ('runs', ', '.join(config.name for config in configs)),
                ('stored cost of those turns', f'{replays.eur(stored)} ({unpaid} unpaid, counted at the mean)'),
                ('expected spend', f'{replays.eur(expected)} (stored cost x {len(configs)} runs x {MARGIN})'),
                ('most one turn can cost', replays.eur(largest)),
                ('max spend', replays.eur(max_spend)),
            ],
        )
        if estimate_only:
            return
        if not conversations:
            raise CommandError('No stored conversation to replay')
        if expected > max_spend:
            raise CommandError(
                f'The expected spend, {replays.eur(expected)}, is above --max-spend-eur {replays.eur(max_spend)}: '
                'raise it or replay fewer conversations with --limit'
            )

        budget = RunBudget(max_spend, prices)
        build = replays.composer(key)
        results = []
        # The pipeline's per-turn lines would read as visitors' turns in the instance's logs; warnings and errors stay
        logging.disable(logging.INFO)
        try:
            for config in configs:
                results.append(
                    replays.replay(
                        conversations,
                        config,
                        build=build,
                        budget=budget,
                        prices=prices,
                        bound=bound,
                        history_limit=HISTORY_LIMIT,
                    )
                )
                if results[-1].stopped is not None:
                    break
        except BaseException:
            # Interrupted: what was spent on the evaluation key is still said
            self.stdout.write(render_sections([replays.spend(budget)]))
            raise
        finally:
            logging.disable(logging.NOTSET)

        sections = [section for result in results for section in replays.figures(result)]
        if len(results) == 2:
            sections.append(replays.comparison(*results))
        sections.append(replays.spend(budget))
        self.stdout.write(render_sections(sections))
        stopped = next((result.stopped for result in results if result.stopped is not None), None)
        if stopped is not None:
            raise CommandError(f'The replay stopped: {stopped}')

    def _preflight(self) -> str:
        key = settings.REPLAY_ANTHROPIC_API_KEY
        missing = []
        if not key:
            missing.append('REPLAY_ANTHROPIC_API_KEY is empty: pass the evaluation workspace key for the run')
        elif key == settings.ANTHROPIC_API_KEY:
            missing.append(
                "REPLAY_ANTHROPIC_API_KEY is production's ANTHROPIC_API_KEY: pass the evaluation workspace key"
            )
        if not settings.VOYAGE_API_KEY:
            missing.append('VOYAGE_API_KEY is empty, so every turn would get the core alone')
        if not settings.ASSISTANT_ENABLED:
            missing.append('ASSISTANT_ENABLED is off, so every turn would be a static reply')
        if settings.ANTHROPIC_MONTHLY_BUDGET_EUR <= 0:
            missing.append('ANTHROPIC_MONTHLY_BUDGET_EUR is not above zero, so every turn would be a static reply')
        if missing:
            raise CommandError('The replay cannot start: ' + '; '.join(missing))
        return key

    def _bound(self, prices):
        """The most one turn can cost, as `run_evals` bounds a case's turn (AD-27): every answer call the tool loop
        may make, each with the template, the core, the k largest chunks, the tools, the history and the question in,
        and the model's cap out, the fixed block priced as written; the question's embedding on every attempt; one
        classifier call. A token is counted as at most one character."""
        from assistant.persistence.models import KnowledgeChunk

        prompt = current_prompt()
        chunks = list(KnowledgeChunk.objects.only('id', 'title', 'text'))
        largest = sorted(chunks, key=lambda chunk: len(render('', [chunk])), reverse=True)[: settings.RETRIEVAL_K]
        knowledge = render(read_log() or '', largest)
        tools = len(canonical_tools(definition.as_sent() for definition in tool_definitions()))
        fixed, variable = split_at_first_slot(prompt.template)
        cached, prompt_chars = tools + len(fixed), len(variable) + len(knowledge) + SLACK_CHARS
        guard_cached = len(read_text(GUARDRAIL_PROMPT_PATH) or '')

        def bound(turn, history_chars, config):
            model = settings.ANTHROPIC_MODEL_STRONG if config.router else settings.ANTHROPIC_MODEL_CHEAP
            question = len(turn.question)
            answer = estimate_eur(
                prices,
                model,
                prompt_chars + history_chars + question,
                settings.MODEL_MAX_TOKENS.get(model, settings.ANTHROPIC_MAX_TOKENS),
                anthropic_model.MAX_RETRIES + MAX_MODEL_CALLS + REWRITE_CALLS,
                cached_tokens=cached,
            )
            embedding = estimate_eur(
                prices, settings.EMBEDDING_MODEL, question + history_chars + SLACK_CHARS, 0, EMBEDDING_RETRIES + 1
            )
            guarding = estimate_eur(
                prices,
                settings.GUARDRAIL_MODEL,
                question + SLACK_CHARS,
                anthropic_classifier.MAX_TOKENS,
                cached_tokens=guard_cached,
            )
            return answer + embedding + guarding

        return bound

    def _print(self, title, lines):
        self.stdout.write(render_sections([replays.Section(title, tuple(lines))]) + '\n')
