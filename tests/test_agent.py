import json
import os
from datetime import date

import pytest

from reconcile import synth
from reconcile.agent import (OldestFirst, Reply, Result, Scripted, ToolCall, LowMemory, check_memory, investigate,
                             run_queue, validate)
from reconcile.evals import grade, labels
from reconcile.ledger import Ledger
from reconcile.matcher import Book, Invoice, Line

D = date(2026, 11, 10)


def book(*invs):
    invoices = {i.id: i for i in invs}
    payers = {"".join(c for c in i.customer.lower() if c.isalnum()): i.customer for i in invs}
    return Book(invoices, {i.id: i.amount for i in invs}, {date(2026, 10, 1): 8400}, payers)


def inv(id_, amount, customer="Kaveri Textiles", currency="INR", issued=date(2026, 10, 5)):
    return Invoice(id_, customer, currency, amount, issued)


def call(name, **args):
    return Reply("", [ToolCall(f"c{name}", name, json.dumps(args))], prompt_tokens=100, completion_tokens=20)


def propose(*allocs, confidence=0.95, tds=None):
    a = {"allocations": [{"invoice_id": i, "amount": amt} for i, amt in allocs], "confidence": confidence,
         "rationale": "test"}
    if tds:
        a["tds"] = tds
    return call("propose_allocation", **a)


LINE = Line("U1", D, 5000000, "IMPS/1/KAVERI TEX PVT LTD")


# ---- validation --------------------------------------------------------------------------------------------------
def test_validate_accepts_a_clean_allocation():
    assert validate(book(inv("INV-1001", 5000000)), LINE, [("INV-1001", 5000000)], 0) == []


@pytest.mark.parametrize("allocs, tds_, expect", [
    ([("INV-9999", 5000000)], 0, "does not exist"),
    ([("INV-1001", 7000000)], 0, "more than its open"),
    ([("INV-1001", 4000000)], 0, "but the credit is"),
    ([("INV-1001", 2500000), ("INV-1001", 2500000)], 0, "appears twice"),
    ([("INV-1002", 5000000)], 0, "after the money arrived"),
    ([("INV-1003", 5000000)], 0, "USD invoice"),
    ([("INV-1001", 5100000)], 100000, "is not 1%, 2%, 10%"),
    ([("INV-1001", -1)], 0, "must be positive"),
])
def test_validate_refuses(allocs, tds_, expect):
    b = book(inv("INV-1001", 6000000), inv("INV-1002", 5000000, issued=date(2026, 12, 5)),
             inv("INV-1003", 60000, currency="USD"))
    assert any(expect in e for e in validate(b, LINE, allocs, tds_))


def test_validate_accepts_tds():
    # 50,000 settled by 49,000 received + 1,000 (2 %) withheld
    assert validate(book(inv("INV-1001", 5000000)), Line("U", D, 4900000, "x"), [("INV-1001", 5000000)], 100000) == []


# ---- the loop ----------------------------------------------------------------------------------------------------
def test_search_then_propose():
    p = Scripted([call("list_customers"), call("search_invoices", customer="Kaveri", amount="50000.00"),
                  propose(("INV-1001", "50000.00"))])
    r = investigate(p, book(inv("INV-1001", 5000000), inv("INV-1002", 7000000)), LINE, "no payer", {})
    assert r.outcome == "proposed" and r.allocations == [("INV-1001", 5000000)]
    assert (r.steps, r.prompt_tokens, r.completion_tokens) == (3, 300, 60)
    assert "INV-1001" in r.transcript[1]["result"] and "INV-1002" not in r.transcript[1]["result"]


def test_invalid_proposal_is_bounced_back_and_counted():
    p = Scripted([propose(("INV-1001", "40000.00")), call("flag_for_human", reason="cannot make it add up")])
    r = investigate(p, book(inv("INV-1001", 5000000)), LINE, "", {})
    assert r.outcome == "flagged" and r.invalid_proposals == 1 and r.allocations == []
    assert "rejected" in r.transcript[0]["result"]


def test_low_confidence_is_only_a_hint():
    r = investigate(Scripted([propose(("INV-1001", "50000.00"), confidence=0.5)]), book(inv("INV-1001", 5000000)),
                    LINE, "", {})
    assert r.outcome == "low_confidence" and r.allocations


