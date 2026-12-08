"""Seeded synthetic bank exports for the onboarding eval: one seed -> one export format, its file and its truth.

Layouts follow the shapes banks publicly document for statement downloads (date, narration, reference, separate
withdrawal/deposit columns or one amount with a Dr/Cr marker, running balance), built from generic vocabulary. No
real bank's sample file, name or logo is used; every name and number is invented.

Quirks are drawn per format: preamble lines, a UTF-8 BOM, Indian or western digit grouping, currency marks, dd/mm,
mm/dd, ISO or month-name dates, newest-first order, negatives as -x, (x) or x-, Dr/Cr on amounts or balances, header
rows repeated at page breaks, opening/closing balance and totals rows, serial and branch columns, semicolons with
decimal commas. A quarter of the formats also carry one data error (a duplicated row, a broken balance, a footer total
that doesn't add up) that the gates must catch and name.

UNSEEN header spellings are not in onboard.SYNONYMS (a test enforces it), so the eval also measures what happens when
a header means nothing to the rules and only the values can tell.
"""
import csv
import io
import random
from datetime import date, timedelta

from .money import fmt
from .synth import INR_CUSTOMERS, UNKNOWN_PAYERS

KNOWN = {
    "date": ["Txn Date", "Tran Date", "Transaction Date", "Date", "Posting Date"],
    "value_date": ["Value Date", "Value Dt", "Val. Date"],
    "narration": ["Narration", "Description", "Particulars", "Transaction Details", "Remarks"],
    "ref": ["Chq./Ref.No.", "Ref No", "Reference No", "UTR No", "Transaction ID"],
    "debit": ["Withdrawal Amt.", "Debit", "Withdrawals", "Debit Amount", "Dr"],
    "credit": ["Deposit Amt.", "Credit", "Deposits", "Credit Amount", "Cr"],
    "amount": ["Amount", "Transaction Amount", "Amount (INR)", "Txn Amount"],
    "drcr": ["Dr/Cr", "Type", "Cr/Dr", "Debit/Credit"],
    "balance": ["Balance", "Closing Balance", "Running Balance", "Balance (INR)", "Available Balance"],
}
UNSEEN = {
    "date": ["Booking Date", "Entry Date"],
    "value_date": ["Effective Date"],
    "narration": ["Memo", "Transaction Narrative"],
    "ref": ["Bank Reference", "Txn Ref"],
    "debit": ["Outflow", "Payments"],
    "credit": ["Inflow", "Receipts"],
    "amount": ["Value", "Net"],
    "drcr": ["Indicator"],
    "balance": ["Ledger Bal", "Running Total"],
}
DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d.%m.%Y", "%m/%d/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %y",
                "%b %d, %Y"]
ORDER_OF = {"%d/%m/%Y": "dmy", "%d-%m-%Y": "dmy", "%d/%m/%y": "dmy", "%d.%m.%Y": "dmy", "%m/%d/%Y": "mdy",
            "%Y-%m-%d": "ymd", "%d-%b-%Y": "dmy", "%d %b %y": "dmy", "%b %d, %Y": "mdy"}
BANKS = ["SBIN", "HDFC", "ICIC", "UTIB", "KKBK", "PUNB"]
BRANCHES = ["Camp", "Shivajinagar", "Kothrud", "Hadapsar", "Aundh"]


def _money(minor: int, style: str, decimal: str) -> str:
    s = fmt(abs(minor), indian=(style == "indian"))
    if style == "plain":
        s = s.replace(",", "")
    if decimal == ",":
        s = s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return s


