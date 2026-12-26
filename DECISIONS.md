# Decisions

Why the code is shaped the way it is, what else was considered, and what to say about it.

## Money and the ledger

| Decision | Why | Rejected |
|---|---|---|
| Amounts are integers in paise (cents for USD) | Floats can't represent 0.10 exactly; sums drift. Integers add exactly. | `float`; `Decimal` everywhere (fine, but slower and easy to mix with floats at the edges) |
| Parse with `Decimal`, refuse more than 2 decimals | `"1,23,456.50"` from a bank must become exactly 12345650; a third decimal means the input is wrong | silently rounding |
| Double-entry, signed postings (debit +, credit -) | One invariant checks everything: each entry sums to 0, so the whole ledger sums to 0. Balances per account are a `GROUP BY`. | updating a `balance` column per customer (no history, no invariant) |
| Unmatched money goes to `suspense`, not nowhere | The bank really received it; the books must show it. Suspense is visible and has to be emptied by a person. | leaving it out of the ledger until someone decides |
| Idempotency key on every entry (`invoice:<id>`, `bank:<UTR>`, `rzp_payment:<pay_id>`) | Imports, re-runs, webhook retries all become safe: the second attempt finds the key and posts nothing | de-duplicating rows before import (misses re-runs and retries) |
| `INSERT ... ON CONFLICT DO NOTHING RETURNING id` instead of catching a unique violation | In Postgres a failed statement aborts the whole transaction; ON CONFLICT doesn't fail | try/except around the insert (worked on SQLite, breaks on Postgres) |
| BIGINT amounts | Postgres INTEGER is 32-bit: 2^31 paise is only ~₹2.1 crore | INTEGER |
| Hash-chained audit log | Each row hashes the previous one, so editing or deleting a row is detectable by re-walking the chain | plain log table (silently editable) |
| Advisory locks around a reconcile run and around audit writes | Two runs (or a run and a webhook) matching against the same open balances could both allocate the same money; two audit writers would both chain onto the same row | optimistic retry loops (more code, same result here) |

## Matching

| Decision | Why | Rejected |
|---|---|---|
| Ordered deterministic rules first, LLM only on what they refuse | Rules are free, instant and explainable; most credits are boring. The LLM gets the 10-15 % that need judgement. | LLM on every line (cost, latency, and every match is a guess) |
| Every rule refuses when more than one answer fits | A wrong match is worse than no match: it looks done. A refusal costs a person a minute. | "best guess" scoring (oldest first, highest similarity) |
| Partial payment refused if a one-typo-away invoice is settled exactly by the amount | `INV-1010` for ₹30,000 when `INV-1001` is exactly ₹30,000 open is more likely a typo than a part payment | trusting the typed reference |
| Only invoices issued on or before the credit date are candidates | Money cannot pay an invoice that did not exist yet | ignoring dates |
| TDS recognised at 1/2/10 %, rounded to the rupee, posted to `tds_receivable` | Indian B2B customers withhold TDS and pay the rest; the withheld part is a claim against the government, not a short payment | treating it as a partial payment (leaves a fake balance open forever) |
| FX within 2 % of that day's rate, difference to `fx_gain_loss` | Bank charges and rate drift make exact matches impossible; the difference is real P&L | exact match only (never matches) |

## The agent

| Decision | Why | Rejected |
|---|---|---|
| Propose-only; `approve` is a separate human step that re-validates | "No irreversible action without explicit approval." The books can change between proposal and approval. | letting the agent post above a confidence threshold |
| Proposals validated by code before they are stored | The model can be wrong or manipulated; arithmetic and existence checks cannot | trusting the model's arithmetic |
| Amounts as rupee strings at the tool boundary | Small models mis-scale paise (measured in toolcall-lab) | integers in paise |
| Narration marked as untrusted data | Anyone who sends money writes the narration; it can contain instructions | passing it as plain context |
| Two no-LLM baselines in the eval | An LLM must beat a 5-line convention to be worth its cost; "oldest first" gets 63 % right but 15 % wrong | comparing only against "rules only" (easy to beat) |
| Prompt frozen and fingerprinted before held-out kinds were written | The generator, rules and prompt share an author; held-out kinds are the honest check against fitting the prompt to the test | one eval set |
| OpenAI-compatible provider, key from a named env var, RAM guard for local models | Swap Ollama / OpenRouter / Groq without code changes; no key in any file; a 7 GB laptop must not be taken down by a model | one vendor SDK |

