"""Onboarding: hand-made exports for each hard case, the gates, approval, and the eval's zero-silent-wrong rule."""
import pytest

from reconcile import onboard as O
from reconcile import onboard_eval as E
from reconcile import onboard_synth as S
from reconcile.ledger import Ledger


def csv(*lines, bom=False) -> bytes:
    return (b"\xef\xbb\xbf" if bom else b"") + ("\n".join(lines) + "\n").encode("utf-8")


def codes(m):
    return [f["code"] for f in m["flags"]]


CLEAN = csv(
    "Statement of Account",
    "Account Name: ASHA TRADERS",
    "",
    "Txn Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance",
    "02/10/2026,NEFT-HDFCR1234567890-KAVERI TEXTILES,HDFCR1234567890,,\"1,00,000.00\",\"1,50,000.00\"",
    "05/10/2026,ATM WDL CAMP,ATM0000123456,\"2,000.00\",,\"1,48,000.00\"",
    "Page 1 of 2",
    "Txn Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance",
    "14/10/2026,UPI/CR/612345678901/NILGIRI FOODS,612345678901,,500.50,\"1,48,500.50\"",
    "20/10/2026,BANK CHARGES GST,CHG0000000999,118.00,,\"1,48,382.50\"",
    "Total,,,\"2,118.00\",\"1,00,500.50\",",
    "Closing Balance,\"1,48,382.50\"",
    bom=True)


def test_clean_export_is_ready_with_every_junk_line_named():
    m = O.propose(CLEAN, "clean.csv")
    assert m["status"] == "ready", m["flags"]
    assert m["encoding"] == "utf-8-sig" and m["header_line"] == 4
    assert m["columns"]["debit"] == "Withdrawal Amt." and m["columns"]["credit"] == "Deposit Amt."
    assert m["columns"]["balance"] == "Closing Balance" and m["date_order"] == "dmy"
    why = {s["line"]: s["why"] for s in m["skipped"]}
    assert why[7] == "page marker" and why[8] == "repeated header" and why[11] == "totals" and why[12] == "closing balance"
    assert all(g["ok"] for g in m["gates"]) and {g["gate"] for g in m["gates"]} == {
        "balance_continuity", "duplicates", "footer_totals"}


def test_dates_that_read_both_ways_are_flagged_not_guessed():
    m = O.propose(csv("Date,Description,Debit,Credit,Balance",
                      "01/10/2026,A PAYMENT,,100.00,1100.00",
                      "03/10/2026,B PAYMENT,,100.00,1200.00",
                      "07/10/2026,C PAYMENT,50.00,,1150.00"))
    assert m["date_order"] is None and "date_order" in codes(m) and m["status"] == "needs_review"


def test_a_day_above_twelve_decides_and_is_cited():
    m = O.propose(csv("Date,Description,Debit,Credit,Balance",
                      "01/10/2026,A PAYMENT,,100.00,1100.00",
                      "13/10/2026,B PAYMENT,,100.00,1200.00",
                      "15/10/2026,C PAYMENT,50.00,,1150.00"))
    assert m["date_order"] == "dmy" and any("line 3" in e for e in m["evidence"])


UNLABELLED = ["Date,Details,Out,In,Bal",
              "02/10/2026,UPI/CR/612345678901/ASHA TRADERS,,900.00,1900.00",
              "14/10/2026,ATM WDL CAMP,200.00,,1700.00",
              "15/10/2026,NEFT-HDFCR1234567890-KAVERI TEXTILES,,300.00,2000.00",
              "18/10/2026,BANK CHARGES,10.00,,1990.00"]


def test_unlabelled_amount_columns_are_resolved_by_the_running_balance():
    m = O.propose(csv(*UNLABELLED))
    assert m["columns"]["debit"] == "Out" and m["columns"]["credit"] == "In" and m["amounts"]["layout"] == "debit_credit"
    assert any("running balance" in e for e in m["evidence"])


def test_unlabelled_amount_columns_without_a_balance_are_flagged():
    m = O.propose(csv(*[",".join(r.split(",")[:4]) for r in UNLABELLED]))
    assert m["amounts"]["layout"] is None and "amounts_ambiguous" in codes(m)


SIGNED = ["Date,Description,Amount",
          "02/10/2026,UPI/CR/612345678901/ASHA TRADERS,900.00",
          "14/10/2026,ATM WDL CAMP,(200.00)",
          "15/10/2026,NEFT-HDFCR1234567890-KAVERI TEXTILES,300.00"]


def test_a_sign_convention_with_nothing_to_check_it_is_flagged():
    m = O.propose(csv(*SIGNED))
    assert m["amounts"]["credit_sign"] is None and "sign_unconfirmed" in codes(m)


def test_opening_and_closing_rows_confirm_the_sign():
    m = O.propose(csv("Opening Balance,1000.00", *SIGNED, "Closing Balance,2000.00"))
    assert m["amounts"]["layout"] == "signed" and m["amounts"]["credit_sign"] == 1


