"""HTTP service over the ledger: gateway webhooks in, statements in, runs, review queue, approvals, a small runs page.

    RECONCILE_DB               SQLite path or postgresql:// URL (default: reconcile.db)
    RAZORPAY_WEBHOOK_SECRET    the secret set on the gateway's webhook (test mode); without it the endpoint is off
    STRIPE_WEBHOOK_SECRET      the whsec_... signing secret of a Stripe test-mode endpoint; without it that endpoint is off
    RECONCILE_ADMIN_TOKEN      bearer token for every other write; without it, writes are refused, never open
    RECONCILE_AGENT_TOKEN      bearer token for agents (the MCP server): may propose and flag, may NOT approve

Run: uvicorn reconcile.service:app
"""
import html
import json
import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import gateway, tracing
from .agent import Tools, payment_history, rupees, validate
from .ledger import Ledger
from .money import fmt, to_minor

tracing.setup()
app = FastAPI(title="reconcile", description="Bank and gateway reconciliation with a propose-only agent")


def ledger():
    led = Ledger(os.environ.get("RECONCILE_DB", "reconcile.db"))
    try:
        yield led
    finally:
        led.close()


def admin(authorization: str = Header(default="")):
    token = os.environ.get("RECONCILE_ADMIN_TOKEN")
    if not token:
        raise HTTPException(503, "writes are disabled: set RECONCILE_ADMIN_TOKEN")
    if authorization != f"Bearer {token}":
        raise HTTPException(401, "bad or missing bearer token")


def agent_or_admin(authorization: str = Header(default="")):
    """Proposals move no money, so an agent token is enough for them. Approval checks `admin` only."""
    tokens = [t for t in (os.environ.get("RECONCILE_AGENT_TOKEN"), os.environ.get("RECONCILE_ADMIN_TOKEN")) if t]
    if not tokens:
        raise HTTPException(503, "writes are disabled: set RECONCILE_AGENT_TOKEN or RECONCILE_ADMIN_TOKEN")
    if authorization not in [f"Bearer {t}" for t in tokens]:
        raise HTTPException(401, "bad or missing bearer token")


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request, led: Ledger = Depends(ledger),
                           x_razorpay_signature: str = Header(default=""),
                           x_razorpay_event_id: str = Header(default="")):
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(503, "webhook disabled: set RAZORPAY_WEBHOOK_SECRET")
    body = await request.body()  # the signature covers these exact bytes, so read them before any parsing
    with tracing.span("webhook.razorpay", event_id=x_razorpay_event_id or None) as s:
        try:
            outcome = await run_in_threadpool(gateway.handle_razorpay, led, body, x_razorpay_signature,
                                              x_razorpay_event_id, secret)
        except gateway.BadSignature:
            raise HTTPException(401, "bad signature")
        if s is not None:
            s.set_attribute("outcome", outcome)
    # 2xx for duplicates too: the gateway only needs to know it can stop retrying.
    return {"outcome": outcome}


@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request, led: Ledger = Depends(ledger), stripe_signature: str = Header(default="")):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(503, "webhook disabled: set STRIPE_WEBHOOK_SECRET")
    body = await request.body()
    with tracing.span("webhook.stripe") as s:
        try:
            outcome = await run_in_threadpool(gateway.handle_stripe, led, body, stripe_signature, secret)
        except gateway.BadSignature as e:
            raise HTTPException(401, f"bad signature: {e}")
        if s is not None:
            s.set_attribute("outcome", outcome)
    return {"outcome": outcome}


@app.post("/invoices", dependencies=[Depends(admin)])
async def upload_invoices(request: Request, name: str = "invoices.csv", led: Ledger = Depends(ledger)):
    return {"new": led.import_invoices_text(name, (await request.body()).decode("utf-8"))}


@app.post("/statements", dependencies=[Depends(admin)])
async def upload_statement(request: Request, name: str = "statement.csv", led: Ledger = Depends(ledger)):
    new, dupes = led.import_statement_text(name, (await request.body()).decode("utf-8"))
    return {"new": new, "already_on_file": dupes}