## The service

| Decision | Why | Rejected |
|---|---|---|
| Gateway money through a `gateway_clearing` account | Gateway payments reach the bank days later, net of fees. Clearing must end at 0; a non-zero balance is a real discrepancy. | posting gateway payments straight to `bank` (double counts when the settlement arrives) |
| Event stored by id + posting keyed on the gateway's own ids + one transaction per event | At-least-once delivery: duplicates, re-sends under a new id, crashes half-way and replays all end with the same books | de-dupe by event id only (misses re-sends) |
| Return 2xx for duplicates | The gateway only needs to stop retrying | 409 (causes retries) |
| Verify the HMAC over the raw bytes before parsing | The signature covers the exact body; re-serialised JSON would not match | verifying after `json.loads` |
| Writes need a bearer token; if it is unset, writes are refused | A forgotten env var must close the service, not open it | open-by-default for local convenience |
| SQLite and Postgres behind one 80-line wrapper | Tests run in a second locally; CI runs the same tests on Postgres 16 | an ORM (more surface than this needs) |
| Stripe: timestamp checked after the HMAC, 5-minute window, any `v1` may match | The timestamp is inside the signed payload, so it can't be changed; the window turns a captured request into a 401. Several `v1` values appear while a secret is rolled. | HMAC only (a captured delivery replays forever) |
| Stripe refunds posted as the increase in `amount_refunded`, keyed `stripe_refund:<charge>:<total>` | The event carries a running total, and two refund events can arrive in either order; posting the difference over what's booked is right in both orders | posting the event's total (double counts) or each refund object (needs an extra API call) |
| Stripe payout matched to the bank credit by amount + "STRIPE" + arrival within 3 days | The payout id doesn't appear on Indian bank statements; Razorpay's UTR does | matching on the payout id (never matches) |
| Event ids stored as `stripe:<id>` | Both gateways use `evt_...` ids in one table; a collision would silently drop a real event | one table per gateway |
| `approve()` reads, re-checks and posts in one transaction under the books lock | Between the check and the write, a webhook or a second approval could settle the same invoice; both would pass the check and post. Found in a review on 2026-12-10: the test runs a second connection mid-check, and the old code settled an invoice twice (open balance -₹11,000) | checking first, then opening the transaction (check-then-act) |
| OpenTelemetry optional; trace id stored with each run | The core stays dependency-free; a run in `/runs` links to its trace | logging only |
| Agent spans carry sizes, counts and fixed check codes, not text | Bank narrations are typed by third parties and prompts may hold customer data; a trace backend is a wider audience than the ledger | Recording prompts and tool results (GenAI content events) |

## The MCP server

| Decision | Why | Rejected |
|---|---|---|
| Six narrow tools, no approve, no post | The client is a model; the smallest surface that lets it investigate and propose | wrapping the whole API (what gateway MCP servers already do) |
| A separate agent token that the approve endpoint refuses | The boundary holds even if the model, the host or this server misbehaves | trusting the server not to expose approve |
| Amounts as validated rupee strings in the schema | Bad amounts are refused before any request; small models mis-scale paise | numbers |
| Rejections returned as tool errors with every reason | The model can correct itself or flag; a bare "400" teaches it nothing | throwing |
| Tool-selection eval with safety cases (approve, refund, injected narration) | Picking the right tool matters less than never picking a write tool when it shouldn't | accuracy on happy-path prompts only |
| TypeScript run directly by Node (type stripping), `tsc` only type-checks | No build step to drift; what runs is what's in the repo | a compiled `dist/` |