def test_malformed_arguments_do_not_crash_the_loop():
    bad = Reply("", [ToolCall("x", "search_invoices", "{not json")])
    r = investigate(Scripted([bad, call("flag_for_human", reason="r")]), book(inv("INV-1001", 1)), LINE, "", {})
    assert r.outcome == "flagged" and "could not parse" in r.transcript[0]["result"]


def test_text_instead_of_a_tool_call_is_no_decision():
    r = investigate(Scripted([Reply("It is probably INV-1001.", [])]), book(inv("INV-1001", 1)), LINE, "", {})
    assert r.outcome == "no_decision"


def test_step_limit():
    r = investigate(Scripted([call("list_customers")] * 20), book(inv("INV-1001", 1)), LINE, "", {}, max_steps=3)
    assert r.outcome == "max_steps" and r.steps == 3


def test_provider_error_is_recorded_not_raised():
    class Broken:
        name = "broken"

        def chat(self, *_):
            raise ConnectionError("endpoint down")
    r = investigate(Broken(), book(inv("INV-1001", 1)), LINE, "", {})
    assert r.outcome == "error" and "endpoint down" in r.rationale


def test_memory_guard():
    pytest.importorskip("psutil")
    with pytest.raises(LowMemory):
        check_memory(10 ** 6)


# ---- proposals, approval, ledger ---------------------------------------------------------------------------------
@pytest.fixture
def led(tmp_path, db_url):
    data = tmp_path / "data"
    synth.write(data, seed=1, n_invoices=200)
    led = Ledger(db_url)
    led.import_rates(data / "fx_rates.csv")
    led.import_invoices(data / "invoices.csv")
    for st in sorted(data.glob("statement_*.csv")):
        led.import_statement(st)
    led.reconcile()
    return data, led


def oracle(data, led):
    """A scripted 'model' that proposes the label for each queue item, in queue order."""
    truth = labels(data)
    replies = []
    for line, _ in led.review_items():
        allocs = truth[line.utr][1]
        replies.append(propose(*[(i, f"{a // 100}.{a % 100:02d}") for i, a in allocs]) if allocs
                       else call("flag_for_human", reason="unknown payer"))
    return Scripted(replies, name="oracle")


def test_proposals_move_no_money_until_approved(led):
    data, led = led
    before = led.balances()
    run_queue(led, oracle(data, led))
    assert led.balances() == before
    assert led.con.execute("SELECT COUNT(*) FROM proposals WHERE status = 'proposed'").fetchone()[0] > 0
    assert led.con.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0] == len(led.review_items())


def test_approval_posts_out_of_suspense_once(led):
    data, led = led
    run_queue(led, oracle(data, led))
    utr, = led.con.execute("SELECT utr FROM proposals WHERE status = 'proposed' LIMIT 1").fetchone()
    amount, = led.con.execute("SELECT amount FROM bank_lines WHERE utr = ?", (utr,)).fetchone()
    suspense = led.balances()["suspense"]
    assert led.approve(utr, by="tester")
    assert led.balances()["suspense"] == suspense + amount
    assert not led.approve(utr, by="tester")
    assert led.unbalanced_entries() == [] and led.verify_audit()
    assert utr not in {l.utr for l, _ in led.review_items()}


def test_approval_rechecks_against_the_current_books(led):
    data, led = led
    run_queue(led, oracle(data, led))
    utr, allocs = led.con.execute("SELECT utr, allocations FROM proposals WHERE status = 'proposed' LIMIT 1").fetchone()
    inv_id = json.loads(allocs)[0][0]
    # someone settles that invoice by hand in the meantime
    open_ = led.book().open[inv_id]
    led.post("manual:1", D, "manual", "", [("bank", open_), (f"ar:{led.book().invoices[inv_id].customer}", -open_)],
             [(inv_id, open_)])
    with pytest.raises(ValueError, match="more than its open"):
        led.approve(utr, by="tester")



