"""Deterministic matching rules. Each rule either finds exactly one explanation for a bank credit or gives up.

Giving up is a valid answer: an unmatched line is parked in suspense for a human (or, in milestone 2, the agent).
A wrong match is not: it moves a customer's balance and hides the real error. So every rule refuses when it sees
more than one plausible answer.
"""
import re
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations

from .money import FX_TOLERANCE, TDS_RATES, convert, tds

REF = re.compile(r"\bINV[\s\-_/]*(\d{4,})\b", re.I)
MAX_BUNDLE_CANDIDATES = 15  # open invoices considered per customer when searching for a bundle (C(15,3) = 455)


@dataclass
class Invoice:
    id: str
    customer: str
    currency: str
    amount: int  # minor units of its own currency
    issued: date


@dataclass
class Line:
    utr: str
    date: date
    amount: int  # paise
    narration: str


@dataclass
class Decision:
    rule: str  # "unmatched" or the rule that matched
    allocations: list = field(default_factory=list)  # [(invoice_id, applied in the invoice's minor units)]
    evidence: str = ""
    tds: int = 0  # paise withheld by the customer, when rule == "tds"


@dataclass
class Book:
    """What the matcher may look at: invoices, what is still open on each, FX rates, payer keys."""
    invoices: dict  # id -> Invoice
    open: dict  # id -> open amount (invoice minor units)
    rates: dict  # date -> paise per USD
    payers: dict  # normalized name -> customer

    def rate(self, d: date) -> int:
        return self.rates[max(k for k in self.rates if k <= d)]

    def open_ids(self, on: date, customer=None):
        """Open invoices that existed on that date: money cannot pay an invoice issued after it arrived."""
        return [i for i, o in self.open.items() if o > 0 and self.invoices[i].issued <= on
                and (customer is None or self.invoices[i].customer == customer)]


def near(a: str, b: str) -> bool:
    """Same length and one substitution or one adjacent swap apart: the typos people make typing an invoice number."""
    if len(a) != len(b) or a == b:
        return False
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    if len(diff) == 1:
        return True
    return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]


def settles(book: Book, line: Line, inv_id: str) -> bool:
    """Would this credit pay off the invoice in full?"""
    inv, o = book.invoices[inv_id], book.open[inv_id]
    if inv.currency == "USD":
        expected = convert(o, book.rate(line.date))
        return abs(line.amount - expected) <= expected * FX_TOLERANCE
    return line.amount == o


def match(line: Line, book: Book) -> Decision:
    refs = list(dict.fromkeys(f"INV-{d}" for d in REF.findall(line.narration)))
    if len(refs) > 1:
        return multi_ref(line, book, refs)
    if refs:
        ref = refs[0]
        if book.open.get(ref, 0) > 0:
            return by_ref(line, book, ref)
        cands = [i for i in book.open_ids(line.date) if near(i[4:], ref[4:]) and settles(book, line, i)]
        if len(cands) == 1:
            return Decision("ref_fuzzy", [(cands[0], book.open[cands[0]])],
                            f"{ref} is not open; {cands[0]} is one typo away and this credit settles it")
        if len(cands) > 1:
            return Decision("unmatched", evidence=f"{ref} could be any of {cands}")
        # A reference that leads nowhere: fall through and try the payer.
    return by_payer(line, book)


def by_ref(line: Line, book: Book, ref: str) -> Decision:
    inv, o = book.invoices[ref], book.open[ref]
    if inv.currency == "USD":
        expected = convert(o, book.rate(line.date))
        if abs(line.amount - expected) <= expected * FX_TOLERANCE:
            return Decision("fx", [(ref, o)], f"USD {o / 100:.2f} at {book.rate(line.date) / 100:.2f} = {expected} paise, "
                                               f"received {line.amount}")
        return Decision("unmatched", evidence=f"{ref} is USD; credit is {line.amount - expected:+} paise off the expected INR")
    if line.amount == o:
        return Decision("exact", [(ref, o)], f"{ref} open {o}, credit {line.amount}")
    for pct in TDS_RATES:
        if line.amount == o - tds(o, pct):
            return Decision("tds", [(ref, o)], f"{ref} open {o} less {pct}% TDS", tds=o - line.amount)
    if line.amount > o:
        return Decision("unmatched", evidence=f"overpayment: {ref} has {o} open, credit is {line.amount}")
    # Less than open: a part payment, unless a one-typo-away invoice is settled by exactly this amount.
    rivals = [i for i in book.open_ids(line.date) if near(i[4:], ref[4:]) and settles(book, line, i)]
    if rivals:
        return Decision("unmatched", evidence=f"part payment of {ref}, or full payment of {rivals} with a typo?")
    return Decision("partial", [(ref, line.amount)], f"{ref} open {o}, part payment {line.amount}")


def multi_ref(line: Line, book: Book, refs: list) -> Decision:
    if all(book.open.get(r, 0) > 0 and book.invoices[r].currency == "INR" for r in refs) \
            and sum(book.open[r] for r in refs) == line.amount:
        return Decision("multi_ref", [(r, book.open[r]) for r in refs], f"{refs} add up to the credit")
    return Decision("unmatched", evidence=f"references {refs} do not add up to the credit")


def payer_of(line: Line, book: Book):
    text = "".join(c for c in line.narration.lower() if c.isalnum())
    found = {c for k, c in book.payers.items() if k[:12] in text}
    return found.pop() if len(found) == 1 else None


def by_payer(line: Line, book: Book) -> Decision:
    cust = payer_of(line, book)
    if cust is None:
        return Decision("unmatched", evidence="no usable reference and no known payer in the narration")
    opens = sorted(i for i in book.open_ids(line.date, cust) if book.invoices[i].currency == "INR")
    singles = [i for i in opens if book.open[i] == line.amount]
    if len(singles) == 1:
        return Decision("payer_amount", [(singles[0], line.amount)], f"{cust}'s only open invoice of this amount")
    if len(singles) > 1:
        return Decision("unmatched", evidence=f"{cust} has {len(singles)} open invoices of exactly this amount")
    pool = opens[:MAX_BUNDLE_CANDIDATES]
    combos = [c for k in (2, 3) for c in combinations(pool, k) if sum(book.open[i] for i in c) == line.amount]
    if len(combos) == 1:
        return Decision("bundle", [(i, book.open[i]) for i in combos[0]], f"{cust}: {list(combos[0])} add up to the credit")
    if combos:
        return Decision("unmatched", evidence=f"{cust}: {len(combos)} different sets of invoices add up to the credit")
    return Decision("unmatched", evidence=f"{cust} has no open invoice or set of invoices for this amount")
