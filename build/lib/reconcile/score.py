"""Score a reconciled ledger against the generator's labels.

Per bank credit there are three outcomes that matter:
  correct  posted to exactly the right invoices with the right amounts (or, for a credit that belongs to no
           invoice, left in suspense)
  review   left in suspense although it does belong to invoices: costs a human a minute, costs no money
  wrong    posted to the wrong invoice or amount: the expensive one, because it looks done
"""
import collections
import csv
import json
from pathlib import Path

from .ledger import Ledger


def score(data: Path, ledger: Ledger) -> dict:
    pred = collections.defaultdict(set)
    for idem, inv, applied in ledger.con.execute(
            "SELECT e.idem_key, a.invoice_id, a.applied FROM entries e JOIN allocations a ON a.entry_id = e.id "
            "WHERE e.idem_key LIKE 'bank:%'"):
        pred[idem[5:]].add((inv, applied))

    by_kind = collections.defaultdict(collections.Counter)
    with (data / "labels.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            truth = {(i, int(a)) for i, a in (x.split(":") for x in r["allocations"].split(";") if x)}
            got = pred.get(r["utr"], set())
            c = by_kind[r["kind"]]
            c["n"] += 1
            if got == truth:
                c["correct"] += 1
            elif not got:
                c["review"] += 1
            else:
                c["wrong"] += 1

    total = sum(by_kind.values(), collections.Counter())
    auto = total["correct"] - by_kind["unknown"]["correct"] - by_kind["stranger"]["correct"] + total["wrong"]  # lines the rules posted to invoices
    dupes_seen = sum(json.loads(d)["duplicates"] for (d,) in ledger.con.execute(
        "SELECT data FROM audit WHERE event = 'import_statement'"))
    credits = ledger.con.execute("SELECT COALESCE(SUM(amount), 0) FROM bank_lines").fetchone()[0]
    return {"by_kind": dict(by_kind), "total": total,
            "auto_matched": auto,
            "precision": (auto - total["wrong"]) / auto if auto else 0.0,
            "duplicates_seen": dupes_seen, "bank_matches_statement": ledger.balances().get("bank", 0) == credits,
            "unbalanced_entries": len(ledger.unbalanced_entries()), "audit_ok": ledger.verify_audit()}


def render(s: dict) -> str:
    rows = ["| Kind | Lines | Correct | Sent to review | Wrong |", "|---|---|---|---|---|"]
    order = ["exact", "ref_format", "ref_typo", "no_ref", "partial", "tds", "bundle", "recurring", "retainer_month", "two_months", "alias", "bill_ref", "fx",
             "unknown", "stranger"]
    for k in sorted(s["by_kind"], key=lambda k: order.index(k) if k in order else 99):
        c = s["by_kind"][k]
        rows.append(f"| {k} | {c['n']} | {c['correct']} | {c['review']} | {c['wrong']} |")
    t = s["total"]
    rows.append(f"| **all** | **{t['n']}** | **{t['correct']}** | **{t['review']}** | **{t['wrong']}** |")
    rows += ["", f"- Auto-matched {s['auto_matched']} credits, precision {100 * s['precision']:.1f} %",
             f"- Duplicate lines seen on import: {s['duplicates_seen']}; bank balance equals unique credits: {s['bank_matches_statement']}",
             f"- Unbalanced entries: {s['unbalanced_entries']}; audit chain intact: {s['audit_ok']}"]
    return "\n".join(rows)
