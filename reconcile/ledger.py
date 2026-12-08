"""Double-entry ledger in SQLite, with idempotent posting and a hash-chained audit log.

Postings are signed paise: debit positive, credit negative. Every entry sums to zero, and that is checked before the
transaction commits. Each entry has an idempotency key, so importing the same statement twice, or running the
reconciler twice, posts nothing new.
"""
import csv
import hashlib
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .matcher import Book, Decision, Invoice, Line, match
from .money import convert, to_minor

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices(id TEXT PRIMARY KEY, customer TEXT NOT NULL, currency TEXT NOT NULL,
    amount INTEGER NOT NULL, issued TEXT NOT NULL, booked_paise INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS fx_rates(date TEXT PRIMARY KEY, paise_per_usd INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bank_lines(utr TEXT PRIMARY KEY, date TEXT NOT NULL, amount INTEGER NOT NULL,
    narration TEXT NOT NULL, source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, idem_key TEXT UNIQUE NOT NULL, date TEXT NOT NULL,
    rule TEXT NOT NULL, memo TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS postings(entry_id INTEGER NOT NULL REFERENCES entries(id), account TEXT NOT NULL,
    amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS allocations(entry_id INTEGER NOT NULL REFERENCES entries(id), invoice_id TEXT NOT NULL
    REFERENCES invoices(id), applied INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS review_queue(utr TEXT PRIMARY KEY REFERENCES bank_lines(utr), reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(utr TEXT PRIMARY KEY REFERENCES bank_lines(utr), allocations TEXT NOT NULL,
    tds INTEGER NOT NULL, confidence REAL NOT NULL, rationale TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS agent_runs(id INTEGER PRIMARY KEY, utr TEXT NOT NULL, model TEXT NOT NULL, outcome TEXT NOT NULL,
    steps INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL, completion_tokens INTEGER NOT NULL, latency_s REAL NOT NULL,
    cost_usd REAL NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY, at TEXT NOT NULL, event TEXT NOT NULL, data TEXT NOT NULL,
    prev TEXT NOT NULL, hash TEXT NOT NULL);
"""


class Unbalanced(Exception):
    pass


class Ledger:
    def __init__(self, path):
        self.con = sqlite3.connect(path)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.executescript(SCHEMA)

    # ---- audit -------------------------------------------------------------------------------------------------
    def audit(self, event: str, **data):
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
        try:
            cur = self.con.execute("INSERT INTO entries(idem_key, date, rule, memo) VALUES (?,?,?,?)",
                                   (idem_key, day.isoformat(), rule, memo))
        except sqlite3.IntegrityError:
            return False
        self.con.executemany("INSERT INTO postings VALUES (?,?,?)", [(cur.lastrowid, acc, amt) for acc, amt in legs])
        self.con.executemany("INSERT INTO allocations VALUES (?,?,?)", [(cur.lastrowid, i, a) for i, a in allocations])
        return True

    # ---- imports -----------------------------------------------------------------------------------------------
    def import_rates(self, path: Path):
        with self.con, path.open(encoding="utf-8") as f:
            rows = [(r["date"], to_minor(r["inr_per_usd"])) for r in csv.DictReader(f)]
            self.con.executemany("INSERT OR REPLACE INTO fx_rates VALUES (?,?)", rows)

    def import_invoices(self, path: Path) -> int:
        """Each invoice raises the customer's receivable (USD invoices booked at the rate on the issue date)."""
        rates = self.rates()
        new = 0
        with self.con, path.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                amount, issued = to_minor(r["amount"]), date.fromisoformat(r["issued"])
                booked = amount if r["currency"] == "INR" else convert(amount, rates[max(d for d in rates if d <= issued)])
                if self.post(f"invoice:{r['invoice_id']}", issued, "invoice", r["invoice_id"],
                             [(f"ar:{r['customer']}", booked), ("revenue", -booked)]):
                    self.con.execute("INSERT INTO invoices VALUES (?,?,?,?,?,?)", (r["invoice_id"], r["customer"],
                                     r["currency"], amount, issued.isoformat(), booked))
                    new += 1
            self.audit("import_invoices", file=path.name, new=new)
        return new

    def import_statement(self, path: Path) -> tuple:
        """Bank CSV -> bank_lines. A UTR already on file is a duplicate: counted and audited, never stored twice."""
        new, dupes = 0, []
        with self.con, path.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                d, m, y = r["Txn Date"].split("/")
                cur = self.con.execute("INSERT OR IGNORE INTO bank_lines VALUES (?,?,?,?,?)",
                                       (r["Ref No"], f"{y}-{m}-{d}", to_minor(r["Credit"]), r["Narration"], path.name))
                if cur.rowcount:
                    new += 1
                else:
                    dupes.append(r["Ref No"])
            self.audit("import_statement", file=path.name, new=new, duplicates=len(dupes), duplicate_utrs=dupes)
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
        """Match every bank credit that has no entry yet, in date order, and post the result."""
        book, counts = self.book(), {}
        for line in self.pending_lines():
            dec = match(line, book)
            with self.con:
                self.post(f"bank:{line.utr}", line.date, dec.rule, dec.evidence, self.legs(line, dec, book),
                          dec.allocations)
                if dec.rule == "unmatched":
                    self.con.execute("INSERT OR REPLACE INTO review_queue VALUES (?,?)", (line.utr, dec.evidence))
                self.audit("match" if dec.allocations else "unmatched", utr=line.utr, rule=dec.rule,
                           allocations=dec.allocations, evidence=dec.evidence)
            for inv, applied in dec.allocations:
                book.open[inv] -= applied
            counts[dec.rule] = counts.get(dec.rule, 0) + 1
        return counts

    def legs(self, line: Line, dec: Decision, book: Book) -> list:
        """Bank debit on one side; receivables (plus TDS receivable, plus FX difference) on the other."""
        legs = [("bank", line.amount)]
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
        because the books may have moved since the agent proposed it."""
        from .agent import validate  # avoid an import cycle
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
        with self.con:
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