def _txns(rng: random.Random, n: int, start: date, span_days: int):
    out, d = [], start
    step = max(1, span_days // max(1, n))
    for i in range(n):
        d = d + timedelta(days=rng.choice([0] * 2 + list(range(1, step + 2))))
        credit = rng.random() < 0.55
        who = rng.choice(INR_CUSTOMERS + UNKNOWN_PAYERS)
        amt = rng.choice([rng.randint(5, 900) * 100, rng.randint(1000, 250000) * 100 + rng.choice([0, 50, 75])])
        rail = rng.choice(["UPI", "NEFT", "IMPS", "RTGS"])
        ref = (str(rng.randint(10 ** 11, 10 ** 12 - 1)) if rail in ("UPI", "IMPS")
               else f"{rng.choice(BANKS)}R{rng.randint(10 ** 10, 10 ** 11 - 1)}")
        if credit:
            narr = (f"{rail}/CR/{ref}/{who.upper()}/{rng.choice(BANKS)}" if rail == "UPI"
                    else f"{rail}-{ref}-{who.upper()}-INV {rng.randint(1001, 1400)}")
        else:
            narr = rng.choice([f"{rail}/DR/{ref}/{who.upper()}", f"ATM WDL {rng.choice(BRANCHES).upper()}",
                               f"CHQ PAID {rng.randint(100000, 999999)} {who.upper()}", "BANK CHARGES GST",
                               f"{rail}-{ref}-VENDOR PAYMENT"])
        out.append({"date": d, "ref": ref, "narration": narr, "debit": 0 if credit else amt,
                    "credit": amt if credit else 0})
    return out


def make(seed: int):
    """-> (file bytes, truth). Same seed, same bytes."""
    rng = random.Random(seed * 7919 + 13)
    layout = rng.choices(["debit_credit", "signed", "indicator", "suffix"], [45, 20, 20, 15])[0]
    n = rng.randint(18, 45)
    start = date(2026, rng.randint(1, 11), rng.randint(1, 18))
    span = rng.choice([8, 20, 35, 60])
    txns = _txns(rng, n, start, span)
    opening = rng.randint(1000, 900000) * 100
    bal = opening
    for t in txns:
        bal += t["credit"] - t["debit"]
        t["balance"] = bal
    closing = bal

    has_balance = rng.random() < 0.8
    fields = ["date"] + (["value_date"] if rng.random() < 0.35 else []) + ["narration"]
    fields += ["ref"] if rng.random() < 0.75 else []
    fields += {"debit_credit": ["debit", "credit"] if rng.random() < 0.8 else ["credit", "debit"],
               "signed": ["amount"], "indicator": ["amount", "drcr"], "suffix": ["amount"]}[layout]
    fields += ["balance"] if has_balance else []
    if rng.random() < 0.3:  # narration and reference swap places in some layouts
        i, j = fields.index("narration"), fields.index("ref") if "ref" in fields else fields.index("narration")
        fields[i], fields[j] = fields[j], fields[i]
    headers = {}
    for f in fields:
        pool = UNSEEN[f] if rng.random() < 0.25 else KNOWN[f]
        headers[f] = rng.choice([h for h in pool if h not in headers.values()] or pool)
    extras = []
    if rng.random() < 0.25:
        extras.append(("serial", rng.choice(["Sl. No.", "S.No", "Sr No"])))
    if rng.random() < 0.2:
        extras.append(("branch", rng.choice(["Branch", "Branch Name"])))

    date_fmt = rng.choice(DATE_FORMATS)
    newest_first = rng.random() < 0.2
    style = rng.choices(["indian", "western", "plain"], [60, 25, 15])[0]
    delim = rng.choices([",", ";", "\t"], [85, 10, 5])[0]
    decimal = "," if delim == ";" and rng.random() < 0.5 else "."
    if decimal == ",":
        style = "western"
    currency = rng.choice(["", "", "", "₹", "Rs. "])
    neg_style = rng.choice(["-x", "(x)", "x-"])
    credit_sign = 1 if rng.random() < 0.85 else -1
    blank = rng.choice(["", "", "0.00", "-"])
    bal_suffix = rng.random() < 0.25
    ind_words = rng.choice([("DR", "CR"), ("D", "C"), ("Debit", "Credit")])

    def money(m):
        return currency + _money(m, style, decimal)

    def signed(m):  # balances can be overdrawn
        return money(m) if m >= 0 else "-" + money(-m)

    def cell(f, t, k):
        if f == "date":
            return t["date"].strftime(date_fmt)
        if f == "value_date":
            return (t["date"] + timedelta(days=rng.choice([0, 0, 0, 1]))).strftime(date_fmt)
        if f == "narration":
            return t["narration"]
        if f == "ref":
            return t["ref"]
        if f in ("debit", "credit"):
            return money(t[f]) if t[f] else blank
        if f == "balance":
            b = t["balance"]
            return (money(b) + (" Cr" if b >= 0 else " Dr")) if bal_suffix else (money(b) if b >= 0 else "-" + money(-b))
        if f == "drcr":
            return ind_words[0] if t["debit"] else ind_words[1]
        if f == "amount":
            v = t["credit"] or t["debit"]
            if layout == "suffix":
                return money(v) + (" Cr" if t["credit"] else " Dr")
            if layout == "indicator":
                return money(v)
            neg = (t["debit"] > 0) == (credit_sign == 1)
            s = money(v)
            return {"-x": "-" + s, "(x)": f"({s})", "x-": s + "-"}[neg_style] if neg else s
        if f == "serial":
            return str(k)
        if f == "branch":
            return rng.choice(BRANCHES)
        raise KeyError(f)

    cols = [f for f in fields]
    names = [headers[f] for f in fields]
    for kind, name in extras:
        pos = 0 if kind == "serial" else rng.randint(1, len(cols))
        cols.insert(pos, kind)
        names.insert(pos, name)

    rows, kinds = [], []  # kinds: what each output line is, for the truth

    def emit(row, kind):
        rows.append(row)
        kinds.append(kind)

    if rng.random() < 0.5:
        emit(["Statement of Account"], "preamble")
        emit([f"Account Name: {rng.choice(INR_CUSTOMERS).upper()}"], "preamble")
        emit([f"Account No: XXXXXXXX{rng.randint(1000, 9999)}"], "preamble")
        emit([f"Period: {txns[0]['date'].strftime(date_fmt)} to {txns[-1]['date'].strftime(date_fmt)}"], "preamble")
        if rng.random() < 0.4:
            emit(["Opening Balance", signed(opening)], "opening")
        emit([], "blank")
    emit(names, "header")
    ordered = list(reversed(txns)) if newest_first else txns
    in_table_opening = rng.random() < 0.25 and "opening" not in kinds
    if in_table_opening and not newest_first:
        r = [""] * len(cols)
        r[cols.index("narration")] = "OPENING BALANCE"
        if "balance" in cols:
            r[cols.index("balance")] = signed(opening)
        else:
            r[-1] = signed(opening)
        emit(r, "opening")
    page_break = rng.randint(8, len(ordered) - 4) if rng.random() < 0.25 else None
    txn_lines = []
    for k, t in enumerate(ordered, 1):
        if page_break and k == page_break:
            if rng.random() < 0.5:
                emit([f"Page 1 of 2"], "page")
            emit(list(names), "header_again")
        emit([cell(f, t, k) for f in cols], "txn")
        txn_lines.append(len(rows))
    totals = rng.random() < 0.3
    if totals:
        if layout == "debit_credit":
            r = [""] * len(cols)
            r[0] = "Total"
            r[cols.index("debit")] = money(sum(t["debit"] for t in txns))
            r[cols.index("credit")] = money(sum(t["credit"] for t in txns))
            emit(r, "totals")
        else:
            emit(["Total Debits", money(sum(t["debit"] for t in txns))], "totals")
            emit(["Total Credits", money(sum(t["credit"] for t in txns))], "totals")
    if rng.random() < 0.35:
        emit(["Closing Balance", signed(closing)], "closing")

    injected = None
    if rng.random() < 0.25:
        kind = rng.choice(["duplicate", "balance"] + (["totals"] if totals else []))
        if kind == "balance" and "balance" not in cols:
            kind = "duplicate"
        if kind == "duplicate":
            i = rng.randrange(1, len(txn_lines) - 1)
            at = txn_lines[i] - 1
            rows.insert(at + 1, list(rows[at]))
            kinds.insert(at + 1, "txn_duplicate")
            injected = {"kind": "duplicate", "lines": [at + 1, at + 2]}
        elif kind == "balance":
            i = rng.randrange(2, len(txn_lines) - 2)
            at = txn_lines[i] - 1
            rows[at][cols.index("balance")] = cell("balance", {**ordered[i], "balance": ordered[i]["balance"] + 10000},
                                                   0)
            injected = {"kind": "balance", "lines": [at + 1]}
        else:
            at = max(i for i, k in enumerate(kinds) if k == "totals")
            wrong = money(sum(t["credit"] for t in txns) + 10000)
            if layout == "debit_credit":
                rows[at][cols.index("credit")] = wrong
            else:
                rows[at][1] = wrong
            injected = {"kind": "totals", "lines": [at + 1]}

    buf = io.StringIO()
    csv.writer(buf, delimiter=delim, lineterminator=rng.choice(["\n", "\r\n"])).writerows(rows)
    data = buf.getvalue().encode("utf-8")
    if rng.random() < 0.3:
        data = b"\xef\xbb\xbf" + data
    truth = {
        "seed": seed, "layout": layout, "date_order": ORDER_OF[date_fmt], "date_format": date_fmt,
        "credit_sign": credit_sign if layout == "signed" else None,
        "columns": {f: headers.get(f) for f in ("date", "value_date", "narration", "ref", "debit", "credit", "amount",
                                                "drcr", "balance")},
        "unseen_headers": sorted(f for f in fields if headers[f] in UNSEEN[f]),
        "row_order": "newest_first" if newest_first else "oldest_first", "delimiter": delim, "decimal": decimal,
        "injected": injected,
        "txns": [[t["date"].isoformat(), t["ref"] if "ref" in fields else "", t["narration"], t["debit"], t["credit"]]
                 for t in ordered],
    }
    return data, truth
