"""Onboarding eval: seeded export formats, graded end to end.

Dev formats are seeds 1-20 (the rules were written against these). Held-out formats are seeds 101-110: they were
first run after the rules were committed, and the rules weren't changed after (see DECISIONS.md).

Per format: is every import-relevant column right, the date order, the amount layout and sign, and do the parsed
transactions equal the truth? The headline is "wrong and silently accepted": a proposal marked ready (no flags, every
gate passed) that is wrong anywhere. It must be 0. Being flagged for a person when unsure is allowed; being wrong
without saying so isn't.
"""
import json
import os
from pathlib import Path

from . import onboard as O
from . import onboard_synth as S

DEV = list(range(1, 21))
HELDOUT = list(range(101, 111))  # first scored against v1 of the rules (commit 77e5d18)
FRESH = list(range(201, 211))    # first scored against v2, after the post-freeze fixes (DECISIONS.md)
IMPORT_FIELDS = ("date", "narration", "ref", "debit", "credit", "amount", "drcr", "balance")
ROOT = Path(os.environ.get("RECONCILE_EVALS", Path(__file__).resolve().parent.parent / "evals"))
RESULTS = ROOT / "results"


def finish(data: bytes, m: dict) -> dict:
    """Parse the file under a mapping and run the gates; ready only if every required field is set and all pass."""
    text, _, _ = O.decode(data)
    line_rows = O.read_rows(text, m.get("delimiter") or ",")
    headers = dict(line_rows).get(m.get("header_line"))
    m = {**m, "_headers": headers, "gates": [], "status": "needs_review"}
    try:
        p = O.parse(line_rows, m) if headers and m.get("date_order") and m["amounts"].get("layout") else None
    except (ValueError, KeyError, TypeError):
        p = None
    if p and p.txns:
        m["gates"] = O.gates(p, m.get("row_order"))
        if not m["flags"] and all(g["ok"] for g in m["gates"]) and not p.unrecognised:
            m["status"] = "ready"
    return m


# ---- an LLM proposer: same file skeleton, the model picks the columns; the same gates judge it ----------------------
TOOL = {"type": "function", "function": {
    "name": "propose_mapping",
    "description": "Map a bank export's columns to reconcile's fields. Use the header text exactly as written, or "
                   "null when no column holds that field.",
    "parameters": {"type": "object", "properties": {
        **{f: {"type": ["string", "null"], "description": d} for f, d in {
            "date": "transaction date", "value_date": "value date", "narration": "description/particulars",
            "ref": "reference/UTR/cheque number", "debit": "money-out column (separate columns layout)",
            "credit": "money-in column (separate columns layout)", "amount": "single amount column",
            "drcr": "column saying Dr or Cr for the amount", "balance": "running balance"}.items()},
        "date_order": {"type": ["string", "null"], "enum": ["dmy", "mdy", "ymd", None]},
        "layout": {"type": ["string", "null"], "enum": list(O.LAYOUTS) + [None]},
        "credit_sign": {"type": ["integer", "null"], "enum": [1, -1, None],
                        "description": "signed layout only: 1 if positive amounts are money in"}},
        "required": list(O.FIELDS) + ["date_order", "layout", "credit_sign"]}}}
PROMPT = ("You onboard a customer's bank statement export into a reconciliation system. Read the first lines of the "
          "file and call propose_mapping once. If you can't tell something from the file (for example dd/mm vs mm/dd "
          "when every day is 12 or less), use null rather than guessing.")


def llm_propose(provider, data: bytes, source: str) -> tuple:
    base = O.propose(data, source)
    if not base.get("header_line"):
        return base, (0, 0)
    text, _, _ = O.decode(data)
    sample = "\n".join(text.splitlines()[:30])
    reply = provider.chat([{"role": "system", "content": PROMPT}, {"role": "user", "content": sample}], [TOOL])
    call = next((c for c in reply.tool_calls if c.name == "propose_mapping"), None)
    args = json.loads(call.arguments) if call else {}
    m = {**base, "columns": {f: args.get(f) for f in O.FIELDS}, "date_order": args.get("date_order"),
         "amounts": {**base["amounts"], "layout": args.get("layout"), "credit_sign": args.get("credit_sign")},
         "flags": [] if call else [{"code": "no_tool_call", "message": "the model didn't call the tool", "lines": []}],
         "evidence": [f"proposed by {provider.name}"]}
    return finish(data, m), (reply.prompt_tokens, reply.completion_tokens)


