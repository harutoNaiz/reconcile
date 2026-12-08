"""Payment-gateway webhooks (Razorpay and Stripe test-mode event shapes) into the same ledger.

Money paid through a gateway reaches the bank later, in a settlement, net of fees. So it passes through a clearing
account:

  payment.captured      Dr gateway_clearing        Cr ar:<customer>  (or suspense, if the invoice is unknown)
  settlement.processed  Dr fees_expense, gst_input Cr gateway_clearing   (the fee, and the GST on it)
  bank credit, UTR of the settlement
                        Dr bank                    Cr gateway_clearing

Stripe uses stripe_clearing the same way: payment_intent.succeeded debits it, charge.refunded credits it (Dr refunds),
and the bank credit for a payout.paid clears the rest.

When every payment, settlement and bank credit has arrived, the clearing account is zero. Anything else is a real
discrepancy (a missing settlement, a payment the gateway never paid out) and is visible as a balance.

Delivery is at-least-once: the same event may arrive several times, out of order, or days later. Each event is
stored under its event id, each posting has an idempotency key from the gateway's own ids, and the whole handling
of one event is a single transaction, so a crash half-way leaves nothing and the gateway's retry starts clean.
"""
import hashlib
import hmac
import json
import time
from datetime import date, datetime, timezone

from .ledger import BOOKS_LOCK, Ledger

class BadSignature(Exception):
    pass


# ---- shared ------------------------------------------------------------------------------------------------------
def _record_event(ledger: Ledger, source: str, event_id: str, etype: str) -> bool:
    """Store the event id; False if it was seen before (then nothing else may happen)."""
    return ledger.con.execute("INSERT INTO webhook_events VALUES (?,?,?,?,?) ON CONFLICT (event_id) DO NOTHING "
                              "RETURNING event_id", (event_id, source, etype, _now(), "processing")).fetchone() is not None


def _finish(ledger: Ledger, event_id: str, outcome: str) -> str:
    ledger.con.execute("UPDATE webhook_events SET outcome = ? WHERE event_id = ?", (outcome, event_id))
    return outcome


def _apply_payment(ledger: Ledger, *, key: str, payment_id: str, amount: int, inv_id, day: date, clearing: str,
                   event_id: str) -> str:
    """Dr <clearing> / Cr the customer's receivable, or suspense when the invoice can't take it. Keyed on the
    gateway's payment id, not the event id: the same payment re-sent under a new event posts once."""
    book = ledger.book()
    reason = ""
    if not inv_id or inv_id not in book.invoices:
        reason = f"invoice {inv_id!r} not found"
    elif book.invoices[inv_id].currency != "INR":
        reason = f"{inv_id} is not an INR invoice"
    elif amount > book.open[inv_id]:
        reason = f"{inv_id} has only {book.open[inv_id]} paise open"
    if reason:
        legs, allocs, status = [(clearing, amount), ("suspense", -amount)], [], "unapplied"
    else:
        legs = [(clearing, amount), (f"ar:{book.invoices[inv_id].customer}", -amount)]
        allocs, status = [(inv_id, amount)], "applied"
    if not ledger.post(key, day, "gateway_payment", reason or f"{payment_id} -> {inv_id}", legs, allocs):
        return "payment already posted"
    ledger.con.execute("INSERT INTO gateway_payments VALUES (?,?,?,?,?)", (payment_id, amount, inv_id, status, reason))
    ledger.audit("gateway_payment", payment_id=payment_id, event_id=event_id, amount=amount, invoice_id=inv_id,
                 status=status, reason=reason)
    return f"payment {status}"


def _day(ts) -> date:
    return datetime.fromtimestamp(ts, timezone.utc).date() if ts else date.today()


# ---- Razorpay ----------------------------------------------------------------------------------------------------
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
        if not _record_event(ledger, "razorpay", event_id, etype):
            return "duplicate event"
        if etype == "payment.captured":
            p = event["payload"]["payment"]["entity"]
            if p.get("currency", "INR") != "INR" or p.get("status", "captured") != "captured":
                return _finish(ledger, event_id, "ignored: not a captured INR payment")
            outcome = _apply_payment(ledger, key=f"rzp_payment:{p['id']}", payment_id=p["id"], amount=int(p["amount"]),
                                     inv_id=(p.get("notes") or {}).get("invoice_id"), day=_day(p.get("created_at")),
                                     clearing="gateway_clearing", event_id=event_id)
        elif etype == "settlement.processed":
            outcome = _settlement(ledger, event["payload"]["settlement"]["entity"], event_id)
        else:
            outcome = "ignored"
        return _finish(ledger, event_id, outcome)


