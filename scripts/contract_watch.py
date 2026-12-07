"""Watch one match / contract live through OUR backend's /ws/contract and print it line by line,
so it can be compared with the exchange's own page (e.g. kalshi.com).

The server must be running (`run project.bat`). Background jobs are NOT needed.

Usage:
  python -m scripts.contract_watch --fixture KXSRBSLGAME-26DEC07RDNIMT
  python -m scripts.contract_watch --fixture KXSRBSLGAME-26DEC07RDNIMT --ticker KXSRBSLGAME-26DEC07RDNIMT-RDN
  python -m scripts.contract_watch --ticker KXCBAGAME-26DEC070635BEDSHAX-SHAX --history --history-limit 20
  python -m scripts.contract_watch --fixture id1000021072083178 --exchange polymarket --seconds 120
  python -m scripts.contract_watch --fixture ... --save reports/watch.jsonl     # also keep every message

Columns for odds lines: time (UTC) | ticker | Yes bid / Yes ask (compare with the exchange's Yes price) |
size at the best price | delay = now - OddsPapi send time. By default a contract is printed only when its
bid or ask changes (sizes change many times a second); --all prints every update. Times are UTC.
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import websockets

LAST_QUOTE: dict[str, tuple] = {}  # ticker -> (yes_bid, yes_ask, active) last printed


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def _cents(v) -> str:
    return f"{v * 100:5.1f}c" if isinstance(v, (int, float)) else "    - "


def _contract_line(c: dict) -> str:
    name = f"{c.get('market_name') or ''} {c.get('outcome_name') or ''}".strip()
    hc = c.get("handicap")
    if hc not in (None, 0, 0.0):
        name += f" ({hc})"
    state = "" if c.get("active", True) else "  [inactive]"
    return (f"{(c.get('ticker') or c['odds_id'])[:44]:44}  bid {_cents(c.get('yes_bid'))} / ask {_cents(c.get('yes_ask'))}"
            f"  size {c.get('back_size') or '-':>9}  {name[:34]}{state}")


def show(m: dict, args) -> None:
    t = m.get("type")
    if t == "subscribed":
        print(f"{_now()} subscribed fixture={m['fixtureId']} exchange={m['exchange']} tickers={m['tickers'] or 'all'}")
    elif t == "snapshot":
        f = m["fixture"]
        clock = f.get("clock") or {}
        print(f"\n{f['home']} vs {f['away']} | {f['tournament_name']} | {f['status_name']} | "
              f"score {f['score']['home']}-{f['score']['away']} | {clock.get('currentPeriod')} {clock.get('currentTime')}")
        print(f"exchange event {f['exchange_fixture_id']}  {f['exchange_url']}")
        print(f"SNAPSHOT {m['contract_count']} contracts at {m['fetched_at_utc'][11:19]} UTC")
        for c in m["contracts"]:
            LAST_QUOTE[c.get("ticker") or c["odds_id"]] = (c.get("yes_bid"), c.get("yes_ask"), c.get("active"))
            print("   " + _contract_line(c))
        print()
    elif t == "history":
        rows = m["rows"]
        print(f"HISTORY {m['ticker']} part {m['part']}/{m['parts']}: {len(rows)} of {m['history_total']} changes | "
              f"opening {m.get('opening')} | closing (kick-off) {m.get('closing')}")
        for r in rows[-args.history_print:]:
            print(f"   {r['changed_at_utc'][:19]}  price {r['price']}  implied {_cents(r['implied_probability'])}"
                  f"  active={r['active']}")
    elif t == "history_complete":
        print(f"HISTORY complete: {m['rows']} rows for {m['contracts']} contracts\n--- live ---")
    elif t == "odds":
        for c in m["contracts"]:
            key = c.get("ticker") or c["odds_id"]
            quote = (c.get("yes_bid"), c.get("yes_ask"), c.get("active"))
            if not args.all and LAST_QUOTE.get(key) == quote:
                continue  # only the size changed
            LAST_QUOTE[key] = quote
            print(f"{_now()} ODDS   {_contract_line(c)}  delay {m.get('delay_ms')} ms")
    elif t == "scores":
        s = m.get("score") or {}
        print(f"{_now()} SCORE  {s.get('home')}-{s.get('away')}  delay {m.get('delay_ms')} ms")
    elif t == "clocks":
        c = m.get("clock") or {}
        if args.clock:
            print(f"{_now()} CLOCK  {c.get('currentPeriod')} {c.get('currentTime')} "
                  f"left {c.get('remainingTimeInPeriod')} stopped={c.get('stopped')}")
    elif t == "fixtures":
        print(f"{_now()} STATUS {m.get('status')}")
    elif t == "bookmakers":
        ex = m.get("exchange") or {}
        print(f"{_now()} EXCHANGE suspended={ex.get('suspended')} stale={ex.get('staleOdds')}")
    elif t == "heartbeat":
        up = m.get("upstream") or {}
        print(f"{_now()} heartbeat (no data for 25 s) upstream connected={up.get('connected')} error={up.get('lastError')}")
    elif t == "error":
        print(f"{_now()} ERROR  {m.get('message')}")
    else:
        print(f"{_now()} {json.dumps(m)[:200]}")


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--server", default="ws://localhost:8000")
    p.add_argument("--fixture", help="OddsPapi fixture id or exchange event ticker")
    p.add_argument("--exchange", default="kalshi")
    p.add_argument("--ticker", help="only these contracts (comma-separated market tickers)")
    p.add_argument("--odds-ids", help="only these contracts (comma-separated OddsPapi odds ids)")
    p.add_argument("--history", action="store_true", help="send every past price change first")
    p.add_argument("--history-limit", type=int, help="only the last N past changes per contract")
    p.add_argument("--history-print", type=int, default=10, help="print the last N history rows per contract")
    p.add_argument("--clock", action="store_true", help="also print clock updates")
    p.add_argument("--all", action="store_true", help="print every odds update (default: only when bid/ask changes)")
    p.add_argument("--seconds", type=int, default=0, help="stop after N seconds (default: until Ctrl+C)")
    p.add_argument("--save", help="append every message as JSON lines to this file")
    args = p.parse_args()

    q = {k: v for k, v in {"fixture": args.fixture, "exchange": args.exchange, "ticker": args.ticker,
                           "odds_ids": args.odds_ids, "history": "true" if args.history else None,
                           "history_limit": args.history_limit}.items() if v}
    url = f"{args.server.rstrip('/')}/ws/contract?{urlencode(q)}"
    print(f"connecting to {url}")
    out = open(args.save, "a", encoding="utf-8") if args.save else None
    deadline = time.monotonic() + args.seconds if args.seconds else None
    try:
        async with websockets.connect(url, max_size=None) as ws:
            while deadline is None or time.monotonic() < deadline:
                timeout = None if deadline is None else max(0.1, deadline - time.monotonic())
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                except asyncio.TimeoutError:
                    break
                m = json.loads(raw)
                if out:
                    out.write(json.dumps({"received_at": datetime.now(timezone.utc).isoformat(), **m}) + "\n")
                show(m, args)
    except websockets.ConnectionClosed as exc:
        print(f"connection closed: {exc}")
    except OSError as exc:
        print(f"cannot connect to {args.server}: {exc}. Is the server running (run project.bat)?")
        return 1
    finally:
        if out:
            out.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass
