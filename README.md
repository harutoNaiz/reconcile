# reconcile

[![ci](https://github.com/harutoNaiz/reconcile/actions/workflows/ci.yml/badge.svg)](https://github.com/harutoNaiz/reconcile/actions/workflows/ci.yml) [![quickstart](https://github.com/harutoNaiz/reconcile/actions/workflows/quickstart.yml/badge.svg)](https://github.com/harutoNaiz/reconcile/actions/workflows/quickstart.yml)

## 60-second tour

Matches incoming bank credits to invoices and posts them to a double-entry ledger, with rules that send anything
uncertain to a person instead of guessing. A wrong match is worse than no match: the books look right and aren't.

![Terminal recording: the demo reconciles 261 synthetic bank credits, lists the review queue, then an export that fails a balance check](docs/assets/demo.gif)

The recording is the real output of the commands below, made in CI ([demo-recording](.github/workflows/demo-recording.yml)).

**What it shows**

1. Rules on 261 synthetic bank credits: **208 matched, 0 wrong; 53 left for a person**, each with a reason.
2. Onboarding 40 synthetic bank-export formats: **0 wrong and silently accepted**; 16 sent to a person.
3. Gateway webhooks (duplicates, out-of-order, crash mid-transaction, replay, forged signature): ledger balances identical in every case.

One command, Python 3.10+, standard library only: `git clone https://github.com/harutoNaiz/reconcile && cd reconcile && python -m reconcile demo`. More below, with the full tables and the caveats.

```mermaid
flowchart LR
    A[Customer's bank export] --> B[Onboard: column mapping + gates<br/>a person approves]
    B --> C[Import, idempotent]
    W[Gateway webhooks<br/>Razorpay, Stripe] --> L
    C --> R[Rules: exact, typo, partial,<br/>TDS, FX, bundle]
    R -->|one explanation| L[(Double-entry ledger<br/>+ hash-chained audit)]
    R -->|unsure| Q[Review queue]
    Q --> AG[LLM agent: proposes only]
    AG --> H[A named person approves]
    H --> L
```

| What was measured | Result |
|---|---|
| Rules on 261 synthetic bank credits (seed 7; seeds 1-5, 11, 42 agree) | **208 matched, 0 wrong; 53 left for a person** (37 the rules couldn't settle, 16 that belong to no invoice) |
| Onboarding 40 synthetic bank-export formats (32 with unseen headers) | 24 ready and right, 16 sent to a person, **0 wrong and silently accepted** |
| Gateway webhooks: duplicates, out-of-order, crash mid-transaction, replay, forged signature | ledger balances identical in every case |

The data is synthetic and the generator shares an author with the rules, so "0 wrong" shows the rules refuse what
they should on these failure modes, not how they'd do on a real bank's statements.

## Run it in 60 seconds

Python 3.10+, standard library only:

```bash
git clone https://github.com/harutoNaiz/reconcile && cd reconcile
python -m reconcile demo                                # synthetic books: import, match, score -> ./data
python -m reconcile review                              # what went to review, and why
python -m reconcile onboard examples/onboard_flagged.csv    # a bank export with a broken balance on line 19
```

CI runs this block literally from a fresh clone on every README change ([quickstart](.github/workflows/quickstart.yml)): 1-2 s on a GitHub runner, clone included (no install step: standard library only).
With Docker, the webhook service and Postgres: `docker compose up --build`, then `curl localhost:8000/health`. CI starts the same stack on every push (the `docker` job in [ci](.github/workflows/ci.yml)).
Everything else (tests, the agent, the service, the MCP server) is under [Run it](#run-it).

## What it does

```
statement_*.csv ─┐                        ┌─► exact / ref_fuzzy / partial / tds / fx / payer_amount / bundle ─► AR settled
invoices.csv ────┼─► import (idempotent) ─► rules ─┤
fx_rates.csv ────┘                        └─► unmatched ─► suspense + review queue (with the reason)
                          every step ─► hash-chained audit log
```

**Rules, in order.** Each one returns exactly one explanation or gives up.

| Rule | Fires when | Refuses when |
|---|---|---|
| `exact` | the reference is an open invoice and the credit equals its open balance | |
| `tds` | the credit equals the open balance less 1, 2 or 10 % TDS (rounded to the rupee) | |
| `partial` | the credit is less than the open balance | a one-typo-away invoice is settled by exactly this amount (part payment of X, or full payment of a mistyped Y?) |
| `fx` | USD invoice, credit within 2 % of the open USD at that day's rate | outside the tolerance |
| `multi_ref` | several references whose open balances add up to the credit | they don't add up |
| `ref_fuzzy` | the reference isn't open, but exactly one invoice one swap/substitution away is settled by this credit | two or more such invoices |
| `payer_amount` | no reference; the payer's name or UPI handle is known and exactly one of their open invoices has this amount | the payer has several invoices of that amount (monthly retainers) |
| `bundle` | no reference; exactly one set of 2-3 of the payer's open invoices adds up to the credit | more than one set does |

Overpayments, unknown payers and anything ambiguous go to **suspense** with a reason, for example
`Godavari Agro has 3 open invoices of exactly this amount`. Candidate searches only consider invoices issued on or
before the credit date.

**Ledger.** SQLite, amounts as integer paise (never floats), debits positive and credits negative.

- Every entry must sum to zero, checked before it commits.
- Every entry has an idempotency key (`invoice:INV-1001`, `bank:<UTR>`). Importing the same statement again, or
  overlapping statements, or re-running the whole pipeline, posts nothing new.
- Invoices debit `ar:<customer>`. A credit debits `bank` and credits the receivable; TDS goes to `tds_receivable`; the
  difference between the booked and received INR on a USD invoice goes to `fx_gain_loss`; unmatched money goes to
  `suspense`.
- Every import, match and refusal is written to an append-only audit log where each row hashes the previous one, so an
  edited row is detectable (`verify_audit`).

## Results: rules (milestone 1)

The data comes from a seeded generator (`reconcile/synth.py`) that injects the failure modes above, plus monthly
retainers, payers under a shortened name, credits from people who owe nothing, and two statements whose date ranges
overlap. 300 invoices, seed 7:

| Kind | Lines | Correct | Sent to review | Wrong |
|---|---|---|---|---|
| exact | 73 | 73 | 0 | 0 |
| ref_format | 18 | 18 | 0 | 0 |
| ref_typo | 21 | 18 | 3 | 0 |
| no_ref | 19 | 19 | 0 | 0 |
| partial | 34 | 34 | 0 | 0 |
| tds | 15 | 15 | 0 | 0 |
| bundle | 16 | 15 | 1 | 0 |
| recurring | 14 | 0 | 14 | 0 |
| retainer_month | 8 | 0 | 8 | 0 |
| alias | 11 | 0 | 11 | 0 |
| fx | 16 | 16 | 0 | 0 |
| unknown | 12 | 12 | 0 | 0 |
| stranger | 4 | 4 | 0 | 0 |
| **all** | **261** | **224** | **37** | **0** |

"Correct" includes the 16 `unknown` and `stranger` credits, whose right answer is to stay unmatched: they go to the
review queue too, so the rules post 208 credits and leave 53 for a person.

- 56 duplicate lines from the overlapping statements were seen and none posted twice (the ledger's bank balance equals
  the sum of unique credits).
- 0 unbalanced entries; audit chain intact.
- Seeds 1, 2, 3, 4, 5, 11 and 42 give the same picture: 0 wrong, 27-44 credits sent to review.

**Read these numbers carefully.** The rules and the generator were written by the same person, so "0 wrong" shows the
rules refuse what they should on these failure modes; it does not show how they would do on a real bank's statements.

## The agent (milestone 2)

The credits left in suspense are the ones that need judgement: which of three identical retainer invoices was paid?
Is `KAVERI TEX PVT LTD` the customer Kaveri Textiles? Is a stranger who sent exactly one invoice's amount paying it?

`reconcile agent` gives each one to an LLM with read-only tools (`search_invoices`, `list_customers`,
`customer_history`) and two ways to finish: `propose_allocation` or `flag_for_human`.

- **It cannot move money.** A proposal goes into a `proposals` table. `reconcile approve <utr> --by <name>` checks it
  again against the books as they are now and only then posts it out of suspense.
- **Proposals are validated by code before they are stored:** the invoices exist, are open, were issued before the
  money arrived, add up to the credit, and any TDS is a real rate. A rejected proposal goes back to the model with the
  reasons.
- Below `--min-confidence` (default 0.8) a proposal is stored only as a hint.
- The narration is passed as untrusted data, and the prompt says never to follow instructions inside it.
- Amounts cross the tool boundary as rupee strings, not paise: small models mis-scale paise (measured in
  toolcall-lab, a separate project of mine).
- Every run records steps, tokens, latency and cost in `agent_runs`.
- The model is anything with an OpenAI-compatible endpoint: local Ollama by default (refused below 3 GB free RAM), or a
  hosted API with `--base-url ... --api-key-env NAME`. The key is read from the environment, never from a file.

## Evals

`python -m reconcile eval --model <model or baseline> --seeds 1 2 3 4 5` runs the rules on each seed, hands every
credit left in suspense to the agent, and grades it against the labels. `eval-report` rebuilds
[`evals/RESULTS.md`](evals/RESULTS.md). Two baselines need no model:

| Agent | Set | Items | Correct % | Flagged % | **Wrong %** |
|---|---|---|---|---|---|
| rules only (flag everything) | dev | 271 | 30 | 70 | **0** |
| oldest open invoice first, no LLM | dev | 271 | 63 | 21 | **15** |
| rules only | held-out | 343 | 22 | 78 | **0** |
| oldest open invoice first, no LLM | held-out | 343 | 44 | 44 | **12** |

"Oldest first" is the usual accounting convention, and it is a strong baseline: it settles every plain retainer and
typo. But it proposes the wrong invoice every time a customer pays a newer month and says so in the narration, and it
cannot place a payer it does not recognise. That is the bar: an LLM agent is only worth its cost if it beats 63 %
correct **without** going above 0 % wrong.

**Held-out set.** The agent prompt was frozen first (fingerprint `bae51992290a`, commit `e983fca`; every eval row
stores the fingerprint). Two kinds were written only after that commit and are off unless you pass `--heldout`:
`bill_ref` (paid from someone's personal UPI with the note "BILL NO 1023") and `two_months` (one credit for two named
retainer months out of three open). Since the prompt never saw them, they test whether the agent generalises or only
fits the cases its author had in mind. CI fails the build if the rules-only baseline is ever wrong on the eval seeds.

**First model run** (`qwen3:4b-instruct` through Ollama on GitHub Actions CPU runners, no key; predictions committed
first, results in [`evals/PROTOCOL_LLM_LOCAL.md`](evals/PROTOCOL_LLM_LOCAL.md) and [`evals/PROTOCOL_NUDGE.md`](evals/PROTOCOL_NUDGE.md), [`evals/PROTOCOL_PAYER_CHECK.md`](evals/PROTOCOL_PAYER_CHECK.md)):

| Agent | Set | Items | Correct % | Flagged % | No decision % | **Wrong %** |
|---|---|---|---|---|---|---|
| qwen3:4b-instruct | dev | 271 | 11 | 2 | 84 | **3** |
| qwen3:4b-instruct | held-out | 343 | 13 | 6 | 77 | **3** |
| qwen3:4b-instruct + finish nudge | dev | 271 | 22 | 17 | 53 | **8** |
| qwen3:4b-instruct + finish nudge | held-out | 343 | 22 | 19 | 53 | **6** |
| qwen3:4b-instruct + nudge + payer check | dev | 271 | 23 | 19 | 57 | **2** |
| qwen3:4b-instruct + nudge + payer check | held-out | 343 | 23 | 22 | 52 | **3** |
| qwen3:4b-instruct + nudge + payer + period check | dev | 271 | 25 | 19 | 56 | **0** |
| qwen3:4b-instruct + nudge + payer + period check | held-out | 343 | 25 | 22 | 52 | **1** |

It fails the bar. Most of the time it writes an analysis and never calls a tool, so nothing happens (safe, useless).
When it does decide, its typical mistake is the costly one: a payment from an unknown payer whose amount matches
another customer's invoice gets posted to that invoice at 0.99 confidence (13 of its 19 wrong proposals); the rules
flag every one of those. Validation can't catch it, because the invoice exists and the amount fits. Asking once more for a tool call when it answers in text (the finish nudge,
[`evals/PROTOCOL_NUDGE.md`](evals/PROTOCOL_NUDGE.md)) doubles the correct share (11 → 22 % on dev, 13 → 22 % on held-out) and raises the wrong count from 8 to 22 on dev and from 11 to 20 on held-out: it acts on more of what it believes, at about the same precision. Refusing any allocation whose bank narration doesn't name the customer or the invoice
(the payer check, [`evals/PROTOCOL_PAYER_CHECK.md`](evals/PROTOCOL_PAYER_CHECK.md)) removed every unknown-payer error (16 → 0); correct answers held overall (134 → 140), though item by item 39 were lost and 45 gained, the run-to-run noise these runs show;
what's left is the right customer's wrong month. Refusing an invoice for another month than the narration names, or a newer one when it names none
(the period check, [`evals/PROTOCOL_PERIOD_CHECK.md`](evals/PROTOCOL_PERIOD_CHECK.md)) removed those too (16 wrong → 2, neither about a period), though after a refusal the model flagged more often than it fixed the proposal. Still below the bar: the rules alone are better. Hosted models
are pending. `scripts/llm_evals.sh` runs every model-dependent eval (dev and held-out sets, the MCP
tool-selection eval) once a hosted key is set in the environment. Hosted-model rows will be added from real runs, not estimates.

## The service: gateway webhooks, Postgres, tracing (milestone 3)

`uvicorn reconcile.service:app` (or `docker compose up`, which adds Postgres) serves:

| Endpoint | What |
|---|---|
| `POST /webhooks/razorpay` | gateway events (test-mode shapes): HMAC-SHA256 checked over the raw body, stored by event id |
| `POST /webhooks/stripe` | `payment_intent.succeeded`, `charge.refunded`, `payout.paid` (test mode): `Stripe-Signature` with a 5-minute window |
| `POST /invoices`, `POST /statements` | CSV in; duplicates by UTR are counted, never stored twice |
| `POST /runs`, `GET /runs` | reconcile now; past runs with the rules that fired and the trace id |
| `GET /review-queue`, `GET /proposals`, `POST /proposals/{utr}/approve` | the human side of the agent |
| `GET /balances`, `GET /` | balances and a small read-only runs page |

**Agent traces.** With the OpenTelemetry SDK installed, each credit the agent works on is one `agent.propose` span
(`utr`, `reconcile.outcome` = proposed | flagged | rejected_by_validator | ..., steps, token totals), with a
`chat <model>` child per model call (`gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` /
`output_tokens` when the provider reports them, latency) and an `execute_tool <name>` child per tool call
(`gen_ai.tool.name`, argument and result sizes in bytes). Attributes hold sizes and counts, not the bank narration,
prompts or tool results. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to read a run in Jaeger or Langfuse. Covered by
`tests/test_agent_tracing.py` against an in-memory exporter; not yet checked against a live Jaeger or Langfuse.

Deploy: [docs/DEPLOY.md](docs/DEPLOY.md) (config ready; not deployed yet).

Writes need `Authorization: Bearer $RECONCILE_ADMIN_TOKEN`; if that variable is unset, writes are refused rather than
left open. Each webhook is off until its secret is set (`RAZORPAY_WEBHOOK_SECRET`, `STRIPE_WEBHOOK_SECRET`; test
mode only).

**Gateway accounting.** A gateway pays the merchant days later, in a settlement, net of its fee and the GST on it.
So gateway money moves through a clearing account: `payment.captured` debits `gateway_clearing` and credits the
customer; `settlement.processed` moves the fee and GST out of clearing; the bank credit carrying the settlement's
UTR clears the rest. Once everything has arrived, `gateway_clearing` is 0.00. If it isn't, the balance is exactly the
money that is missing.

**Stripe** goes through `stripe_clearing` the same way: `payment_intent.succeeded` debits it and credits the
customer (the invoice id travels in `metadata`), `charge.refunded` credits it, and the bank credit for a
`payout.paid` clears the rest. The signature is Stripe's scheme: `Stripe-Signature: t=...,v1=...`, an HMAC of
`"{t}.{body}"`, any of several `v1` values may match (secret rolling), and a timestamp more than 5 minutes old is
refused, so a captured delivery can't be replayed. `amount_refunded` is a running total, so only the increase over
what is booked is posted, and an older total arriving late does nothing. Stripe payouts carry no reference the bank
statement repeats, so the credit is matched on amount, "STRIPE" in the narration and arrival within 3 days.

**Chaos table** (`python -m reconcile chaos`, also run in CI on SQLite and Postgres 16). Delivery is at-least-once,
so each scenario delivers the same events badly and compares the final books with a clean in-order delivery:

| Gateway | Scenario | HTTP codes | Entries | Books equal the reference | Clearing account | In review | Audit chain |
|---|---|---|---|---|---|---|---|
| Razorpay | in order (reference) | 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | every event delivered 3 times | 200 200 200 200 200 200 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | same payment re-sent under a new event id | 200 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | bank credit before the settlement webhook, payments last | 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Razorpay | crash mid-transaction, then retry | 500 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | all events replayed after the run | 200 200 200 200 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | one delivery with a bad signature | 401 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Razorpay | one delivery with a forged body | 401 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Stripe | in order (reference) | 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Stripe | every event delivered 2-3 times | 200 200 200 200 200 200 200 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Stripe | refund totals arrive newest first | 200 200 200 200 200 200 | 6 | yes | 0.00 | 0 | ok |
| Stripe | bank credit before the payout webhook, payments last | 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Stripe | correctly signed delivery replayed 10 min later | 401 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Stripe | secret being rolled (two v1 signatures) | 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |
| Stripe | one delivery with a forged body | 401 200 200 200 200 200 200 | 7 | yes | 0.00 | 0 | ok |

The out-of-order cases need one more entry (the bank credit is parked in suspense, then moved when the settlement
or payout webhook lands), but no money moves twice: the balances are identical. "Refund totals arrive newest first"
needs one fewer: the 500 total books the whole refund, and the 300 total that arrives after it books nothing. Why each piece is built this way is in
[DECISIONS.md](DECISIONS.md).

## Onboarding a customer's bank export (milestone 6)

Before any of the above runs, someone has to turn a customer's export into reconcile's statement format. Every bank's
download is different: preamble lines, a UTF-8 BOM, `1,00,000.00`, `(500.00)` and `500.00 Dr`, separate withdrawal
and deposit columns or one signed amount, the header repeated at every page break, opening/closing and total rows,
and dates that may be dd/mm or mm/dd.

```
reconcile onboard export.csv
  -> export.csv.mapping.yaml: each column, the date order, the amount layout, the evidence for each, and flags
  -> a person reviews it, fills in anything left null
reconcile onboard export.csv --approve export.csv.mapping.yaml --by asha
  -> re-reads the file (sha256 must match), re-runs every gate, writes data/statement_export.csv
```

It is deterministic and never guesses. A day above 12 decides dd/mm and is cited by line. The running balance, or
the file's own totals, decide which amount column is money in and the sign convention. What the evidence leaves open
stays null and is flagged, and approval refuses nulls. Three gates run before any import, each naming file lines:
balance continuity, duplicate rows, and totals against the footer.

Try it on the two synthetic exports in [`examples/`](examples/): `onboard_ready.csv` maps cleanly, and `onboard_flagged.csv` fails balance continuity at line 19. The walkthrough, with expected output, is in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md#demo-onboarding-a-customers-bank-export-about-60-seconds).

Measured on 40 seeded synthetic export formats ([evals/ONBOARDING.md](evals/ONBOARDING.md)); 32 use header spellings
the rules have never seen.
Synthetic data. References use real public IFSC bank prefixes for realism; no affiliation with any bank; no real
accounts. (The two files in `examples/` use fictional codes instead.)

| split | formats | ready and right | **wrong, silently accepted** | sent to a person | injected data errors named by line |
|---|---|---|---|---|---|
| dev (rules written against these) | 20 | 12 | **0** | 8 | 4 of 4 |
| held-out (first scored at the v1 freeze) | 10 | 6 | **0** | 4 | 3 of 3 |
| fresh (first scored at the v2 freeze) | 10 | 6 | **0** | 4 | 2 of 2 |

**Don't read the zero as proof.** The generator and the rules share an author. Feeding v1 quirks the generator never
makes found two exports it got wrong and marked ready (references a spreadsheet turned into `6.12346E+11`, and two
accounts pasted into one file) and a crash on balances printed once a day. They're fixed, they're regression tests,
and v2 was scored on seeds it had never seen. What it still sends to a person that it shouldn't (a UTR sitting in
the narration, a period line that settles the date order) is in [FAILURES.md](FAILURES.md). An LLM proposer tier
uses the same gates and fills in with a key (`bash scripts/llm_evals.sh`).

## Run it

```bash
pip install pytest
python -m pytest -q                        # 127 tests: rules, ledger, agent, approval, webhooks, onboarding, tracing
python -m reconcile demo                   # synth + import + reconcile + score into ./data
python -m reconcile review                 # what is in suspense, and why
python -m reconcile run                    # safe to run again: nothing new is posted

pip install openai psutil                  # only for the agent
python -m reconcile agent --model qwen3:4b                     # local Ollama
python -m reconcile agent --model <name> --base-url https://openrouter.ai/api/v1 --api-key-env OPENROUTER_API_KEY
python -m reconcile proposals
python -m reconcile approve <utr> --by <your name>
python -m reconcile eval --model baseline:oldest-first          # or a model name

python -m reconcile onboard export.csv                              # propose a mapping for a bank export
python -m reconcile onboard export.csv --approve export.csv.mapping.yaml --by <your name>
python -m reconcile onboard-eval --max-silent-wrong 0               # 40 synthetic formats

pip install ".[service]"                   # FastAPI, Postgres driver, OpenTelemetry
python -m reconcile chaos                  # the webhook chaos table
RECONCILE_ADMIN_TOKEN=... RAZORPAY_WEBHOOK_SECRET=... docker compose up --build
docker compose --profile tracing up        # plus Jaeger on :16686 (set OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318)
```

The rules, ledger and evals use only the Python standard library (3.10+). All names, amounts and references are
synthetic.

## Roadmap

1. **Core.** Rules, ledger, idempotency, audit, generator, scorer. Done.
2. **Agent on the review queue.** Propose-only, validated, human approval, cost accounting. Done; a local qwen3:4b-instruct is measured (below the bar), hosted models pending.
3. **Service and observability.** FastAPI over Postgres, gateway webhooks with a chaos table, OpenTelemetry. Done.
4. **MCP server** (TypeScript, [mcp/](mcp/)): read tools plus `propose_allocation` and `flag_for_human`; approval is
   deliberately not a tool, and the agent token is refused by the approve endpoint. Tool-selection eval with 7
   safety cases; e2e over stdio in CI. Done; model results pending.
5. **Deployment design doc** (hypothetical): [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), discovery questions, data
   mapping, a phased rollout (replay, shadow, propose-only, narrow auto-post), what not to automate, metrics.
6. **Onboarding a customer's export.** Proposed column mapping with evidence, flags instead of guesses, gates that
   name lines, approval with `--by`; 40-format eval, LLM proposer tier pending a key. Done.

## AI assistance

Built with Claude Code (Anthropic's coding agent), which wrote most of the code, experiments and docs. I set the
goals and the rules it works under: synthetic or public data only, no number without a committed result behind it,
real commit dates. Why each design choice was made is in [DECISIONS.md](DECISIONS.md).
