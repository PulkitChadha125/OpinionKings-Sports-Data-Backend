"""Regression tests for unbounded in-memory growth."""

from app.api.vendors import _kind
from app.services.latency import LatencyTracker
from app.services.live_hub import LiveHub


def test_live_hub_snapshots_are_lru_capped():
    hub = LiveHub(max_snapshots=100)
    for i in range(10_000):
        hub.publish(f"fixture:id{i}", {"type": "odds", "payload": {"x": i}})
    assert len(hub.latest) == 100
    assert "fixture:id9999" in hub.latest and "fixture:id0" not in hub.latest
    hub.forget("fixture:id9999")
    assert "fixture:id9999" not in hub.latest


def test_live_hub_unsubscribe_cleans_topic():
    hub = LiveHub()
    q = hub.subscribe("fixture:a")
    hub.unsubscribe("fixture:a", q)
    hub.unsubscribe("fixture:a", q)  # twice is harmless
    assert hub.subscriber_count == 0 and "fixture:a" not in hub._subs


def test_latency_pending_is_bounded_without_drain():
    t = LatencyTracker(window=500)
    for _ in range(20_000):  # BACKGROUND_JOBS_ENABLED=false: nothing ever calls drain()
        t.record("oddspapi", "rest:fixtures", 100.0)
    assert len(t._pending[("oddspapi", "rest:fixtures")]) == 500
    assert t.drain()[0]["count"] == 500


def test_passthrough_latency_key_uses_first_segment_only():
    assert _kind("fixtures/odds") == _kind("fixtures/live") == "passthrough:fixtures"
    assert _kind("") == "passthrough:root"