def test_inverted_sign_is_read_from_the_balance():
    m = O.propose(csv("Date,Description,Amount,Balance",
                      "02/10/2026,UPI/CR/612345678901/ASHA TRADERS,-900.00,1900.00",
                      "14/10/2026,ATM WDL CAMP,200.00,1700.00",
                      "15/10/2026,NEFT-HDFCR1234567890-KAVERI TEXTILES,-300.00,2000.00"))
    assert m["amounts"]["credit_sign"] == -1


def test_semicolons_and_decimal_commas():
    m = O.propose(csv("Datum;Description;Amount;Dr/Cr;Balance",
                      "02.10.2026;UPI/CR/612345678901/ASHA TRADERS;1.900,00;CR;2.900,00",
                      "14.10.2026;ATM WDL CAMP;200,00;DR;2.700,00",
                      "15.10.2026;NEFT-HDFCR1234567890-KAVERI;300,50;CR;3.000,50"))
    assert m["delimiter"] == ";" and m["amounts"]["decimal"] == "," and m["amounts"]["layout"] == "indicator"
    assert m["columns"]["date"] == "Datum" and any("values" in e or "date order" in e for e in m["evidence"])


def test_not_utf8_is_flagged():
    m = O.propose(CLEAN.replace(b"ASHA", "ÄSHA".encode("cp1252"))[3:])
    assert m["encoding"] == "cp1252" and "encoding" in codes(m)


@pytest.mark.parametrize("change,gate,line", [
    (lambda t: t.replace(b"14/10/2026,UPI", b"05/10/2026,ATM WDL CAMP,ATM0000123456,\"2,000.00\",,\"1,48,000.00\"\n"
                                            b"14/10/2026,UPI"), "duplicates", 9),
    (lambda t: t.replace(b"\"1,48,500.50\"", b"\"1,49,500.50\""), "balance_continuity", 9),
    (lambda t: t.replace(b"\"1,00,500.50\",", b"\"1,00,600.50\","), "footer_totals", 11),
])
def test_each_gate_names_the_line(change, gate, line):
    m = O.propose(change(CLEAN))
    g = next(g for g in m["gates"] if g["gate"] == gate)
    assert not g["ok"] and line in g["lines"] and m["status"] == "needs_review"


def test_approval_rechecks_and_writes_reconciles_statement_format(tmp_path, db_url):
    m = O.propose(CLEAN, "clean.csv")
    O.write_proposal(m, tmp_path / "clean.mapping.yaml")
    loaded = O.load_yaml((tmp_path / "clean.mapping.yaml").read_text(encoding="utf-8"))
    assert loaded["columns"] == m["columns"] and loaded["header_line"] == 4
    with pytest.raises(O.NotApproved, match="--by"):
        O.approve(CLEAN, loaded, by="")
    with pytest.raises(O.NotApproved, match="changed"):
        O.approve(CLEAN + b"\n", loaded, by="asha")
    text, done = O.approve(CLEAN, loaded, by="asha")
    assert done["status"] == "approved" and done["approved_by"] == "asha"
    assert text.splitlines() == ["Txn Date,Ref No,Narration,Credit",
                                 "02/10/2026,HDFCR1234567890,NEFT-HDFCR1234567890-KAVERI TEXTILES,100000.00",
                                 "14/10/2026,612345678901,UPI/CR/612345678901/NILGIRI FOODS,500.50"]
    led = Ledger(db_url)
    assert led.import_statement_text("statement_clean.csv", text) == (2, 0)


def test_approval_refuses_nulls_and_failed_gates_unless_waived():
    amb = csv("Date,Description,Debit,Credit,Balance", "01/10/2026,A PAYMENT,,100.00,1100.00",
              "03/10/2026,B PAYMENT,,100.00,1200.00", "07/10/2026,C PAYMENT,50.00,,1150.00")
    m = O.propose(amb)
    with pytest.raises(O.NotApproved, match="date_order"):
        O.approve(amb, m, by="asha")
    m["date_order"] = "dmy"  # the person decided
    assert O.approve(amb, m, by="asha")[1]["status"] == "approved"
    broken = CLEAN.replace(b"\"1,48,500.50\"", b"\"1,49,500.50\"")
    m = O.propose(broken)
    with pytest.raises(O.NotApproved, match="balance_continuity"):
        O.approve(broken, m, by="asha")
    assert O.approve(broken, m, by="asha", waive=["balance_continuity"])[1]["waived"] == ["balance_continuity"]


def test_missing_reference_gets_a_stable_key():
    m = O.propose(csv(*UNLABELLED))
    text, _ = O.approve(csv(*UNLABELLED), m, by="asha")
    refs = [r.split(",")[1] for r in text.splitlines()[1:]]
    assert all(r.startswith("NOREF-") for r in refs) and len(set(refs)) == len(refs) == 2


def test_unseen_header_spellings_are_not_in_the_synonym_table():
    for f, names in S.UNSEEN.items():
        for h in names:
            assert O.norm(h) not in set().union(*O.SYNONYMS.values()), h


def test_generator_is_deterministic():
    assert S.make(5) == S.make(5) and S.make(5)[0] != S.make(6)[0]


