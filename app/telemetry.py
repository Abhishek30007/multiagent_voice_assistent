import time
from contextlib import contextmanager
from typing import Any, Dict, List

LATENCY_BUCKETS = ("agent_execution", "full_answer", "last_word_to_answer")


class MetricsCollector:
    """In-memory call/latency counters for the dashboard."""

    def __init__(self):
        self.call_count = 0
        self.failed_calls = 0
        self.unsupported_queries = 0
        self.latencies: Dict[str, List[float]] = {k: [] for k in LATENCY_BUCKETS}

    def record_call(self, status: str = "completed") -> None:
        self.call_count += 1
        if status == "failed":
            self.failed_calls += 1

    def record_unsupported_query(self) -> None:
        self.unsupported_queries += 1

    def record_latency(self, name: str, duration_ms: float) -> None:
        if name in self.latencies:
            self.latencies[name].append(duration_ms)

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
            "latencies": {name: stats(vals) for name, vals in self.latencies.items()},
        }


metrics_collector = MetricsCollector()


@contextmanager
def measure_time(name: str):
    t0 = time.perf_counter()
    try:
        yield
    finally:
        metrics_collector.record_latency(name, (time.perf_counter() - t0) * 1000.0)
