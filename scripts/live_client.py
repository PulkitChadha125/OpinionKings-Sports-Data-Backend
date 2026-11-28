"""Frontend-side check: connect to OUR backend's /ws/live and report what arrives.

The backend must run with BACKGROUND_JOBS_ENABLED=true (that starts the OddsPapi WebSocket).

Usage:
  python -m scripts.live_client                                  # all fixtures, 60 s
  python -m scripts.live_client --fixture-id id1000077268380666  # one match
  python -m scripts.live_client --url ws://localhost:8000/ws/live --seconds 300 --every 10

Prints messages/s by type (odds, scores, fixtures, lifecycle, heartbeat) and the longest silence.
The backend sends a heartbeat after 25 s without data, so heartbeats only = no live data flowing.
"""

import argparse
import asyncio
import json
import sys
import time
from collections import Counter

import websockets


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="ws://localhost:8000/ws/live")
    p.add_argument("--fixture-id")
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--every", type=int, default=10)
    p.add_argument("--max-gap", type=float, default=15.0)
    p.add_argument("--show", type=int, default=1, help="print the first N data messages (truncated)")
    args = p.parse_args()

    url = args.url + (f"?fixture_id={args.fixture_id}" if args.fixture_id else "")
    print(f"connecting to {url} for {args.seconds}s")
    totals, interval = Counter(), Counter()
    max_gap = interval_gap = 0.0
    shown = 0
    deadline = time.monotonic() + args.seconds
    next_report = time.monotonic() + args.every
    async with websockets.connect(url, max_size=None) as ws:
        last = time.monotonic()
        while time.monotonic() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, min(next_report, deadline) - time.monotonic()))
                now = time.monotonic()
                interval_gap = max(interval_gap, now - last)
                last = now
                msg = json.loads(raw)
                kind = "snapshot" if msg.get("snapshot") else msg.get("type", "?")
                totals[kind] += 1
                interval[kind] += 1
                if kind not in ("heartbeat",) and shown < args.show:
                    shown += 1
                    print("   sample:", raw[:300] + ("..." if len(raw) > 300 else ""))
            except asyncio.TimeoutError:
                pass
            if time.monotonic() >= next_report:
                interval_gap = max(interval_gap, time.monotonic() - last)
                max_gap = max(max_gap, interval_gap)
                per = " ".join(f"{k}={v / args.every:.1f}/s" for k, v in sorted(interval.items())) or "nothing"
                print(f"{args.seconds - (deadline - time.monotonic()):5.0f}s  gap={interval_gap:5.1f}s  {per}")
                interval.clear()
                interval_gap = 0.0
                next_report += args.every
    data = sum(v for k, v in totals.items() if k != "heartbeat")
    ok = data > 0 and max_gap <= args.max_gap
    print(f"\nreceived {dict(totals)}  longest_silence={max_gap:.1f}s")
    print("VERDICT:", "PASS - continuous feed reaching the frontend" if ok else "FAIL - no continuous data")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
