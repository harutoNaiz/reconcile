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
