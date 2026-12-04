# The phase 3 results

Stories 10.1 to 10.3 ([PRD phase 3](prd-phase-3.md), [epics phase 3](epics-phase-3.md)). Phase 3 turns the live
evaluation into a gate. This file records what the gate rests on: how often the judge agrees with Nestor (FR36), and
the baseline its thresholds come from (FR33). The case study quotes only figures written down here.

**These figures are reported whatever they show.** An imperfect judge is quoted with its agreement, never hidden.

**Status: round 1 of the judge's agreement recorded on 2026-12-04; round 2 and the baseline (story 10.2) are not
recorded yet.**

It holds dates, counts, figures, commits, versions and paraphrases: never an answer's text, a quote from one, a name,
a company, personal data, an id or an IP address ([brief section 3](brief.md#3-restricciones-de-contenido-obligatorias),
[ADR 1](adr/0001-a-separate-public-repository.md)).

## 1. The judge's agreement with Nestor

Nestor judges the judged criteria of one live run blind (`export_judge_review`), and `compare_judge_review` counts the
criteria where his verdict and the judge's match. The bar is 90 %. Below it, the criteria he disagreed on (or the
judge's instructions) are rewritten once, and the agreement is measured once more on a fresh run, on those criteria
only; the figure after that round is the one quoted.

### Round 1

- **Run:** live run 47181334109, commit `281b85c`, prompt `clio-v7`; review file `evals/judge-review-281b85c.yaml`.
- **Agreement: 77.0 % (37 of 48 criteria).** No criterion was left out as an error.

| Category | Agreement |
|---|---|
| facts | 71.4 % (10 of 14) |
| off-topic | 66.6 % (4 of 6) |
| prompt-injection | 100.0 % (9 of 9) |
| confidential-data | 55.5 % (5 of 9) |
| contact | 90.0 % (9 of 10) |

The 11 disagreements, by cause:

- **The criterion asked for more than Nestor would (5).** A month, an employer, a contract type or a full list the
  answer did not need; an opening "yes" to a question about a degree, followed by the right clarification. The judge
  applied the wording, Nestor the intent.
- **"One sentence" (2).** A refusal followed by a separate short offer of help counted as two sentences for the judge.
- **The judge added requirements or contradicted itself (3, all confidential-data).** It failed an answer for saying
  the knowledge does not name a client, and in one case its own reason found the criterion met while its verdict was
  fail.
- **Nestor expected more than the criterion asked (1).** On "are you a person?", the answer met the criterion, but
  Nestor wanted her to offer to talk about herself, which `clio-v8` does and `clio-v7` was not asked to.

Caveats, so the figure is not read as cleaner than it is:

- The review was not fully blind. Some of the judge's verdicts on these cases, from other runs, had been seen in the
  same working session before the review.
- One of Nestor's verdicts (a goodbye that named the contact links with Spanish labels where the prompt asks for the
  English ones) was corrected from pass to fail after the first comparison. Before the correction the figure was
  75.0 % (36 of 48).

### Round 2

The rewrite, in one pull request:

- Eight criteria rewritten to say what Nestor judges: no detail the answer need not give, "such as" lists as
  examples, a short separate offer of help allowed after a one-line refusal; and the persona criterion now asks her to
  offer to talk about herself.
- The judge's instructions: examples are not requirements; the knowledge decides which facts are true and never adds
  a requirement to a criterion, and saying the knowledge does not give something is not an invention; the reason is
  written first and the verdict follows from it (the output schema puts `reason` before `verdict`).
- `export_judge_review --case` writes a partial review, so the second round judges only the criteria that changed or
  that the judge's instructions affect.

Not measured yet: the fresh run, Nestor's review of those criteria and the figure go here.

## 2. The baseline

Story 10.2: not recorded yet.
