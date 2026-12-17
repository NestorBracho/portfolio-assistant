---
title: 'Story 19.2: The prompts reach the provider as a fixed block marked for its cache'
type: 'feature'
created: '2026-12-16'
status: 'done'
route: 'oneshot'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Every call pays full price for about 7,000 tokens of system prompt and tool definitions that never change between turns, and the classifier does the same with its own prompt (FR112, FR113, AD-49).

**Approach:** `generate` renders two blocks, split at the template's first slot (`${log}`), whose concatenation is byte-identical to today's; `anthropic_model` sends them as two system text blocks with one `cache_control` breakpoint (default five minutes) on the fixed one. `anthropic_classifier` marks its prompt the same way. Every call of a model sends the same tools in the same order, the same thinking setting and, for the classifier, the same schema; that includes the answer-language rewrite (PR #127), which sends the tools too, with `tool_choice: none`, so it still cannot act. The evaluation estimates the cached part at the cache-write rate and reports cache tokens by kind. Offline tests prove all of it. The versions stay `clio-v35` and `guard-v6` unless a hash changes. A real token count is recorded, or left as Nestor's step if the local key still fails.

Approval: the brief of the session that started this one (story 19.2's scope, on Nestor's behalf) is the approved intent.

</frozen-after-approval>

## Implementation Notes

- Rewrite call (PR #127): sends the same tools with `tool_choice: {"type": "none"}` (`may_use_tools=False` on the port).
  The provider's caching page (checked 2026-12-16) says a changed tool choice leaves the tools and system caches intact,
  and a changed tool list invalidates both. `generate` never runs a tool from that call in any case.
- `PromptBlocks` (`core/ports`) carries both blocks; `split_at_first_slot` cuts the template, skipping an escaped `$$`.
  The hash is over the template, so `clio-v35` stands; the classifier adapter is not in the guard hash, so `guard-v6`
  stands.
- `adapters/anthropic_cache.cached_block` is the one place that builds the breakpoint. Each marker can be removed on its
  own (FR115): the model's in `to_system`, the classifier's in `classify`.
- Evaluation: tools, fixed block and classifier prompt are estimated as cache writes on every call; `Spend` and the
  report (format 10) show cache tokens by kind.
- Token count: the local key answers 401 on `count_tokens` (2026-12-16). The minimum is 512 tokens for both models
  (provider's page); the blocks are 29,234 and 5,407 characters. The count is Nestor's step.
- Not done here: the live check and the cost-per-run comparison (the pull request stays a draft).
- Review fixes: the runner's log, `guard_report` and `warm_guardrail` also show cache tokens, since `input_tokens` is now
  only the uncached part.

## Review Triage Log

| # | Finding | Verdict | Evidence | Route |
|---|---------|---------|----------|-------|
| 1 | The runner's log drops the cache tokens | medium | `_loggable_usage` wrote only uncached input | patch |
| 2 | `guard_report` understates the classifier's input | medium | it summed `input_tokens` only | patch |
| 3 | `warm_guardrail` has the same gap | low | same | patch |
| 4 | `generate`'s docstring still says "without tools" | low | contradicted the code | patch |
| 5 | The estimate's wiring has no test | medium | nothing checked `cached_tokens` is passed | patch |
| 6 | The report's cache columns were only tested at zero | medium | a swap would pass | patch |
| 7 | The token count is missing | medium | local key answers 401 | reported: Nestor's step, with a ready script |
| 8 | Spec and sprint status disagree | false | the spec was mid-review; both are closed together | reject |
| 9 | The epic says `clio-v34` | low | it says "unless the hash changes"; the brief settles it | reject |
| 10 | A rewrite could write a tool call as text | maybe-false (low) | needs live answers; the live check covers it | reject |
| 11 | `_prefix` omits `tool_choice` without saying why | low | now stated in the helper | patch |
| 12 | Whitespace-only blocks, empty classifier prompt | false | neither can come from the committed, hash-checked files | reject |
| 13 | Nothing alerts when the cache never hits | low | the report, the warm-up and each message now show it; FR115 reads production | reject |
