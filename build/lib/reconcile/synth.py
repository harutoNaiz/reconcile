"""Seeded synthetic invoices and bank statements, with the failure modes real reconciliation runs into.

Every name, number and handle here is made up. Same seed -> same files.

Each invoice gets one "kind" that decides how it is paid:
  exact       one credit, exact amount, clean reference           INV-1001
  ref_format  same, but the reference is written loosely           inv 1001 / INV1001 / INV/1001
  ref_typo    reference has two adjacent digits swapped            INV-1010 for INV-1001
  no_ref      no reference, only the payer's name or UPI handle
  partial     paid in two credits, both with the reference
  tds         customer withheld TDS (1, 2 or 10 %) before paying
  bundle      one credit pays 2-3 invoices of the same customer
  recurring   monthly retainer: 2-3 open invoices of the same amount, the oldest paid without a reference
  retainer_month  same, but a newer month is paid and the narration says which ("RETAINER NOV 26")
  alias       no reference, and the payer appears under a shortened name ("KAVERI TEX PVT LTD")
Plus two kinds of credit that belong to no invoice: unknown payers, and strangers who send exactly the amount of
someone's open invoice (the right answer is still "not ours").
  fx          USD invoice, paid in INR at that day's rate minus bank charges
  unpaid      no payment yet
And two statement files whose date ranges overlap, so the
overlap's lines appear twice (the same UTR imported again must never be posted twice).
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

from .money import TDS_RATES, convert, fmt, tds

INR_CUSTOMERS = ["Asha Traders", "Kaveri Textiles", "Nilgiri Foods", "Deccan Hardware", "Sahyadri Pharma",
                 "Malabar Spice Co", "Konkan Logistics", "Vindhya Ceramics", "Tapti Electricals", "Godavari Agro",
                 "Narmada Papers", "Hampi Print House"]
USD_CUSTOMERS = ["Bluefin Analytics LLC", "Harbor Pike Inc"]
UNKNOWN_PAYERS = ["R K Enterprises", "Sunrise Agencies", "M S Kulkarni", "Om Sai Distributors"]
KINDS = {"exact": 30, "ref_format": 10, "ref_typo": 8, "no_ref": 10, "partial": 8, "tds": 8, "bundle": 6, "recurring": 5,
         "retainer_month": 4, "alias": 4, "unpaid": 10}
# Held-out kinds: written after the agent prompt was frozen (sha bae51992290a, commit e983fca). Off by default, so the
# dev set does not change; `reconcile eval --heldout` turns them on.
HELDOUT_KINDS = {"bill_ref": 6, "two_months": 5}
PERSONAL_HANDLES = ["ramesh.k@oksbi", "priya.accounts@okhdfcbank", "9845012345@ybl", "anand.r@okicici"]
MONTHLY = ("recurring", "retainer_month", "two_months")
START = date(2026, 10, 1)


def key(name: str) -> str:
    """'Asha Traders' -> 'ashatraders': how a payer shows up once narration punctuation is stripped."""
    return "".join(c for c in name.lower() if c.isalnum())


def upi_handle(name: str) -> str:
    return key(name)[:12] + "@okaxis"


def alias(name: str) -> str:
    """'Kaveri Textiles' -> 'KAVERI TEX PVT LTD': how a company's own bank account often names it."""
    first, *rest = name.upper().split()
    return f"{first} {rest[0][:3] if rest else ''} PVT LTD".replace("  ", " ")


