import pytest
from httpx import AsyncClient
from app.telemetry import measure_time, metrics_collector


def test_metrics_collector():
    metrics_collector.record_call(status="completed")
    metrics_collector.record_call(status="failed")
    metrics_collector.record_unsupported_query()
    metrics_collector.record_latency("agent_execution", 150.0)
    metrics_collector.record_latency("agent_execution", 200.0)

    summary = metrics_collector.get_summary()
    assert summary["total_calls"] >= 2
    assert summary["failed_calls"] >= 1
    assert summary["latencies"]["agent_execution"]["avg_ms"] > 0


def test_measure_time():
    with measure_time("full_answer"):
        _ = 1 + 1
    summary = metrics_collector.get_summary()
    assert summary["latencies"]["full_answer"]["samples"] >= 1


@pytest.mark.asyncio
async def test_metrics_dashboard_api(client: AsyncClient):
    res = await client.get("/api/v1/metrics/dashboard")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert "latencies" in data["data"]
