"""Customer-data onboarding: a bank export nobody has seen before -> a proposed column mapping -> a person approves it
(`--by`) -> reconcile's statement format.

Deterministic, no LLM. Headers are matched against synonyms, every column's values are profiled, and the two must
agree. What the evidence doesn't decide (dd/mm vs mm/dd, which unlabelled amount column is the credit, a sign
convention with nothing to check it against) is left empty and flagged for a person: never guessed. Evidence that
does decide: a day above 12, the row order, the running balance, and the file's own opening/closing/total rows.

Before anything is imported, three gates run on the parsed rows: running-balance continuity, duplicate rows, and
totals against the file's footer. Every failure names the file line.
"""
import csv
import hashlib
import io
import itertools
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

FIELDS = ("date", "value_date", "narration", "ref", "debit", "credit", "amount", "drcr", "balance")
AMOUNT_ROLES = ("debit", "credit", "amount", "balance")
LAYOUTS = ("debit_credit", "signed", "indicator", "suffix")

# Exact header spellings, normalised by norm(). Written from general banking vocabulary, not from any one bank's file.
SYNONYMS = {
    "date": {"date", "txn date", "tran date", "trans date", "transaction date", "posting date", "post date", "txn dt",
             "tran dt"},
    "value_date": {"value date", "value dt", "val date", "val dt"},
    "narration": {"narration", "description", "particulars", "details", "remarks", "transaction details",
                  "transaction remarks", "transaction description", "transaction particulars"},
    "ref": {"ref", "ref no", "reference", "reference no", "reference number", "chq ref no", "chq no", "cheque no",
            "cheque number", "chq ref number", "utr", "utr no", "utr number", "transaction id", "txn id",
            "instrument no"},
    "debit": {"debit", "debits", "withdrawal", "withdrawals", "withdrawal amt", "withdrawal amount", "debit amount",
              "debit amt", "dr", "dr amount", "paid out", "money out"},
    "credit": {"credit", "credits", "deposit", "deposits", "deposit amt", "deposit amount", "credit amount",
               "credit amt", "cr", "cr amount", "paid in", "money in"},
    "amount": {"amount", "amt", "txn amount", "transaction amount", "txn amt"},
    "drcr": {"dr cr", "cr dr", "type", "txn type", "debit credit", "credit debit", "d c", "dr cr indicator"},
    "balance": {"balance", "closing balance", "running balance", "available balance", "balance amount", "bal",
                "book balance"},
}
IGNORE = {"s no", "sl no", "sr no", "serial no", "serial", "sno", "branch", "branch code", "branch name"}

BLANKS = {"", "-", "--"}
INDICATORS = {"dr": "debit", "d": "debit", "debit": "debit", "cr": "credit", "c": "credit", "credit": "credit"}
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), 1)}
DATE_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
DATE_NUM = re.compile(r"^(\d{1,2})([-/.])(\d{1,2})\2(\d{2}|\d{4})$")
DATE_DMON = re.compile(r"^(\d{1,2})[-/ ]([A-Za-z]{3,9})[-/ ,]+(\d{2}|\d{4})$")
DATE_MOND = re.compile(r"^([A-Za-z]{3,9})[-/ ](\d{1,2}),?[-/ ]+(\d{2}|\d{4})$")
TIME = re.compile(r"\s+\d{1,2}:\d{2}(:\d{2})?(\s*[ap]m)?$", re.I)
OPENING = re.compile(r"\b(opening\s+bal(ance)?|balance\s+b/?f|b/f|brought\s+forward)\b", re.I)
CLOSING = re.compile(r"\b(closing\s+bal(ance)?|balance\s+c/?f|c/f|carried\s+forward)\b", re.I)
TOTAL = re.compile(r"^\s*(grand\s+)?(transaction\s+)?totals?\b", re.I)
PAGE = re.compile(r"^\s*page\s+\d+(\s+of\s+\d+)?\s*$", re.I)


def norm(header: str) -> str:
    h = header.lower().replace("₹", " ")
    h = re.sub(r"\(\s*(inr|rs\.?)\s*\)", " ", h)
    h = re.sub(r"[^a-z0-9]+", " ", h)
    return " ".join(t for t in h.split() if t not in ("inr", "rs"))


def token_field(n: str):
    """Fallback when no exact synonym matches: one telling word."""
    t = set(n.split())
    if t & {"date", "dt"}:
        return "value_date" if t & {"value", "val"} else "date"
    if t & {"balance", "bal"}:
        return "balance"
    if t & {"narration", "description", "particulars", "remarks", "remark", "details", "detail"}:
        return "narration"
    if {"dr", "cr"} <= t or {"debit", "credit"} <= t:
        return "drcr"
    if t & {"withdrawal", "withdrawals", "debit", "debits"}:
        return "debit"
    if t & {"deposit", "deposits", "credit", "credits"}:
        return "credit"
    if t & {"ref", "reference", "utr", "chq", "cheque", "instrument"}:
        return "ref"
    if t & {"amount", "amt"}:
        return "amount"
    return None


def header_field(header: str):
    n = norm(header)
    if not n:
        return None, None
    if n in IGNORE:
        return "ignore", "exact"
    for f, names in SYNONYMS.items():
        if n in names:
            return f, "exact"
    f = token_field(n)
    return (f, "token") if f else (None, None)


# ---- values -------------------------------------------------------------------------------------------------------
def date_style(s: str):
    s = TIME.sub("", s.strip())
    if DATE_ISO.match(s):
        return ("iso",)
    m = DATE_NUM.match(s)
    if m:
        return ("num", int(m.group(1)), int(m.group(3)))
    m = DATE_DMON.match(s)
    if m and m.group(2)[:3].lower() in MONTHS:
        return ("dmon",)
    m = DATE_MOND.match(s)
    if m and m.group(1)[:3].lower() in MONTHS:
        return ("mond",)
    return None


