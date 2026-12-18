import time
from contextlib import contextmanager
from typing import Any, Dict, List

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

trace.set_tracer_provider(TracerProvider())
tracer = trace.get_tracer("personal_ai_twin", "1.0.0")

LATENCY_BUCKETS = (
    "incoming_call",
    "speech_to_text",
    "agent_execution",
    "gmail_retrieval",
    "calendar_retrieval",
    "evidence_validation",
    "time_to_first_spoken_response",
)


class MetricsCollector:
    """In-memory call/latency counters for the dashboard."""

    def __init__(self):
        self.call_count = 0
        self.failed_calls = 0
        self.unsupported_queries = 0
        self.latencies: Dict[str, List[float]] = {k: [] for k in LATENCY_BUCKETS}
        self.tokens_consumed = 0
        self.estimated_total_cost_usd = 0.0

    def record_call(self, status: str = "completed") -> None:
        self.call_count += 1
        if status == "failed":
            self.failed_calls += 1

    def record_unsupported_query(self) -> None:
        self.unsupported_queries += 1

    def record_latency(self, name: str, duration_ms: float) -> None:
        if name in self.latencies:
            self.latencies[name].append(duration_ms)

    def record_tokens(self, tokens: int) -> None:
        self.tokens_consumed += tokens
        self.estimated_total_cost_usd += (tokens / 1000.0) * 0.00015

    def get_summary(self) -> Dict[str, Any]:
        def stats(arr: List[float]) -> Dict[str, Any]:
            if not arr:
                return {"avg_ms": 0.0, "p95_ms": 0.0, "samples": 0}
            s = sorted(arr)
            p95 = s[min(int(len(s) * 0.95), len(s) - 1)]
            return {"avg_ms": round(sum(s) / len(s), 2), "p95_ms": round(p95, 2), "samples": len(s)}

        return {
            "total_calls": self.call_count,
            "failed_calls": self.failed_calls,
            "failed_call_rate_pct": round(self.failed_calls / self.call_count * 100, 2) if self.call_count else 0.0,
            "unsupported_response_rate_pct": round(self.unsupported_queries / max(self.call_count, 1) * 100, 2),
            "tokens_consumed": self.tokens_consumed,
            "estimated_cost_usd": round(self.estimated_total_cost_usd, 4),
            "latencies": {name: stats(vals) for name, vals in self.latencies.items()},
        }


metrics_collector = MetricsCollector()


@contextmanager
def trace_span(name: str, attributes: Dict[str, Any] | None = None):
    t0 = time.perf_counter()
    with tracer.start_as_current_span(name) as span:
        for k, v in (attributes or {}).items():
            span.set_attribute(k, str(v))
        try:
            yield span
        finally:
            ms = (time.perf_counter() - t0) * 1000.0
            span.set_attribute("duration_ms", ms)
            metrics_collector.record_latency(name, ms)
