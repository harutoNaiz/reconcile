"""Agent spans: one agent.propose per credit, a `chat <model>` child per model call, `execute_tool <name>` per tool call.
Attributes carry sizes and counts, never the narration or the model's text. Skipped without the OpenTelemetry SDK."""
import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from reconcile import tracing  # noqa: E402
from reconcile.agent import Reply, Scripted, investigate  # noqa: E402
from test_agent import LINE, book, call, inv, propose  # noqa: E402

SECRET_NARRATION = "IMPS/1/KAVERI TEX PVT LTD"


@pytest.fixture
def spans():
    tracing.setup()
    provider = trace.get_tracer_provider()
    if not hasattr(provider, "add_span_processor"):
        pytest.skip("a non-SDK tracer provider is installed")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter


def run(spans, replies):
    investigate(Scripted(replies, name="stub-model"), book(inv("INV-1001", 5000000)), LINE, "two fit", {})
    return {s.name: s for s in spans.get_finished_spans()}, spans.get_finished_spans()


def test_span_tree_for_a_proposal(spans):
    by_name, finished = run(spans, [call("search_invoices", customer="Kaveri"), propose(("INV-1001", "50000.00"))])
    root = by_name["agent.propose"]
    assert root.parent is None and root.attributes["utr"] == "U1"
    assert root.attributes["reconcile.outcome"] == "proposed"
    assert root.attributes["gen_ai.usage.input_tokens"] == 200 and root.attributes["gen_ai.usage.output_tokens"] == 40
    chats = [s for s in finished if s.name == "chat stub-model"]
    tools = [s for s in finished if s.name.startswith("execute_tool")]
    assert len(chats) == 2 and [t.name for t in tools] == ["execute_tool search_invoices",
                                                           "execute_tool propose_allocation"]
    assert all(s.parent.span_id == root.context.span_id for s in chats + tools)
    c = chats[0].attributes
    assert c["gen_ai.operation.name"] == "chat" and c["gen_ai.request.model"] == "stub-model"
    assert c["gen_ai.usage.input_tokens"] == 100 and c["gen_ai.usage.output_tokens"] == 20
    assert c["reconcile.latency_ms"] >= 0 and c["reconcile.tool_calls"] == 1
    t = tools[0].attributes
    assert t["gen_ai.operation.name"] == "execute_tool" and t["gen_ai.tool.name"] == "search_invoices"
    assert t["reconcile.result_bytes"] > 0 and t["reconcile.rejected"] is False


def test_flagged_and_rejected_outcomes(spans):
    by_name, _ = run(spans, [call("flag_for_human", reason="payer unknown")])
    assert by_name["agent.propose"].attributes["reconcile.outcome"] == "flagged"
    spans.clear()
    # a proposal the validator refuses, then the model gives up without finishing
    by_name, finished = run(spans, [propose(("INV-9999", "50000.00")), Reply("not sure", [])])
    root = by_name["agent.propose"].attributes
    assert root["reconcile.outcome"] == "rejected_by_validator" and root["reconcile.invalid_proposals"] == 1
    assert root["reconcile.validator_check"] == "unknown_invoice"
    assert not any("INV-9999" in str(v) for v in root.values())
    assert [s.attributes["reconcile.rejected"] for s in finished if s.name.endswith("propose_allocation")] == [True]


def test_no_prompt_or_result_text_in_attributes(spans):
    _, finished = run(spans, [call("search_invoices", customer="Kaveri"), propose(("INV-1001", "50000.00"))])
    for s in finished:
        for k, v in s.attributes.items():
            assert isinstance(v, (int, float, bool)) or k in {
                "utr", "gen_ai.operation.name", "gen_ai.request.model", "gen_ai.tool.name", "reconcile.outcome",
                "reconcile.result", "reconcile.validator_check"}, (s.name, k)
            assert SECRET_NARRATION not in str(v) and "Kaveri Textiles" not in str(v) and "test" != v


def test_every_validator_message_maps_to_a_code():
    from reconcile.agent import check_code
    samples = {
        "the narration names Mar 2026, but INV-1 bills Feb 2026 (issued 2026-02-01). Open ...": "period_mismatch",
        "the narration names no month and no invoice number, and X has an open invoice": "period_oldest_first",
        "nothing in the bank narration ties this credit to X, the customer of INV-1": "payer_mismatch",
        "no allocations": "no_allocations", "INV-1 does not exist": "unknown_invoice",
        "INV-1 appears twice": "duplicate_invoice", "INV-1 is a USD invoice; only INR invoices can be proposed": "currency",
        "INV-1 was issued on 2026-03-02, after the money arrived on 2026-03-01": "issued_after_credit",
        "INV-1: amount must be positive": "non_positive_amount",
        "INV-1: ₹600.00 is more than its open ₹500.00": "over_open_amount",
        "allocations ₹500.00 minus TDS ₹0.00 = ₹500.00, but the credit is ₹400.00": "sum_mismatch",
        "TDS ₹7.00 is not 2%, 10% of ₹500.00": "tds_rate",
    }
    for msg, code in samples.items():
        assert check_code(msg) == code, msg
    assert check_code("something new") == "other"
