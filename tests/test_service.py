import json
import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from reconcile import chaos, gateway  # noqa: E402
from reconcile.ledger import Ledger  # noqa: E402

_ref = {}


def reference(provider):
    if provider not in _ref:
        scenarios, clearing = chaos.GROUPS[provider]
        with chaos.service() as (client, url):
            next(iter(scenarios.values()))(client)
            _ref[provider] = chaos.summary(url, clearing)
    return _ref[provider]


CASES = [(p, n) for p, (sc, _) in chaos.GROUPS.items() for n in sc]


@pytest.mark.parametrize("provider,name", CASES, ids=[f"{p}:{n}" for p, n in CASES])
def test_chaos_scenario_leaves_the_books_as_a_clean_delivery_would(provider, name, db_url):
    scenarios, clearing = chaos.GROUPS[provider]
    with chaos.service(db_url) as (client, url):
        codes = scenarios[name](client)
        s = chaos.summary(url, clearing)
    assert s["balances"] == reference(provider)["balances"]
    assert s["clearing"] == 0 and s["review"] == 0 and s["unbalanced"] == 0 and s["audit_ok"]
    assert all(c in (200, 401, 500) for c in codes)


def test_signature_check():
    body = b'{"event":"payment.captured"}'
    gateway.verify_razorpay(body, gateway.sign(body, "s"), "s")
    for bad in ("", "0" * 64, gateway.sign(body, "other")):
        with pytest.raises(gateway.BadSignature):
            gateway.verify_razorpay(body, bad, "s")


def test_rejected_deliveries_store_nothing(db_url):
    with chaos.service(db_url) as (client, url):
        assert chaos.deliver(client, chaos.P1, signature="f" * 64) == 401
        assert chaos.summary(url)["events"] == 0


def test_unknown_invoice_goes_to_suspense_not_to_a_customer(db_url):
    with chaos.service(db_url) as (client, url):
        assert chaos.deliver(client, ("evt_x", gateway.payment_event("pay_X", 5000, "INV-404"))) == 200
        led = Ledger(url)
        assert led.balances()["suspense"] == -5000 and led.balances()["gateway_clearing"] == 5000
        assert led.con.execute("SELECT status FROM gateway_payments WHERE payment_id = 'pay_X'").fetchone() == (
            "unapplied",)
        led.close()


def test_gateway_overpayment_is_not_applied(db_url):
    with chaos.service(db_url) as (client, url):
        chaos.deliver(client, ("evt_o", gateway.payment_event("pay_O", 100001, "INV-1")))  # INV-1 is 1,000.00
        led = Ledger(url)
        assert led.con.execute("SELECT status, reason FROM gateway_payments").fetchone()[0] == "unapplied"
        led.close()


def test_writes_need_the_admin_token(db_url):
    with chaos.service(db_url) as (client, _):
        assert client.post("/runs").status_code == 401
        assert client.post("/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401
        os.environ.pop("RECONCILE_ADMIN_TOKEN")
        assert client.post("/runs", headers=chaos.auth()).status_code == 503  # unset token: closed, not open
        os.environ["RECONCILE_ADMIN_TOKEN"] = chaos.TOKEN
        assert client.get("/balances").status_code == 200  # reads stay open


def test_webhook_is_off_without_a_secret(db_url):
    with chaos.service(db_url) as (client, _):
        os.environ.pop("RAZORPAY_WEBHOOK_SECRET")
        assert chaos.deliver(client, chaos.P1) == 503
        os.environ["RAZORPAY_WEBHOOK_SECRET"] = chaos.SECRET


def test_runs_endpoint_records_a_trace(db_url):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    exporter = InMemorySpanExporter()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))
    with chaos.service(db_url) as (client, _):
        for e in (chaos.P1, chaos.P2, chaos.S1):
            chaos.deliver(client, e)
        chaos.statement_and_run(client)
        runs = client.get("/runs").json()
        assert runs[0]["counts"] == {"settlement": 1} and runs[0]["trace_id"]
        assert "gateway_clearing" in client.get("/").text
    names = [s.name for s in exporter.get_finished_spans()]
    assert "reconcile.run" in names and "reconcile.line" in names and names.count("webhook.razorpay") == 3
    line = next(s for s in exporter.get_finished_spans() if s.name == "reconcile.line")
    assert line.attributes["rule"] == "settlement"


