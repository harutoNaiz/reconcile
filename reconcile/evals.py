"""Evals: can an agent clear the review queue without proposing the wrong invoice?

For each seed: generate data, run the rules, then give every credit left in suspense to an agent (or a baseline).
Each item is scored against the generator's labels:

  correct   proposed exactly the right invoices and amounts, or flagged a credit that belongs to no invoice
  flagged   left for a person although an answer exists: safe, costs a person a minute
  failed    the model gave no decision (plain text instead of a tool call, step limit, endpoint error): also safe,
            but it says the model is not usable as is
  wrong     proposed something other than the truth: a person approving it would post to the wrong invoice

Results go to evals/results/<model>.jsonl (one row per item, resumable) and evals/RESULTS.md.
"""
import collections
import csv
import json
import os
import re
import statistics
import tempfile
from pathlib import Path

from . import synth
from .agent import PROMPT_SHA, OldestFirst, Result, investigate, payment_history
from .ledger import Ledger

ROOT = Path(os.environ.get("RECONCILE_EVALS", Path(__file__).resolve().parent.parent / "evals"))
RESULTS = ROOT / "results"


def labels(data: Path) -> dict:
    with (data / "labels.csv").open(encoding="utf-8") as f:
        return {r["utr"]: (r["kind"], sorted((i, int(a)) for i, a in (x.split(":") for x in r["allocations"].split(";") if x)))
                for r in csv.DictReader(f)}


def grade(truth: list, r: Result) -> str:
    if r.outcome != "proposed":
        if r.outcome in ("flagged", "low_confidence"):
            return "correct" if not truth else "flagged"
        return "failed"
    return "correct" if sorted(r.allocations) == truth else "wrong"


def results_file(agent_name: str, heldout: bool = False) -> Path:
    return RESULTS / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', agent_name)}{'.heldout' if heldout else ''}.jsonl"


