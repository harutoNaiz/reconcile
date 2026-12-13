# The finish nudge: protocol

Written and committed **before the run**. Follows the first model run ([PROTOCOL_LLM_LOCAL.md](PROTOCOL_LLM_LOCAL.md)).

## Why

qwen3:4b-instruct ended 84 % of dev items by writing its analysis as text, without calling `propose_allocation` or
`flag_for_human`. toolcall-lab measured the same failure on the same model and fixed most of it with a one-time
nudge; it also found that a nudge carries out whatever the model meant, mistakes included.

## The change

A harness change, not a prompt change (`PROMPT_SHA` stays `bae51992290a`): when a reply has no tool call, the loop
asks once more, then stops as before.

> You haven't finished. Call exactly one tool now: propose_allocation if the evidence is conclusive, or
> flag_for_human with your reason if it isn't.

Code: `FINISH_NUDGE` and `investigate(..., nudge=True)` in `reconcile/agent.py`; `reconcile eval --nudge` writes
`evals/results/<model>+nudge.jsonl`, each row with `nudged`. Test: `test_finish_nudge_asks_once_for_a_tool_call_after_a_text_answer`.

## Setup

As the first run: `qwen3:4b-instruct`, seeds 1-5, dev and held-out, `evals-llm-local.yml` with `nudge: true`.

## Predictions

1. **It decides.** "No decision" on dev falls from 84 % to **under 30 %**.
2. **It acts on its mistakes.** Wrong proposals on dev **rise above 8** (the first run's count), led by `stranger`.
3. **Mostly flags.** Of the dev items that were undecided in the first run and are decided now, **more become
   flags than proposals**, because the nudge offers flagging as the answer when unsure.

Anything else is exploratory.

## Result

Run [48499007605](https://github.com/harutoNaiz/reconcile/actions/runs/48499007605) (commit ab12ed2, prompt
`bae51992290a` on every row), 10 jobs, all succeeded. Same item sets as the first run (271 dev, 343 held-out).

| Set | Run | Correct | Flagged | No decision | **Wrong** | precision of proposals | p50 / p95 per item |
|---|---|---|---|---|---|---|---|
| dev | first | 30 (11 %) | 6 | 227 (84 %) | **8 (3 %)** | 30/38 = 79 % | 78 s / 175 s |
| dev | nudge | 59 (22 %) | 46 | 144 (53 %) | **22 (8 %)** | 59/81 = 73 % | 87 s / 214 s |
| held-out | first | 45 (13 %) | 22 | 265 (77 %) | **11 (3 %)** | 45/56 = 80 % | 64 s / 244 s |
| held-out | nudge | 75 (22 %) | 66 | 182 (53 %) | **20 (6 %)** | 75/95 = 79 % | 92 s / 242 s |

| # | prediction | result |
|---|---|---|
| 1 | no decision on dev under 30 % | **missed.** 53 %. The nudge fired on 222 of 271 dev items; on 140 of them the model answered in text again |
| 2 | wrong on dev above 8, led by `stranger` | **held.** 22; `stranger` 8, `recurring` 7, `retainer_month` 5, `unknown` 2 |
| 3 | of dev items undecided before and decided now, more flags than proposals | **missed, narrowly.** 44 flags, 47 proposals (graded: 39 flagged, 36 correct, 16 wrong, 1 no decision) |

**What it shows.**

1. **The nudge roughly doubles what gets decided, and what gets decided wrong.** Correct 11 % → 22 % on dev and 13 % → 22 % on held-out;
   wrong 8 → 22 on dev and 11 → 20 on held-out. Precision of the proposals barely moves (79 % → 73 % on dev, 80 % →
   79 % on held-out): it doesn't make the model more careless, it makes it act on more of what it thinks.
2. **It still mostly doesn't decide.** Half the queue still ends with text and no tool call, even after being told
   exactly which two tools to call.
3. **Against the bar** (beat 63 % correct with 0 % wrong): further away on the wrong side. The rules alone are still
   better (30 % correct, 0 % wrong).
4. **Run-to-run noise is real.** 9 dev items the first run got right were not right this time (7 undecided, 2 flagged);
   the item-level comparison in prediction 3 carries that noise.

Next: the payer check ([PROTOCOL_PAYER_CHECK.md](PROTOCOL_PAYER_CHECK.md)) targets the `stranger` errors.
