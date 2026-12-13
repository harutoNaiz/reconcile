# The period check: protocol

Written and committed **before the run**. Follows the payer-check run ([PROTOCOL_PAYER_CHECK.md](PROTOCOL_PAYER_CHECK.md)),
which removed every `stranger` error. All 16 errors left (5 dev, 11 held-out) had the right customer and the wrong
invoice period: 8 `recurring`, 5 `retainer_month`, 2 `two_months`, 1 `ref_typo`. For example the narration
"NEFT/.../ASHA TRADERS/SEP 26 RETAINER FEE" was proposed as INV-1010 (October's retainer); the label is INV-1011
(September's). Validation passed them: the invoice was open, the customer right, the amount fit.

## The change

`validate(..., period_check=True)` adds two rules, both about which month an invoice bills. In the generator
(`reconcile/synth.py`), a monthly invoice is issued on the 5th of the month it bills, and a narration that names
a period names that issue month ("RETAINER NOV 26" pays the invoice issued 2026-11-05). So:

- **The narration names a month** (SEP, SEPT, SEPTEMBER, "SEP+NOV 26", "SEPT-OCT"; a two- or four-digit year counts
  for the month it follows): every proposed invoice must have been issued in a named month. The refusal says which
  month the narration names, which month the proposed invoice bills, and lists the customer's open invoices issued in
  the named month(s), or tells the model to flag.
- **It names no month:** an invoice may not be chosen over an older open invoice of the same customer with the same
  open amount. A payment that doesn't say which period it covers settles the oldest one first (in the data, that is
  what a `recurring` credit pays; it is also the usual accounting convention, and the `oldest-first` baseline's rule).
  Invoices of a different amount don't count, so a customer's other open bills don't block a proposal.
- An invoice whose own number appears in the narration is exempt from both rules: the number is more specific than a
  month.

Code: `named_months`, `period_errors` and `validate` in `reconcile/agent.py`; `reconcile eval --period-check`; each
row records the proposals the check refused (`period_refusals`, like `payer_refusals`). Tests:
`test_named_months_reads_the_billing_months_in_a_narration`,
`test_period_check_refuses_an_invoice_for_another_month_than_the_narration_names`,
`test_period_check_without_a_month_wants_the_oldest_of_equal_open_invoices`. Off by default; the prompt is unchanged
(PROMPT_SHA `bae51992290a`), and `ledger.approve` and the service API are unchanged.

**A caveat stated up front.** The rule is fitted to the generator's narration format: month tokens written as
`SEP 26`, invoices issued in the month they bill, retainers of identical amounts. Real narrations name periods less
tidily ("Q3 fees", "for services in Aug" on an invoice dated 1 Sep, a date like "05/10"), and real invoices are often
issued after the month they bill. This run measures how the agent reacts to the check, not the check's real-world
recall.

**Checked offline before this run**, on the stored proposals, by rebuilding each seed's book exactly as the eval does
and validating each proposal again with the check on:

| Proposals of | wrong refused | correct refused |
|---|---|---|
| nudge + payer check (ab32703), dev | 5 of 5 | 0 of 55 |
| nudge + payer check (ab32703), held-out | 10 of 11 | 0 of 70 |
| nudge only, dev + held-out | 23 of 42 | 0 of 125 |
| first run, dev + held-out | 6 of 19 | 0 of 75 |

The one payer-check error it misses is a `ref_typo` whose swapped digits (INV-1104 for INV-1140) are another open
invoice of the same customer: its number is in the narration, so it is exempt. On the older runs every miss is a
`stranger`, `unknown` or that same `ref_typo`; the payer check covers the strangers. The refusal lists the right
invoice among its candidates, so this run mostly measures whether a 4B model follows a concrete correction.

## Setup

`qwen3:4b-instruct`, seeds 1-5, dev and held-out, `evals-llm-local.yml` with `nudge: true`, `payer_check: true` and
`period_check: true`, compared with the nudge + payer-check run (ab32703, run 48504805286).

## Predictions

1. **Primary:** at most **2 wrong** proposals on dev and at most **3** on held-out (nudge + payer check: 5 and 11).
2. **It refuses nothing right:** of all proposals the period check refused, **0** match the label.
3. **Refusals turn into right answers:** of the items where the period check refused at least one proposal, at least
   **half** end `correct` (rather than flagged, undecided or wrong).
