"""Payment-gateway webhooks (Razorpay test-mode event shapes) into the same ledger.

Money paid through a gateway reaches the bank later, in a settlement, net of fees. So it passes through a clearing
account:

  payment.captured      Dr gateway_clearing        Cr ar:<customer>  (or suspense, if the invoice is unknown)
  settlement.processed  Dr fees_expense, gst_input Cr gateway_clearing   (the fee, and the GST on it)
  bank credit, UTR of the settlement
                        Dr bank                    Cr gateway_clearing

When every payment, settlement and bank credit has arrived, gateway_clearing is zero. Anything else is a real
discrepancy (a missing settlement, a payment the gateway never paid out) and is visible as a balance.

Delivery is at-least-once: the same event may arrive several times, out of order, or days later. Each event is
stored under its event id, each posting has an idempotency key from the gateway's own ids, and the whole handling
of one event is a single transaction, so a crash half-way leaves nothing and the gateway's retry starts clean.
"""
import hashlib
import hmac
import json
from datetime import date, datetime, timezone

from .ledger import BOOKS_LOCK, Ledger

class BadSignature(Exception):
    pass


def verify_razorpay(body: bytes, signature: str, secret: str):
    """Razorpay signs the raw body with HMAC-SHA256 and the webhook secret, hex-encoded. Compare in constant time."""
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise BadSignature("signature does not match the body")


def handle_razorpay(ledger: Ledger, body: bytes, signature: str, event_id: str, secret: str) -> str:
    """Returns the outcome. Raises BadSignature (-> 401). Any other exception rolls everything back (-> 500, retry)."""
    verify_razorpay(body, signature, secret)
    event = json.loads(body)
    etype = event.get("event", "")
    event_id = event_id or "sha256:" + hashlib.sha256(body).hexdigest()  # no id header: the body itself is the key
    with ledger.con:
        ledger.con.lock(BOOKS_LOCK)
        new = ledger.con.execute("INSERT INTO webhook_events VALUES (?,?,?,?,?) ON CONFLICT (event_id) DO NOTHING "
                                 "RETURNING event_id", (event_id, "razorpay", etype, _now(), "processing")).fetchone()
        if new is None:
            return "duplicate event"
        if etype == "payment.captured":
            outcome = _payment(ledger, event["payload"]["payment"]["entity"], event_id)
        elif etype == "settlement.processed":
            outcome = _settlement(ledger, event["payload"]["settlement"]["entity"], event_id)
        else:
            outcome = "ignored"
        ledger.con.execute("UPDATE webhook_events SET outcome = ? WHERE event_id = ?", (outcome, event_id))
        return outcome


def _payment(ledger: Ledger, p: dict, event_id: str) -> str:
    pay_id, amount = p["id"], int(p["amount"])
    if p.get("currency", "INR") != "INR" or p.get("status", "captured") != "captured":
        return "ignored: not a captured INR payment"
    day = datetime.fromtimestamp(p.get("created_at", 0), timezone.utc).date() if p.get("created_at") else date.today()
    inv_id = (p.get("notes") or {}).get("invoice_id")
    book = ledger.book()
    reason = ""
    if not inv_id or inv_id not in book.invoices:
        reason = f"invoice {inv_id!r} not found"
    elif book.invoices[inv_id].currency != "INR":
        reason = f"{inv_id} is not an INR invoice"
    elif amount > book.open[inv_id]:
        reason = f"{inv_id} has only {book.open[inv_id]} paise open"
    if reason:
        legs, allocs, status = [("gateway_clearing", amount), ("suspense", -amount)], [], "unapplied"
    else:
        legs = [("gateway_clearing", amount), (f"ar:{book.invoices[inv_id].customer}", -amount)]
        allocs, status = [(inv_id, amount)], "applied"
    # Keyed on the gateway's payment id, not the event id: the same payment re-sent under a new event posts once.
    if not ledger.post(f"rzp_payment:{pay_id}", day, "gateway_payment", reason or f"{pay_id} -> {inv_id}", legs, allocs):
        return "payment already posted"
    ledger.con.execute("INSERT INTO gateway_payments VALUES (?,?,?,?,?)", (pay_id, amount, inv_id, status, reason))
    ledger.audit("gateway_payment", payment_id=pay_id, event_id=event_id, amount=amount, invoice_id=inv_id,
                 status=status, reason=reason)
    return f"payment {status}"


def _settlement(ledger: Ledger, s: dict, event_id: str) -> str:
    sid, amount, fees, tax, utr = s["id"], int(s["amount"]), int(s.get("fees", 0)), int(s.get("tax", 0)), s["utr"]
    day = datetime.fromtimestamp(s.get("created_at", 0), timezone.utc).date() if s.get("created_at") else date.today()
    legs = [("fees_expense", fees - tax), ("gst_input", tax), ("gateway_clearing", -fees)]
    if not ledger.post(f"rzp_settlement:{sid}", day, "gateway_settlement", f"{sid} utr {utr}",
                       [l for l in legs if l[1]]):
        return "settlement already posted"
    ledger.con.execute("INSERT INTO settlements VALUES (?,?,?,?,?)", (sid, utr, amount, fees, tax))
    ledger.audit("gateway_settlement", settlement_id=sid, event_id=event_id, utr=utr, amount=amount, fees=fees, tax=tax)
    # Out of order: the bank credit may already be in suspense because it arrived before this webhook.
    row = ledger.con.execute("SELECT b.amount, b.date FROM review_queue r JOIN bank_lines b USING (utr) WHERE b.utr = ?",
                             (utr,)).fetchone()
    if row and row[0] == amount:
        ledger.post(f"settle:{utr}", date.fromisoformat(row[1]), "settlement", f"late settlement {sid}",
                    [("suspense", amount), ("gateway_clearing", -amount)])
        ledger.con.execute("DELETE FROM review_queue WHERE utr = ?", (utr,))
        ledger.audit("settlement_matched_late", utr=utr, settlement_id=sid)
        return "settlement posted; bank credit moved out of suspense"
    return "settlement posted"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---- test-mode event builders (shapes follow Razorpay's documented webhook payloads; all values are fake) ---------
def payment_event(pay_id: str, amount: int, invoice_id: str | None, created_at: int = 1764547200) -> dict:
    return {"entity": "event", "event": "payment.captured", "contains": ["payment"], "created_at": created_at,
            "payload": {"payment": {"entity": {"id": pay_id, "entity": "payment", "amount": amount, "currency": "INR",
                                               "status": "captured", "method": "upi", "created_at": created_at,
                                               "notes": {"invoice_id": invoice_id} if invoice_id else {}}}}}


def settlement_event(setl_id: str, utr: str, gross: int, fee_bps: int = 200, created_at: int = 1764633600) -> dict:
    """Fee of fee_bps on the gross, plus 18 % GST on the fee; the settlement pays out the rest."""
    fee = gross * fee_bps // 10000
    tax = fee * 18 // 100
    fees = fee + tax
    return {"entity": "event", "event": "settlement.processed", "contains": ["settlement"], "created_at": created_at,
            "payload": {"settlement": {"entity": {"id": setl_id, "entity": "settlement", "amount": gross - fees,
                                                  "status": "processed", "fees": fees, "tax": tax, "utr": utr,
                                                  "created_at": created_at}}}}


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
