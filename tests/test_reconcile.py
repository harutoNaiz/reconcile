from datetime import date

import pytest

from reconcile import synth
from reconcile.ledger import Ledger, Unbalanced
from reconcile.matcher import Book, Invoice, Line, match, near
from reconcile.money import convert, fmt, tds, to_minor
from reconcile.score import score

D = date(2026, 11, 1)


# ---- money -------------------------------------------------------------------------------------------------------
def test_to_minor_parses_bank_formats():
    assert to_minor("1,23,456.50") == 12345650
    assert to_minor("500") == 50000
    assert to_minor("0.05") == 5
    with pytest.raises(ValueError):
        to_minor("1.005")


def test_fmt_uses_indian_grouping():
    assert fmt(12345650) == "1,23,456.50"
    assert fmt(12345650, indian=False) == "123,456.50"
    assert fmt(-99) == "-0.99"


def test_tds_rounds_to_whole_rupees():
    assert tds(12345650, 2) == 246900  # 2469.13 -> 2469
    assert tds(10000000, 10) == 1000000


def test_convert_usd_to_inr():
    assert convert(100, 8400) == 8400  # $1 at 84.00
    assert convert(12345, 8350) == 1030808  # $123.45 at 83.50 = 10308.075 -> half up


# ---- matcher -----------------------------------------------------------------------------------------------------
def make_book(*invs):
    invoices = {i.id: i for i in invs}
    payers = {"".join(c for c in i.customer.lower() if c.isalnum()): i.customer for i in invs}
    return Book(invoices, {i.id: i.amount for i in invs}, {date(2026, 10, 1): 8400}, payers)


def inv(id_, amount, customer="Asha Traders", currency="INR", issued=date(2026, 10, 5)):
    return Invoice(id_, customer, currency, amount, issued)


def line(amount, narration, d=D):
    return Line("U1", d, amount, narration)


def test_near_accepts_one_swap_or_substitution():
    assert near("1001", "1010") and near("1001", "1002")
    assert not near("1001", "1001") and not near("1001", "1100") and not near("1001", "10011")


@pytest.mark.parametrize("narr", ["NEFT/N1/ASHA TRADERS/INV-1001", "inv 1001", "INV1001 thanks", "INV/1001"])
def test_reference_in_any_common_format(narr):
    d = match(line(50000, narr), make_book(inv("INV-1001", 50000)))
    assert (d.rule, d.allocations) == ("exact", [("INV-1001", 50000)])


def test_typo_matches_only_when_the_neighbour_is_settled_exactly():
    book = make_book(inv("INV-1001", 50000))
    assert match(line(50000, "INV-1010"), book).allocations == [("INV-1001", 50000)]
    assert match(line(40000, "INV-1010"), book).rule == "unmatched"


def test_typo_with_two_candidates_goes_to_review():
    d = match(line(50000, "INV-1011"), make_book(inv("INV-1001", 50000), inv("INV-1021", 50000)))
    assert d.rule == "unmatched" and "could be any" in d.evidence


def test_part_payment_that_fully_pays_a_typo_neighbour_is_ambiguous():
    # INV-1010 exists and is bigger; INV-1001 is exactly this amount. Partial on 1010, or a typo for 1001?
    book = make_book(inv("INV-1001", 30000), inv("INV-1010", 90000))
    assert match(line(30000, "INV-1010"), book).rule == "unmatched"
    assert match(line(20000, "INV-1010"), book).rule == "partial"


def test_overpayment_is_not_absorbed():
    assert match(line(60000, "INV-1001"), make_book(inv("INV-1001", 50000))).rule == "unmatched"


@pytest.mark.parametrize("pct", [1, 2, 10])
def test_tds_short_payment(pct):
    amount = 12345650
    d = match(line(amount - tds(amount, pct), "INV-1001 LESS TDS"), make_book(inv("INV-1001", amount)))
    assert d.rule == "tds" and d.allocations == [("INV-1001", amount)] and d.tds == tds(amount, pct)


def test_fx_within_tolerance_only():
    book = make_book(inv("INV-1001", 10000, "Harbor Pike Inc", "USD"))  # $100 at 84.00 = 8400.00
    assert match(line(838000, "SWIFT/INV-1001"), book).rule == "fx"  # 0.24 % short: bank charges
    assert match(line(800000, "SWIFT/INV-1001"), book).rule == "unmatched"  # 4.8 % short