# ---- grading ---------------------------------------------------------------------------------------------------------
def grade(m: dict, data: bytes, truth: dict) -> dict:
    fields = {f: m["columns"].get(f) == truth["columns"][f] for f in O.FIELDS}
    date_ok = m.get("date_order") == truth["date_order"]
    layout_ok = m["amounts"].get("layout") == truth["layout"] and (
        truth["layout"] != "signed" or m["amounts"].get("credit_sign") == truth["credit_sign"])
    txns_ok = False
    if m.get("date_order") and m["amounts"].get("layout") and m.get("header_line"):
        text, _, _ = O.decode(data)
        line_rows = O.read_rows(text, m["delimiter"])
        try:
            p = O.parse(line_rows, {**m, "_headers": dict(line_rows)[m["header_line"]]})
            dup = truth["injected"]["lines"][1] if (truth["injected"] or {}).get("kind") == "duplicate" else None
            got = [[t.date.isoformat(), t.ref, t.narration, t.debit, t.credit] for t in p.txns if t.line != dup]
            txns_ok = got == truth["txns"]
        except (ValueError, KeyError):
            txns_ok = False
    wrong = not (all(fields[f] for f in IMPORT_FIELDS) and date_ok and layout_ok and txns_ok)
    inj = truth["injected"]
    failing = {ln for g in m["gates"] if not g["ok"] for ln in g["lines"]}
    return {
        "seed": truth["seed"], "layout": truth["layout"], "date_format": truth["date_format"],
        "unseen_headers": truth["unseen_headers"], "status": m["status"],
        "flags": [f["code"] for f in m["flags"]], "gates_failed": [g["gate"] for g in m["gates"] if not g["ok"]],
        "fields": fields, "date_order_ok": date_ok, "layout_ok": layout_ok, "txns_ok": txns_ok, "wrong": wrong,
        "silent_wrong": m["status"] == "ready" and wrong,
        "wrong_values": sorted([f for f in IMPORT_FIELDS if not fields[f] and m["columns"].get(f) is not None]
                               + (["date_order"] if m.get("date_order") and not date_ok else [])
                               + (["layout"] if m["amounts"].get("layout") and not layout_ok else [])),
        "injected": inj["kind"] if inj else None,
        "injected_named": bool(inj) and set(inj["lines"]) <= failing,
        "false_alarm": not inj and bool(failing),
    }


def results_file(name: str) -> Path:
    return RESULTS / f"onboard_{name.replace('/', '_').replace(':', '_')}.jsonl"


def run(name: str = "baseline:rules", provider=None, seeds=None, usd_per_mtok=(0.0, 0.0)) -> list:
    seeds = seeds or DEV + HELDOUT + FRESH
    rows = []
    for seed in seeds:
        data, truth = S.make(seed)
        if provider is None:
            m, tok = O.propose(data, f"format_{seed}.csv"), (0, 0)
        else:
            m, tok = llm_propose(provider, data, f"format_{seed}.csv")
        r = grade(m, data, truth)
        r["split"] = "heldout" if seed in HELDOUT else "fresh" if seed in FRESH else "dev"
        r["usd"] = (tok[0] * usd_per_mtok[0] + tok[1] * usd_per_mtok[1]) / 1e6
        rows.append(r)
    RESULTS.mkdir(parents=True, exist_ok=True)
    results_file(name).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return rows


def pct(n, d):
    return f"{100 * n / d:.0f}%" if d else "n/a"


