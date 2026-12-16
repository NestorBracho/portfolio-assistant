# Deferred work

## From story 17.3 review (2026-12-12)

- `run_evals`'s budget estimate for the input classifier (`_turn_estimate`'s guarding term) has no test of its own.
- When a case's record is missing, its turn's `guard_usages` are not added to the run's `guarding` spend.
- The input guardrail checks the month's cap as the budget stage does, with no estimate of the classifier call itself.

- source_spec: `_bmad-output/implementation-artifacts/spec-16-7-clio-knows-what-the-visitor-is-reading.md`
  summary: Story 16.7's section and fragment do not reach retrieval; a question asked from a case card that names the case only in its section relies on the prompt and `get_case_study`.
  evidence: `knowledge.py` passes the page title only (spec boundary). The pending `es-pregunta-desde-un-caso` will show in phase 5's baseline whether answers miss the case; if they do, add the section to `query_text`.
- source_spec: `_bmad-output/implementation-artifacts/spec-16-7-clio-knows-what-the-visitor-is-reading.md`
  summary: The patterns drop a selected fragment that quotes an attack or prompt markup (a code block with `<section>`, a passage quoting "ignore previous instructions"), though the classifier prompt says such passages are kept.
  evidence: AD-45 drops any page field a pattern hits; the question still goes on. `guard_report` (18.1) over real traffic, and a look-alike pending case once the knowledge holds such a passage, would measure how often it happens.

- source_spec: `_bmad-output/implementation-artifacts/spec-19-1-cache-tokens-are-priced.md`
  summary: `evals/budget.estimate_eur` prices every estimated input token at the uncached input rate, so once 19.2 marks the prompt for the cache a first call's cache write (1.25x input) can cost more than its estimate.
  evidence: not reachable in 19.1 (no `cache_control` is sent); 19.2 should estimate the fixed block at the cache-write rate.
- source_spec: `_bmad-output/implementation-artifacts/spec-19-1-cache-tokens-are-priced.md`
  summary: The live run's budget and report (`evals/budget.Spend`, `evals/report.py`) tally input and output tokens only; cache tokens are priced into the run's cost but not shown.
  evidence: 19.2 compares the report's cost per run with the previous run's; showing cache tokens per kind would explain the difference.
- source_spec: `_bmad-output/implementation-artifacts/spec-19-3-the-classifier-labels-each-question.md`
  summary: `guard_hash` does not cover the classifier adapter's output schema, so a change to its fields, their order or `MAX_TOKENS` can ship under the same `guard-vN`.
  evidence: `config/wiring.guardrail_modules` reads `core/` only; 19.3 changed the prompt too, so its version moved anyway. Hashing the schema would close it.

## Closed

- From story 1.5: `baseline_report` counted a message saved without a cost (`cost_unknown`) as zero. Closed by story
  19.1 (FR114): an unpriced message now counts at the ceiling, its answering tokens (cache tokens included) at the
  highest configured prices plus its recorded classifier and embedding costs, in `baseline_report` as in `spend_eur`.