def test_payer_and_amount_without_reference():
    book = make_book(inv("INV-1001", 50000), inv("INV-1002", 70000))
    assert match(line(70000, "UPI/ashatraders@okaxis/payment"), book).allocations == [("INV-1002", 70000)]


def test_bundle_unique_vs_ambiguous():
    book = make_book(inv("INV-1001", 10000), inv("INV-1002", 20000), inv("INV-1003", 5000))
    d = match(line(30000, "IMPS/1/ASHA TRADERS"), book)
    assert d.rule == "bundle" and d.allocations == [("INV-1001", 10000), ("INV-1002", 20000)]
    # 10000 + 20000 and 15000 + 15000 both make 30000: no way to tell, so a human decides
    book = make_book(inv("INV-1001", 10000), inv("INV-1002", 20000), inv("INV-1003", 15000), inv("INV-1004", 15000))
    assert match(line(30000, "IMPS/1/ASHA TRADERS"), book).rule == "unmatched"


def test_single_beats_bundle_only_when_unique():
    book = make_book(inv("INV-1001", 10000), inv("INV-1002", 20000), inv("INV-1003", 30000))
    assert match(line(30000, "IMPS/1/ASHA TRADERS"), book).allocations == [("INV-1003", 30000)]


def test_same_amount_twice_goes_to_review():
    book = make_book(inv("INV-1001", 10000), inv("INV-1002", 10000))
    assert match(line(10000, "UPI/ashatraders@okaxis/payment"), book).rule == "unmatched"


def test_invoice_issued_after_the_credit_is_not_a_candidate():
    book = make_book(inv("INV-1001", 10000, issued=date(2026, 12, 1)))
    assert match(line(10000, "UPI/ashatraders@okaxis/payment"), book).rule == "unmatched"


def test_unknown_payer():
    assert match(line(10000, "NEFT/N1/SUNRISE AGENCIES/ADVANCE"), make_book(inv("INV-1001", 10000))).rule == "unmatched"


# ---- ledger ------------------------------------------------------------------------------------------------------
@pytest.fixture
def run(tmp_path):
    data = tmp_path / "data"
    synth.write(data, seed=3, n_invoices=120)
    led = Ledger(tmp_path / "ledger.db")
    led.import_rates(data / "fx_rates.csv")
    led.import_invoices(data / "invoices.csv")
    for st in sorted(data.glob("statement_*.csv")):
        led.import_statement(st)
    led.reconcile()
    return data, led


def test_every_entry_balances_and_audit_verifies(run):
    _, led = run
    assert led.unbalanced_entries() == []
    assert sum(led.balances().values()) == 0
    assert led.verify_audit()


def test_overlapping_statements_post_each_credit_once(run):
    data, led = run
    s = score(data, led)
    assert s["duplicates_seen"] > 0 and s["bank_matches_statement"]


def test_rerun_is_a_no_op(run):
    data, led = run
    before = led.con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    for st in sorted(data.glob("statement_*.csv")):
        assert led.import_statement(st)[0] == 0
    assert led.import_invoices(data / "invoices.csv") == 0
    assert led.reconcile() == {}
    assert led.con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == before


def test_receivables_equal_what_is_still_open(run):
    _, led = run
    book = led.book()
    for cust in {i.customer for i in book.invoices.values() if i.currency == "INR"}:
        open_ = sum(book.open[i] for i, v in book.invoices.items() if v.customer == cust)
        assert led.balances()[f"ar:{cust}"] == open_


def test_every_review_item_sits_in_suspense(run):
    _, led = run
    queued = led.con.execute("SELECT COALESCE(SUM(b.amount), 0) FROM review_queue JOIN bank_lines b USING (utr)"
                             ).fetchone()[0]
    assert -led.balances().get("suspense", 0) == queued


def test_tampering_breaks_the_audit_chain(run):
    _, led = run
    led.con.execute("UPDATE audit SET data = '{}' WHERE seq = 3")
    assert not led.verify_audit()


def test_unbalanced_entry_is_refused(tmp_path):
    led = Ledger(tmp_path / "l.db")
    with pytest.raises(Unbalanced):
        led.post("x", D, "manual", "", [("bank", 100), ("suspense", -99)])
    assert led.con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


def test_rules_never_post_to_the_wrong_invoice(run):
    data, led = run
    assert score(data, led)["total"]["wrong"] == 0
