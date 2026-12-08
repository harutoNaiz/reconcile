"""Webhook chaos scenarios: what at-least-once delivery does to a ledger, run through the real HTTP service.

Razorpay world: two invoices paid through the gateway, one settlement (2 % fee plus 18 % GST on the fee) and the
bank credit for that settlement. Stripe world: the same two invoices paid as PaymentIntents, two partial refunds on
the second charge (reported as running totals), one payout and its bank credit. A scenario delivers those events in some disorderly
way; the final balances are compared with a clean, in-order delivery. They must be identical (no money posted twice
or lost), gateway_clearing must end at 0.00, and the audit chain must verify. A disorderly scenario may need more
entries than the reference (a credit parked in suspense and moved out later) without any money moving twice.
"""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import gateway
from .ledger import Ledger
from .money import fmt

SECRET = "whsec_test_only"
STRIPE_SECRET = "whsec_stripe_test_only"
TOKEN = "admin-test-token"
INVOICES = "invoice_id,customer,currency,amount,issued\nINV-1,Asha Traders,INR,1000.00,2026-11-20\n" \
           "INV-2,Kaveri Textiles,INR,2500.00,2026-11-21\n"
P1 = ("evt_p1", gateway.payment_event("pay_T1", 100000, "INV-1"))
P2 = ("evt_p2", gateway.payment_event("pay_T2", 250000, "INV-2"))
S1 = ("evt_s1", gateway.settlement_event("setl_T1", "UTRSETL0001", 350000))
NET = S1[1]["payload"]["settlement"]["entity"]["amount"]
STATEMENT = f"Txn Date,Narration,Ref No,Credit\n02/12/2026,NEFT/PG SETTLEMENT/setl_T1,UTRSETL0001,\"{fmt(NET)}\"\n"

SPI1 = ("evt_spi1", gateway.stripe_event("evt_spi1", "payment_intent.succeeded",
                                         gateway.stripe_payment_intent("pi_T1", 100000, "INV-1")))
SPI2 = ("evt_spi2", gateway.stripe_event("evt_spi2", "payment_intent.succeeded",
                                         gateway.stripe_payment_intent("pi_T2", 250000, "INV-2")))
SR1 = ("evt_sr1", gateway.stripe_event("evt_sr1", "charge.refunded",
                                       gateway.stripe_charge_refunded("ch_T2", "pi_T2", 250000, 30000)))
SR2 = ("evt_sr2", gateway.stripe_event("evt_sr2", "charge.refunded",
                                       gateway.stripe_charge_refunded("ch_T2", "pi_T2", 250000, 50000)))
SPAYOUT = 350000 - 50000  # fees are not in these events (see DECISIONS.md), so the payout is payments less refunds
SPO = ("evt_spo", gateway.stripe_event("evt_spo", "payout.paid", gateway.stripe_payout("po_T1", SPAYOUT)))
STRIPE_STATEMENT = (f"Txn Date,Narration,Ref No,Credit\n02/12/2026,NEFT/STRIPE PAYMENTS INDIA/PAYOUT,UTRSTRP0001,"
                    f"\"{fmt(SPAYOUT)}\"\n")


@contextmanager
def service(db_url=None):
    from fastapi.testclient import TestClient
    from .service import app
    with tempfile.TemporaryDirectory() as tmp:
        url = db_url or str(Path(tmp) / "chaos.db")
        old = {k: os.environ.get(k) for k in ("RECONCILE_DB", "RAZORPAY_WEBHOOK_SECRET", "STRIPE_WEBHOOK_SECRET",
                                              "RECONCILE_ADMIN_TOKEN")}
        os.environ.update(RECONCILE_DB=url, RAZORPAY_WEBHOOK_SECRET=SECRET, STRIPE_WEBHOOK_SECRET=STRIPE_SECRET,
                          RECONCILE_ADMIN_TOKEN=TOKEN)
        try:
            client = TestClient(app, raise_server_exceptions=False)
            client.post("/invoices", content=INVOICES, headers=auth())
            yield client, url
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def deliver(client, event, body_override=None, signature=None):
    event_id, payload = event
    body = json.dumps(payload).encode()
    sig = signature or gateway.sign(body, SECRET)
    return client.post("/webhooks/razorpay", content=body_override or body,
                       headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id,
                                "Content-Type": "application/json"}).status_code


