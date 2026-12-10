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