def run(agent_name: str, provider, seeds, n_invoices=300, min_confidence=0.8, usd_per_mtok=(0.0, 0.0),
        heldout=False, nudge=False, payer_check=False, period_check=False) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = results_file(agent_name, heldout)
    done = set()
    if out.exists():
        done = {(r["seed"], r["utr"]) for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    with out.open("a", encoding="utf-8") as f, tempfile.TemporaryDirectory() as tmp:
        for seed in seeds:
            data = Path(tmp) / f"s{seed}"
            synth.write(data, seed, n_invoices, heldout=heldout)
            led = Ledger(":memory:")
            led.import_rates(data / "fx_rates.csv")
            led.import_invoices(data / "invoices.csv")
            for st in sorted(data.glob("statement_*.csv")):
                led.import_statement(st)
            led.reconcile()
            truth, history = labels(data), payment_history(led)
            for line, reason in led.review_items():
                if (seed, line.utr) in done:
                    continue
                book = led.book()
                if agent_name == "baseline:rules-only":
                    r = Result("flagged", rationale="rules only")
                elif agent_name == OldestFirst.name:
                    r = OldestFirst().decide(book, line)
                else:
                    r = investigate(provider, book, line, reason, history, min_confidence, nudge=nudge,
                                    payer_check=payer_check, period_check=period_check)
                kind, t = truth[line.utr]
                row = {"model": agent_name, "prompt_sha": None if agent_name.startswith("baseline:") else PROMPT_SHA,
                       "set": "heldout" if heldout else "dev", "seed": seed, "utr": line.utr, "kind": kind, "grade": grade(t, r),
                       "outcome": r.outcome, "truth": t, "proposal": r.allocations, "tds": r.tds,
                       "confidence": r.confidence, "steps": r.steps, "invalid_proposals": r.invalid_proposals, "nudged": r.nudged, "payer_refusals": r.payer_refusals,
                       "period_refusals": r.period_refusals,
                       "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
                       "latency_s": r.latency_s,
                       "cost_usd": (r.prompt_tokens * usd_per_mtok[0] + r.completion_tokens * usd_per_mtok[1]) / 1e6,
                       "rationale": r.rationale, "narration": line.narration, "rule_reason": reason}
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                print(f"[{row['grade']:7s}] seed {seed} {kind:10s} {r.outcome:14s} {r.latency_s:6.1f}s  "
                      f"{line.narration[:40]}")
    return out


def wrong_count(agent_name: str, heldout: bool = False) -> tuple:
    out = results_file(agent_name, heldout)
    rows = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    return sum(r["grade"] == "wrong" for r in rows), len(rows)


def pct(n, d):
    return f"{100 * n / d:.0f}" if d else "-"


def report() -> str:
    # The onboarding eval keeps its rows in the same folder (onboard_*.jsonl); they aren't review-queue results.
    rows = [json.loads(l) for p in sorted(RESULTS.glob("*.jsonl")) if not p.name.startswith("onboard_")
            for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        raise SystemExit("no eval results yet: run `python -m reconcile eval --model baseline:oldest-first` first")
    by = collections.defaultdict(list)
    for r in rows:
        by[r["model"] + (" [held-out]" if r.get("set") == "heldout" else "")].append(r)
    out = ["# Agent evals: the review queue", "",
           "Items are the credits the rules left in suspense (seeds: "
           + ", ".join(sorted({str(r['seed']) for r in rows}, key=int)) + "). "
           "Wrong = proposed an allocation that differs from the label. Flagged and failed are safe: nothing is proposed. "
           "[held-out] rows add two kinds written after the agent prompt was frozen (sha bae51992290a).",
           "", "| Agent | Items | Correct % | Flagged % | Failed % | **Wrong %** | Invalid proposals caught | "
               "Tokens / item | p50 s | p95 s | $ / 1k items |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, rs in sorted(by.items(), key=lambda kv: (-sum(r["grade"] == "correct" for r in kv[1]) / len(kv[1]), kv[0])):
        n, g = len(rs), collections.Counter(r["grade"] for r in rs)
        lat = sorted(r["latency_s"] for r in rs)
        tok = sum(r["prompt_tokens"] + r["completion_tokens"] for r in rs) / n
        out.append(f"| {m} | {n} | {pct(g['correct'], n)} | {pct(g['flagged'], n)} | {pct(g['failed'], n)} | "
                   f"**{pct(g['wrong'], n)}** | {sum(r['invalid_proposals'] for r in rs)} | {tok:.0f} | "
                   f"{statistics.median(lat):.1f} | {lat[min(n - 1, int(0.95 * n))]:.1f} | "
                   f"{1000 * sum(r['cost_usd'] for r in rs) / n:.2f} |")
    kinds = sorted({r["kind"] for r in rows})
    out += ["", "## By kind (correct / flagged / failed / wrong)", "", "| Kind | " + " | ".join(by) + " |",
            "|---|" + "---|" * len(by)]
    for k in kinds:
        cells = []
        for m in by:
            g = collections.Counter(r["grade"] for r in by[m] if r["kind"] == k)
            cells.append(f"{g['correct']} / {g['flagged']} / {g['failed']} / {g['wrong']}" if g else "-")
        out.append(f"| {k} | " + " | ".join(cells) + " |")
    wrong = [r for r in rows if r["grade"] == "wrong"]
    if wrong:
        out += ["", "## Wrong proposals (up to 10 per agent)", ""]
        for m in by:
            out += [f"- **{m}** · seed {r['seed']} · {r['kind']} · `{r['narration'][:50]}`: proposed "
                    f"{r['proposal']}, truth {r['truth']} (confidence {r['confidence']})"
                    for r in [w for w in by[m] if w["grade"] == "wrong"][:10]]
    sel = ROOT / "model_selection.json"
    if sel.exists():
        m = json.loads(sel.read_text(encoding="utf-8"))
        out += ["", "## How the models were chosen", "", f"From {m['source']} on {m['fetched'][:10]}:", "",
                m["rule"], ""]
        out += [f"- {k}: `{m[k]['id']}`, ${m[k]['usd_per_m_in']} in / ${m[k]['usd_per_m_out']} out per 1M tokens, "
                f"released {m[k]['released']}" for k in ("small", "frontier")]
    text = "\n".join(out) + "\n"
    (ROOT / "RESULTS.md").write_text(text, encoding="utf-8")
    return text