def _settlement(ledger: Ledger, s: dict, event_id: str) -> str:
    sid, amount, fees, tax, utr = s["id"], int(s["amount"]), int(s.get("fees", 0)), int(s.get("tax", 0)), s["utr"]
    legs = [("fees_expense", fees - tax), ("gst_input", tax), ("gateway_clearing", -fees)]
    if not ledger.post(f"rzp_settlement:{sid}", _day(s.get("created_at")), "gateway_settlement", f"{sid} utr {utr}",
                       [l for l in legs if l[1]]):
        return "settlement already posted"
    ledger.con.execute("INSERT INTO settlements VALUES (?,?,?,?,?)", (sid, utr, amount, fees, tax))
    ledger.audit("gateway_settlement", settlement_id=sid, event_id=event_id, utr=utr, amount=amount, fees=fees, tax=tax)
    # Out of order: the bank credit may already be in suspense because it arrived before this webhook.
    row = ledger.con.execute("SELECT b.amount, b.date FROM review_queue r JOIN bank_lines b USING (utr) WHERE b.utr = ?",
                             (utr,)).fetchone()
    if row and row[0] == amount:
        _move_out_of_suspense(ledger, utr, amount, date.fromisoformat(row[1]), "gateway_clearing", f"late settlement {sid}")
        return "settlement posted; bank credit moved out of suspense"
    return "settlement posted"


def _move_out_of_suspense(ledger: Ledger, utr: str, amount: int, day: date, clearing: str, memo: str):
    ledger.post(f"settle:{utr}", day, "settlement", memo, [("suspense", amount), (clearing, -amount)])
    ledger.con.execute("DELETE FROM review_queue WHERE utr = ?", (utr,))
    ledger.audit("settlement_matched_late", utr=utr, memo=memo)


# ---- Stripe ------------------------------------------------------------------------------------------------------
STRIPE_TOLERANCE_S = 300  # Stripe's own libraries default to five minutes


def verify_stripe(body: bytes, header: str, secret: str, now: float | None = None,
                  tolerance: int = STRIPE_TOLERANCE_S):
    """Stripe-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "t.body">[,v1=...]. Several v1 values can appear while a
    secret is being rolled; any one matching is enough. The timestamp is inside the signed payload, so an old captured
    request can't be re-dated; refusing it outside the window stops replays."""
    parts = [kv.split("=", 1) for kv in (header or "").split(",") if "=" in kv]
    ts = next((v for k, v in parts if k == "t"), None)
    sigs = [v for k, v in parts if k == "v1"]
    if not ts or not ts.isdigit() or not sigs:
        raise BadSignature("malformed Stripe-Signature header")
    expected = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise BadSignature("signature does not match the body")
    if abs((now if now is not None else time.time()) - int(ts)) > tolerance:
        raise BadSignature("timestamp outside the tolerance window (replayed request?)")


def handle_stripe(ledger: Ledger, body: bytes, signature: str, secret: str, now: float | None = None) -> str:
    verify_stripe(body, signature, secret, now)
    event = json.loads(body)
    # Prefixed: Stripe and Razorpay ids share one table and both start with evt_.
    etype, event_id, obj = event.get("type", ""), "stripe:" + event["id"], event["data"]["object"]
    with ledger.con:
        ledger.con.lock(BOOKS_LOCK)
        if not _record_event(ledger, "stripe", event_id, etype):
            return "duplicate event"
        if etype == "payment_intent.succeeded":
            if obj.get("currency", "inr").lower() != "inr":
                return _finish(ledger, event_id, "ignored: not an INR payment")
            outcome = _apply_payment(ledger, key=f"stripe_pi:{obj['id']}", payment_id=obj["id"],
                                     amount=int(obj.get("amount_received", obj.get("amount", 0))),
                                     inv_id=(obj.get("metadata") or {}).get("invoice_id"), day=_day(obj.get("created")),
                                     clearing="stripe_clearing", event_id=event_id)
        elif etype == "charge.refunded":
            outcome = _stripe_refund(ledger, obj, event_id)
        elif etype == "payout.paid":
            outcome = _stripe_payout(ledger, obj, event_id)
        else:
            outcome = "ignored"
        return _finish(ledger, event_id, outcome)


