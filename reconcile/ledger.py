"""Double-entry ledger (SQLite or Postgres), with idempotent posting and a hash-chained audit log.

Postings are signed paise: debit positive, credit negative. Every entry sums to zero, and that is checked before the
transaction commits. Each entry has an idempotency key, so importing the same statement twice, or running the
reconciler twice, posts nothing new.
"""
import csv
import hashlib
import io
import json
from datetime import date, datetime
from pathlib import Path

from . import tracing
from .db import DB
from .matcher import Book, Decision, Invoice, Line, match
from .money import convert, to_minor

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices(id TEXT PRIMARY KEY, customer TEXT NOT NULL, currency TEXT NOT NULL,
    amount BIGINT NOT NULL, issued TEXT NOT NULL, booked_paise BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS fx_rates(date TEXT PRIMARY KEY, paise_per_usd BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS bank_lines(utr TEXT PRIMARY KEY, date TEXT NOT NULL, amount BIGINT NOT NULL,
    narration TEXT NOT NULL, source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries(id {ID}, idem_key TEXT UNIQUE NOT NULL, date TEXT NOT NULL,
    rule TEXT NOT NULL, memo TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS postings(entry_id BIGINT NOT NULL REFERENCES entries(id), account TEXT NOT NULL,
    amount BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS allocations(entry_id BIGINT NOT NULL REFERENCES entries(id), invoice_id TEXT NOT NULL
    REFERENCES invoices(id), applied BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS review_queue(utr TEXT PRIMARY KEY REFERENCES bank_lines(utr), reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(utr TEXT PRIMARY KEY REFERENCES bank_lines(utr), allocations TEXT NOT NULL,
    tds BIGINT NOT NULL, confidence DOUBLE PRECISION NOT NULL, rationale TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_runs(id {ID}, utr TEXT NOT NULL, model TEXT NOT NULL, outcome TEXT NOT NULL,
    steps INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL, completion_tokens INTEGER NOT NULL, latency_s DOUBLE PRECISION NOT NULL,
    cost_usd DOUBLE PRECISION NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS webhook_events(event_id TEXT PRIMARY KEY, source TEXT NOT NULL, type TEXT NOT NULL,
    received_at TEXT NOT NULL, outcome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gateway_payments(payment_id TEXT PRIMARY KEY, amount BIGINT NOT NULL, invoice_id TEXT,
    status TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settlements(settlement_id TEXT PRIMARY KEY, utr TEXT UNIQUE NOT NULL, amount BIGINT NOT NULL,
    fees BIGINT NOT NULL, tax BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS gateway_refunds(charge_id TEXT PRIMARY KEY, refunded BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS stripe_payouts(payout_id TEXT PRIMARY KEY, amount BIGINT NOT NULL, arrival TEXT NOT NULL,
    bank_utr TEXT);
CREATE TABLE IF NOT EXISTS runs(id {ID}, started TEXT NOT NULL, finished TEXT NOT NULL, counts TEXT NOT NULL,
    trace_id TEXT);
CREATE TABLE IF NOT EXISTS audit(seq {ID}, at TEXT NOT NULL, event TEXT NOT NULL, data TEXT NOT NULL,
    prev TEXT NOT NULL, hash TEXT NOT NULL);
"""


AUDIT_LOCK, BOOKS_LOCK = 4201, 4202  # advisory lock keys (Postgres)


class Unbalanced(Exception):
    pass


class Ledger:
    def __init__(self, url):
        """A file path or ':memory:' for SQLite, or a postgresql:// URL."""
        self.con = DB(url)
        self.con.script(SCHEMA.format(ID=self.con.id_col))

    def close(self):
        self.con.raw.close()

    # ---- audit -------------------------------------------------------------------------------------------------
    def audit(self, event: str, **data):
        self.con.lock(AUDIT_LOCK)  # one writer at a time, or two requests would both chain onto the same row
        prev = (self.con.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone() or ("genesis",))[0]
        at = datetime.now().isoformat(timespec="seconds")
        body = json.dumps(data, sort_keys=True, default=str)
        h = hashlib.sha256(f"{prev}|{at}|{event}|{body}".encode()).hexdigest()
        self.con.execute("INSERT INTO audit(at, event, data, prev, hash) VALUES (?,?,?,?,?)", (at, event, body, prev, h))

    def verify_audit(self) -> bool:
        prev = "genesis"
        for at, event, body, p, h in self.con.execute("SELECT at, event, data, prev, hash FROM audit ORDER BY seq"):
            if p != prev or hashlib.sha256(f"{prev}|{at}|{event}|{body}".encode()).hexdigest() != h:
                return False
            prev = h
        return True

    # ---- posting -----------------------------------------------------------------------------------------------
    def post(self, idem_key: str, day: date, rule: str, memo: str, legs: list, allocations=()) -> bool:
        """Post one balanced entry. Returns False (and posts nothing) if the key was used before."""
        if sum(a for _, a in legs) != 0:
            raise Unbalanced(f"{idem_key}: legs sum to {sum(a for _, a in legs)}")
        # ON CONFLICT rather than catching a unique violation: in Postgres a failed statement aborts the transaction.
        row = self.con.execute("INSERT INTO entries(idem_key, date, rule, memo) VALUES (?,?,?,?) "
                               "ON CONFLICT (idem_key) DO NOTHING RETURNING id",
                               (idem_key, day.isoformat(), rule, memo)).fetchone()
        if row is None:
            return False
        self.con.executemany("INSERT INTO postings VALUES (?,?,?)", [(row[0], acc, amt) for acc, amt in legs])
        self.con.executemany("INSERT INTO allocations VALUES (?,?,?)", [(row[0], i, a) for i, a in allocations])
        return True

    # ---- imports -----------------------------------------------------------------------------------------------
    def import_rates(self, path: Path):
        with self.con, path.open(encoding="utf-8") as f:
            rows = [(r["date"], to_minor(r["inr_per_usd"])) for r in csv.DictReader(f)]
            self.con.executemany("INSERT INTO fx_rates VALUES (?,?) ON CONFLICT (date) "
                                 "DO UPDATE SET paise_per_usd = excluded.paise_per_usd", rows)

    def import_invoices(self, path: Path) -> int:
        return self.import_invoices_text(path.name, path.read_text(encoding="utf-8"))

    def import_invoices_text(self, name: str, text: str) -> int:
        """Each invoice raises the customer's receivable (USD invoices booked at the rate on the issue date)."""
        rates = self.rates()
        new = 0
        with self.con:
            for r in csv.DictReader(io.StringIO(text)):
                amount, issued = to_minor(r["amount"]), date.fromisoformat(r["issued"])
                booked = amount if r["currency"] == "INR" else convert(amount, rates[max(d for d in rates if d <= issued)])
                if self.post(f"invoice:{r['invoice_id']}", issued, "invoice", r["invoice_id"],
                             [(f"ar:{r['customer']}", booked), ("revenue", -booked)]):
                    self.con.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?)", (r["invoice_id"], r["customer"],
                                     r["currency"], amount, issued.isoformat(), booked))
                    new += 1
            self.audit("import_invoices", file=name, new=new)
        return new

    def import_statement(self, path: Path) -> tuple:
        return self.import_statement_text(path.name, path.read_text(encoding="utf-8"))

    def import_statement_text(self, name: str, text: str) -> tuple:
        """Bank CSV -> bank_lines. A UTR already on file is a duplicate: counted and audited, never stored twice."""
        new, dupes = 0, []
        with self.con:
            for r in csv.DictReader(io.StringIO(text)):
                d, m, y = r["Txn Date"].split("/")
                cur = self.con.execute("INSERT INTO bank_lines VALUES (?,?,?,?,?) "
                                       "ON CONFLICT (utr) DO NOTHING",
                                       (r["Ref No"], f"{y}-{m}-{d}", to_minor(r["Credit"]), r["Narration"], name))
                if cur.rowcount:
                    new += 1
                else:
                    dupes.append(r["Ref No"])
            self.audit("import_statement", file=name, new=new, duplicates=len(dupes), duplicate_utrs=dupes)
        return new, len(dupes)

    # ---- reconciliation ----------------------------------------------------------------------------------------
    def rates(self) -> dict:
        return {date.fromisoformat(d): r for d, r in self.con.execute("SELECT date, paise_per_usd FROM fx_rates")}

    def book(self) -> Book:
        invoices, open_ = {}, {}
        for i, c, cur, amt, issued, applied in self.con.execute(
                "SELECT i.id, i.customer, i.currency, i.amount, i.issued, COALESCE(SUM(a.applied), 0) "
                "FROM invoices i LEFT JOIN allocations a ON a.invoice_id = i.id GROUP BY i.id"):
            invoices[i] = Invoice(i, c, cur, amt, date.fromisoformat(issued))
            open_[i] = amt - applied
        payers = {"".join(ch for ch in c.lower() if ch.isalnum()): c for c in {v.customer for v in invoices.values()}}
        return Book(invoices, open_, self.rates(), payers)

    def pending_lines(self) -> list:
        rows = self.con.execute("SELECT b.utr, b.date, b.amount, b.narration FROM bank_lines b "
                                "LEFT JOIN entries e ON e.idem_key = 'bank:' || b.utr WHERE e.id IS NULL "
                                "ORDER BY b.date, b.utr").fetchall()
        return [Line(u, date.fromisoformat(d), a, n) for u, d, a, n in rows]

    def reconcile(self) -> dict:
        """Match every bank credit that has no entry yet, in date order, and post the result. One transaction, under a
        lock: a second run (or a webhook settling an invoice) must not match against open balances that are moving."""
        counts, started = {}, datetime.now().isoformat(timespec="seconds")
        with self.con, tracing.span("reconcile.run") as run_span:
            self.con.lock(BOOKS_LOCK)
            book = self.book()
            settlements = dict(self.con.execute("SELECT utr, amount FROM settlements"))
            from .gateway import stripe_payout_matches  # gateway imports this module, so import here
            payouts = self.con.execute("SELECT payout_id, amount, arrival FROM stripe_payouts WHERE bank_utr IS NULL"
                                       ).fetchall()
            for line in self.pending_lines():
                with tracing.span("reconcile.line", utr=line.utr, amount_paise=line.amount) as line_span:
                    po = next((p for p in payouts if stripe_payout_matches(
                        line.narration, line.amount, line.date, p[1], date.fromisoformat(p[2]))), None)
                    if settlements.get(line.utr) == line.amount:  # the gateway told us this payout is coming
                        dec = Decision("settlement", [], f"gateway settlement paid out, utr {line.utr}")
                    elif po:
                        dec = Decision("stripe_payout", [], f"Stripe payout {po[0]}")
                        payouts.remove(po)
                        self.con.execute("UPDATE stripe_payouts SET bank_utr = ? WHERE payout_id = ?", (line.utr, po[0]))
                    else:
                        dec = match(line, book)
                    if line_span is not None:
                        line_span.set_attribute("rule", dec.rule)
                    self.post(f"bank:{line.utr}", line.date, dec.rule, dec.evidence, self.legs(line, dec, book),
                              dec.allocations)
                    if dec.rule == "unmatched":
                        self.con.execute("INSERT INTO review_queue VALUES (?,?) ON CONFLICT (utr) "
                                         "DO UPDATE SET reason = excluded.reason", (line.utr, dec.evidence))
                    self.audit("unmatched" if dec.rule == "unmatched" else "match", utr=line.utr, rule=dec.rule,
                               allocations=dec.allocations, evidence=dec.evidence)
                    for inv, applied in dec.allocations:
                        book.open[inv] -= applied
                    counts[dec.rule] = counts.get(dec.rule, 0) + 1
            if run_span is not None:
                run_span.set_attributes({f"rule.{k}": v for k, v in counts.items()})
            self.con.execute("INSERT INTO runs(started, finished, counts, trace_id) VALUES (?,?,?,?)",
                             (started, datetime.now().isoformat(timespec="seconds"), json.dumps(counts),
                              tracing.current_trace_id()))
        return counts

    def legs(self, line: Line, dec: Decision, book: Book) -> list:
        """Bank debit on one side; receivables (plus TDS receivable, plus FX difference) on the other."""
        legs = [("bank", line.amount)]
        if dec.rule == "settlement":
            return legs + [("gateway_clearing", -line.amount)]
        if dec.rule == "stripe_payout":
            return legs + [("stripe_clearing", -line.amount)]
        if not dec.allocations:
            return legs + [("suspense", -line.amount)]
        for inv_id, applied in dec.allocations:
            inv = book.invoices[inv_id]
            booked = self.con.execute("SELECT booked_paise FROM invoices WHERE id = ?", (inv_id,)).fetchone()[0]
            legs.append((f"ar:{inv.customer}", -(applied if inv.currency == "INR" else booked * applied // inv.amount)))
        if dec.tds:
            legs.append(("tds_receivable", dec.tds))
        rest = -sum(a for _, a in legs)
        if rest:
            if not any(book.invoices[i].currency == "USD" for i, _ in dec.allocations):
                raise Unbalanced(f"{line.utr}: {dec.rule} left {rest} paise unexplained")
            legs.append(("fx_gain_loss", rest))
        return legs

    # ---- human approval of agent proposals ----------------------------------------------------------------------
    def review_items(self) -> list:
        """Credits in suspense: (Line, the rule's reason)."""
        rows = self.con.execute("SELECT b.utr, b.date, b.amount, b.narration, r.reason FROM review_queue r "
                                "JOIN bank_lines b USING (utr) ORDER BY b.date, b.utr").fetchall()
        return [(Line(u, date.fromisoformat(d), a, n), why) for u, d, a, n, why in rows]

    def approve(self, utr: str, by: str) -> bool:
        """Post a proposal: move the credit out of suspense into the receivables it settles. Checked again first,
        because the books may have moved since the agent proposed it. The check and the posting share one
        transaction under the books lock, as in reconcile(): otherwise a webhook or a second approval could settle
        the same invoice between the check and the write, and both would post."""
        from .agent import validate  # avoid an import cycle
        with self.con:
            self.con.lock(BOOKS_LOCK)
            row = self.con.execute("SELECT allocations, tds FROM proposals WHERE utr = ? AND status = 'proposed'",
                                   (utr,)).fetchone()
            if not row:
                return False
            allocs, tds_ = [tuple(a) for a in json.loads(row[0])], row[1]
            line = next(l for l, _ in self.review_items() if l.utr == utr)
            book = self.book()
            errors = validate(book, line, allocs, tds_)
            if errors:
                raise ValueError("; ".join(errors))
            legs = [("suspense", line.amount)] + [(f"ar:{book.invoices[i].customer}", -a) for i, a in allocs]
            if tds_:
                legs.append(("tds_receivable", tds_))
            if not self.post(f"resolve:{utr}", line.date, "approved", f"approved by {by}", legs, allocs):
                return False
            self.con.execute("DELETE FROM review_queue WHERE utr = ?", (utr,))
            self.con.execute("UPDATE proposals SET status = 'approved' WHERE utr = ?", (utr,))
            self.audit("approve", utr=utr, by=by, allocations=allocs, tds=tds_)
        return True

    # ---- reports -----------------------------------------------------------------------------------------------
    def balances(self) -> dict:
        return dict(self.con.execute("SELECT account, SUM(amount) FROM postings GROUP BY account ORDER BY account"))

    def unbalanced_entries(self) -> list:
        return self.con.execute("SELECT entry_id, SUM(amount) FROM postings GROUP BY entry_id HAVING SUM(amount) != 0"
                                ).fetchall()
