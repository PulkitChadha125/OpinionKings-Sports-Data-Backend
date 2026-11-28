"""Continuity check for the OddsPapi WebSocket feed.

Runs the backend's real consumer (app.services.oddspapi_ws.OddsPapiStream) and reports, every
--every seconds: messages/s per channel, the longest silence, delivery delay (now - vendor ts) and
every disconnect with its close code. Ends with a PASS/FAIL verdict.

Usage:
  python -m scripts.ws_monitor                              # 120 s, filters from .env
  python -m scripts.ws_monitor --seconds 600 --every 30     # 10 minute soak
  python -m scripts.ws_monitor --channels odds --bookmakers kalshi --sport-ids 10
  python -m scripts.ws_monitor --fixture-ids id1000077268380666,id1000009872735934
  python -m scripts.ws_monitor --active-fixtures 50          # stream only N fixtures that have prices

PASS = no disconnects and no silence longer than --max-gap seconds.
"""

import argparse
import asyncio
import logging
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.providers.oddspapi import OddsPapiClient  # noqa: E402
from app.services.latency import LatencyTracker, percentile  # noqa: E402
from app.services.live_hub import LiveHub  # noqa: E402
from app.services.normalize import as_list  # noqa: E402
from app.services.oddspapi_ws import OddsPapiStream  # noqa: E402


class RecordingTracker(LatencyTracker):
    """Captures WebSocket delivery delays per reporting interval."""

    def __init__(self):
        super().__init__()
        self.delays: list[float] = []
        self.errors: list[str] = []

    def record(self, provider, kind, latency_ms, ok=True):
        super().record(provider, kind, latency_ms, ok)
        if kind.startswith("ws:") and kind != "ws:connection" and latency_ms is not None:
            self.delays.append(latency_ms)


class MonitoredStream(OddsPapiStream):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.connects = 0
        self.disconnects: list[tuple[float, str]] = []
        self.interval_counts: dict[str, int] = defaultdict(int)
        self.interval_bytes = 0
        self.last_msg_at: float | None = None
        self.max_gap_interval = 0.0
        self.max_gap_total = 0.0
        self.started = time.monotonic()

    async def _session(self, deadline):
        self.connects += 1
        try:
            await super()._session(deadline)
        except Exception as exc:
            code = getattr(getattr(exc, "rcvd", None), "code", None)
            reason = getattr(getattr(exc, "rcvd", None), "reason", "") or str(exc)
            self.disconnects.append((time.monotonic() - self.started, f"{code or type(exc).__name__}: {reason[:120]}"))
            raise

    async def handle_raw(self, raw):
        now = time.monotonic()
        if self.last_msg_at is not None:
            gap = now - self.last_msg_at
            self.max_gap_interval = max(self.max_gap_interval, gap)
            self.max_gap_total = max(self.max_gap_total, gap)
        self.last_msg_at = now
        self.interval_bytes += len(raw)
        before = dict(self.message_counts)
        result = await super().handle_raw(raw)
        for ch, n in self.message_counts.items():
            if n != before.get(ch, 0):
                self.interval_counts[ch] += n - before.get(ch, 0)
        return result