def _stripe_refund(ledger: Ledger, ch: dict, event_id: str) -> str:
    """`amount_refunded` is the charge's running total, so two partial refunds arrive as 200 then 500, and may arrive
    in either order. Post only the increase over what is already booked; an older, smaller total changes nothing."""
    total = int(ch["amount_refunded"])
    row = ledger.con.execute("SELECT refunded FROM gateway_refunds WHERE charge_id = ?", (ch["id"],)).fetchone()
    booked = row[0] if row else 0
    if total <= booked:
        return "refund total already booked"
    delta = total - booked
    ledger.post(f"stripe_refund:{ch['id']}:{total}", _day(ch.get("created")), "gateway_refund",
                f"{ch['id']} refunded total {total}", [("refunds", delta), ("stripe_clearing", -delta)])
    ledger.con.execute("INSERT INTO gateway_refunds VALUES (?,?) ON CONFLICT (charge_id) DO UPDATE SET "
                       "refunded = excluded.refunded", (ch["id"], total))
    ledger.audit("gateway_refund", charge_id=ch["id"], event_id=event_id, total=total, posted=delta)
    return f"refund booked: {delta}"


STRIPE_PAYOUT_WINDOW_DAYS = 3


def _stripe_payout(ledger: Ledger, po: dict, event_id: str) -> str:
    """Stripe payouts carry no bank reference we can rely on, so the bank credit is found by amount, the word STRIPE
    in the narration, and an arrival date within a few days. Nothing is posted until that credit is seen."""
    if po.get("status", "paid") != "paid" or po.get("currency", "inr").lower() != "inr":
        return "ignored: not a paid INR payout"
    amount, arrival = int(po["amount"]), _day(po.get("arrival_date"))
    new = ledger.con.execute("INSERT INTO stripe_payouts VALUES (?,?,?,NULL) ON CONFLICT (payout_id) DO NOTHING "
                             "RETURNING payout_id", (po["id"], amount, arrival.isoformat())).fetchone()
    if new is None:
        return "payout already recorded"
    ledger.audit("stripe_payout", payout_id=po["id"], event_id=event_id, amount=amount, arrival=arrival)
    for utr, d, amt, narr in ledger.con.execute(
            "SELECT b.utr, b.date, b.amount, b.narration FROM review_queue r JOIN bank_lines b USING (utr) "
            "ORDER BY b.date").fetchall():
        if stripe_payout_matches(narr, amt, date.fromisoformat(d), amount, arrival):
            _move_out_of_suspense(ledger, utr, amt, date.fromisoformat(d), "stripe_clearing", f"late payout {po['id']}")
            ledger.con.execute("UPDATE stripe_payouts SET bank_utr = ? WHERE payout_id = ?", (utr, po["id"]))
            return "payout recorded; bank credit moved out of suspense"
    return "payout recorded"


def stripe_payout_matches(narration: str, line_amount: int, line_date: date, amount: int, arrival: date) -> bool:
    return ("STRIPE" in narration.upper() and line_amount == amount
            and abs((line_date - arrival).days) <= STRIPE_PAYOUT_WINDOW_DAYS)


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


DEC_1 = 1796083200   # 2026-12-01 00:00 UTC
DEC_2 = DEC_1 + 86400


def stripe_event(event_id: str, etype: str, obj: dict, created: int = DEC_1) -> dict:
    return {"id": event_id, "object": "event", "type": etype, "created": created, "livemode": False,
            "data": {"object": obj}}


def stripe_payment_intent(pi_id: str, amount: int, invoice_id: str | None) -> dict:
    return {"id": pi_id, "object": "payment_intent", "amount": amount, "amount_received": amount, "currency": "inr",
            "status": "succeeded", "created": DEC_1, "metadata": {"invoice_id": invoice_id} if invoice_id else {}}


def stripe_charge_refunded(ch_id: str, pi_id: str, amount: int, refunded_total: int) -> dict:
    return {"id": ch_id, "object": "charge", "amount": amount, "amount_refunded": refunded_total, "currency": "inr",
            "payment_intent": pi_id, "refunded": refunded_total == amount, "created": DEC_1}


def stripe_payout(po_id: str, amount: int, arrival_date: int = DEC_2) -> dict:
    return {"id": po_id, "object": "payout", "amount": amount, "currency": "inr", "status": "paid",
            "arrival_date": arrival_date, "created": DEC_1}


def stripe_sign(body: bytes, secret: str, t: int | None = None) -> str:
    t = int(time.time()) if t is None else t
    return f"t={t},v1=" + hmac.new(secret.encode(), str(t).encode() + b"." + body, hashlib.sha256).hexdigest()
