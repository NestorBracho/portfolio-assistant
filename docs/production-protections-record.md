# The protections in production: record

Story 2.6. Filled in by Nestor while following [the procedure](production-protections.md). It holds dates, outcomes
and the lines the tools print: never an IP address, a visitor's text, an account id or a secret. Times are UTC.

| | |
| --- | --- |
| Run on | _YYYY-MM-DD, HH:MM–HH:MM UTC_ |
| Run by | Nestor |
| Deployed commit or image tag | _sha_ |
| Laptop Python | _3.x_ |
| Cap before the run (`ANTHROPIC_MONTHLY_BUDGET_EUR`) | _10_ |

## Outcomes

| Step | Story AC | Command | Expected | Outcome | Time (UTC) |
| --- | --- | --- | --- | --- | --- |
| 1 | Baseline | `probe --expect answered` | 200, `answered`, PASS | _PASS / FAIL_ | |
| 2 | Kill switch off | `ASSISTANT_ENABLED=false`, recreate `api` | command returns, container healthy | _done_ | |
| 2 | Kill switch off | `probe --expect disabled --language es` | 200, `disabled`, catalog text, PASS | | |
| 2 | Kill switch off | `probe --expect disabled --language en` | 200, `disabled`, catalog text, PASS | | |
| 2 | Kill switch off | `count_messages --conversation` (each) | 1 message, `disabled`, `with_model` 0, `with_cost` 0 | | |
| 3 | Rate limit | `burst` | 40 × 200 `disabled`, 2 × 429 `rate_limited` with `Retry-After`, PASS | | |
| 3 | Rate limit | `count_messages --conversation <burst id>` | 40 messages, all `disabled`, `with_model` 0 | | |
| 3 | Rate limit | `logs … \| grep -c '"message": "rate limited"'` | 2 or more | | |
| 4 | Kill switch on, no deploy | `ASSISTANT_ENABLED=true`, recreate `api`; `probe --expect answered` | 200, `answered`, PASS | | |
| 5 | Cap reached | `ANTHROPIC_MONTHLY_BUDGET_EUR=0`, recreate `api` | command returns, container healthy | | |
| 5 | Cap reached | `probe --expect budget_reached --language es` | 200, `budget_reached`, catalog text, PASS | | |
| 5 | Cap reached | `probe --expect budget_reached --language en` | 200, `budget_reached`, catalog text, PASS | | |
| 5 | Cap reached | `count_messages --conversation` (each) | 1 message, `budget_reached`, `with_model` 0, `with_cost` 0 | | |
| 5 | Cap restored | cap back to its value, recreate `api`; `probe --expect answered` | 200, `answered`, PASS | | |
| 6 | Console limit | set in the Anthropic Console | a monthly limit slightly above the cap | | |
| 7 | Final state | `grep` of `.env` | `ASSISTANT_ENABLED=true`, cap at its value | | |

## The tools' output

Paste the lines as printed. They hold no address and no answer text; if a line ever does, leave it out and note it
as a bug.

### Probes (steps 1, 2, 4 and 5)

One line per probe as printed; each holds its conversation id.

```text
probe status= reason= language= … conversation_id=
```

### Step 3: the burst

```text
burst limit=40 max=45 window_left_s=
…
burst admitted= rate_limited= retry_after= conversation_id=
```

### Step 3: the count of the burst's conversation

```json
```

### Step 7: the count of the whole run (`count_messages --since <start>`)

```json
```

## Anthropic Console limit

| | |
| --- | --- |
| Set on | _YYYY-MM-DD_ |
| Amount | _e.g. 12 USD a month_ |
| Applies to | _organization / workspace (no id)_ |

## Notes

_Anything that differed from the procedure, reruns (for example after `window rolled over, rerun`), and failures
with the story that fixes them._

## Sign-off

The four acceptance criteria of story 2.6 hold in production: _yes / no_. Signed by Nestor on _YYYY-MM-DD_.
