import argparse
import sys
from pathlib import Path

from . import synth
from .ledger import Ledger
from .money import fmt
from .score import render, score


def cmd_synth(a):
    print(synth.write(Path(a.out), a.seed, a.invoices))


def cmd_run(a):
    data, led = Path(a.data), Ledger(a.db)
    led.import_rates(data / "fx_rates.csv")
    print(f"invoices: {led.import_invoices(data / 'invoices.csv')} new")
    for st in sorted(data.glob("statement_*.csv")):
        new, dup = led.import_statement(st)
        print(f"{st.name}: {new} new credits, {dup} already on file")
    print("matched:", led.reconcile())
    print("\nbalances:")
    for acc, bal in led.balances().items():
        if not acc.startswith("ar:"):
            print(f"  {acc:16s} {fmt(bal):>18s}")
    print(f"  {'ar:* (total)':16s} {fmt(sum(b for k, b in led.balances().items() if k.startswith('ar:'))):>18s}")
    print(f"review queue: {led.con.execute('SELECT COUNT(*) FROM review_queue').fetchone()[0]} credits")


def cmd_score(a):
    print(render(score(Path(a.data), Ledger(a.db))))


def cmd_review(a):
    for utr, d, amt, narr, reason in Ledger(a.db).con.execute(
            "SELECT b.utr, b.date, b.amount, b.narration, r.reason FROM review_queue r JOIN bank_lines b USING (utr) "
            "ORDER BY b.date"):
        print(f"{d}  {fmt(amt):>14s}  {narr[:48]:48s}  {reason}")


def cmd_demo(a):
    out = Path(a.out)
    db = out / "ledger.db"
    if db.exists():
        db.unlink()
    cmd_synth(argparse.Namespace(out=out, seed=a.seed, invoices=a.invoices))
    cmd_run(argparse.Namespace(data=out, db=db))
    print()
    cmd_score(argparse.Namespace(data=out, db=db))


def main():
    ap = argparse.ArgumentParser(prog="reconcile")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth", help="write synthetic invoices, statements and labels")
    s.add_argument("--out", default="data")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--invoices", type=int, default=300)
    r = sub.add_parser("run", help="import and reconcile (safe to re-run)")
    r.add_argument("--data", default="data")
    r.add_argument("--db", default="data/ledger.db")
    sc = sub.add_parser("score", help="compare the ledger with labels.csv")
    sc.add_argument("--data", default="data")
    sc.add_argument("--db", default="data/ledger.db")
    rv = sub.add_parser("review", help="list credits parked in suspense, with the reason")
    rv.add_argument("--db", default="data/ledger.db")
    d = sub.add_parser("demo", help="synth + run + score in one go")
    d.add_argument("--out", default="data")
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--invoices", type=int, default=300)
    a = ap.parse_args()
    {"synth": cmd_synth, "run": cmd_run, "score": cmd_score, "review": cmd_review, "demo": cmd_demo}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