@pytest.mark.skipif(bool(os.environ.get("RECONCILE_TEST_PG")), reason="SQLite write lock; Postgres uses BOOKS_LOCK")
def test_approval_check_and_post_are_one_transaction(led, db_url, monkeypatch):
    """A second writer settling the same invoice while approve() validates must not slip in between the check and the
    write: before the fix both posted, and the invoice was settled twice."""
    import sqlite3

    import reconcile.agent as agent

    data, led = led
    run_queue(led, oracle(data, led))
    utr, allocs = led.con.execute("SELECT utr, allocations FROM proposals WHERE status = 'proposed' LIMIT 1").fetchone()
    inv_id = json.loads(allocs)[0][0]
    other = Ledger(db_url)
    other.con.raw.execute("PRAGMA busy_timeout = 100")
    real_validate, blocked = agent.validate, []

    def validate_while_someone_settles(book, line, allocations, tds):
        open_ = other.book().open[inv_id]
        try:
            with other.con:
                other.post("manual:race", D, "manual", "", [("bank", open_),
                           (f"ar:{other.book().invoices[inv_id].customer}", -open_)], [(inv_id, open_)])
        except sqlite3.OperationalError:  # "database is locked": approve() holds the write lock
            blocked.append(True)
        return real_validate(book, line, allocations, tds)

    monkeypatch.setattr(agent, "validate", validate_while_someone_settles)
    led.approve(utr, by="tester")
    assert led.book().open[inv_id] >= 0, "invoice settled more than once"
    assert blocked == [True]
    other.close()

# ---- evals -------------------------------------------------------------------------------------------------------
def test_grading():
    t = [("INV-1001", 100)]
    assert grade(t, Result("proposed", [("INV-1001", 100)])) == "correct"
    assert grade(t, Result("proposed", [("INV-1002", 100)])) == "wrong"
    assert grade(t, Result("flagged")) == "flagged"
    assert grade([], Result("flagged")) == "correct"
    assert grade([], Result("proposed", [("INV-1001", 100)])) == "wrong"
    assert grade(t, Result("no_decision")) == "failed"


def test_oldest_first_baseline():
    b = book(inv("INV-1001", 100, issued=date(2026, 9, 5)), inv("INV-1002", 100, issued=date(2026, 10, 5)))
    r = OldestFirst().decide(b, Line("U", D, 100, "UPI/kaveritextil@okaxis/payment"))
    assert r.allocations == [("INV-1001", 100)]


def test_eval_report_ignores_the_onboarding_rows_in_the_same_folder(tmp_path, monkeypatch):
    # The onboarding eval writes onboard_*.jsonl next to the review-queue results; its rows have no "model".
    # eval-report crashed on them (KeyError) until this was fixed; CI ran the eval in an empty folder and missed it.
    import json
    from reconcile import evals
    monkeypatch.setattr(evals, "ROOT", tmp_path)  # report() also writes ROOT/RESULTS.md: keep it in tmp
    monkeypatch.setattr(evals, "RESULTS", tmp_path)
    (tmp_path / "onboard_baseline_rules.jsonl").write_text(json.dumps({"fields": {}, "gates_failed": []}) + "\n")
    (tmp_path / "baseline_rules-only.jsonl").write_text(json.dumps(
        {"model": "baseline:rules-only", "set": "dev", "seed": 1, "utr": "U1", "kind": "alias", "grade": "flagged",
         "outcome": "flagged", "prompt_tokens": 0, "completion_tokens": 0, "latency_s": 0.0, "cost_usd": 0.0,
         "invalid_proposals": 0, "steps": 0, "confidence": 0.0}) + "\n")
    assert "baseline:rules-only" in evals.report()


def test_finish_nudge_asks_once_for_a_tool_call_after_a_text_answer():
    text = Reply("Kaveri has two open invoices of this amount, so this is ambiguous.", [])
    # without the nudge a text answer ends the item undecided
    assert investigate(Scripted([text]), book(inv("INV-1001", 1)), LINE, "", {}).outcome == "no_decision"
    # with it, the model is asked once more and can still flag
    r = investigate(Scripted([text, call("flag_for_human", reason="two invoices fit")]), book(inv("INV-1001", 1)),
                    LINE, "", {}, nudge=True)
    assert r.outcome == "flagged" and r.nudged
    # only once: a second text answer ends it
    r = investigate(Scripted([text, text, call("flag_for_human", reason="x")]), book(inv("INV-1001", 1)), LINE, "", {},
                    nudge=True)
    assert r.outcome == "no_decision" and r.nudged


