"""Send scripted agent runs through the real scoring path, to prove it end to end in compose.

usage: python scripts/online_eval_smoke.py --otlp http://localhost:4318 [--runs 12]
A scripted agent and a scripted judge: free, deterministic, no API key. Exits 1 if a run's text
shows up on a span or a verdict is missing.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent.graph import build_graph
from agent.model import Decision, Message, ScriptedModel, ToolCall, ToolSpec
from agent.quality import EVAL_SPAN, QualityMonitor
from agent.telemetry import TENANT
from agent.tools import Tool

CANARY = "canary-7f3a"  # in every question, document and answer; must never reach a span
ANSWERS = [f"300 C {CANARY} [d1]", f"300 C {CANARY} [d9]", f"300 C {CANARY}"]


def agent(answer: str) -> ScriptedModel:
    def policy(messages: list[Message]) -> Decision:
        if any(m["role"] == "tool" for m in messages):
            return Decision(text=answer, input_tokens=100, output_tokens=10)
        call = ToolCall("c1", "search", {"query": CANARY})
        return Decision(tool_calls=(call,), input_tokens=50, output_tokens=10)

    return ScriptedModel(policy)  # type: ignore[arg-type]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--otlp", required=True)
    ap.add_argument("--runs", type=int, default=12)
    a = ap.parse_args()

    seen = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": "pap-agent"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(f"{a.otlp}/v1/traces")))
    provider.add_span_processor(SimpleSpanProcessor(seen))
    trace.set_tracer_provider(provider)
    tr = trace.get_tracer("pap.agent")

    search = Tool(ToolSpec("search", "", {}), lambda _t, _a: f"[d1] the core is 300 C {CANARY}")

    def verdict(m: list[Message]) -> Decision:
        ok = "[d1]\n</answer>" in m[1]["content"]
        return Decision("VERDICT: SUPPORTED" if ok else "VERDICT: UNSUPPORTED")

    judge = ScriptedModel(verdict)  # type: ignore[arg-type]
    quality = QualityMonitor(judge, sample_rate=1.0, tracer=tr)
    for i in range(a.runs):
        graph = build_graph(agent(ANSWERS[i % len(ANSWERS)]), [search], tracer=tr)
        with tr.start_as_current_span("invoke_agent") as span:
            span.set_attribute(TENANT, "smoke")
            out = asyncio.run(graph.ainvoke({"tenant_id": "smoke", "question": f"temp? {CANARY}"}))
            quality.observe(f"smoke-{uuid.uuid4()}", out, span)
    quality.close()
    provider.shutdown()

    spans = seen.get_finished_spans()
    verdicts = sum(s.name == EVAL_SPAN for s in spans)
    leaked = [s.name for s in spans if CANARY in s.to_json()]
    print(f"ONLINE_EVAL_RUNS={a.runs} VERDICTS={verdicts} LEAKED_SPANS={len(leaked)}")
    if leaked or verdicts != a.runs:
        sys.exit(1)


if __name__ == "__main__":
    main()
