# First model run of the review-queue agent: protocol

Written and committed **before the run**. The agent prompt is unchanged since it was frozen (fingerprint
`bae51992290a`, commit `e983fca`); every row of the run records the fingerprint, so a mismatch would show.

## Setup

- Model: `qwen3:4b-instruct` through Ollama (pinned release, checksum verified) on GitHub Actions CPU runners.
  No API key and no API spend: the development laptop has too little free RAM to run a model, and no hosted key
  is set up. Hosted models (`scripts/llm_evals.sh`) stay pending.
- `python -m reconcile eval --model qwen3:4b-instruct --seeds <s> [--heldout]`, one job per seed (1-5) and set
  (dev, held-out), `.github/workflows/evals-llm-local.yml`. Default proposal threshold (confidence 0.8), the same
  validation as always; nothing is posted.
- The shards are concatenated into `evals/results/qwen3_4b-instruct.jsonl` and `.heldout.jsonl` and reported
  with `python -m reconcile eval-report`.

## The bar (from the README, written before any model ran)

An LLM agent is worth its cost only if it beats oldest-first's 63 % correct on dev **without** going above
0 % wrong.

## Predictions

1. **Primary: a 4B model doesn't meet the bar.** At least 3 wrong proposals on dev (5 seeds, 271 items). Wrong
   means a proposal that passes validation and names the wrong invoice or amount, the costly failure.
2. **It reads narrations.** On `retainer_month` (the customer names the month; oldest-first is wrong on all 42), the
   agent is correct on at least half (≥ 21 of 42).
3. **It generalises worse than it fits.** On the two held-out kinds (`bill_ref`, `two_months`), its correct % is
   lower than its correct % on the dev kinds in the held-out set.

Anything else is exploratory. If the run fails part-way, the shards that finished are reported as a partial run
and labelled so.

## Result

Run [48479396546](https://github.com/harutoNaiz/reconcile/actions/runs/48479396546) (commit 9c157ec, prompt
`bae51992290a` on every row, model digest `0edcdef3…`), 10 jobs on 4-vCPU runners. Every job graded all its items;
each then crashed in the final report step on a bug unrelated to the agent (the report read the onboarding eval's
rows; fixed in 0655b0f). The item sets match the baselines' exactly (271 dev, 343 held-out).

| Set | Items | Correct | Flagged | No decision | **Wrong** | p50 / p95 per item |
|---|---|---|---|---|---|---|
| dev | 271 | 30 (11 %) | 6 | 227 (84 %) | **8 (3 %)** | 78 s / 175 s |
| held-out | 343 | 45 (13 %) | 22 | 265 (77 %) | **11 (3 %)** | 64 s / 244 s |

| # | prediction | result |
|---|---|---|
| 1 | ≥ 3 wrong proposals on dev | **held.** 8 |
| 2 | `retainer_month` correct ≥ 21 of 42 | **missed.** 7 correct, 2 wrong, 4 flagged, 29 undecided |
| 3 | held-out kinds score lower than the dev kinds in the held-out set | **missed, the other way.** 25 % correct on `bill_ref` + `two_months` vs 8 % on the dev kinds: "BILL NO 1023" is an invoice number in plain sight, which a model reads and the rules don't |

**What it shows.**

1. **Mostly no decision.** In 84 % of dev items the model wrote its analysis as text and stopped without calling
   `propose_allocation` or `flag_for_human`. Nothing is posted in that case, so it is safe, but the item goes back to a
   person with no answer. It's the same announce-without-acting failure toolcall-lab measured on the same model.
2. **The wrong proposals are the dangerous kind.** 6 of the 8 dev errors (7 more on held-out) are `stranger`
   credits: an unknown payer whose amount happens to match an open invoice of a *different* customer. The model posts
   it to that customer's invoice at confidence 0.99. Oldest-first and the rules flag every one of these.
   Validation can't catch it: the invoice exists and the amount fits.
3. **Against the bar** (beat 63 % correct with 0 % wrong): no. 11 % correct with 3 % wrong is worse than the rules
   alone (30 % correct, 0 % wrong). With this model, the agent should not see the queue.