def _year(y: str) -> int:
    return 2000 + int(y) if len(y) == 2 else int(y)


def parse_date(s: str, order: str):
    s = TIME.sub("", s.strip())
    try:
        if m := DATE_ISO.match(s):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m := DATE_NUM.match(s):
            a, b, y = int(m.group(1)), int(m.group(3)), _year(m.group(4))
            if order == "dmy":
                return date(y, b, a)
            if order == "mdy":
                return date(y, a, b)
            return None
        if (m := DATE_DMON.match(s)) and m.group(2)[:3].lower() in MONTHS:
            return date(_year(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
        if (m := DATE_MOND.match(s)) and m.group(1)[:3].lower() in MONTHS:
            return date(_year(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    except ValueError:
        return None
    return None


@dataclass
class Amount:
    minor: int
    neg: bool
    sfx: str | None  # "dr" / "cr" written after the number


def _number(t: str, decimal: str):
    if decimal == ".":
        m = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3}|\d+)(?:\.(\d{1,2}))?", t)
    else:
        m = re.fullmatch(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?", t)
    if not m:
        return None
    if m.group(2) is None and re.fullmatch(r"\d+", t) and (len(t) > 7 or (len(t) > 1 and t[0] == "0")):
        return None  # a 12-digit UTR or a zero-padded cheque number is not an amount
    return int(re.sub(r"\D", "", m.group(1))) * 100 + int((m.group(2) or "").ljust(2, "0"))


def parse_amount(s: str, decimal: str = "."):
    """'1,00,000.00' / '(1,234.50)' / '1,234.50-' / '₹ 500 Cr' -> Amount; None if it isn't one."""
    t = s.strip().replace(" ", " ")
    if t in BLANKS:
        return None
    sfx = None
    if m := re.search(r"\s*(dr|cr)\.?$", t, re.I):
        sfx, t = m.group(1).lower(), t[:m.start()].strip()
    neg = False
    if t.startswith("(") and t.endswith(")"):
        neg, t = True, t[1:-1].strip()
    if t.endswith("-"):
        neg, t = True, t[:-1].strip()
    if t.startswith(("-", "+")):
        neg, t = neg or t[0] == "-", t[1:].strip()
    t = re.sub(r"^(₹|rs\.?|inr)\s*", "", t, flags=re.I)
    if t.startswith("-"):
        neg, t = True, t[1:].strip()
    n = _number(t, decimal)
    return None if n is None else Amount(n, neg, sfx)


def is_amount(s: str) -> bool:
    return parse_amount(s, ".") is not None or parse_amount(s, ",") is not None


def is_blank(s: str) -> bool:
    return s.strip() in BLANKS


def is_ref(s: str) -> bool:
    s = s.strip()
    return (bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/\-_.]{5,34}", s)) and sum(c.isdigit() for c in s) >= 4
            and date_style(s) is None and not is_amount(s))


# ---- reading ------------------------------------------------------------------------------------------------------
def decode(data: bytes):
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8"), "utf-8-sig", None
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16", None
    try:
        return data.decode("utf-8"), "utf-8", None
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252", "not valid UTF-8; read as Windows-1252, check names"


def read_rows(text: str, delimiter: str) -> list:
    """[(line number, [cells])], cells stripped. Line numbers are the file's, 1-based."""
    out, reader = [], csv.reader(io.StringIO(text), delimiter=delimiter)
    start = 1
    for row in reader:
        out.append((start, [c.strip() for c in row]))
        start = reader.line_num + 1
    return out


def sniff_delimiter(text: str) -> str:
    best, best_score = ",", -1
    for d in (",", ";", "\t", "|"):
        widths = [len(r) for _, r in read_rows(text, d) if any(r)]
        wide = [w for w in widths if w >= 3]
        if not wide:
            continue
        mode = max(set(wide), key=wide.count)
        score = wide.count(mode) * mode
        if score > best_score:
            best, best_score = d, score
    return best


# ---- the mapping --------------------------------------------------------------------------------------------------
@dataclass
class Txn:
    line: int
    date: date
    narration: str
    ref: str
    debit: int
    credit: int
    balance: int | None = None


@dataclass
class Parsed:
    txns: list = field(default_factory=list)
    skipped: list = field(default_factory=list)       # [{"line", "why"}]
    unrecognised: list = field(default_factory=list)  # lines that are neither data nor known junk
    opening: tuple | None = None   # (line, minor)
    closing: tuple | None = None
    totals: dict = field(default_factory=dict)        # {"debit": (line, minor), "credit": (line, minor)}


def col_index(headers: list, ref):
    """A mapping names a column by its header text, or '#N' (1-based) when the header is blank or repeated."""
    if ref is None:
        return None
    if isinstance(ref, str) and ref.startswith("#") and ref[1:].isdigit():
        return int(ref[1:]) - 1
    hits = [j for j, h in enumerate(headers) if h == ref]
    if len(hits) != 1:
        raise ValueError(f"column {ref!r} is not exactly one header in the file")
    return hits[0]


def col_ref(headers: list, j: int) -> str:
    h = headers[j] if j < len(headers) else ""
    return h if h and headers.count(h) == 1 else f"#{j + 1}"


def _cell(row, j):
    return row[j] if j is not None and j < len(row) else ""


def _last_amount(row, decimal):
    for c in reversed(row):
        if c and (a := parse_amount(c, decimal)) is not None:
            return -a.minor if (a.neg or a.sfx == "dr") else a.minor
    found = re.findall(r"[\d,.]*\d[.,]\d{2}(?:\s*(?:dr|cr))?", " ".join(row), re.I)  # "Opening Balance: 5,000.00 Cr"
    for f in reversed(found):
        if (a := parse_amount(f, decimal)) is not None:
            return -a.minor if (a.neg or a.sfx == "dr") else a.minor
    return None


def classify(line_rows: list, header_line: int, headers: list):
    """Lines that are never data, whatever the mapping: preamble, blanks, repeated headers, page markers and the
    balance/total rows (kept: they become validation evidence)."""
    junk, rest = {}, []
    nh = [norm(h) for h in headers]
    for ln, row in line_rows:
        text = " ".join(c for c in row if c)
        first = next((c for c in row if c), "")
        if ln < header_line:
            junk[ln] = "preamble"
        elif ln == header_line:
            junk[ln] = "header"
        elif not text:
            junk[ln] = "blank"
        elif [norm(c) for c in row[:len(nh)]] == nh:
            junk[ln] = "repeated header"
        elif PAGE.match(text):
            junk[ln] = "page marker"
        elif OPENING.search(text):
            junk[ln] = "opening balance"
        elif CLOSING.search(text):
            junk[ln] = "closing balance"
        elif TOTAL.match(first):
            junk[ln] = "totals"
        else:
            rest.append((ln, row))
    return junk, rest


def parse(line_rows: list, m: dict) -> Parsed:
    """Apply a mapping (proposed or human-edited) to the file's rows. No inference happens here."""
    headers = m["_headers"]
    cols = {f: col_index(headers, m["columns"].get(f)) for f in FIELDS}
    amt, dec = m["amounts"], m["amounts"].get("decimal") or "."
    out = Parsed()
    junk, rest = classify(line_rows, m["header_line"], headers)
    by_line = dict(line_rows)
    for ln, why in sorted(junk.items()):
        out.skipped.append({"line": ln, "why": why})
        row = by_line[ln]
        if why == "opening balance" and (v := _last_amount(row, dec)) is not None:
            out.opening = (ln, v)
        elif why == "closing balance" and (v := _last_amount(row, dec)) is not None:
            out.closing = (ln, v)
        elif why == "totals":
            text = " ".join(row).lower()
            if amt.get("layout") == "debit_credit" and cols["debit"] is not None and cols["credit"] is not None \
                    and (d := parse_amount(_cell(row, cols["debit"]), dec)) and \
                    (c := parse_amount(_cell(row, cols["credit"]), dec)):
                out.totals = {"debit": (ln, d.minor), "credit": (ln, c.minor)}
            elif (v := _last_amount(row, dec)) is not None:
                if re.search(r"debit|withdraw", text):
                    out.totals["debit"] = (ln, abs(v))
                elif re.search(r"credit|deposit", text):
                    out.totals["credit"] = (ln, abs(v))
        elif why == "preamble":
            text = " ".join(row)
            if OPENING.search(text) and (v := _last_amount(row, dec)) is not None:
                out.opening = (ln, v)
            elif CLOSING.search(text) and (v := _last_amount(row, dec)) is not None:
                out.closing = (ln, v)
    for ln, row in rest:
        d = parse_date(_cell(row, cols["date"]), m.get("date_order")) if cols["date"] is not None else None
        if d is None:
            out.unrecognised.append(ln)
            continue
        dr_cr = _amounts(row, cols, amt, dec)
        if dr_cr is None:
            out.unrecognised.append(ln)
            continue
        bal = None
        if cols["balance"] is not None and (b := parse_amount(_cell(row, cols["balance"]), dec)) is not None:
            bal = -b.minor if (b.neg or b.sfx == "dr") else b.minor
        out.txns.append(Txn(ln, d, _cell(row, cols["narration"]), _cell(row, cols["ref"]), dr_cr[0], dr_cr[1], bal))
    return out


def _amounts(row, cols, amt, dec):
    """(debit, credit) in minor units for one row under a layout, or None."""
    layout = amt.get("layout")
    if layout == "debit_credit":
        d, c = parse_amount(_cell(row, cols["debit"]), dec), parse_amount(_cell(row, cols["credit"]), dec)
        if (d is None and not is_blank(_cell(row, cols["debit"]))) or \
                (c is None and not is_blank(_cell(row, cols["credit"]))):
            return None
        return (d.minor if d else 0), (c.minor if c else 0)
    a = parse_amount(_cell(row, cols["amount"]), dec)
    if a is None:
        return None
    if layout == "suffix":
        side = {"dr": "debit", "cr": "credit"}.get(a.sfx)
    elif layout == "indicator":
        side = INDICATORS.get(_cell(row, cols["drcr"]).lower().strip(". "))
    elif layout == "signed" and amt.get("credit_sign") in (1, -1):
        positive = not a.neg
        side = "credit" if positive == (amt["credit_sign"] == 1) else "debit"
    else:
        return None
    if side is None:
        return None
    return (a.minor, 0) if side == "debit" else (0, a.minor)


# ---- evidence -----------------------------------------------------------------------------------------------------
def continuity(txns: list, direction=None):
    """Does each printed balance equal the previous printed balance plus the rows in between? Rows with no balance
    (some banks print one per day) carry their amounts forward to the next printed balance.
    -> (share of checks that agree or None if fewer than two balances, direction, failing lines, number of checks)"""
    def walk(seq):
        bad, checks, last, acc = [], 0, None, 0
        for t in seq:
            acc += t.credit - t.debit
            if t.balance is None:
                continue
            if last is not None:
                checks += 1
                if last + acc != t.balance:
                    bad.append(t.line)
            last, acc = t.balance, 0
        return bad, checks
    runs = {"oldest_first": walk(txns), "newest_first": walk(list(reversed(txns)))}
    if direction not in runs:
        direction = min(runs, key=lambda k: len(runs[k][0]))
    bad, checks = runs[direction]
    return (1 - len(bad) / checks if checks else None), direction, sorted(bad), checks


def footer_agrees(p: Parsed):
    """None when the file has no totals or opening+closing to check against; else whether this reading agrees."""
    checks = []
    if "credit" in p.totals:
        checks.append(sum(t.credit for t in p.txns) == p.totals["credit"][1])
    if "debit" in p.totals:
        checks.append(sum(t.debit for t in p.txns) == p.totals["debit"][1])
    if p.opening and p.closing:
        checks.append(p.opening[1] + sum(t.credit - t.debit for t in p.txns) == p.closing[1])
    return all(checks) if checks else None


def monotonic(ds: list) -> bool:
    return len(set(ds)) >= 2 and (all(a <= b for a, b in zip(ds, ds[1:])) or all(a >= b for a, b in zip(ds, ds[1:])))


def infer_date_order(values: list):
    """values: [(line, text)]. Returns (order or None, evidence)."""
    styles = [(ln, v, date_style(v)) for ln, v in values]
    kinds = {s[0] for _, _, s in styles if s}
    if not kinds:
        return None, "no dates"
    if kinds == {"iso"}:
        return "ymd", "ISO dates (yyyy-mm-dd)"
    if kinds == {"dmon"}:
        return "dmy", "month written as a word, after the day"
    if kinds == {"mond"}:
        return "mdy", "month written as a word, before the day"
    if kinds != {"num"}:
        return None, f"mixed date styles {sorted(kinds)}"
    day_first = [(ln, v) for ln, v, s in styles if s and s[1] > 12]
    month_first = [(ln, v) for ln, v, s in styles if s and s[2] > 12]
    if day_first and month_first:
        return None, (f"line {day_first[0][0]} ({day_first[0][1]}) reads only as dd/mm but line {month_first[0][0]} "
                      f"({month_first[0][1]}) only as mm/dd")
    if day_first:
        return "dmy", f"line {day_first[0][0]}: {day_first[0][1]} can only be dd/mm"
    if month_first:
        return "mdy", f"line {month_first[0][0]}: {month_first[0][1]} can only be mm/dd"
    dmy = [parse_date(v, "dmy") for _, v, _ in styles]
    mdy = [parse_date(v, "mdy") for _, v, _ in styles]
    ok_d, ok_m = None not in dmy and monotonic(dmy), None not in mdy and monotonic(mdy)
    if ok_d and not ok_m:
        return "dmy", "every day and month is 12 or less; only dd/mm keeps the rows in date order"
    if ok_m and not ok_d:
        return "mdy", "every day and month is 12 or less; only mm/dd keeps the rows in date order"
    return None, "every day and month is 12 or less and both readings keep the rows in order: can't tell dd/mm from mm/dd"


@dataclass
class Col:
    j: int
    header: str
    nonblank: list
    fill: float
    date: float = 0.0
    amount: float = 0.0
    suffix: float = 0.0
    indicator: float = 0.0
    ref: float = 0.0
    text: float = 0.0
    avg_len: float = 0.0
    unique: float = 0.0
    serial: bool = False


def profile(j: int, header: str, rows: list) -> Col:
    vals = [_cell(r, j) for _, r in rows]
    nb = [v for v in vals if not is_blank(v)]
    c = Col(j, header, nb, len(nb) / len(vals) if vals else 0.0)
    if not nb:
        return c
    n = len(nb)
    c.date = sum(date_style(v) is not None for v in nb) / n
    c.amount = sum(is_amount(v) for v in nb) / n
    c.suffix = sum(bool(re.search(r"(dr|cr)\.?$", v, re.I)) and is_amount(v) for v in nb) / n
    c.indicator = sum(v.lower().strip(". ") in INDICATORS for v in nb) / n
    c.ref = sum(is_ref(v) for v in nb) / n
    c.text = sum(sum(ch.isalpha() for ch in v) >= 3 for v in nb) / n
    c.avg_len = sum(len(v) for v in nb) / n
    c.unique = len(set(nb)) / n
    if all(re.fullmatch(r"\d{1,5}", v) for v in nb):
        ints = [int(v) for v in nb]
        c.serial = len(ints) > 2 and all(b - a in (1, -1) for a, b in zip(ints, ints[1:]))
    return c


def compatible(f: str, c: Col) -> bool:
    if not c.nonblank:
        return f in ("ref", "debit", "credit")  # an all-blank cheque or debit column is possible
    if f in ("date", "value_date"):
        return c.date >= 0.9
    if f in AMOUNT_ROLES:
        return c.amount >= 0.9
    if f == "drcr":
        return c.indicator >= 0.95
    if f == "narration":
        return c.text >= 0.6 and c.date < 0.5 and c.amount < 0.5
    if f == "ref":
        return c.date < 0.5 and c.amount < 0.5
    return False


def _decimal(cols: list):
    dot = comma = 0
    for c in cols:
        if c.date >= 0.9:
            continue
        for v in c.nonblank:
            v = re.sub(r"\s*(dr|cr)\.?$|[()\-]", "", v.strip(), flags=re.I).strip()
            dot += bool(re.search(r"\d\.\d{2}$", v))
            comma += bool(re.search(r"\d,\d{2}$", v))
    if comma and not dot:
        return ",", None
    if dot and comma:
        return None, "some amounts end in .dd and some in ,dd: decimal separator unclear"
    return ".", None


def _skeleton(text: str):
    delimiter = sniff_delimiter(text)
    line_rows = read_rows(text, delimiter)
    scored = []
    for ln, row in line_rows[:40]:
        known = {header_field(c)[0] for c in row if c} - {None}
        has_date = any(date_style(c) for c in row)
        scored.append((len(known) if not has_date else 0, -ln, ln, row))
    best = max(scored, default=(0, 0, 0, []))
    if best[0] >= 2:
        return delimiter, line_rows, best[2], best[3], None
    # no recognisable header: the last row before the first dated row with at least 3 cells
    for i, (ln, row) in enumerate(line_rows):
        if any(date_style(c) for c in row) and i > 0 and sum(bool(c) for c in line_rows[i - 1][1]) >= 3:
            return delimiter, line_rows, line_rows[i - 1][0], line_rows[i - 1][1], "no header names recognised"
    return delimiter, line_rows, None, None, "no header row found"


def propose(data: bytes, source: str = "export.csv") -> dict:
    text, encoding, enc_note = decode(data)
    m = {"source": source, "sha256": hashlib.sha256(data).hexdigest(), "status": "needs_review", "encoding": encoding,
         "delimiter": None, "header_line": None,
         "columns": {f: None for f in FIELDS}, "date_order": None, "row_order": None,
         "amounts": {"layout": None, "credit_sign": None, "decimal": None},
         "flags": [], "evidence": [], "skipped": [], "gates": [], "approved_by": None, "approved_at": None,
         "waived": []}

    def flag(code, message, lines=()):
        m["flags"].append({"code": code, "message": message, "lines": sorted(set(lines))})

    if enc_note:
        flag("encoding", enc_note)
    delimiter, line_rows, header_line, headers, note = _skeleton(text)
    m["delimiter"] = delimiter
    if header_line is None:
        flag("no_header", note)
        return m
    if note:
        flag("no_header_names", note + f"; line {header_line} taken as the header, columns judged by their values")
    m["header_line"], m["_headers"] = header_line, headers
    junk, rest = classify(line_rows, header_line, headers)
    data_rows = [(ln, r) for ln, r in rest if any(date_style(c) for c in r)]
    if len(data_rows) < 3:
        flag("too_few_rows", f"only {len(data_rows)} dated rows under the header on line {header_line}")
        return m
    width = max(len(headers), max(len(r) for _, r in data_rows))
    cols = [profile(j, headers[j] if j < len(headers) else "", data_rows) for j in range(width)]
    decimal, dec_note = _decimal(cols)
    m["amounts"]["decimal"] = decimal
    if dec_note:
        flag("decimal", dec_note)

    # 1. headers, checked against values
    assigned, source_of = {}, {}
    claims = {}
    for c in cols:
        f, how = header_field(c.header)
        if f == "ignore":
            continue
        if f and not compatible(f, c):
            flag("header_type_conflict", f"column {c.header!r} is named like {f} but its values don't look like one")
            continue
        if f:
            claims.setdefault(f, []).append((c.j, how))
    for f, js in claims.items():
        exact = [j for j, how in js if how == "exact"]
        if len(js) == 1:
            j = js[0][0]
        elif len(exact) == 1:
            j = exact[0]  # an exact synonym beats a one-word guess ("Txn Date" over "Effective Date")
        else:
            flag("duplicate_field", f"{len(js)} columns could be {f}: " + ", ".join(repr(headers[j]) for j, _ in js))
            continue
        assigned[f], source_of[f] = j, "header"
    free = lambda: [c for c in cols if c.j not in assigned.values() and c.nonblank and not c.serial  # noqa: E731
                    and header_field(c.header)[0] != "ignore"]

    # 2. values fill what headers didn't
    if "date" not in assigned:
        ds = [c for c in free() if c.date >= 0.9 and c.fill >= 0.9]
        if len(ds) == 1:
            assigned["date"], source_of["date"] = ds[0].j, "values"
        elif len(ds) > 1:
            flag("two_date_columns", "two unlabelled date columns: can't tell the transaction date from the value "
                                     "date: " + ", ".join(repr(c.header) for c in ds))
    if "date" in assigned and "value_date" not in assigned:
        ds = [c for c in free() if c.date >= 0.9]
        if len(ds) == 1:  # a second date column beside a known transaction date is the value date
            assigned["value_date"], source_of["value_date"] = ds[0].j, "values"
        elif len(ds) > 1:
            flag("extra_date_columns", "more than one other date column: " + ", ".join(repr(c.header) for c in ds))
    if "narration" not in assigned:
        ts = sorted((c for c in free() if compatible("narration", c) and c.avg_len >= 10),
                    key=lambda c: -c.avg_len)
        if ts and (len(ts) == 1 or ts[0].avg_len >= 1.6 * ts[1].avg_len):
            assigned["narration"], source_of["narration"] = ts[0].j, "values"
        elif ts:
            flag("narration_unclear", "several text columns could be the narration: "
                 + ", ".join(repr(c.header) for c in ts[:3]))
    if "ref" not in assigned:
        rs = [c for c in free() if c.ref >= 0.8 and c.unique >= 0.9 and c.fill >= 0.5]
        if len(rs) == 1:
            assigned["ref"], source_of["ref"] = rs[0].j, "values"
        elif len(rs) > 1:
            flag("ref_unclear", "several columns look like references: " + ", ".join(repr(c.header) for c in rs))
    if "drcr" not in assigned:
        ind = [c for c in free() if c.indicator >= 0.95]
        if len(ind) == 1:
            assigned["drcr"], source_of["drcr"] = ind[0].j, "values"
    for f in ("date", "narration"):
        if f not in assigned and not any(x["code"] in ("two_date_columns", "narration_unclear") for x in m["flags"]):
            flag(f"{f}_unmapped", f"no column found for {f}")
    if "ref" not in assigned and not any(x["code"] == "ref_unclear" for x in m["flags"]):
        flag("no_ref_column", "no reference/UTR column: the import key becomes date + amount + narration, which "
                              "can't tell two identical payments on one day apart")

    if "ref" in assigned:
        sci = [ln for ln, r in data_rows if re.fullmatch(r"\d(\.\d+)?E\+\d+", _cell(r, assigned["ref"]), re.I)]
        if sci:
            flag("ref_mangled", "references look like spreadsheet scientific notation (6.12346E+11): the digits are "
                                "lost; export the file again with that column as text", sci)

    # 3. dates
    if "date" in assigned:
        vals = [(ln, _cell(r, assigned["date"])) for ln, r in data_rows if date_style(_cell(r, assigned["date"]))]
        order, why = infer_date_order(vals)
        m["date_order"] = order
        (m["evidence"].append(f"date order {order}: {why}") if order else flag("date_order", why))

    # 4. amounts: every reading the columns allow, judged by the running balance and the footer
    for f in list(assigned):
        m["columns"][f] = col_ref(headers, assigned[f])
    _amount_layout(m, cols, assigned, source_of, headers, line_rows, flag)

    # 5. the rows under the chosen mapping, and the gates
    if m["date_order"] and m["amounts"]["layout"] and "date" in assigned:
        p = parse(line_rows, m)
        m["skipped"] = p.skipped
        again = [s["line"] for s in p.skipped if s["why"] == "repeated header"]
        if again and not m["columns"]["balance"]:
            flag("repeated_header_unverified", "the header repeats mid-file and there's no balance column to show the "
                 "rows after it are the same account (a page break, or a second account's table?)", again)
        if p.unrecognised:
            flag("unrecognised_rows", f"{len(p.unrecognised)} rows are neither transactions nor known balance/total "
                                      "rows (multi-line narration? a second table?)", p.unrecognised)
        if p.txns:
            ds = [t.date for t in p.txns]
            by_date = ("oldest_first" if all(a <= b for a, b in zip(ds, ds[1:])) else
                       "newest_first" if all(a >= b for a, b in zip(ds, ds[1:])) else None)
            _, by_bal, _, _ = continuity(p.txns)
            m["row_order"] = by_date or by_bal
        m["gates"] = gates(p, m["row_order"])
    if not m["flags"] and m["gates"] and all(g["ok"] for g in m["gates"]):
        m["status"] = "ready"
    return m


def _amount_layout(m, cols, assigned, source_of, headers, line_rows, flag):
    pool = [c for c in cols if c.amount >= 0.9 and not c.serial and header_field(c.header)[0] != "ignore"
            and c.j not in [assigned.get(f) for f in ("date", "value_date", "narration", "ref", "drcr")]]
    fixed = {f: assigned[f] for f in AMOUNT_ROLES if f in assigned}
    unknown = [c.j for c in pool if c.j not in fixed.values()]
    for c in cols:  # all-blank debit/credit columns named by header (an account with no debits) are still fixed
        if not c.nonblank and header_field(c.header)[0] in ("debit", "credit") and c.j not in fixed.values():
            fixed[header_field(c.header)[0]] = c.j
    hyps = []
    for roles in itertools.product((None,) + AMOUNT_ROLES, repeat=len(unknown)):
        r = dict(fixed)
        ok = True
        for j, role in zip(unknown, roles):
            if role is None:
                continue
            if role in r:
                ok = False
                break
            r[role] = j
        if not ok:
            continue
        variants = [r]
        if source_of.get("debit") == "header" and source_of.get("credit") == "header":
            variants.append({**r, "debit": r["credit"], "credit": r["debit"]})  # headers, checked by the balance
        for rv in variants:
            for layout, sign in _layouts(rv, assigned, cols):
                hyps.append((rv, layout, sign))
    scored = []
    if "date" not in assigned:
        return
    # amounts don't depend on how dates are read: an undecided date order gets a provisional one, for this step only
    provisional = m["date_order"] or next(
        (o for o in ("dmy", "mdy") if parse(line_rows, {**m, "date_order": o, "amounts": {
            **m["amounts"], "layout": "signed", "credit_sign": 1}}).txns), "dmy")
    for rv, layout, sign in hyps:
        mm = {**m, "date_order": provisional,
              "columns": {**m["columns"], **{f: None for f in AMOUNT_ROLES},
                          **{f: col_ref(headers, j) for f, j in rv.items()}},
              "amounts": {**m["amounts"], "layout": layout, "credit_sign": sign}}
        p = parse(line_rows, mm)
        if not p.txns or len(p.unrecognised) > max(2, len(p.txns) // 10):
            continue
        if layout == "debit_credit" and sum(bool(t.debit) and bool(t.credit) for t in p.txns) > len(p.txns) * 0.05:
            continue
        cont = None
        if "balance" in rv:
            share, _, bad, checks = continuity(p.txns)
            cont = bool(checks) and len(bad) <= max(1, checks // 10) and share
        foot = footer_agrees(p)
        headers_agree = all(source_of.get(f) != "header" or assigned[f] == j for f, j in rv.items())
        scored.append({"roles": rv, "layout": layout, "sign": sign, "cont": cont, "foot": foot,
                       "headers_agree": headers_agree, "unused": len(unknown) - sum(1 for _ in rv if _ not in fixed)})
    if not scored:
        flag("amounts", "no reading of the amount columns parses the rows")
        return
    # evidence: a running balance that moves by exactly each row's amount (at most one row in ten off: the gates
    # report those), or totals that add up
    with_bal = [s for s in scored if s["cont"]]
    if with_bal:
        best = max(s["cont"] for s in with_bal)
        top = [s for s in with_bal if s["cont"] == best]
        top = [s for s in top if s["foot"] is not False] or top
        if len(top) > 1:
            fewest = min(s["unused"] for s in top)
            top = [s for s in top if s["unused"] == fewest]
        if len(top) == 1:
            s = top[0]
            if not s["headers_agree"]:
                flag("balance_contradicts_headers", "the running balance only adds up with the debit and credit "
                     "columns swapped from what their headers say")
                return
            _choose(m, s, headers, f"running balance agrees on {best:.0%} of rows")
            return
        flag("amounts_ambiguous", f"{len(top)} readings of the amount columns fit the running balance equally")
        return
    footed = [s for s in scored if s["foot"] is True and s["unused"] == 0]
    if len(footed) == 1:
        _choose(m, footed[0], headers, "the file's own totals/opening/closing rows add up")
        return
    certain = [s for s in scored if s["unused"] == 0 and s["headers_agree"] and s["layout"] != "signed"
               and all(source_of.get(f) == "header" for f in s["roles"]
                       if f in ("debit", "credit", "balance")) and not _swapped_variant(s, source_of, assigned)]
    if len(certain) == 1:
        _choose(m, certain[0], headers, "headers name every amount column" + (
            "; the running balance doesn't confirm it (see the balance gate)" if "balance" in certain[0]["roles"]
            else "; nothing to check them against"))
        return
    if "balance" in fixed:
        flag("balance_breaks", "the balance column doesn't follow from the amounts under any reading")
        return
    if len(unknown) < 2 and any(s["layout"] == "signed" for s in scored):
        flag("sign_unconfirmed", "one signed amount column and no balance or totals to tell whether minus means "
                                 "money out or money in")
    else:
        flag("amounts_ambiguous", "can't tell which amount column is which without a balance or totals")


def _swapped_variant(s, source_of, assigned):
    return s["layout"] == "debit_credit" and s["roles"].get("debit") != assigned.get("debit")


def _layouts(r: dict, assigned: dict, cols: list):
    if {"debit", "credit"} <= r.keys() and "amount" not in r:
        yield "debit_credit", None
    elif "amount" in r and not ({"debit", "credit"} & r.keys()):
        if "drcr" in assigned:
            yield "indicator", None
        elif cols[r["amount"]].suffix >= 0.9:
            yield "suffix", None
        else:
            yield "signed", 1
            yield "signed", -1


def _choose(m, s, headers, why):
    for f in AMOUNT_ROLES:
        m["columns"][f] = col_ref(headers, s["roles"][f]) if f in s["roles"] else None
    m["amounts"]["layout"], m["amounts"]["credit_sign"] = s["layout"], s["sign"]
    m["evidence"].append(f"amounts {s['layout']}" + (f" (credit sign {s['sign']:+d})" if s["sign"] else "")
                         + f": {why}")


# ---- gates --------------------------------------------------------------------------------------------------------
def gates(p: Parsed, row_order) -> list:
    out = []
    if any(t.balance is not None for t in p.txns):
        _, direction, bad, checks = continuity(p.txns, row_order)
        chron = p.txns if direction == "oldest_first" else list(reversed(p.txns))
        if p.opening:
            acc = p.opening[1]
            for t in chron:
                acc += t.credit - t.debit
                if t.balance is not None:
                    checks += 1
                    if acc != t.balance:
                        bad.append(t.line)
                    break
        if p.closing:
            last = max((k for k, t in enumerate(chron) if t.balance is not None))
            checks += 1
            if chron[last].balance + sum(t.credit - t.debit for t in chron[last + 1:]) != p.closing[1]:
                bad.append(p.closing[0])
        bad = sorted(set(bad))
        out.append({"gate": "balance_continuity", "ok": bool(checks) and not bad, "lines": bad,
                    "message": "fewer than two balances in the file: continuity can't be checked" if not checks else
                    f"every printed balance follows from the rows before it ({checks} checks)" if not bad else
                    f"balance doesn't follow from the rows before it on {len(bad)} line(s)"})
    seen, dupes = {}, []
    for t in p.txns:
        k = (t.date, t.ref, t.debit, t.credit, t.narration, t.balance)
        if k in seen:
            dupes += [seen[k], t.line]
        seen.setdefault(k, t.line)
    refs = {}
    for t in p.txns:
        if t.ref:
            refs.setdefault(t.ref, []).append(t)
    reused = [x.line for ts in refs.values() if len({(x.date, x.debit, x.credit) for x in ts}) > 1 for x in ts]
    bad = sorted(set(dupes + reused))
    out.append({"gate": "duplicates", "ok": not bad, "lines": bad,
                "message": "no repeated rows or reused references" if not bad else
                f"{len(set(dupes))} identical rows, {len(set(reused))} rows reusing a reference for another amount"})
    if p.totals or (p.opening and p.closing):
        bad, msgs = [], []
        for side in ("credit", "debit"):
            if side in p.totals:
                got = sum(getattr(t, side) for t in p.txns)
                if got != p.totals[side][1]:
                    bad.append(p.totals[side][0])
                    msgs.append(f"{side}s add up to {got / 100:.2f}, the file says {p.totals[side][1] / 100:.2f}")
        if p.opening and p.closing:
            net = p.opening[1] + sum(t.credit - t.debit for t in p.txns)
            if net != p.closing[1]:
                bad.append(p.closing[0])
                msgs.append(f"opening + rows = {net / 100:.2f}, closing says {p.closing[1] / 100:.2f}")
        out.append({"gate": "footer_totals", "ok": not bad, "lines": sorted(set(bad)),
                    "message": "; ".join(msgs) or "totals in the file agree with its rows"})
    return out


# ---- the proposal file: a small YAML subset, so the core stays dependency-free ------------------------------------
def _scalar(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def dump_yaml(obj: dict, indent: int = 0) -> str:
    out, pad = [], " " * indent
    for k, v in obj.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and v:
            out.append(f"{pad}{k}:")
            out.append(dump_yaml(v, indent + 2))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            out.append(f"{pad}{k}:")
            for item in v:
                body = dump_yaml(item, indent + 4).split("\n")
                out.append(f"{pad}  - " + body[0].lstrip())
                out.extend(body[1:])
        else:
            out.append(f"{pad}{k}: {_scalar(v)}")
    return "\n".join(out)


def load_yaml(text: str) -> dict:
    lines = [(len(ln) - len(ln.lstrip(" ")), ln.strip()) for ln in text.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]

    def value(s):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s  # a person typed an unquoted string

    def block(i, indent):
        if lines[i][1].startswith("- "):
            items = []
            while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
                lines[i] = (indent + 2, lines[i][1][2:])
                item, i = block(i, indent + 2)
                items.append(item)
            return items, i
        d = {}
        while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
            k, _, rest = lines[i][1].partition(":")
            rest = rest.strip()
            if rest:
                d[k.strip()], i = value(rest), i + 1
            elif i + 1 < len(lines) and lines[i + 1][0] > indent:
                d[k.strip()], i = block(i + 1, lines[i + 1][0])
            elif i + 1 < len(lines) and lines[i + 1][0] == indent and lines[i + 1][1].startswith("- "):
                d[k.strip()], i = block(i + 1, indent)
            else:
                d[k.strip()], i = None, i + 1
        return d, i

    return block(0, lines[0][0])[0] if lines else {}


HEAD = """# reconcile onboarding proposal for {source}
# status {status}: {nflags} flag(s), gates {gates}.
# Check every column below against the file. Fix anything flagged (a null means the evidence didn't decide it and a
# person must), then approve:
#   reconcile onboard {source} --approve <this file> --by <your name>
"""


def write_proposal(m: dict, path: Path) -> None:
    gates_ = ", ".join(f"{g['gate']} {'ok' if g['ok'] else 'FAILED'}" for g in m["gates"]) or "not run"
    path.write_text(HEAD.format(source=m["source"], status=m["status"], nflags=len(m["flags"]), gates=gates_)
                    + dump_yaml(m) + "\n", encoding="utf-8")


# ---- approval: re-check everything, then write reconcile's statement format --------------------------------------
class NotApproved(Exception):
    pass


def approve(data: bytes, m: dict, by: str, waive=(), source: str | None = None):
    """Returns (canonical statement CSV text, updated mapping). Raises NotApproved with every reason."""
    reasons = []
    if not by or not by.strip():
        reasons.append("--by is required: approvals are recorded against a person")
    if hashlib.sha256(data).hexdigest() != m.get("sha256"):
        reasons.append("the file changed since this mapping was proposed; propose again")
    text, _, _ = decode(data)
    line_rows = read_rows(text, m.get("delimiter") or ",")
    headers = dict(line_rows).get(m.get("header_line"))
    if headers is None:
        reasons.append("header_line doesn't point at a line of the file")
    cols, amt = m.get("columns") or {}, m.get("amounts") or {}
    need = ["date", "narration"] + {"debit_credit": ["debit", "credit"], "signed": ["amount"],
                                    "indicator": ["amount", "drcr"], "suffix": ["amount"]}.get(amt.get("layout"), [])
    reasons += [f"columns.{f} is null" for f in need if not cols.get(f)]
    if amt.get("layout") not in LAYOUTS:
        reasons.append(f"amounts.layout must be one of {', '.join(LAYOUTS)}")
    if amt.get("layout") == "signed" and amt.get("credit_sign") not in (1, -1):
        reasons.append("amounts.credit_sign must be 1 (plus = money in) or -1 for a signed amount column")
    if m.get("date_order") not in ("dmy", "mdy", "ymd"):
        reasons.append("date_order must be dmy, mdy or ymd")
    if reasons:
        raise NotApproved(reasons)
    mm = {**m, "_headers": headers}
    try:
        p = parse(line_rows, mm)
    except ValueError as e:
        raise NotApproved([str(e)])
    if not p.txns:
        raise NotApproved(["no transactions parse under this mapping"])
    if p.unrecognised:
        reasons.append(f"lines {p.unrecognised[:10]} parse as neither transactions nor balance/total rows")
    ds = [t.date for t in p.txns]
    order = ("oldest_first" if all(a <= b for a, b in zip(ds, ds[1:])) else
             "newest_first" if all(a >= b for a, b in zip(ds, ds[1:])) else m.get("row_order"))
    g = gates(p, order)
    for x in g:
        if not x["ok"] and x["gate"] not in waive:
            reasons.append(f"gate {x['gate']} failed on lines {x['lines']}: {x['message']} (fix the file, or "
                           f"--waive {x['gate']} if you checked those lines)")
    if reasons:
        raise NotApproved(reasons)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Txn Date", "Ref No", "Narration", "Credit"])
    seen = {}
    for t in p.txns:
        if not t.credit:
            continue  # reconcile matches money in; debits stay in the source file
        ref = t.ref
        if not ref:
            k = f"{t.date}|{t.credit}|{t.narration}"
            seen[k] = seen.get(k, 0) + 1
            ref = "NOREF-" + hashlib.sha1(f"{k}|{seen[k]}".encode()).hexdigest()[:12]
        w.writerow([t.date.strftime("%d/%m/%Y"), ref, t.narration, f"{t.credit // 100}.{t.credit % 100:02d}"])
    out = {k: v for k, v in m.items() if not k.startswith("_")}
    out.update(status="approved", approved_by=by.strip(), gates=g, waived=list(waive),
               approved_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return buf.getvalue(), out