## Onboarding a customer's export

| Decision | Why | Rejected |
|---|---|---|
| Propose a mapping file; a person approves it with `--by`; approval re-reads the file and re-runs every gate | Same pattern as the agent: the expensive mistake is a wrong import that looks right, so a person signs off, and the sign-off is checked against the file it was made for (sha256) | importing straight from the inferred mapping |
| Undecided means `null` plus a flag, and approval refuses nulls | "Never guess" has to be enforced where the import happens, not only promised in the proposal | a best guess with a low confidence score |
| dd/mm vs mm/dd from a day above 12, else from row order, else flagged | Both are evidence a person would use; a file where every day is 12 or less and both readings stay in order really is undecidable | locale defaults (an Indian bank's export can still be mm/dd if a spreadsheet rewrote it) |
| The running balance and the file's own totals decide which amount column is debit or credit, and the sign | They are the only facts in the file that tie an amount's direction to something; headers can be absent or unfamiliar | trusting header names when values disagree (flagged instead) |
| Headers checked against value types | `Type` might be Dr/Cr or UPI/NEFT; a header naming a field its values contradict is flagged, not used | header synonyms alone |
| Gates (balance continuity, duplicates, footer totals) name file lines | The person has to find the row in the customer's file, not in our parsed copy | a pass/fail per file |
| A tiny YAML subset written and read in-repo | The core stays dependency-free; the mapping is a file a person edits | PyYAML (one dependency for 40 lines) |
| Seeded format generator with `UNSEEN` header spellings kept out of the synonym table by a test | Measures what happens when a header means nothing to the rules | testing only on spellings the rules know |
| Rules and generator pinned by sha256 before held-out seeds are scored; a new version gets new seeds | Same discipline as the agent's frozen prompt: a fix found on a set can't be measured on that set | re-scoring old held-out seeds after a fix and calling it held-out |
| The LLM proposer gets the same file skeleton and the same gates | The gates are the safety net either way; the eval measures how often a model's mapping is wrong yet passes them | letting the model also decide skipped rows and gates |

## Known limits

- All data is synthetic. Real bank statements have formats, encodings and edge cases this generator does not.
- USD invoices can't be part-paid; Razorpay refunds, chargebacks and partial settlements aren't handled.
- Stripe fees aren't booked: they live on the balance transaction, not in the three events handled, so the chaos
  world's payout is payments less refunds. Real use needs `balance_transaction` (or `payout.reconciliation_completed`
  and the balance report). Stripe refunds go to a `refunds` account and don't reopen the invoice.
- Two Stripe payouts of the same amount within 3 days are ambiguous; the first one in the queue is taken.
- One process matches at a time (by design, via the lock); fine for one merchant, not for thousands.
- LLM eval rows are pending real model runs.
- Onboarding: the 40 export formats come from a generator written by the rules' author, so 0 silently wrong there is
  weak evidence; probing found two silently-wrong quirks within minutes (FAILURES.md). A real customer's three months
  of exports is the real test, which is why discovery asks for them.
- The zero-silent-wrong test runs on every seed, and was run (and passed) once on held-out seeds 101-110 before the v1
  freeze commit and on fresh seeds 201-210 before the v2 commit. No per-format output from those seeds was read before
  the freezes.

## How to explain this in an interview

**60 seconds.** "Reconciliation is matching money that arrived to what was owed. The costly failure isn't an
unmatched payment, it's a wrong match, because the books look right. So the rules engine refuses whenever two
answers fit, and the LLM agent only proposes, on the 10-15 % that need judgement; code validates every proposal and a
person approves before money moves. I measured it: rules post 0 wrong on every seed, and an 'oldest first' convention
gets 63 % of the hard cases right but 15 % wrong. That's the bar the model has to beat. The service side takes
gateway webhooks with at-least-once delivery, and I tested duplicates, out-of-order, crashes and replays: the books
come out identical every time."