def test_approve_endpoint(db_url):
    with chaos.service(db_url) as (client, url):
        r = client.post("/proposals/NOPE/approve", json={"by": "tester"}, headers=chaos.auth())
        assert r.status_code == 404


def test_agent_token_can_propose_but_not_approve(db_url, monkeypatch):
    monkeypatch.setenv("RECONCILE_AGENT_TOKEN", "agent-token")
    agent = {"Authorization": "Bearer agent-token"}
    with chaos.service(db_url) as (client, url):
        # a bank credit nobody can place -> review queue
        client.post("/statements", params={"name": "s.csv"}, headers=chaos.auth(),
                    content='Txn Date,Narration,Ref No,Credit\n25/11/2026,IMPS/1/ASHA TRA PVT LTD,UTRX1,"1,000.00"\n')
        client.post("/runs", headers=chaos.auth())
        assert [q["utr"] for q in client.get("/review-queue").json()] == ["UTRX1"]
        assert client.get("/invoices", params={"amount": "1000.00"}).json()["invoices"][0]["invoice_id"] == "INV-1"
        bad = client.post("/review-queue/UTRX1/proposal", headers=agent, json={
            "allocations": [{"invoice_id": "INV-1", "amount": "900.00"}], "confidence": 0.9, "rationale": "x"})
        assert bad.status_code == 422
        assert any("but the credit is" in e for e in bad.json()["detail"]["rejected"])
        assert client.get("/proposals").json() == []  # a rejected proposal is not stored
        ok = client.post("/review-queue/UTRX1/proposal", headers=agent, json={
            "allocations": [{"invoice_id": "INV-1", "amount": "1000.00"}], "confidence": 0.9,
            "rationale": "ASHA TRA PVT LTD is Asha Traders; only open invoice of this amount", "source": "mcp:test"})
        assert ok.status_code == 200 and ok.json()["status"] == "proposed"
        before = client.get("/balances").json()
        assert client.post("/proposals/UTRX1/approve", json={"by": "agent"}, headers=agent).status_code == 401
        assert client.get("/balances").json() == before  # the agent token moved no money
        assert client.post("/proposals/UTRX1/approve", json={"by": "accountant"}, headers=chaos.auth()).status_code == 200
        assert client.get("/review-queue").json() == []
        assert client.post("/review-queue/NOPE/flag", headers=agent, json={"reason": "r"}).status_code == 404


def test_stripe_signature_scheme():
    body, secret, t = b'{"id":"evt_1"}', "whsec_x", 1_800_000_000
    header = gateway.stripe_sign(body, secret, t)
    gateway.verify_stripe(body, header, secret, now=t + 299)
    for bad_header, now in [(header, t + 301), (header, t - 301),                      # outside the window
                            (header.replace(f"t={t}", f"t={t + 1}"), t),                # re-dated: v1 no longer matches
                            ("v1=" + header.split("v1=")[1], t), ("t=abc,v1=00", t), ("", t)]:  # malformed
        with pytest.raises(gateway.BadSignature):
            gateway.verify_stripe(body, bad_header, secret, now=now)
    with pytest.raises(gateway.BadSignature):
        gateway.verify_stripe(body + b" ", header, secret, now=t)                     # body changed


def test_stripe_and_razorpay_event_ids_do_not_collide(db_url):
    """Both gateways use evt_ ids; the same id from each must be two events, not a duplicate."""
    with chaos.service(db_url) as (client, url):
        rzp = ("evt_same", gateway.payment_event("pay_S1", 100000, "INV-1"))
        stp = ("evt_same", gateway.stripe_event("evt_same", "payment_intent.succeeded",
                                                gateway.stripe_payment_intent("pi_S1", 250000, "INV-2")))
        assert chaos.deliver(client, rzp) == 200 and chaos.deliver_stripe(client, stp) == 200
        assert chaos.summary(url)["events"] == 2


def test_stripe_webhook_off_without_secret(db_url):
    with chaos.service(db_url) as (client, url):
        secret = os.environ.pop("STRIPE_WEBHOOK_SECRET")  # service() restores the environment on exit
        try:
            assert chaos.deliver_stripe(client, chaos.SPI1) == 503
        finally:
            os.environ["STRIPE_WEBHOOK_SECRET"] = secret