def months_back(d: date, k: int) -> date:
    """The 5th of the month k months before d's month: retainers are invoiced on a fixed day."""
    m = d.year * 12 + d.month - 1 - k
    return date(m // 12, m % 12 + 1, 5)


def generate(seed: int = 7, n_invoices: int = 300, days: int = 60, heldout: bool = False):
    rng = random.Random(seed)
    rates, r = {}, 8400  # paise per USD
    for d in range(days + 60):
        rates[START + timedelta(d)] = r
        r += rng.randint(-15, 15)

    invoices, lines, used_utrs = [], [], set()

    def utr():
        while (u := str(rng.randrange(10 ** 11, 10 ** 12))) in used_utrs:
            pass
        used_utrs.add(u)
        return u

    def credit(day, amount, narration, kind, allocs):
        lines.append({"date": day, "utr": utr(), "amount": amount, "narration": narration,
                      "kind": kind, "allocs": allocs})

    def neft(cust, ref):
        return f"NEFT/N{rng.randrange(10 ** 8, 10 ** 9)}/{cust.upper()}/{ref}"

    def inr_amount():
        rupees = rng.randrange(500, 500000)
        return rupees * 100 + rng.choice([0, 0, 0, 50, rng.randrange(100)])

    num = 1001
    while num < 1001 + n_invoices:
        usd = rng.random() < 0.08
        kinds = {**KINDS, **HELDOUT_KINDS} if heldout else KINDS
        kind = "fx" if usd else rng.choices(list(kinds), weights=list(kinds.values()))[0]
        cust = rng.choice(USD_CUSTOMERS if usd else INR_CUSTOMERS)
        issued = START + timedelta(rng.randrange(days))
        if kind in MONTHLY:
            issued = months_back(issued, 0)
        paid = issued + timedelta(rng.randrange(1, 15 if kind in MONTHLY else 30))
        group = []
        retainer = max(100000, inr_amount() // 100000 * 100000)  # whole thousands of rupees, the same every month
        for k in range(3 if kind == "two_months" else rng.randint(2, 3) if kind in ("bundle", *MONTHLY) else 1):
            amount = retainer if kind in MONTHLY else rng.randrange(200, 20000) * 100 if usd else inr_amount()
            group.append({"id": f"INV-{num}", "customer": cust, "currency": "USD" if usd else "INR",
                          "amount": amount, "issued": months_back(issued, k) if kind in MONTHLY else issued,
                          "kind": kind})
            num += 1
        invoices += group
        inv = group[0]
        ref, amt = inv["id"], inv["amount"]
        digits = ref[4:]

        if kind == "exact":
            credit(paid, amt, neft(cust, ref), kind, [(ref, amt)])
        elif kind == "ref_format":
            loose = rng.choice([f"INV{digits}", f"inv {digits}", f"INV/{digits}", f"Inv-{digits}"])
            credit(paid, amt, neft(cust, loose), kind, [(ref, amt)])
        elif kind == "ref_typo":
            i = rng.choice([i for i in range(len(digits) - 1) if digits[i] != digits[i + 1]] or [None])
            typo = digits if i is None else digits[:i] + digits[i + 1] + digits[i] + digits[i + 2:]
            credit(paid, amt, neft(cust, f"INV-{typo}"), kind, [(ref, amt)])
        elif kind in ("no_ref", "recurring"):
            narr = rng.choice([f"UPI/{upi_handle(cust)}/payment", f"IMPS/{rng.randrange(10 ** 9)}/{cust.upper()}"])
            oldest = group[-1]["id"]  # recurring invoices run back in time, one a month; the oldest gets paid
            credit(paid, amt, narr, kind, [(oldest, amt)])
        elif kind == "retainer_month":
            inv = group[rng.randrange(len(group) - 1)]  # any month but the oldest
            month = inv["issued"].strftime("%b %y").upper()
            credit(paid, amt, neft(cust, rng.choice([f"RETAINER {month}", f"{month} RETAINER FEE"])), kind,
                   [(inv["id"], amt)])
        elif kind == "bill_ref":  # paid from someone's personal UPI, reference typed as a bill number
            note = rng.choice([f"BILL NO {digits}", f"bill {digits}", f"#{digits} payment"])
            credit(paid, amt, f"UPI/{rng.choice(PERSONAL_HANDLES)}/{note}", kind, [(ref, amt)])
        elif kind == "two_months":  # two of three open retainer months, named in the narration
            pair = sorted(rng.sample(group, 2), key=lambda g: g["issued"])
            months = "+".join(g["issued"].strftime("%b").upper() for g in pair)
            credit(paid, 2 * amt, neft(cust, f"RETAINER {months} {pair[-1]['issued']:%y}"), kind,
                   [(g["id"], g["amount"]) for g in pair])
        elif kind == "alias":
            narr = rng.choice([f"NEFT/N{rng.randrange(10 ** 8, 10 ** 9)}/{alias(cust)}/PAYMENT",
                               f"IMPS/{rng.randrange(10 ** 9)}/{alias(cust)}"])
            credit(paid, amt, narr, kind, [(ref, amt)])
        elif kind == "partial":
            first = amt * rng.randint(30, 70) // 100
            credit(paid, first, neft(cust, ref), kind, [(ref, first)])
            credit(paid + timedelta(rng.randrange(3, 20)), amt - first, neft(cust, ref), kind, [(ref, amt - first)])
        elif kind == "tds":
            pct = rng.choice(TDS_RATES)
            credit(paid, amt - tds(amt, pct), neft(cust, f"{ref} LESS TDS"), kind, [(ref, amt)])
        elif kind == "bundle":
            total = sum(g["amount"] for g in group)
            narr = rng.choice([f"UPI/{upi_handle(cust)}/bulk payment", neft(cust, "MULTIPLE INVOICES")])
            credit(paid, total, narr, kind, [(g["id"], g["amount"]) for g in group])
        elif kind == "fx":
            inr = convert(amt, rates[paid])
            inr -= inr * rng.randrange(0, 80) // 10000  # bank charges up to 0.8 %
            credit(paid, inr, f"SWIFT/{cust.upper()}/{ref}", kind, [(ref, amt)])

    for _ in range(max(1, len(lines) // 20)):
        payer = rng.choice(UNKNOWN_PAYERS)
        credit(START + timedelta(rng.randrange(days + 30)), inr_amount(),
               rng.choice([neft(payer, "ADVANCE"), f"UPI/{upi_handle(payer)}/payment"]), "unknown", [])

    unpaid = [i for i in invoices if i["kind"] == "unpaid"]
    for i in rng.sample(unpaid, min(len(unpaid), max(1, len(lines) // 60))):
        payer = rng.choice(UNKNOWN_PAYERS)
        credit(i["issued"] + timedelta(rng.randrange(1, 20)), i["amount"],
               rng.choice([neft(payer, "PAYMENT"), f"UPI/{upi_handle(payer)}/payment"]), "stranger", [])

    lines.sort(key=lambda x: (x["date"], x["utr"]))
    return invoices, lines, rates


def write(out: Path, seed: int = 7, n_invoices: int = 300, heldout: bool = False) -> dict:
    invoices, lines, rates = generate(seed, n_invoices, heldout=heldout)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "invoices.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["invoice_id", "customer", "currency", "amount", "issued"])
        for i in invoices:
            w.writerow([i["id"], i["customer"], i["currency"], fmt(i["amount"]).replace(",", ""),
                        i["issued"].isoformat()])
    with (out / "fx_rates.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "inr_per_usd"])
        for d, r in sorted(rates.items()):
            w.writerow([d.isoformat(), fmt(r)])

    # Two monthly-ish statements whose ranges overlap by ten days, as happens when a statement is re-downloaded.
    split = START + timedelta(45)
    parts = {"statement_1.csv": [l for l in lines if l["date"] <= split + timedelta(5)],
             "statement_2.csv": [l for l in lines if l["date"] >= split - timedelta(5)]}
    for name, part in parts.items():
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Txn Date", "Narration", "Ref No", "Credit"])
            for l in part:
                w.writerow([l["date"].strftime("%d/%m/%Y"), l["narration"], l["utr"], fmt(l["amount"])])

    with (out / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["utr", "kind", "allocations"])
        for l in lines:
            w.writerow([l["utr"], l["kind"], ";".join(f"{i}:{a}" for i, a in l["allocs"])])
    return {"invoices": len(invoices), "credits": len(lines),
            "duplicated_by_overlap": sum(len(p) for p in parts.values()) - len(lines)}