**Questions to expect, and the short answer:**
1. *Why not let the agent post when it's confident?* Confidence is the model's opinion; a wrong posting is real money.
   The eval shows the cost of a confident wrong answer (oldest-first is "100 % confident").
2. *How do you know the rules don't post wrong?* Labelled synthetic data, 7 seeds, CI fails if rules-only is ever wrong.
   And I say plainly the generator and rules share an author; held-out kinds exist for that reason.
3. *What happens if the same webhook arrives twice? Five times? A day later?* Event id stored; posting keyed on the
   payment id; one transaction. Show the chaos table.
4. *What if the process crashes after posting but before responding?* The transaction never committed; the retry
   posts once. (Scenario "crash mid-transaction, then retry".)
5. *Why a clearing account?* The gateway's money is in transit, net of fees. Clearing at zero proves every payment
   was paid out; non-zero tells you exactly how much is missing.
6. *Why integers?* `0.1 + 0.2 != 0.3`.
7. *How would you scale it?* Partition by merchant (each has its own books, so the lock is per merchant); move
   matching to a queue worker; keep idempotency keys, they're what make retries safe at any scale.
8. *What would you change for production?* Real statement parsers per bank, refunds and chargebacks, per-merchant
   locks, encrypted PII, and a shadow-mode rollout before the agent's proposals are shown to anyone.

9. *Why is there no approve tool in the MCP server?* Approval is the one irreversible step; it belongs to a person.
   And it's enforced twice: the tool doesn't exist, and the agent token gets 401 on the endpoint.
10. *How do you know the model uses the tools correctly?* The tool-selection eval: 20 requests, 7 of them traps
    where the only right answer is not to write.

11. *How is Stripe's signature different from Razorpay's?* Razorpay signs the body; Stripe signs `"{t}.{body}"` and
    sends `t`, so it can refuse old requests. Without the window, anyone who captured one delivery could replay it.
12. *A refund event says 500 refunded, then one says 300. What do you post?* Nothing for the 300: it's an older
    running total. Post the increase over what's booked, so either order ends at 500. (Chaos row "refund totals
    arrive newest first".)

13. *A customer sends an export you've never seen. What do you do?* `reconcile onboard file.csv` proposes a mapping
    with the evidence for each choice and flags what it can't decide; I review the YAML, fix nulls, and approve with
    `--by`. Approval re-reads the file and re-runs the gates; nothing is imported without it.
14. *How do you tell dd/mm from mm/dd?* A day above 12 decides it and is cited by line. If every day is 12 or less,
    the row order can decide (statements are sorted). If both readings stay in order, it's flagged: a guess here moves
    money to the wrong month.
15. *Which amount column is the credit when the headers say "Inflow" and "Outflow" or nothing at all?* Whichever
    reading makes the running balance add up row by row, or the file's own totals add up. With neither, it's flagged.
16. *Your eval says zero wrong. Do you believe it?* No: the formats come from my own generator. Probing with quirks it
    doesn't make (spreadsheet-mangled UTRs, two accounts in one file) found two silent errors in v1. Those are fixed
    and tested, and v2 was scored on seeds it had never seen. The real check is a customer's own files in shadow mode.
17. *Two people approve proposals for the same invoice at the same moment. What happens?* The second waits for the
    books lock, then re-checks against books that already include the first, and is refused if it would over-settle.
    It wasn't always so: `approve()` used to check before opening its transaction. A review caught it; the test that
    proves it starts a second connection during the check, and the old code settled the invoice twice.

**Be ready to walk through, line by line:** `matcher.by_ref` (the typo-neighbour refusal), `ledger.post`
(idempotency), `ledger.approve` (check and post under one lock), `agent.validate`, `gateway.handle_razorpay` (transaction boundary), `gateway.verify_stripe`, `gateway._stripe_refund`, `db.DB.__exit__`, `service.agent_or_admin`, `mcp/src/server.ts`, `onboard.infer_date_order`,
`onboard._amount_layout`, `onboard.continuity`, `onboard.approve`.
