# The payer check: protocol

Written and committed **before the run**. Follows the first model run ([PROTOCOL_LLM_LOCAL.md](PROTOCOL_LLM_LOCAL.md)),
whose costliest mistake was posting an unknown payer's credit to another customer's invoice of the same amount
(13 of 19 wrong proposals, all at confidence ≥ 0.99). Validation passed them: the invoice existed and the amount fit.

## The change

`validate(..., payer_check=True)` refuses an allocation unless the bank narration ties the credit to the invoice's
customer: the invoice number appears in it ("BILL NO 1023" for INV-1023), or a distinctive word of the customer's
name does (generic business words such as TRADERS or AGENCIES don't count; UPI handles like `kaveritextil@okaxis`
contain the name). The refusal tells the model that an amount match alone isn't evidence and to flag the credit.
Code: `payer_evidence` and `validate` in `reconcile/agent.py`; `reconcile eval --payer-check`; each row records the
proposals the check refused (`payer_refusals`). Tests: `test_payer_evidence_needs_the_customer_or_the_invoice_number_in_the_narration`,
`test_payer_check_refuses_a_proposal_for_a_customer_the_narration_never_names`. Off by default for now; `ledger.approve`
and the service API are unchanged.

**A caveat stated up front.** The synthetic payer names are derived from the customer names by my own generator,
so this rule fits the data's construction. Checked offline on the first run's proposals before this run: it would
have refused 14 of 19 wrong proposals and 0 of 75 correct ones. Real bank narrations name payers less tidily (parent
companies, individuals), so this run measures the agent's reaction to the check, not the check's real-world recall.

## Setup

`qwen3:4b-instruct`, seeds 1-5, dev and held-out, `evals-llm-local.yml` with `nudge: true` and `payer_check: true`
(the combination that would ship), compared with the nudge-only run (ab12ed2, run 48499007605).

## Predictions

1. **Primary:** at most **3 wrong** proposals on dev and at most **3** on held-out (first run: 8 and 11).
2. **It refuses nothing right:** of all proposals the check refused, **0** match the label.
3. **No harm to correct answers:** correct items on dev are at least **90 %** of the nudge-only run's.

## Result

Run [48504805286](https://github.com/harutoNaiz/reconcile/actions/runs/48504805286) (commit ab32703, prompt
`bae51992290a`), 10 jobs. One (seed 4, dev) stopped part-way on the eval's own memory guard (2.99 GB free, 3.0 needed)
and was rerun whole on 2026-12-13; every shard is complete and the item sets match the earlier runs (271 / 343).

| Set | Run | Correct | Flagged | No decision | **Wrong** | precision of proposals | p50 / p95 per item |
|---|---|---|---|---|---|---|---|
| dev | nudge | 59 (22 %) | 46 | 144 (53 %) | **22** | 59/81 = 73 % | 87 s / 214 s |
| dev | nudge + payer check | 61 (23 %) | 51 | 154 (57 %) | **5** | 61/66 = 92 % | 75 s / 163 s |
| held-out | nudge | 75 (22 %) | 66 | 182 (53 %) | **20** | 75/95 = 79 % | 92 s / 242 s |
| held-out | nudge + payer check | 79 (23 %) | 75 | 178 (52 %) | **11** | 79/90 = 88 % | 94 s / 262 s |

| # | prediction | result |
|---|---|---|
| 1 | at most 3 wrong on dev and at most 3 on held-out | **missed.** 5 and 11 |
| 2 | 0 refused proposals match the label | **held.** 12 refused (5 dev, 7 held-out), all `stranger`, none correct |
| 3 | correct on dev at least 90 % of the nudge run's | **held.** 61 vs 59 |

**What it shows.**

1. **The costly mistake is gone.** `stranger` credits posted to another customer's invoice: 16 in the nudge run
   (8 + 8), **0** here. The check refused 12 such proposals; after the refusal the model flagged 5 and left 7
   undecided, both safe. The other strangers ended undecided without a proposal being made, so part of the drop is
   run-to-run variation, not the check.
2. **What's left is the right customer, wrong month.** All 16 remaining errors are `recurring`, `retainer_month`,
   `two_months` or one `ref_typo`: the payer is right, the invoice period isn't. The payer check can't see that by
   design; it needs a period rule (the narration says "RETAINER SEP", the invoice says which month it bills).
3. **Correct answers held overall** (59 → 61 dev, 75 → 79 held-out; item by item 39 were lost and 45 gained, the
   run-to-run noise PROTOCOL_NUDGE finding 4 describes), and precision of the proposals rose from 73 % to 92 % on dev (79 % to 88 % held-out).
4. **Against the bar** (beat 63 % correct with 0 % wrong): still no. 23 % correct with 2-3 % wrong is still worse
   than the rules alone (30 % correct, 0 % wrong). The check fixes a class of error; it doesn't fix a model that
   leaves half the queue undecided.

**Caveat, again:** the check matches names the way this repo's generator writes them; its real-world recall is
untested.
