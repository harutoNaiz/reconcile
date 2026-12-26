"""OpenTelemetry spans when the SDK is installed, no-ops when it is not (the core stays dependency-free).

One span per reconciliation run with a child per bank credit (utr, rule), one per webhook (event type, outcome).
Export goes to OTLP when OTEL_EXPORTER_OTLP_ENDPOINT is set (Jaeger, Grafana Tempo, Langfuse...), to stdout when
RECONCILE_TRACE_CONSOLE=1.
The agent adds `agent.propose` per queue item, `chat <model>` per model call and `execute_tool <name>` per tool call
(GenAI semantic-convention attribute names). Attributes carry sizes and counts, never prompt or tool-result text. The run's trace id is stored with the run, so /runs links to the trace.
"""
import os
from contextlib import contextmanager

try:
    from opentelemetry import trace
except ImportError:  # pragma: no cover
    trace = None

_configured = False


def setup(exporter=None):
    """Install a tracer provider once. `exporter` is for tests (an in-memory exporter)."""
    global _configured
    if trace is None or _configured:
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
    provider = TracerProvider(resource=Resource.create({"service.name": "reconcile"}))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        except ImportError:
            pass
    if os.environ.get("RECONCILE_TRACE_CONSOLE") == "1":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    _configured = True


@contextmanager
def span(name: str, **attrs):
    if trace is None:
        yield None
        return
    with trace.get_tracer("reconcile").start_as_current_span(
            name, attributes={k: v for k, v in attrs.items() if v is not None}) as s:
        yield s


def set_attrs(s, **attrs):
    """Set attributes on a span after the fact (token counts arrive with the reply). No-op without the SDK."""
    if s is not None:
        for k, v in attrs.items():
            if v is not None:
                s.set_attribute(k, v)


def current_trace_id():
    if trace is None:
        return None
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