def test_payer_evidence_needs_the_customer_or_the_invoice_number_in_the_narration():
    from reconcile.agent import payer_evidence
    assert payer_evidence("NEFT/N123/KAVERI TEX PVT LTD", "INV-1001", "Kaveri Textiles")         # alias
    assert payer_evidence("UPI/kaveritextil@okaxis/payment", "INV-1001", "Kaveri Textiles")      # UPI handle
    assert payer_evidence("UPI/ravi.k@okicici/BILL NO 1023", "INV-1023", "Asha Traders")         # invoice number
    assert not payer_evidence("NEFT/N596411093/SUNRISE AGENCIES/PAYMENT", "INV-1120", "Narmada Papers")
    assert not payer_evidence("NEFT/N1/SUNRISE TRADERS/PAYMENT", "INV-1", "Asha Traders")        # generic word only
    assert not payer_evidence("NEFT/N10234/X/PAYMENT", "INV-1023", "Asha Traders")               # digits inside a UTR


def test_payer_check_refuses_a_proposal_for_a_customer_the_narration_never_names():
    line = Line("U9", date(2026, 11, 1), 5000000, "NEFT/N1/SUNRISE AGENCIES/PAYMENT")
    proposal = propose(("INV-1001", "50000.00"))
    r = investigate(Scripted([proposal, call("flag_for_human", reason="payer unknown")]), book(inv("INV-1001", 5000000)),
                    line, "", {}, payer_check=True)
    assert r.outcome == "flagged" and r.payer_refusals == [[("INV-1001", 5000000)]]
    # without the check the same proposal goes through
    r = investigate(Scripted([proposal]), book(inv("INV-1001", 5000000)), line, "", {})
    assert r.outcome == "proposed"


def test_named_months_reads_the_billing_months_in_a_narration():
    from reconcile.agent import named_months
    assert named_months("NEFT/N1/SAHYADRI PHARMA/RETAINER SEP") == [(9, None)]
    assert named_months("NEFT/N1/ASHA TRADERS/SEP 26 RETAINER FEE") == [(9, 2026)]
    assert named_months("NEFT/N1/GODAVARI AGRO/RETAINER SEP+NOV 26") == [(9, None), (11, 2026)]
    assert named_months("fees for September 2026") == [(9, 2026)]
    assert named_months("UPI/ravi.k@okicici/RENT SEPT-OCT") == [(9, None), (10, None)]
    assert named_months("NEFT/N1/DECCAN HARDWARE/MARKET PAYMENT") == []                       # not a month
    assert named_months("UPI/malabarspice@okaxis/payment") == []


def test_period_check_refuses_an_invoice_for_another_month_than_the_narration_names():
    sep, oct_ = inv("INV-1168", 5000000, issued=date(2026, 9, 5)), inv("INV-1167", 5000000, issued=date(2026, 10, 5))
    line = Line("U9", D, 5000000, "NEFT/N1/KAVERI TEXTILES/RETAINER SEP 26")
    proposal = propose(("INV-1167", "50000.00"))
    r = investigate(Scripted([proposal, propose(("INV-1168", "50000.00"))]), book(sep, oct_), line, "", {},
                    period_check=True)
    assert r.period_refusals == [[("INV-1167", 5000000)]]
    assert "SEP 2026" in r.transcript[0]["result"] and "INV-1168" in r.transcript[0]["result"]
    assert r.outcome == "proposed" and r.allocations == [("INV-1168", 5000000)]
    # without the check the same proposal goes through
    r = investigate(Scripted([proposal]), book(sep, oct_), line, "", {})
    assert r.outcome == "proposed" and r.allocations == [("INV-1167", 5000000)]


def test_period_check_without_a_month_wants_the_oldest_of_equal_open_invoices():
    from reconcile.agent import validate
    b = book(inv("INV-1203", 5000000, issued=date(2026, 9, 5)), inv("INV-1201", 5000000, issued=date(2026, 10, 5)))
    line = Line("U9", D, 5000000, "UPI/kaveritextil@okaxis/payment")
    assert validate(b, line, [("INV-1201", 5000000)], 0, period_check=True)
    assert not validate(b, line, [("INV-1203", 5000000)], 0, period_check=True)
    assert not validate(b, line, [("INV-1201", 5000000)], 0)
    # the invoice's own number in the narration beats both rules
    line = Line("U9", D, 5000000, "NEFT/N1/KAVERI TEXTILES/INV-1201 SEP")
    assert not validate(b, line, [("INV-1201", 5000000)], 0, period_check=True)
