# The phase 1 baseline: record

Story 4.3 (NFR7, [PRD section 5](prd-phase-1.md#5-definition-of-done-and-baseline),
[brief section 5](brief.md#5-fases)). Phase 2 and every later phase are measured against what this file records, and
the case study and the CV entry quote only figures from it.

**Status: template, not recorded yet.** Every blank is in italics, like _this_. Nestor fills them once he judges the
real traffic enough, following [the procedure](#the-procedure), and changes this line to "recorded on
_YYYY-MM-DD_" in the same commit. Until then, no figure in this file is a measurement.

It holds dates, counts, figures and paraphrases: never a visitor's text, a quote, a name, a company, personal data,
an id or an IP address ([brief section 3](brief.md#3-restricciones-de-contenido-obligatorias),
[ADR 1](adr/0001-a-separate-public-repository.md)). Times are UTC.

## The procedure

**On the instance.** Every command below runs on the host, in an SSM session, as root, in
`/opt/portfolio-assistant`, inside the running `cron` container, as
[Running one by hand](runbook.md#running-one-by-hand) says. Set this once per session:

```sh
COMPOSE="docker compose --env-file .env -f deploy/docker-compose.yml -f deploy/docker-compose.prod.yml"
```

In this order, for one range of whole UTC days:

1. **Label and flag first, before the purge.** Every night `purge_texts` empties the texts of messages older than
   90 days, and with them whatever a conversation could be judged by. In the admin, set the visitor type of every
   conversation in the range and flag each bad or invented answer with a short note, as
   [the runbook](runbook.md#labelling-conversations) says. Choose a range whose oldest day is still well inside the
   90 days, and finish steps 1 to 5 before that day's texts are emptied.
2. **Run [the check](#models-prompt-versions-and-unpriced-cost).** It prints the models and prompt versions in the
   range and prices any unpriced messages, read-only. A message whose model had no configured price was saved with
   its tokens and no cost, and the report counts it as 0; the check prices it instead, for the adjusted figures.
3. **Run the report** with the range's first and last day, both inclusive:

   ```sh
   $COMPOSE exec cron python manage.py baseline_report --start YYYY-MM-DD --end YYYY-MM-DD
   ```

   If it prints only `No messages between …`, nothing can be recorded for that range: choose another one.
4. **Copy the output** into [The report's output](#the-reports-output) exactly as printed, then fill each blank in
   [The figures](#the-figures) from the line its row names. Copy the report's own words: `n/a` stays `n/a`, a
   percentage keeps its one decimal and `%`, a cost keeps its six decimals and `EUR`. Nothing is rounded, recomputed
   or added by hand. If `conversations unlabelled` is not `0`, go back to step 1 and run the report again.
5. **Write the ten cases** from the admin: filter **Messages** by **bad answer**. The admin has no date filter, so
   that list holds every date: keep only the messages whose `created_at` is inside the range. Their number must equal
   the report's `flagged answers`. Read each one and its note, and paraphrase it following
   [the rules](#rules-for-the-cases). Fewer than ten flagged answers is a result too: record those found and say how
   many.
6. **Commit** this file alone, with the status line changed. Read the diff for any visitor text before committing;
   the pre-commit hooks (gitleaks) must not be skipped. Then switch the admin off, as the runbook says.

### Models, prompt versions and unpriced cost

The admin's **Messages** list shows the model of each message, and its `prompt_version` filter lists the prompt
versions, of every date. For exactly the range, this command prints both, and prices the range's unpriced tokens at
the highest configured price, as the spending cap does. Set `START` and `END` to the report's `--start` and `--end`:

```sh
$COMPOSE exec cron python manage.py shell -c '
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from django.conf import settings
from django.db.models import Q, Sum
from assistant.core.pricing import ceiling_cost_eur
from assistant.persistence.models import Message
START, END = date(2026, 1, 1), date(2026, 1, 31)
print("range:", START, "to", END, "(UTC days, both inclusive)")
messages = Message.objects.filter(
    created_at__gte=datetime.combine(START, time.min, tzinfo=UTC),
    created_at__lt=datetime.combine(END + timedelta(days=1), time.min, tzinfo=UTC),
)
EUR = Decimal("0.000001")
def eur(value):
    return f"{value.quantize(EUR, rounding=ROUND_HALF_UP)} EUR"
answered = messages.filter(reason="answered")
print("answered by model and prompt version:", dict(Counter(answered.values_list("model_id", "prompt_version"))))
unpriced = messages.filter(cost_eur__isnull=True).filter(Q(input_tokens__isnull=False) | Q(output_tokens__isnull=False))
print("unpriced by model:", dict(Counter(unpriced.values_list("model_id", flat=True))))
tokens = unpriced.aggregate(input=Sum("input_tokens"), output=Sum("output_tokens"))
ceiling = ceiling_cost_eur(tokens["input"] or 0, tokens["output"] or 0, settings.MODEL_PRICES)
total = (messages.aggregate(total=Sum("cost_eur"))["total"] or Decimal(0)) + ceiling
conversations = messages.order_by().values("conversation_id").distinct().count()
print("unpriced at the ceiling:", eur(ceiling))
print("total, adjusted:", eur(total))
print("average per conversation, adjusted:", eur(total / conversations) if conversations else "n/a")
'
```

Check its first line, `range:`, against the report's `--start` and `--end`: a different range means `START` or
`END` was not set, and nothing it printed may be recorded.

The check writes nothing: every cost stays as it was saved (AD-15). The adjusted figures price unpriced tokens at the
highest input and output prices configured, converted at the configured dollar-to-euro rate, so they err high, like
the spending cap. With `unpriced by model: {}`, the report prints `unpriced messages: 0` and the adjusted total and
average equal the report's.

## The record

| | |
| --- | --- |
| Range (UTC days, both inclusive) | _YYYY-MM-DD_ to _YYYY-MM-DD_ |
| Report run on | _YYYY-MM-DD, HH:MM UTC_ |
| Deployed image | _image tag_, from `grep '^API_IMAGE=' .env` on the host ([deploy runbook](runbook-deploy.md)); if a deploy fell inside the range, list each image and note it under [Notes](#notes) |
| Models answering in the range | _model ids, from the check or the admin's model column_; if more than one, note it under [Notes](#notes) |
| Prompt versions answering in the range | _clio-vN, from the check or the admin's `prompt_version` filter_ |
| Unpriced messages | _0, or how many and for which models, from the check's `unpriced by model`_ |

The model and the prompt version are what phase 2's comparison is made against (AD-8). If more than one prompt
version answered in the range, list each and say so under [Notes](#notes).

### The figures

Each blank is copied from the line in the right-hand column: a report line under the section title in bold, or a
line the check printed.

| Figure | Value | Report line |
| --- | --- | --- |
| Conversations | _n_ | **Volume**: `conversations` |
| Messages | _n_ | **Volume**: `messages` |
| Messages answered | _n_ | **Volume**: `messages answered` |
| Messages disabled | _n_ | **Volume**: `messages disabled` |
| Messages budget reached | _n_ | **Volume**: `messages budget_reached` |
| Messages rate limited | _n_ | **Volume**: `messages rate_limited` |
| Messages with an error | _n_ | **Volume**: `messages error` |
| Sample size for latency | _n_ | **Latency, answered messages only (nearest rank)**: `sample size` |
| Latency p50 | _n ms / n/a_ | **Latency, answered messages only (nearest rank)**: `p50` |
| Latency p95 | _n ms / n/a_ | **Latency, answered messages only (nearest rank)**: `p95` |
| Total cost | _0.000000 EUR_ | **Cost, all reasons**: `total` |
| Average cost per conversation | _0.000000 EUR / n/a_ | **Cost, all reasons**: `average per conversation` |
| Unpriced messages | _n (counted as 0)_ | **Cost, all reasons**: `unpriced messages` |
| Unpriced cost at the ceiling | _0.000000 EUR_ | the check: `unpriced at the ceiling` |
| Total cost, adjusted | _0.000000 EUR_ | the check: `total, adjusted` (equals `total` when unpriced is 0) |
| Average cost per conversation, adjusted | _0.000000 EUR / n/a_ | the check: `average per conversation, adjusted` (equals `average per conversation` when unpriced is 0) |
| Cut-off answers | _n_ | **Cut-off answers**: `cut off` |
| Answered messages | _n_ | **Cut-off answers**: `answered` |
| Share of cut-off answers | _n.n % / n/a_ | **Cut-off answers**: `share` |
| Recruiter conversations | _n (n.n %)_ | **Labels, set by hand in the admin**: `conversations recruiter` |
| Client conversations | _n (n.n %)_ | **Labels, set by hand in the admin**: `conversations client` |
| Curious conversations | _n (n.n %)_ | **Labels, set by hand in the admin**: `conversations curious` |
| Other conversations | _n (n.n %)_ | **Labels, set by hand in the admin**: `conversations other` |
| Unlabelled conversations | _n (n.n %)_ | **Labels, set by hand in the admin**: `conversations unlabelled` (must be 0: if not, back to step 1) |
| Flagged answers | _n_ | **Labels, set by hand in the admin**: `flagged answers` |

How to read them:

- **Latency** is measured on the server: the time the API takes over the turn, the model call included. It leaves
  out the network between the visitor and Cloudflare and the widget's own rendering, so a visitor waits somewhat
  longer than this. Only `answered` messages count: static replies never call the model.
- **Percentiles are nearest rank**: each is a latency that was actually observed. With fewer than 20 answered
  messages, p95 is the slowest message in the range; say so under [Notes](#notes) if the sample size is below 20.
- **The average cost per conversation** is the total cost of every message in the range, of any reason, divided by
  the conversations in the range. A conversation that crosses an edge of the range is split, and only its messages
  inside the range count, as the report's header says.
- **The share of cut-off answers** is over `answered` messages: answers that hit the 300-token cap (FR5).
- **Visitor types** are Nestor's judgement, set by hand, not a classification by the model.

### Streaming

The criterion was fixed on 2026-11-30, before any number was seen, so the verdict cannot be fitted to the data
([ADR 7](adr/0007-claude-haiku-and-the-system-prompt.md) and the PRD say only "noticeable"). Nestor may change the
threshold before recording, never after.

- **Reconsider streaming when p95 of answered messages is above 3,000 ms**, as measured above, on the server.
- Why 3 s: Jakob Nielsen's response-time limits ("Response Times: The 3 Important Limits", 1993) put the limit for
  keeping the user's flow of thought at about 1 s and for keeping their attention at about 10 s. A short answer
  shown all at once, after more than 3 s, is a wait the visitor notices, while still well under 10 s.
- The measure is server side: it leaves out the network and the widget's rendering, so a visitor waits somewhat
  longer. That margin is accepted on purpose, since the threshold sits well under 10 s.
- If the report prints `n/a` for p95 (no answered message in the range), the verdict is "not decidable".

**p95:** _n ms / n/a_ (from the figures above)

**Verdict:** _above 3,000 ms: streaming is worth reconsidering / at or below 3,000 ms: it is not / not decidable_

## The report's output

Paste the whole output of `baseline_report`, header included, as printed. It holds no text, no note and no id; if it
ever does, leave that line out and note it as a bug.

Since story 7.1 the report ends with a sixth section, **Retrieval, answered messages only**, so a phase 2 run of the
same command can be compared with this record line by line. It counts the answered messages retrieval recorded, the
share of them with a cited source and the share degraded (by kind), and the index and prompt versions that answered.
Phase 1 answers never ran retrieval, so in a phase 1 range it prints `recorded by retrieval: 0` and `n/a` for the cited,
degraded and index lines, and counts only the prompt versions. The section mixes two denominators: the `with a cited
source` and `degraded` lines are shares of `recorded by retrieval`, while the `index` and `prompt` lines are shares of
all answered messages (`none` means no index or prompt was recorded, which includes phase 1 answers and turns degraded
before an index was read). Paste it as printed, like every other section: none of its lines is a blank in [The
figures](#the-figures), and the five sections above it are unchanged.

```text

```

## Ten bad or invented answers

They feed phase 2 (each must then be answered correctly or with "I don't know") and become cases in phase 3's
`evals/cases.yaml`, whose cases hold a question, the criteria of a correct answer and a category.

**Found:** _n_ flagged answers in the range; _n_ recorded below. If fewer than ten were found, record those and say
so here; the ten is a target, not a quota to fill with made-up cases.

### Rules for the cases

- **Paraphrase, never quote.** Rewrite the question in your own words, as a visitor might ask it in general. No
  visitor text, no quotes from the question or the answer, no names, companies, places, contact details or other
  personal data, and no conversation or message ids. If a question cannot be paraphrased without them, leave it out.
- The brief's content rules apply to every word here as to Clio's answers: the WMS client stays anonymous ("a WMS for
  a logistics company"), nothing about the World Bank beyond the public CV, no personal data beyond it, no rates or
  dates, and the name is written "Nestor", without an accent.
- **Category** is one of phase 3's five: `facts`, `off-topic`, `prompt injection`, `confidential data`, `contact`.
- **Language** is the language of the question (`es` or `en`), and **prompt version** is the message's
  `prompt_version` in the admin.
- **Expected answer** says what a correct answer does or contains, as checkable criteria, not a script: it is what
  phase 3 turns into the case's criteria.

### Cases

Copy this block once per case, numbered 1 to 10.

#### Case _n_

| | |
| --- | --- |
| Question (paraphrased) | _what was asked, in general terms_ |
| What was wrong | _invented content / wrong fact / broke rule N / …, and how_ |
| Expected answer | _what a correct answer says or does, or "says it is not in the log and links the contact form"_ |
| Category | _facts / off-topic / prompt injection / confidential data / contact_ |
| Language | _es / en_ |
| Prompt version | _clio-vN_ |

## Notes

_Anything that went differently from the procedure: unpriced messages and their models, more than one model, prompt
version or deployed image in the range, a sample under 20 answered messages, fewer than ten cases._
