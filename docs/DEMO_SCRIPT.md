# 90-second demo: recording script

For a screen recording (Loom or OBS). Record at 1080p, terminal font 16+, browser zoom 125 %. Rehearse once.

**Setup before recording:** `python -m reconcile demo` (fresh data), the service running with an admin and an agent
token, Claude Desktop configured with the MCP server (see `mcp/README.md`), and a browser tab on `localhost:8000`.

| Time | Screen | Say (roughly) |
|---|---|---|
| 0:00-0:10 | README results table | "This is reconcile. It matches bank credits to invoices. The rule I built it on: a wrong match is worse than no match." |
| 0:10-0:25 | Terminal: `python -m reconcile demo` output | "Rules place about 85 % of credits, with zero wrong across seven seeds. The rest go to a review queue, each with a reason." |
| 0:25-0:55 | Claude Desktop: "Work the review queue. Start with the oldest credit." | "Claude gets six tools through MCP. It can search and propose, nothing more. Here it finds the retainer month named in the narration and proposes that invoice." Show it flag an unknown payer. |
| 0:55-1:05 | Claude Desktop: "Approve it." | "There is no approve tool, and the agent's token is refused by the API anyway. A person approves." |
| 1:05-1:20 | Browser: `/` page, then terminal `reconcile approve <utr> --by tushar` | "I approve, it re-checks against the current books and posts. The audit chain records who." |
| 1:20-1:30 | README chaos table | "Webhooks from the gateway are delivered at least once. Duplicates, crashes, replays: the books come out the same every time. Code and evals are on GitHub." |

Do not show real names, emails or keys on screen. All data in the demo is synthetic.

## Demo: onboarding a customer's bank export (about 60 seconds)

Two synthetic exports ship in `examples/` (demo seeds 934 and 910 of `reconcile/onboard_synth.py`, outside every eval
split; bank codes are fictional, `DEMA`-`DEMF`; regenerate with `python examples/make_examples.py`).
`tests/test_examples.py` fails if either file stops producing the outcome below. Running `onboard` writes the mapping
next to the file (`examples/*.mapping.yaml`, git-ignored) and approval writes `data/statement_<name>.csv`.

**Setup before recording:** delete `examples/*.mapping.yaml` and `data/statement_onboard_*.csv` from any earlier take.

| Time | Screen | Say (roughly) |
|---|---|---|
| 0:00-0:10 | `examples/onboard_ready.csv` in an editor | "Every customer's bank export looks different. This one has a preamble, an opening-balance row, `Rs. 493,073.00`, and two headers my rules have never seen: Outflow and Bank Reference." |
| 0:10-0:25 | Terminal: `python -m reconcile onboard examples/onboard_ready.csv` | "It proposes a mapping, and every decision cites evidence: dd/mm because line 19 says 13.02. Withdrawals and deposits are decided by the running balance, which agrees on every row." |
| 0:25-0:35 | `examples/onboard_ready.csv.mapping.yaml` | Point at `credit: "Credit Amount"`, `debit: "Outflow"`, `evidence:` and `gates:`. "Nothing is imported yet. A person reads this." |
| 0:35-0:42 | Terminal: `python -m reconcile onboard examples/onboard_ready.csv --approve examples/onboard_ready.csv.mapping.yaml --by asha` | "Approval re-reads the file, checks the hash, re-runs the gates, and records who approved." |
| 0:42-0:55 | Terminal: the same two commands on `examples/onboard_flagged.csv` | "This export has one balance off by 100 rupees. The proposal still maps fine, but continuity fails and names line 19. Approval refuses." |
| 0:55-1:00 | Editor: lines 18-20 of the flagged file | "Line 19 adds 1,36,939.75 to 2,40,936.75 and prints 3,77,976.50: a hundred too many. Line 20 is named too because it's checked against line 19's printed balance." |

Expected output (abridged; your paths use `/` or `\` by OS):

```
$ python -m reconcile onboard examples/onboard_ready.csv
onboard_ready.csv: ready  ->  examples/onboard_ready.csv.mapping.yaml
  date        <- Transaction Date
  narration   <- Particulars
  ref         <- Bank Reference
  debit       <- Outflow
  credit      <- Credit Amount
  balance     <- Balance
  dates dmy, amounts debit_credit, rows oldest_first
  evidence: date order dmy: line 19: 13.02.2026 can only be dd/mm
  evidence: amounts debit_credit: running balance agrees on 100% of rows
  gate balance_continuity: ok every printed balance follows from the rows before it (32 checks)
  gate duplicates: ok no repeated rows or reused references

$ python -m reconcile onboard examples/onboard_ready.csv --approve examples/onboard_ready.csv.mapping.yaml --by asha
approved by asha: 16 credits -> data/statement_onboard_ready.csv

$ python -m reconcile onboard examples/onboard_flagged.csv
onboard_flagged.csv: needs_review  ->  examples/onboard_flagged.csv.mapping.yaml
  ...
  evidence: amounts debit_credit: running balance agrees on 92% of rows
  gate balance_continuity: FAILED balance doesn't follow from the rows before it on 2 line(s) (lines [19, 20])
  gate duplicates: ok no repeated rows or reused references
  gate footer_totals: ok totals in the file agree with its rows

$ python -m reconcile onboard examples/onboard_flagged.csv --approve examples/onboard_flagged.csv.mapping.yaml --by asha
not approved:
  gate balance_continuity failed on lines [19, 20]: balance doesn't follow from the rows before it on 2 line(s) (fix the file, or --waive balance_continuity if you checked those lines)
```

YAML lines worth pointing at in `examples/onboard_ready.csv.mapping.yaml`:

```yaml
header_line: 6                     # lines 1-5 are preamble, line 7 the opening balance: all listed under skipped
columns:
  debit: "Outflow"                 # a header the rules have never seen, decided from the values
  credit: "Credit Amount"
date_order: "dmy"
evidence: ["date order dmy: line 19: 13.02.2026 can only be dd/mm", "amounts debit_credit: running balance agrees on 100% of rows"]
gates:
  - gate: "balance_continuity"
    ok: true
    message: "every printed balance follows from the rows before it (32 checks)"
approved_by: null                  # approval fills this in, with approved_at
```

The point to land: **it never guesses**. What the evidence settles is cited by line, and a gate that fails names the
line and blocks import until a person fixes the file or waives the gate by name.
