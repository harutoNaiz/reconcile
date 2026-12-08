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


def provider_from(a):
    from .agent import OpenAICompatible
    return OpenAICompatible(a.model, a.base_url, a.api_key_env, a.min_free_gb)


def cmd_agent(a):
    from .agent import run_queue
    for line, _, r, cost in run_queue(Ledger(a.db), provider_from(a), a.min_confidence, a.max_steps,
                                      (a.usd_in, a.usd_out)):
        print(f"{line.utr}  {fmt(line.amount):>14s}  {r.outcome:14s} {r.allocations or ''} {r.rationale[:80]}")


def cmd_proposals(a):
    for utr, allocs, tds_, conf, why, model, status in Ledger(a.db).con.execute(
            "SELECT utr, allocations, tds, confidence, rationale, model, status FROM proposals ORDER BY status, utr"):
        print(f"{utr}  {status:8s} {conf:.2f}  {allocs}{f' tds {tds_}' if tds_ else ''}  [{model}] {why[:80]}")


def cmd_approve(a):
    led = Ledger(a.db)
    for utr in a.utr:
        print(utr, "approved and posted" if led.approve(utr, a.by) else "no open proposal")


def cmd_eval(a):
    from . import evals
    provider = None if a.model.startswith("baseline:") else provider_from(a)
    evals.run(a.model, provider, a.seeds, a.invoices, a.min_confidence, (a.usd_in, a.usd_out), a.heldout)
    print(evals.report())
    if a.max_wrong is not None:
        wrong, n = evals.wrong_count(a.model, a.heldout)
        if wrong > a.max_wrong:
            sys.exit(f"{a.model}: {wrong} wrong of {n}, more than the allowed {a.max_wrong}")


def cmd_eval_report(_):
    from . import evals
    print(evals.report())


def cmd_chaos(_):
    from . import chaos
    print(chaos.render(chaos.run_all()))


def model_args(p):
    p.add_argument("--model", required=True, help="model name, or baseline:rules-only / baseline:oldest-first in eval")
    p.add_argument("--base-url", default="http://localhost:11434/v1")
    p.add_argument("--api-key-env", default=None, help="NAME of the env var that holds the key (never the key)")
    p.add_argument("--min-free-gb", type=float, default=3.0, help="local models: refuse below this much free RAM")
    p.add_argument("--min-confidence", type=float, default=0.8, help="below this a proposal is only a hint")
    p.add_argument("--usd-in", type=float, default=0.0, help="price per 1M prompt tokens, for cost accounting")
    p.add_argument("--usd-out", type=float, default=0.0, help="price per 1M completion tokens")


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
    ag = sub.add_parser("agent", help="milestone 2: let a model investigate the review queue (proposes only)")
    ag.add_argument("--db", default="data/ledger.db")
    ag.add_argument("--max-steps", type=int, default=8)
    model_args(ag)
    pr = sub.add_parser("proposals", help="list agent proposals")
    pr.add_argument("--db", default="data/ledger.db")
    ap_ = sub.add_parser("approve", help="post proposals after checking them again")
    ap_.add_argument("utr", nargs="+")
    ap_.add_argument("--by", required=True, help="who approves (goes into the audit log)")
    ap_.add_argument("--db", default="data/ledger.db")
    ev = sub.add_parser("eval", help="score an agent or baseline on the review queues of several seeds")
    ev.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ev.add_argument("--invoices", type=int, default=300)
    ev.add_argument("--heldout", action="store_true", help="add the kinds written after the prompt was frozen")
    ev.add_argument("--max-wrong", type=int, default=None, help="exit 1 if this agent has more wrong proposals (for CI)")
    model_args(ev)
    sub.add_parser("eval-report", help="evals/results/*.jsonl -> evals/RESULTS.md")
    sub.add_parser("chaos", help="webhook chaos scenarios through the HTTP service (needs fastapi, httpx)")
    a = ap.parse_args()
    {"synth": cmd_synth, "run": cmd_run, "score": cmd_score, "review": cmd_review, "demo": cmd_demo,
     "agent": cmd_agent, "proposals": cmd_proposals, "approve": cmd_approve, "eval": cmd_eval,
     "eval-report": cmd_eval_report, "chaos": cmd_chaos}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