def deliver_stripe(client, event, body_override=None, signature=None, t=None):
    body = json.dumps(event[1]).encode()
    sig = signature or gateway.stripe_sign(body, STRIPE_SECRET, t)
    return client.post("/webhooks/stripe", content=body_override or body,
                       headers={"Stripe-Signature": sig, "Content-Type": "application/json"}).status_code


def statement_and_run(client, statement=STATEMENT):
    client.post("/statements", params={"name": "dec.csv"}, content=statement, headers=auth())
    return client.post("/runs", headers=auth()).status_code


def summary(url, clearing="gateway_clearing"):
    led = Ledger(url)
    try:
        bal = led.balances()
        return {"entries": led.con.execute("SELECT COUNT(*) FROM entries").fetchone()[0],
                "clearing": bal.get(clearing, 0), "suspense": bal.get("suspense", 0),
                "review": led.con.execute("SELECT COUNT(*) FROM review_queue").fetchone()[0],
                "events": led.con.execute("SELECT COUNT(*) FROM webhook_events").fetchone()[0],
                "audit_ok": led.verify_audit(), "unbalanced": len(led.unbalanced_entries()),
                "balances": {k: v for k, v in bal.items() if v}}  # an account touched and emptied equals one never used
    finally:
        led.close()


# ---- scenarios: each returns the HTTP codes it saw --------------------------------------------------------------
def in_order(c):
    return [deliver(c, P1), deliver(c, P2), deliver(c, S1), statement_and_run(c)]


def duplicate_x3(c):
    return [deliver(c, e) for e in (P1, P1, P1, P2, P2, P2, S1, S1, S1)] + [statement_and_run(c)]


def same_payment_new_event_id(c):
    return [deliver(c, P1), deliver(c, ("evt_p1_resent", P1[1])), deliver(c, P2), deliver(c, S1),
            statement_and_run(c)]


def bank_credit_before_settlement(c):
    return [statement_and_run(c), deliver(c, S1), deliver(c, P2), deliver(c, P1)]


def retry_after_500(c):
    """The first delivery of P1 dies half-way (after posting, before commit); the gateway retries."""
    original, failed = Ledger.audit, []

    def flaky(self, event, **data):
        if event == "gateway_payment" and not failed:
            failed.append(1)
            raise ConnectionError("simulated crash mid-transaction")
        return original(self, event, **data)
    Ledger.audit = flaky
    try:
        codes = [deliver(c, P1)]
    finally:
        Ledger.audit = original
    return codes + [deliver(c, P1), deliver(c, P2), deliver(c, S1), statement_and_run(c)]


def replayed_next_day(c):
    codes = in_order(c)
    return codes + [deliver(c, e) for e in (S1, P2, P1)] + [statement_and_run(c)]


def bad_signature(c):
    return [deliver(c, P1, signature="0" * 64)] + in_order(c)


def tampered_body(c):
    forged = json.dumps(gateway.payment_event("pay_T1", 999900, "INV-1")).encode()
    return [deliver(c, P1, body_override=forged)] + in_order(c)


# ---- Stripe scenarios --------------------------------------------------------------------------------------------
def stripe_run(c):
    return statement_and_run(c, STRIPE_STATEMENT)


def s_in_order(c):
    return [deliver_stripe(c, e) for e in (SPI1, SPI2, SR1, SR2, SPO)] + [stripe_run(c)]


