# Deploying reconcile for a merchant: a design document

> **Hypothetical.** This is how I would take reconcile into a real business. The merchant below is invented; no
> customer has used this. Numbers marked *measured* come from this repo's tests and evals (synthetic data); everything
> else is a plan to be checked against the customer's reality.

## The customer (invented)

A Pune distributor of packaged foods: ~900 B2B customers (kirana wholesalers, modern trade), ~4,000 invoices a month,
two current accounts (one large bank, one co-operative bank), and a payment gateway for customers who pay by link or
UPI. Today two accountants reconcile in spreadsheets, three days behind, and month-end close takes a week.

## 1. Discovery (first week, before writing code)

Questions, and why each matters:

| Question | Why it matters |
|---|---|
| Walk me through last Tuesday's reconciliation, screen by screen. | The real process, not the documented one. Where they copy-paste is where the time goes. |
| Send me the raw export from each bank account, three months, exactly as downloaded. Has anyone opened and re-saved them in a spreadsheet? | `reconcile onboard <file>` proposes a mapping for each; whatever it flags is the list of questions for this customer. A re-saved file may have mangled references (`6.12346E+11`) and needs a fresh download. |
| Are dates in these files day-first? Does any export put two accounts in one file, or print the balance only once a day? | The three quirks onboarding can't always settle from the file alone (FAILURES.md). |
| Which payments take longest to place, and why? | Tells me which rules and kinds matter here (retainers? TDS? payers under a parent company's name?). |
| How do customers write references, if at all? Show me 50 real narrations. | Sets the reference patterns. Co-operative bank narrations are often truncated at 30-40 characters. |
| Do customers deduct TDS? At which rates? Who tracks Form 16A? | TDS short-payments are a separate account and a separate follow-up, not a part payment. |
| When a customer pays for several invoices, how do you decide which? Is "oldest first" your policy or a habit? | If it's policy, the oldest-first baseline is correct for them and the agent isn't needed for those cases. |
| What is the most expensive reconciliation mistake you've made? | Defines "wrong" for this customer, and the threshold for automation. |
| Who may approve a match? Is there a maker-checker rule? | Maps to `approve --by`; may need two approvers above an amount. |
| What does the accounting system (Tally or other) need back, in what format, how often? | The output contract. Nothing is done until it's back in their books. |
| Who owns this after I leave? | Decides how much goes into config vs code, and what the runbook must cover. |

**Exit criterion:** a signed-off list of the kinds of payments they receive, with a rough share of each, and 3
months of real statements and invoices to replay.

## 2. Data mapping

| Their source | Format quirks to expect | Into reconcile |
|---|---|---|
| Bank A statement (CSV/XLS export) | Indian number grouping, DD/MM/YYYY, debit and credit in separate columns, header rows above the table | `reconcile onboard` → reviewed mapping → `approve --by` → `bank_lines` (credits only), UTR as the key. *Measured on synthetic formats:* 0 of 40 wrong and silently accepted, 40% sent to a person ([evals/ONBOARDING.md](../evals/ONBOARDING.md)) |
| Co-operative bank (PDF only) | Narration truncated, no UTR on some lines | needs a parser; without a UTR the key is date + amount + narration hash, and is flagged as weaker |
| Gateway | Webhooks (`payment.captured`, `settlement.processed`), settlement reports | `gateway_payments`, `settlements`, `gateway_clearing` |
| Invoices from the accounting system | Customer names differ from bank names ("Sri Balaji Traders" vs "S B TRADERS") | `invoices`, plus an alias table per customer built during shadow mode |
| Customer master | GSTIN, UPI handles, known payer accounts | payer matching (`payer_of`) |

## 3. Rollout in phases

| Phase | Weeks | What runs | What a person does | Move on when |
|---|---|---|---|---|
| 0. Replay | 1-2 | The rules on 3 past months, already reconciled by hand | Compare our matches with theirs, line by line | Rules agree with the accountants on everything they post; every disagreement is understood |
| 1. Shadow | 3-4 | Rules + agent on live data; **nothing** is shown as a decision | Accountants work as before; we compare daily | Wrong % on live data at 0 for 2 weeks; review queue under 15 % of credits |
| 2. Propose-only | 5-8 | Rules post; the agent proposes; every proposal needs `approve` | Accountants approve or reject proposals instead of searching | Approval rate and time-to-approve measured; rejected proposals reviewed weekly |
| 3. Auto-post (narrow) | 9+ | Rules post; agent proposals of one kind, under ₹X, with confidence above Y, auto-approved | Spot-check a sample; everything else as in phase 2 | Only if phase 2 showed 0 wrong for that kind over a month. Never for strangers or overpayments. |

Phase 3 is optional. If the customer is happy at phase 2 (searching replaced by approving), that is a good outcome.

## 4. What I would not automate

- **Money that belongs to nobody yet** (unknown payers, strangers paying an exact invoice amount): always a person.
  *Measured:* the "stranger" kind exists in the eval precisely because a too-helpful model would claim it.
- **Overpayments and refunds:** these involve talking to the customer.
- **Anything a rule refused because two answers fit**, unless the narration settles it (retainer month named) and the
  agent has a record on that kind from phase 2.

## 5. Success metrics

| Metric | Target | Where it comes from |
|---|---|---|
| Wrong postings | 0 | Weekly sample audit + every customer dispute traced back. *Measured on synthetic data:* rules 0 wrong across 7 seeds. |
| Auto-matched share | 80-90 % of credits | `reconcile run` counts. *Measured on synthetic data:* ~85 % (224 of 261, seed 7). |
| Review queue age | nothing older than 2 working days | `review_queue` + approval timestamps |
| Days behind | from 3 to same-day | the accountants' own measure |
| Month-end close | from 5-7 days to 2 | finance lead |
| `gateway_clearing` | 0.00 at every settlement date | balances; non-zero = missing payout, investigate the same day |
| Agent cost | known per 1,000 credits | `agent_runs`; reported monthly |

## 6. Operations

- **Webhooks:** at-least-once delivery handled (*measured:* chaos table, 8 scenarios, books identical every time).
  Alert if no webhook arrives for N hours on a business day.
- **Access:** writes behind a token per accountant (audit records who approved); reads on the internal network only.
- **Data:** customer names and narrations are business data with personal information in them (proprietor names,
  phone-number UPI handles). Encrypt at rest, keep in India, delete statements after the retention period they set.
- **Failure:** if the service is down, nothing is lost: statements can be re-imported and webhooks are retried by
  the gateway; idempotency keys make both safe.
- **Handover:** a runbook (import, run, review, approve, month-end checks), the DECISIONS.md of this repo, and two
  hours with whoever owns it.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Their data is messier than the generator | Phase 0 replay on real history before anything goes live |
| Accountants don't trust it | Shadow phase; they see it agree with them before it changes their work |
| The agent is confidently wrong on a kind we didn't foresee | Propose-only by default; auto-post only per kind, after a clean month |
| A bank changes its export format | Parser tests on saved samples; import fails loudly rather than reading wrong columns (the `to_minor` refusal of a third decimal is one such guard) |