def report() -> str:
    L = ["# Onboarding eval: messy bank exports -> a mapping a person approves", "",
         "Generated by `python -m reconcile onboard-eval`. Each format is a seeded synthetic bank export "
         "(`reconcile/onboard_synth.py`): dev seeds 1-20; held-out seeds 101-110, first scored against v1 of the "
         "rules; fresh seeds 201-210, first scored against v2. `baseline_rules_v1` is the record at the v1 freeze. "
         "**Wrong, silently accepted** = "
         "marked ready (no flags, every gate passed) but wrong in a column, the date order, the amount layout or a "
         "parsed transaction. **Flagged** = sent to a person with the reasons.", ""]
    files = sorted(RESULTS.glob("onboard_*.jsonl"))
    runs = {f.stem.removeprefix("onboard_"): [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
            for f in files}
    L += ["| proposer | split | formats | ready, right | **wrong, silently accepted** | flagged for a person | "
          "flagged, but proposed a wrong value | injected errors named | false alarms |",
          "|---|---|---|---|---|---|---|---|---|"]
    for name, rows in runs.items():
        for split in ("dev", "heldout", "fresh"):
            rs = [r for r in rows if r["split"] == split]
            if not rs:
                continue
            inj = [r for r in rs if r["injected"]]
            L.append(f"| {name} | {split} | {len(rs)} | {sum(r['status'] == 'ready' and not r['wrong'] for r in rs)} | "
                     f"**{sum(r['silent_wrong'] for r in rs)}** | {sum(r['status'] != 'ready' for r in rs)} "
                     f"({pct(sum(r['status'] != 'ready' for r in rs), len(rs))}) | "
                     f"{sum(r['status'] != 'ready' and bool(r['wrong_values']) for r in rs)} | "
                     f"{sum(r['injected_named'] for r in inj)} of {len(inj)} | {sum(r['false_alarm'] for r in rs)} |")
    if "baseline_rules" not in runs:
        return "\n".join(L) + "\n"
    rows = runs["baseline_rules"]
    L += ["", "## Mapping accuracy per field (rules)", "",
          "A field counts as right when the proposal names the same column as the truth, including \"no such column\". "
          "A field left empty because the evidence didn't decide it counts as wrong here (it was flagged).", "",
          "| field | dev | held-out | fresh |", "|---|---|---|---|"]
    for f in O.FIELDS:
        cells = []
        for split in ("dev", "heldout", "fresh"):
            rs = [r for r in rows if r["split"] == split]
            cells.append(f"{pct(sum(r['fields'][f] for r in rs), len(rs))}")
        L.append(f"| {f} | {' | '.join(cells)} |")
    for label, key in (("date order (dd/mm, mm/dd, ISO)", "date_order_ok"), ("amount layout and sign", "layout_ok"),
                       ("every transaction parsed right", "txns_ok")):
        cells = [pct(sum(r[key] for r in rows if r["split"] == s), sum(r["split"] == s for r in rows))
                 for s in ("dev", "heldout", "fresh")]
        L.append(f"| {label} | {' | '.join(cells)} |")
    unseen = [r for r in rows if r["unseen_headers"]]
    L += ["", f"{len(unseen)} of {len(rows)} formats use at least one header spelling the rules have never seen "
              f"(`UNSEEN` in the generator; a test keeps them out of the synonym table). "
              f"{sum(r['status'] == 'ready' and not r['wrong'] for r in unseen)} of those were still mapped right "
              f"and marked ready, from the values alone.", "",
          "## Why formats were sent to a person (rules)", "", "| reason | dev | held-out | fresh |", "|---|---|---|---|"]
    reasons = sorted({c for r in rows for c in r["flags"] + [f"gate:{g}" for g in r["gates_failed"]]})
    for c in reasons:
        cells = [str(sum(c in r["flags"] + [f"gate:{g}" for g in r["gates_failed"]] for r in rows
                         if r["split"] == s)) for s in ("dev", "heldout", "fresh")]
        L.append(f"| {c} | {' | '.join(cells)} |")
    L += ["", "## Every format (rules)", "",
          "| seed | split | layout | dates | unseen headers | injected | status | why |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        why = ", ".join(r["flags"] + [f"gate:{g}" for g in r["gates_failed"]]) or "-"
        L.append(f"| {r['seed']} | {r['split']} | {r['layout']} | `{r['date_format']}` | "
                 f"{', '.join(r['unseen_headers']) or '-'} | {r['injected'] or '-'} | {r['status']}"
                 f"{' **WRONG**' if r['wrong'] and r['status'] == 'ready' else ''} | {why} |")
    model_runs = [n for n in runs if not n.startswith("baseline_rules")]
    if not model_runs:
        L += ["", "## LLM proposer: not run", "",
              "The same files, with a model choosing the columns, date order and layout from the first 30 lines, "
              "judged by the same gates. Needs a key: `export OPENROUTER_API_KEY=...` then `bash scripts/llm_evals.sh`."]
    return "\n".join(L) + "\n"