@app.post("/runs", dependencies=[Depends(admin)])
def start_run(led: Ledger = Depends(ledger)):
    counts = led.reconcile()
    run_id, trace_id = led.con.execute("SELECT id, trace_id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return {"run_id": run_id, "counts": counts, "trace_id": trace_id}


@app.get("/runs")
def list_runs(led: Ledger = Depends(ledger)):
    return [{"run_id": i, "started": s, "finished": f, "counts": json.loads(c), "trace_id": t}
            for i, s, f, c, t in led.con.execute("SELECT id, started, finished, counts, trace_id FROM runs "
                                                 "ORDER BY id DESC LIMIT 50")]


@app.get("/review-queue")
def review_queue(led: Ledger = Depends(ledger)):
    return [{"utr": l.utr, "date": l.date.isoformat(), "amount": fmt(l.amount), "narration": l.narration,
             "reason": why} for l, why in led.review_items()]


@app.get("/proposals")
def proposals(led: Ledger = Depends(ledger)):
    return [{"utr": u, "allocations": json.loads(a), "tds": t, "confidence": c, "rationale": r, "model": m,
             "status": st} for u, a, t, c, r, m, st in led.con.execute("SELECT * FROM proposals ORDER BY utr")]


@app.get("/invoices")
def search_invoices(customer: str | None = None, amount: str | None = None, ref: str | None = None,
                    include_paid: bool = False, led: Ledger = Depends(ledger)):
    try:
        return Tools(led.book(), None, {}).search_invoices(customer, amount, ref, include_paid)
    except ValueError as e:
        raise HTTPException(422, f"bad amount: {e}")


@app.get("/customers")
def customers(led: Ledger = Depends(ledger)):
    return Tools(led.book(), None, {}).list_customers()


@app.get("/customers/{name}/history")
def customer_history(name: str, led: Ledger = Depends(ledger)):
    return Tools(led.book(), None, payment_history(led)).customer_history(name)


class Allocation(BaseModel):
    invoice_id: str
    amount: str  # rupees, e.g. "76000.00"


class Proposal(BaseModel):
    allocations: list[Allocation]
    tds: str | None = None
    confidence: float
    rationale: str
    source: str = "api"


@app.post("/review-queue/{utr}/proposal", dependencies=[Depends(agent_or_admin)])
def propose(utr: str, p: Proposal, led: Ledger = Depends(ledger)):
    """Store a proposal for a credit in suspense, after the same checks the in-process agent gets. Moves no money."""
    line = next((l for l, _ in led.review_items() if l.utr == utr), None)
    if line is None:
        raise HTTPException(404, "no credit with this UTR is waiting for review")
    try:
        allocs = [(a.invoice_id.strip().upper(), to_minor(a.amount)) for a in p.allocations]
        tds_ = to_minor(p.tds) if p.tds else 0
    except (ValueError, ArithmeticError) as e:
        raise HTTPException(422, {"rejected": [f"bad amount: {e}"]})
    errors = validate(led.book(), line, allocs, tds_)
    if errors:
        raise HTTPException(422, {"rejected": errors, "credit": rupees(line.amount)})
    status = "proposed" if p.confidence >= 0.8 else "hint"
    with led.con:
        led.con.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?) ON CONFLICT (utr) DO UPDATE SET "
                        "allocations = excluded.allocations, tds = excluded.tds, confidence = excluded.confidence, "
                        "rationale = excluded.rationale, model = excluded.model, status = excluded.status",
                        (utr, json.dumps(allocs), tds_, p.confidence, p.rationale[:500], p.source[:80], status))
        led.audit("proposal", utr=utr, source=p.source, allocations=allocs, confidence=p.confidence)
    return {"utr": utr, "status": status, "note": "a person must approve this before anything is posted"}


class Flag(BaseModel):
    reason: str
    source: str = "api"


@app.post("/review-queue/{utr}/flag", dependencies=[Depends(agent_or_admin)])
def flag(utr: str, f: Flag, led: Ledger = Depends(ledger)):
    if not any(l.utr == utr for l, _ in led.review_items()):
        raise HTTPException(404, "no credit with this UTR is waiting for review")
    with led.con:
        led.audit("flag", utr=utr, source=f.source, reason=f.reason[:500])
    return {"utr": utr, "status": "left for a person"}


class Approval(BaseModel):
    by: str


@app.post("/proposals/{utr}/approve", dependencies=[Depends(admin)])
def approve(utr: str, body: Approval, led: Ledger = Depends(ledger)):
    try:
        if not led.approve(utr, body.by):
            raise HTTPException(404, "no open proposal for this credit")
    except ValueError as e:
        raise HTTPException(409, f"proposal no longer fits the books: {e}")
    return {"approved": utr}


@app.get("/balances")
def balances(led: Ledger = Depends(ledger)):
    return {acc: fmt(v) for acc, v in led.balances().items()}


@app.get("/", response_class=HTMLResponse)
def runs_page(led: Ledger = Depends(ledger)):
    """Read-only page: last runs, key balances, review queue size."""
    bal = led.balances()
    runs = led.con.execute("SELECT id, finished, counts, trace_id FROM runs ORDER BY id DESC LIMIT 20").fetchall()
    queue = led.con.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0]
    rows = "".join(f"<tr><td>{i}</td><td>{html.escape(f)}</td><td>{html.escape(c)}</td>"
                   f"<td><code>{html.escape(t or '-')}</code></td></tr>" for i, f, c, t in runs)
    keys = ["bank", "gateway_clearing", "suspense", "fees_expense", "gst_input", "tds_receivable", "fx_gain_loss"]
    bal_rows = "".join(f"<tr><td>{k}</td><td style='text-align:right'>{fmt(bal.get(k, 0))}</td></tr>" for k in keys)
    return f"""<!doctype html><meta charset=utf-8><title>reconcile</title>
<style>body{{font:14px system-ui;margin:2rem;max-width:60rem}}td,th{{padding:.3rem .8rem;border-bottom:1px solid #ddd;
text-align:left}}table{{border-collapse:collapse;margin-bottom:2rem}}</style>
<h1>reconcile</h1><p>{queue} credits waiting for review.
gateway_clearing should be 0.00 once every payment, settlement and bank credit has arrived.</p>
<h2>Balances</h2><table>{bal_rows}</table>
<h2>Runs</h2><table><tr><th>Run</th><th>Finished</th><th>Rules fired</th><th>Trace</th></tr>{rows}</table>"""