async def pick_active_fixtures(settings, n: int) -> list[str]:
    async with httpx.AsyncClient() as http:
        client = OddsPapiClient(http, LatencyTracker(), settings.oddspapi_api_key, settings.oddspapi_base_url,
                                settings.oddspapi_lang)
        out: list[str] = []
        for sport in settings.sport_id_list:
            for f in as_list(await client.fixtures(sport_id=sport, bookmakers=settings.exchange_list)):
                status = (f.get("status") or {}).get("statusId")
                bms = f.get("bookmakers") or {}
                if status in (0, 1) and any((bms.get(ex) or {}).get("hasOdds") for ex in settings.exchange_list):
                    out.append(f["fixtureId"])
        # live first: they move the most
        return out[:n]


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--every", type=int, default=10, help="report interval in seconds")
    p.add_argument("--channels", help="comma list, default ODDSPAPI_WS_CHANNELS")
    p.add_argument("--bookmakers", help="comma list, default EXCHANGES")
    p.add_argument("--sport-ids", help="comma list, default SPORT_IDS")
    p.add_argument("--fixture-ids", help="comma list of OddsPapi fixture ids (narrowest filter)")
    p.add_argument("--active-fixtures", type=int, help="auto-pick N upcoming/live fixtures with prices")
    p.add_argument("--max-gap", type=float, default=15.0, help="longest allowed silence for PASS")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")

    s = get_settings()
    if not s.oddspapi_api_key:
        print("ODDSPAPI_API_KEY not set in .env")
        return 2
    channels = [c.strip() for c in (args.channels or s.oddspapi_ws_channels).split(",") if c.strip()]
    filters = dict(s.ws_filters)
    if args.bookmakers:
        filters["bookmakers"] = [b.strip() for b in args.bookmakers.split(",")]
    if args.sport_ids:
        filters["sportIds"] = [int(x) for x in args.sport_ids.split(",")]
    fixture_ids = [f.strip() for f in (args.fixture_ids or "").split(",") if f.strip()]
    if args.active_fixtures:
        fixture_ids = await pick_active_fixtures(s, args.active_fixtures)
    if fixture_ids:
        filters["fixtureIds"] = fixture_ids

    shown = {k: (v if k != "fixtureIds" else f"{len(v)} fixtures") for k, v in filters.items()}
    print(f"OddsPapi WS {s.oddspapi_ws_url}  channels={channels}  filters={shown}  for {args.seconds}s\n")
    print(f"{'t(s)':>5} {'conn':>4} {'msg/s':>7} {'KB/s':>7} {'gap(s)':>6} {'delay p50/p95 ms':>17}  per channel")
    print("      (delay = local clock - vendor ts; a constant offset is clock skew, a rising value means we lag)")

    tracker = RecordingTracker()
    stream = MonitoredStream(s.oddspapi_ws_url, s.oddspapi_api_key, channels, tracker, LiveHub(), filters=filters)
    task = asyncio.create_task(stream.run(stop_after=args.seconds))
    reported_disc = 0
    t0 = time.monotonic()
    while not task.done():
        await asyncio.sleep(args.every)
        el = time.monotonic() - t0
        if el > args.seconds + 1:  # test window over; the stream is just closing
            continue
        total = sum(stream.interval_counts.values())
        if stream.last_msg_at:  # silence up to now counts too
            stream.max_gap_interval = max(stream.max_gap_interval, time.monotonic() - stream.last_msg_at)
            stream.max_gap_total = max(stream.max_gap_total, stream.max_gap_interval)
        d = tracker.delays
        per = " ".join(f"{k}={v / args.every:.0f}/s" for k, v in sorted(stream.interval_counts.items()))
        print(f"{el:5.0f} {('up' if stream.connected else 'DOWN'):>4} {total / args.every:7.1f} "
              f"{stream.interval_bytes / 1024 / args.every:7.1f} {stream.max_gap_interval:6.1f} "
              f"{percentile(d, 50):8.0f}/{percentile(d, 95):<8.0f}  {per}")
        for at, why in stream.disconnects[reported_disc:]:
            print(f"      !! disconnect at {at:.0f}s -> {why}")
        reported_disc = len(stream.disconnects)
        stream.interval_counts.clear()
        stream.interval_bytes = 0
        stream.max_gap_interval = 0.0
        tracker.delays = []
    await asyncio.wait_for(task, timeout=60)

    total = sum(stream.message_counts.values())
    ok = not stream.disconnects and stream.max_gap_total <= args.max_gap and total > 0
    print(f"\nconnections={stream.connects} disconnects={len(stream.disconnects)} messages={total} "
          f"({total / args.seconds:.1f}/s) longest_silence={stream.max_gap_total:.1f}s "
          f"login_ok={stream.last_login_ok is not None}")
    if stream.last_login_ok:
        acc = {k: stream.last_login_ok.get(k) for k in ("receiveType", "channels") if k in stream.last_login_ok}
        print(f"login_ok: {acc}")
    print("VERDICT:", "PASS - continuous feed" if ok else "FAIL - feed is not continuous")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
