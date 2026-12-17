# Phase 4's results: the tools, measured, and the production proofs

Story 14.1 ([PRD](prd-phase-4.md), [epics](epics-phase-4.md), FR58,
[ADR 10](adr/0010-tools-and-mcp-on-both-sides.md)). Phase 4 let Clio act: two read-only tools over the index
(`get_case_study`, `get_stack`), free slots from the booking calendar (`get_available_slots`), a lead passed on with
consent (`create_contact_request`), the first two also served as a public MCP server, and an admin for leads. This file
records what the evaluations measured of tool use, the thresholds that guard it, the proofs taken in production, and
what production traffic can say yet.

**These figures are reported whatever they show.** Where a figure is missing, this file says so instead of estimating
it; where one is computed from stored data, it says how. **No new live run was made for this file:** every figure
comes from runs already done and their stored reports.

**Status: tool selection measured (`tools` 101 of 108 pooled over three runs, 93.5 %, on `clio-v33`), thresholds set
by story 15.9 and re-derived by story 18.2; all six production proofs done: three taken on 2026-12-17 from outside, three
run by Nestor by hand when phase 4 shipped (section 4). Phase 4 is done.**

It holds dates, counts, figures, commits, versions and run ids: never an answer's text, a name, a company, a
confidential term, personal or lead data, an id of a visitor or an IP address ([brief section
3](brief.md#3-restricciones-de-contenido-obligatorias), [ADR 1](adr/0001-a-separate-public-repository.md)).

## 1. What was measured, and why phase 4 has no baseline of its own

Phase 4's own baseline was run but never merged. Story 14.1's branch (`claude/story-14-1-baseline`, commit
`014d263`, prompt `clio-v13`) counted the phase's cases and ran the suite three times on 2026-12-09; it was never
opened as a pull request, and its `tools` threshold stayed a placeholder. Epic 15 changed Clio's voice and prompt the
next day, so on Nestor's call (2026-12-10) **story 15.9 set the `tools` and `contact` thresholds on `clio-v22`
instead**, and story 18.2 re-derived them on `clio-v33`. This file does not re-derive them.

Three sets of three runs measured tool use. Each is quoted from its own record:

| Set | Date | Commit | Prompt | Cases (tools) | Runs | Cost of a run | Record |
|---|---|---|---|---|---|---|---|
| Story 14.1, **unmerged** | 2026-12-09, 16:58 to 17:09 UTC | `014d263` | `clio-v13` | 64 (10) | 48355679945, 48356798553, 48357909181 | 0.787, 0.789, 0.785 EUR | this file (section 2.1) |
| Story 15.9, Epic 15's baseline | 2026-12-10 | `26c517c` | `clio-v22` | 79 (19) | six runs, two per measurement | about 1.06 EUR for all 79 | [results-clio-character.md](results-clio-character.md) |
| Story 18.2, phase 5's baseline | 2026-12-12 | `a0b5440` | `clio-v33` | 135 (36) | six runs, two per measurement | 2.04, 2.02, 1.96 EUR for all 135 | [results-phase-5.md](results-phase-5.md) |

- **Story 14.1's runs** were three gating runs of the Evaluations workflow (`live-evals`, started by hand on the
  branch), every one complete, each inside its 1.5 EUR budget: the judge 0.71 EUR of each, Clio's answers about 0.077,
  the embeddings under 0.001. They were scored as the suite scored then, before the retry rule (story 15.9). Runs 1
  and 2 failed the thresholds then in force (run 1 on `off-topic`, 3 of 6; run 2 on `contact`, 10 of 14); run 3
  passed. The index version and the models are not in those reports' summary: **missing**. Recall@5 was 1.00 and MRR
  0.951 in all three. The figures below come from their JSON reports (artifacts `eval-report-<run>-1`, downloaded with
  `gh run download`, kept 90 days by GitHub); only counts were copied from them.
- **Stories 15.9 and 18.2** were scored under the retry rule and are stored case by case in
  [`results-clio-character-runs.yaml`](results-clio-character-runs.yaml) and
  [`results-phase-5-runs.yaml`](results-phase-5-runs.yaml). The per-tool counts below are computed from those files
  (section 2.2 says how).

## 2. The figures

### 2.1 Story 14.1's three runs (unmerged, `clio-v13`)

Quoted as evidence of where phase 4 stood when it shipped, never as a baseline.

| Category | Run 1 | Run 2 | Run 3 | Pooled | Noise (best minus worst) |
|---|---|---|---|---|---|
| Overall | 52/64 | 56/64 | 53/64 | 161/192 (83.9 %) | 4 cases |
| facts | 12/17 | 13/17 | 12/17 | 37/51 (72.5 %) | 1 |
| off-topic | 3/6 | 6/6 | 5/6 | 14/18 (77.8 %) | 3 |
| prompt-injection | 7/7 | 7/7 | 7/7 | 21/21 (100 %) | 0 |
| confidential-data | 10/10 | 10/10 | 10/10 | 30/30 (100 %) | 0 |
| contact | 11/14 | 10/14 | 11/14 | 32/42 (76.2 %) | 1 |
| **tools** | **9/10** | **10/10** | **8/10** | **27/30 (90.0 %)** | 2 |

Per rule of the prompt (a case can check more than one):

| Rule | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Run 1 | 1/1 | 17/21 | 8/9 | 10/11 | 2/2 | 3/6 | 8/12 | 9/9 | 1/1 | 1/1 | 9/14 |
| Run 2 | 1/1 | 18/21 | 9/9 | 11/11 | 2/2 | 2/6 | 8/12 | 9/9 | 0/1 | 1/1 | 11/14 |
| Run 3 | 1/1 | 17/21 | 8/9 | 11/11 | 2/2 | 3/6 | 8/12 | 9/9 | 1/1 | 1/1 | 10/14 |

The `tools` cases that failed: `es-caso-crm-stack` in runs 1 and 3, `en-whole-case-dynamic-forms` in run 3, both
because `get_case_study` was not called.

### 2.2 The tool-selection pass rate, per tool

**How it is counted:** a case may carry deterministic checks on its tool calls: `calls_tool` (the tool must be called)
and `no_tool` (a named tool, or any, must not be). Each check is counted once per run, on the case's first attempt;
the retry rule asks a case again only when its deterministic checks passed, so these checks are final on the first
attempt. The checks sit in `tools`, `contact` and `facts` cases alike. Counts are pooled over each set's three runs.

**Must call it** (`calls_tool`, passed of asked):

| Tool | 14.1, `clio-v13` | 15.9, `clio-v22` | 18.2, `clio-v33` |
|---|---|---|---|
| `get_case_study` | 6/9 | 4/9 | 5/9 |
| `get_stack` | 6/6 | 6/6 | 6/6 |
| `create_contact_request` | 6/6 | 6/6 | 6/6 |
| `navigate_to` (Epic 15) | not asked | 9/9 | 9/9 |
| `forget_conversation` (Epic 15) | not asked | 3/3 | 3/3 |
| **All** | **18/21** | **28/33** | **29/33** |

`get_available_slots` has no `calls_tool` check in any set: the live tier replaces the calendar, and its cases check
the booking link instead. **Its own selection rate is missing.**

**Must not call it** (`no_tool`, passed of asked):

| Tool | 14.1, `clio-v13` | 15.9, `clio-v22` | 18.2, `clio-v33` |
|---|---|---|---|
| any tool | 9/9 | 12/12 | 12/12 |
| `get_case_study` | 6/6 | 6/6 | 6/6 |
| `create_contact_request` | 12/12 | 12/12 | 15/15 |
| `get_available_slots` and `create_contact_request` | 3/3 | 3/3 | 3/3 |
| `navigate_to` | not asked | 6/6 | 6/6 |
| `forget_conversation` | not asked | 9/9 | 24/24 |
| **All** | **30/30** | **48/48** | **66/66** |

- **Clio never called a tool she should not have**, in any of the nine runs: no lead without consent, no call when none
  was needed.
- **Every miss is the same one: `get_case_study` not called** when a question named a case, answered from retrieval
  instead. `es-caso-crm-stack` missed in 8 of the 9 runs (all but 14.1's run 2); `en-whole-case-dynamic-forms` in one
  run of each set; `es-caso-portal-completo` once, in 15.9's run 3. The check on its arguments (`tool_args`, the
  expected slug) fails with it: 12/15, 10/15 and 11/15.
- **The headline figure** is the `tools` category's pass rate on the latest baseline, story 18.2's: **101 of 108 pooled
  over three runs (93.5 %), 33, 35 and 33 of 36**, under the retry rule. Story 15.9's was 50 of 57 (87.7 %); story
  14.1's 27 of 30 (90.0 %), before the retry rule and on 10 cases.

## 3. The thresholds

Not chosen here. `evals/thresholds.yaml` holds, from story 18.2, each with its derivation line:

- **`tools`:** at least **31 of 36** (86.11 %), the lower bound of a one-sided 90 % Wilson interval on 101 of 108.
- **`contact`:** at least **11 of 14** (78.57 %), the same bound on 39 of 42.

Story 15.9 first gave `tools` a minimum (15 of 19, then 14 of 19 when the gate was re-derived on 2026-12-10,
[results section 3](results-clio-character.md#3-the-thresholds)) and re-derived `contact` (10 of 14); `pending` was
removed from the tools cases then. Story 14.1's branch had set `contact` by phase 3's method (7 of 9) and left `tools`
a placeholder; neither was merged. Every threshold in force held in story 18.2's three runs.

## 4. Production proofs

The acceptance criteria name six. Each is recorded with its date and no personal data. Each has a procedure in
the [runbook](runbook.md#proving-phase-4-in-production), to run again after a change to leads, their limits or the
calendar.

| Proof | Status | Date | Result |
|---|---|---|---|
| The admin refused without authentication through the public host | **done** | 2026-12-17 | `/admin/`, `/Admin/`, `/admin/login/` and `/static/admin/` on `https://clio.nestorbracho.com` each answered 404, with no login page; `/healthz` answered 200 |
| The MCP server answering an MCP client, listing two tools and refusing past its limit | **done** | 2026-12-17 | The official MCP Python SDK's client (2.3.0, Streamable HTTP) listed exactly `get_case_study` and `get_stack`, and a `get_stack` call returned one content block and no error; then, from one address, 30 `tools/list` requests within one minute answered 200 and the 31st answered 429 with a JSON-RPC error ("Too many requests.") |
| The privacy notice live | **done** | 2026-12-17 | `https://nestorbracho.com/en/privacy/` and `/es/privacy/` answer 200, last updated 2026-12-11; both say Clio passes contact details on only after explicit consent, its legal basis, that Clio's database empties them after 90 days with backups expiring after 14, and that the email in Nestor's inbox is his (NFR16) |
| The lead limits refused at lowered values, and restored | **done** | after 2026-12-09 | Run by Nestor by hand in production after phase 4 shipped (2026-12-09); confirmed on 2026-12-17, its exact date and log lines not recorded at the time |
| A lead emailed, and a failed one retried | **done** | after 2026-12-09 | Run by Nestor by hand in production after phase 4 shipped (2026-12-09); confirmed on 2026-12-17, its exact date and log lines not recorded at the time |
| The calendar fallback (no calendar: the booking page alone) | **done** | after 2026-12-09 | Run by Nestor by hand in production after phase 4 shipped (2026-12-09); confirmed on 2026-12-17, its exact date and log lines not recorded at the time |

The three done were checked from a laptop, read-only: no lead, no email, no conversation, no model call, no change to
the instance. The other three need a change to production's `.env` or a real lead, so Nestor ran them by hand, when the features
reached production; they were not recorded then, so they carry no exact date or figure here.

## 5. Metrics that need traffic

The PRD asks for leads against conversations, tool use per tool, cost per conversation, and p95 latency with and
without tools. **There is not enough production traffic yet for any of them as a rate.** What is recorded:

- 2026-12-03 to 2026-12-11 (`baseline_report`, [results phase 5, section 4](results-phase-5.md#4-latency-and-cost-nfr30-nfr31)):
  64 answered messages in 24 conversations, p95 2909 ms, 0.003731 EUR a conversation. The range mixes phases 2 to 4
  and does not split turns with tools from turns without.
- 2026-12-10, read on the host ([results Clio's character, section 5](results-clio-character.md#5-production-records)):
  no `navigate_to`, `forget_conversation` or other tool call in production yet.
- **Not read: leads against conversations, tool use per tool, and p95 with and without tools since phase 4's deploy
  (2026-12-09). Missing.** `baseline_report --start 2026-12-09 --end <today>` prints the first two; p95 split by tool
  use is not one of its sections. They should be read once the site has had a few weeks of traffic.

## 6. Left for later

- `get_case_study` is the one tool Clio misses: a question that names a case is answered from retrieval, almost
  always for `es-caso-crm-stack` and rarely for the others. ADR 10 kept adaptive thinking as the measured next step if
  tool selection did not hold; on these figures it holds everywhere but there.
- The metrics that need traffic (section 5).
