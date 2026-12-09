"""The two demo exports in examples/ keep the outcomes docs/DEMO_SCRIPT.md shows on screen."""
import importlib.util
from pathlib import Path

import pytest

from reconcile import onboard as O

EX = Path(__file__).resolve().parents[1] / "examples"


def _load_maker():
    spec = importlib.util.spec_from_file_location("make_examples", EX / "make_examples.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_examples_are_what_the_generator_makes_and_name_no_real_bank():
    mk = _load_maker()
    for name, seed in mk.DEMOS.items():
        data = (EX / name).read_bytes()
        assert data == mk.build(seed), f"{name} drifted from seed {seed}: run python examples/make_examples.py"
        assert not any(code.encode() in data for code in mk.FICTIONAL), name


def test_ready_example_maps_cleanly_and_approves():
    data = (EX / "onboard_ready.csv").read_bytes()
    m = O.propose(data, "onboard_ready.csv")
    assert m["status"] == "ready" and m["flags"] == []
    assert m["columns"]["credit"] == "Credit Amount" and m["columns"]["debit"] == "Outflow"
    assert m["date_order"] == "dmy" and m["amounts"]["layout"] == "debit_credit" and m["header_line"] == 6
    assert all(g["ok"] for g in m["gates"]) and {g["gate"] for g in m["gates"]} >= {"balance_continuity", "duplicates"}
    text, done = O.approve(data, m, "asha")
    assert done["status"] == "approved" and len(text.splitlines()) - 1 == 16


def test_flagged_example_fails_balance_continuity_at_line_19():
    data = (EX / "onboard_flagged.csv").read_bytes()
    m = O.propose(data, "onboard_flagged.csv")
    assert m["status"] == "needs_review"
    g = {x["gate"]: x for x in m["gates"]}
    assert not g["balance_continuity"]["ok"] and g["balance_continuity"]["lines"] == [19, 20]
    assert g["duplicates"]["ok"] and g["footer_totals"]["ok"]
    with pytest.raises(O.NotApproved, match=r"balance_continuity failed on lines \[19, 20\]"):
        O.approve(data, m, "asha")
    assert O.approve(data, m, "asha", waive=["balance_continuity"])[1]["waived"] == ["balance_continuity"]
