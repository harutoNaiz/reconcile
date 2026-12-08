# reconcile

Match bank credits to invoices and post them to a double-entry ledger, with rules that would rather ask a human than
guess.

Reconciliation is the boring core of every payments and accounting system: money arrives with a half-typed reference
(`inv 1001`, `INV-1010` for `INV-1001`), short by TDS, in two parts, three invoices at once, or in dollars minus bank
charges. The expensive mistake is not leaving a credit unmatched. It is matching it to the wrong invoice, because then
the books look right and are not.

This is milestone 1: the deterministic core. Milestone 2 adds an LLM agent that works only on the review queue this
milestone leaves behind.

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

## Results

The data comes from a seeded generator (`reconcile/synth.py`) that injects the failure modes above, plus credits from
payers who owe nothing and two statements whose date ranges overlap. 300 invoices, seed 7:

| Kind | Lines | Correct | Sent to review | Wrong |
|---|---|---|---|---|
| exact | 80 | 80 | 0 | 0 |
| ref_format | 24 | 24 | 0 | 0 |
| ref_typo | 26 | 21 | 5 | 0 |
| no_ref | 19 | 19 | 0 | 0 |
| partial | 50 | 50 | 0 | 0 |
| tds | 22 | 22 | 0 | 0 |
| bundle | 10 | 10 | 0 | 0 |
| recurring | 11 | 0 | 11 | 0 |
| fx | 23 | 23 | 0 | 0 |
| unknown | 13 | 13 | 0 | 0 |
| **all** | **278** | **262** | **16** | **0** |

- 50 duplicate lines from the overlapping statements were seen and none posted twice (the ledger's bank balance equals
  the sum of unique credits).
- 0 unbalanced entries; audit chain intact.
- Seeds 1, 2, 3, 4, 5, 11 and 42 give the same picture: 0 wrong, 9-19 credits sent to review.

**Read these numbers carefully.** The rules and the generator were written by the same person, so "0 wrong" shows the
rules refuse what they should on these failure modes; it does not show how they would do on a real bank's statements.
The useful part is the review column: the 16 credits left are the ones that need judgement (which of three identical
retainer invoices was paid? is `INV-1120` an overpayment or a typo?), and that is the work milestone 2 gives to an
agent, with a human approving anything it proposes.

## Run it

```bash
pip install pytest
python -m pytest -q                        # 31 tests: money parsing, every rule and refusal, ledger invariants
python -m reconcile demo                   # synth + import + reconcile + score into ./data
python -m reconcile review                 # what is in suspense, and why
python -m reconcile run                    # safe to run again: nothing new is posted
```

No dependencies beyond the Python standard library (3.10+). All names, amounts and references are synthetic.

## Roadmap

1. **Core (this).** Rules, ledger, idempotency, audit, generator, scorer.
2. **Agent on the review queue.** Tools such as `search_invoices`, `propose_allocation`, `ask_customer`; proposals need
   human approval before anything is posted; token and cost accounting per run.
3. **Evals.** Harder generator cases, precision/recall per kind for rules vs rules + agent, run in CI.
4. **MCP server** (TypeScript) over the ledger, on Postgres.
