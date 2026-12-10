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