def s_duplicate_x3(c):
    return [deliver_stripe(c, e) for e in (SPI1, SPI1, SPI1, SPI2, SPI2, SR1, SR1, SR2, SR2, SR2, SPO, SPO)] + \
        [stripe_run(c)]


def s_refund_totals_out_of_order(c):
    """The 500 total arrives before the 300 total: the older, smaller total must not book anything."""
    return [deliver_stripe(c, e) for e in (SPI1, SPI2, SR2, SR1, SPO)] + [stripe_run(c)]


def s_bank_credit_before_payout(c):
    return [stripe_run(c)] + [deliver_stripe(c, e) for e in (SPO, SR2, SPI2, SR1, SPI1)]


def s_replayed_outside_window(c):
    """A captured, correctly signed delivery re-sent ten minutes later is refused (timestamp is signed)."""
    import time
    return [deliver_stripe(c, SPI1, t=int(time.time()) - 600)] + s_in_order(c)


def s_rolled_secret(c):
    """While a secret is being rolled the header carries two v1 signatures; one valid is enough."""
    import time
    body = json.dumps(SPI1[1]).encode()
    t = int(time.time())
    good = gateway.stripe_sign(body, STRIPE_SECRET, t).split(",v1=")[1]
    codes = [deliver_stripe(c, SPI1, signature=f"t={t},v1={'0' * 64},v1={good}")]
    return codes + [deliver_stripe(c, e) for e in (SPI2, SR1, SR2, SPO)] + [stripe_run(c)]


def s_forged_body(c):
    forged = json.dumps(gateway.stripe_event("evt_spi1", "payment_intent.succeeded",
                                             gateway.stripe_payment_intent("pi_T1", 999900, "INV-1"))).encode()
    return [deliver_stripe(c, SPI1, body_override=forged)] + s_in_order(c)


STRIPE_SCENARIOS = {
    "in order (reference)": s_in_order,
    "every event delivered 2-3 times": s_duplicate_x3,
    "refund totals arrive newest first": s_refund_totals_out_of_order,
    "bank credit before the payout webhook, payments last": s_bank_credit_before_payout,
    "correctly signed delivery replayed 10 min later": s_replayed_outside_window,
    "secret being rolled (two v1 signatures)": s_rolled_secret,
    "one delivery with a forged body": s_forged_body,
}


SCENARIOS = {
    "in order (reference)": in_order,
    "every event delivered 3 times": duplicate_x3,
    "same payment re-sent under a new event id": same_payment_new_event_id,
    "bank credit before the settlement webhook, payments last": bank_credit_before_settlement,
    "crash mid-transaction, then retry": retry_after_500,
    "all events replayed after the run": replayed_next_day,
    "one delivery with a bad signature": bad_signature,
    "one delivery with a forged body": tampered_body,
}


GROUPS = {"Razorpay": (SCENARIOS, "gateway_clearing"), "Stripe": (STRIPE_SCENARIOS, "stripe_clearing")}


def run_all(db_url_factory=None) -> list:
    rows = []
    for provider, (scenarios, clearing) in GROUPS.items():
        ref = None
        for name, fn in scenarios.items():
            with service(db_url_factory() if db_url_factory else None) as (client, url):
                codes = fn(client)
                s = summary(url, clearing)
            ref = ref or s
            rows.append({"provider": provider, "scenario": name, "codes": codes, **s,
                         "same_books": s["balances"] == ref["balances"]})
    return rows


def render(rows) -> str:
    out = ["| Gateway | Scenario | HTTP codes | Entries | Books equal the reference | Clearing account | In review | "
           "Audit chain |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['provider']} | {r['scenario']} | {' '.join(map(str, r['codes']))} | {r['entries']} | "
                   f"{'yes' if r['same_books'] else '**NO**'} | "
                   f"{fmt(r['clearing'])} | {r['review']} | {'ok' if r['audit_ok'] else 'BROKEN'} |")
    return "\n".join(out)
