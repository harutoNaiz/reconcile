"""HTTP service over the ledger: gateway webhooks in, statements in, runs, review queue, approvals, a small runs page.

    RECONCILE_DB               SQLite path or postgresql:// URL (default: reconcile.db)
    RAZORPAY_WEBHOOK_SECRET    the secret set on the gateway's webhook (test mode); without it the endpoint is off
    RECONCILE_ADMIN_TOKEN      bearer token for every other write; without it, writes are refused, never open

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
from .ledger import Ledger
from .money import fmt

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