def test_no_format_is_silently_wrong(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "RESULTS", tmp_path)
    rows = E.run("baseline:rules")
    assert sum(r["silent_wrong"] for r in rows) == 0
    assert all(r["injected_named"] for r in rows if r["injected"]) and not any(r["false_alarm"] for r in rows)



# ---- found by probing the frozen v1 rules with quirks the generator never makes (FAILURES.md); fixed in v2 ---------
PROBE = ["Date,Narration,UTR No,Debit,Credit,Balance",
         "11/10/2026,UPI/CR/612345678901/ASHA TRADERS,612345678901,,900.00,1900.00",
         "13/10/2026,ATM WDL CAMP,712345678901,200.00,,1700.00",
         "15/10/2026,NEFT-HDFCR1-KAVERI TEXTILES,812345678901,,300.00,2000.00",
         "19/10/2026,BANK CHARGES,912345678901,10.00,,1990.00"]


def test_spreadsheet_mangled_references_are_flagged():
    sci = [r.replace(r.split(",")[2], f"{r.split(',')[2][0]}.12346E+11") if i else r for i, r in enumerate(PROBE)]
    m = O.propose(csv(*sci))
    assert "ref_mangled" in codes(m) and m["status"] == "needs_review"


def test_a_second_table_with_nothing_to_prove_same_account_is_flagged():
    nb = [",".join(r.split(",")[:5]) for r in PROBE]
    m = O.propose(csv(*nb, "", nb[0], "21/10/2026,UPI/CR/111111111111/X,111111111111,,50.00",
                      "22/10/2026,ATM,222222222222,20.00,"))
    assert "repeated_header_unverified" in codes(m) and m["status"] == "needs_review"


DAY_END = ["Date,Narration,UTR No,Amount,Dr/Cr,Balance",
           "11/10/2026,UPI/CR/612345678901/ASHA TRADERS,612345678901,900.00,CR,",
           "11/10/2026,UPI/CR/512345678901/NILGIRI FOODS,512345678901,100.00,CR,2000.00",
           "13/10/2026,ATM WDL CAMP,712345678901,200.00,DR,1800.00",
           "15/10/2026,NEFT-HDFCR1-KAVERI TEXTILES,812345678901,300.00,CR,",
           "19/10/2026,BANK CHARGES,912345678901,10.00,DR,2090.00"]


def test_balances_printed_once_a_day_carry_forward():
    m = O.propose(csv(*DAY_END))
    g = next(g for g in m["gates"] if g["gate"] == "balance_continuity")
    assert g["ok"] and m["status"] == "ready"
    m = O.propose(csv(*DAY_END[:-1], DAY_END[-1].replace("2090.00", "9999.00")))
    g = next(g for g in m["gates"] if g["gate"] == "balance_continuity")
    assert not g["ok"] and g["lines"] == [6]


def test_one_balance_is_not_a_continuity_check():
    rows = [r if i in (0, 3) else r.rsplit(",", 1)[0] + "," for i, r in enumerate(DAY_END)]
    m = O.propose(csv(*rows))
    g = next(g for g in m["gates"] if g["gate"] == "balance_continuity")
    assert not g["ok"] and "can't be checked" in g["message"]

# The rules and the generator, pinned. v1 (77e5d18) was frozen before held-out seeds 101-110 were first scored; v2 (the
# fixes above) before fresh seeds 201-210 were. A new version of the rules needs new seeds it hasn't been scored on.
FROZEN = {"reconcile/onboard.py": "b54ed23785f2d901728bf9b2e3b4978033172b7d29da999152047419b17e97f3",
          "reconcile/onboard_synth.py": "4cf9680796cffdcaf29d3a5b471d32099095ef079dac1f719d7f1416c2ca8427"}


@pytest.mark.parametrize("path", sorted(FROZEN))
def test_rules_and_generator_are_frozen(path):
    import hashlib
    from pathlib import Path
    data = (Path(__file__).resolve().parent.parent / path).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == FROZEN[path]


def test_llm_proposals_face_the_same_gates():
    """The model tier needs a key to run for real; a scripted model checks the plumbing: its columns are used, and a
    swapped debit/credit is caught by the running balance, not trusted."""
    import json as _json
    from reconcile.agent import Reply, Scripted, ToolCall
    good = {"date": "Txn Date", "value_date": None, "narration": "Narration", "ref": "Chq./Ref.No.",
            "debit": "Withdrawal Amt.", "credit": "Deposit Amt.", "amount": None, "drcr": None,
            "balance": "Closing Balance", "date_order": "dmy", "layout": "debit_credit", "credit_sign": None}
    swapped = {**good, "debit": "Deposit Amt.", "credit": "Withdrawal Amt."}
    for args, status in ((good, "ready"), (swapped, "needs_review")):
        model = Scripted([Reply("", [ToolCall("1", "propose_mapping", _json.dumps(args))], 900, 60)], name="scripted")
        m, tokens = E.llm_propose(model, CLEAN, "clean.csv")
        assert m["status"] == status and tokens == (900, 60)
