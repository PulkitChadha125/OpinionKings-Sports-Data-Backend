"""Shared OddsPapi feed for /ws/stream (subscribe to exchange tickers by message).

One upstream OddsPapi WebSocket per exchange, logged in with `bookmakers=[exchange]` and no sport or
fixture filter, so it carries every match OddsPapi streams for that exchange (Kalshi, 2026-12-07:
~600 fixtures, ~320 messages/s, ~0.7 MB/s JSON on one connection, no disconnects). OddsPapi filters are
login-only, so a per-ticker upstream filter would mean a reconnect on every subscribe; instead we take
the whole exchange once and route each message to the clients subscribed to that fixture.

The upstream opens with the first client on that exchange and closes IDLE_CLOSE_SEC after the last one
leaves. Uses one of the 8 OddsPapi connections per key, whatever the number of clients.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from app.services.latency import LatencyTracker
from app.services.oddspapi_ws import OddsPapiStream

log = logging.getLogger(__name__)

CHANNELS = ["fixtures", "scores", "clocks", "odds", "bookmakers"]
IDLE_CLOSE_SEC = 30
QUEUE_SIZE = 5000
_ids = itertools.count(1)


@dataclass
class FixtureSub:
    """What one client follows on one fixture. `tickers` holds market tickers or the event ticker."""
    fixture_id: str
    event_ticker: str | None
    sport_id: int | None
    catalogue: dict
    tickers: set[str] = field(default_factory=set)


class Session:
    """One connected /ws/stream client."""

    def __init__(self, exchange: str):
        self.id = next(_ids)
        self.exchange = exchange
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.subs: dict[str, FixtureSub] = {}
        self.dropped = 0

    def push(self, msg: dict) -> None:
        try:
            self.queue.put_nowait(msg)
        except asyncio.QueueFull:  # slow client: drop the oldest update (every update is full latest state)
            self.dropped += 1
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(msg)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    def ticker_count(self) -> int:
        return sum(len(s.tickers) for s in self.subs.values())


class _Router:
    """Stands in for LiveHub as the OddsPapiStream's `hub`: routes each message by fixture id."""

    def __init__(self):
        self.by_fixture: dict[str, set[Session]] = defaultdict(set)
        self.everything: set[Session] = set()  # clients with no subscriptions that asked for all data
        self.messages = 0
        self.routed = 0

    def publish(self, topic: str, message: dict) -> None:
        self.messages += 1
        sessions = self.by_fixture.get(message.get("fixtureId") or "")
        if sessions or self.everything:
            self.routed += 1
            for s in list(sessions or ()):
                s.push(message)
            for s in list(self.everything):
                s.push(message)


@dataclass
class _Feed:
    exchange: str
    stream: OddsPapiStream
    router: _Router
    task: asyncio.Task
    sessions: set[Session] = field(default_factory=set)
    idle_task: asyncio.Task | None = None


class TickerStreamManager:
    def __init__(self, url: str, api_key: str, tracker: LatencyTracker,
                 stream_factory: Callable[..., OddsPapiStream] = OddsPapiStream, idle_close_sec: float = IDLE_CLOSE_SEC):
        self.url, self.api_key, self.tracker = url, api_key, tracker
        self._factory = stream_factory
        self.idle_close_sec = idle_close_sec
        self._feeds: dict[str, _Feed] = {}
        self._lock = asyncio.Lock()
        self._bg: set[asyncio.Task] = set()  # strong refs: asyncio keeps only weak ones

    async def attach(self, session: Session) -> _Feed:
        """Register a client; opens the exchange's upstream if it isn't running."""
        async with self._lock:
            feed = self._feeds.get(session.exchange)
            if feed is None:
                router = _Router()
                stream = self._factory(self.url, self.api_key, CHANNELS, self.tracker, router,
                                       filters={"bookmakers": [session.exchange]})
                task = asyncio.create_task(stream.run(), name=f"ticker-ws:{session.exchange}")
                feed = _Feed(session.exchange, stream, router, task)
                self._feeds[session.exchange] = feed
                log.info("ticker stream: upstream opened for %s", session.exchange)
            if feed.idle_task:
                feed.idle_task.cancel()
                feed.idle_task = None
            feed.sessions.add(session)
            return feed

    def follow(self, session: Session, fixture_id: str) -> None:
        feed = self._feeds.get(session.exchange)
        if feed:
            feed.router.by_fixture[fixture_id].add(session)

    def receive_all(self, session: Session, on: bool) -> None:
        """Send this client every message of the exchange (used while it has no subscriptions)."""
        feed = self._feeds.get(session.exchange)
        if feed:
            (feed.router.everything.add if on else feed.router.everything.discard)(session)

    def unfollow(self, session: Session, fixture_id: str) -> None:
        feed = self._feeds.get(session.exchange)
        if not feed:
            return
        subs = feed.router.by_fixture.get(fixture_id)
        if subs is not None:
            subs.discard(session)
            if not subs:
                feed.router.by_fixture.pop(fixture_id, None)

    async def detach(self, session: Session) -> None:
        async with self._lock:
            feed = self._feeds.get(session.exchange)
            if not feed:
                return
            # every fixture, not just session.subs: a client that leaves mid-subscribe is already routed
            # (follow happens before the snapshot) but not yet in session.subs
            for fid, subs in list(feed.router.by_fixture.items()):
                subs.discard(session)
                if not subs:
                    feed.router.by_fixture.pop(fid, None)
            feed.router.everything.discard(session)
            session.subs.clear()
            feed.sessions.discard(session)
            if not feed.sessions and feed.idle_task is None:
                feed.idle_task = asyncio.create_task(self._close_when_idle(feed), name=f"ticker-ws-idle:{feed.exchange}")
                self._bg.add(feed.idle_task)
                feed.idle_task.add_done_callback(self._bg.discard)

    async def _close_when_idle(self, feed: _Feed) -> None:
        await asyncio.sleep(self.idle_close_sec)
        async with self._lock:
            if feed.sessions or self._feeds.get(feed.exchange) is not feed:
                return
            del self._feeds[feed.exchange]
        feed.task.cancel()
        await asyncio.gather(feed.task, return_exceptions=True)
        log.info("ticker stream: upstream closed for %s (idle)", feed.exchange)

    async def close(self) -> None:
        feeds, self._feeds = list(self._feeds.values()), {}
        for f in feeds:
            f.task.cancel()
        for t in list(self._bg):
            t.cancel()
        await asyncio.gather(*(f.task for f in feeds), *self._bg, return_exceptions=True)

    def status(self) -> dict:
        out = {}
        for ex, f in self._feeds.items():
            out[ex] = {
                "clients": len(f.sessions),
                "fixtures_followed": len(f.router.by_fixture),
                "clients_receiving_all": len(f.router.everything),
                "tickers_followed": sum(s.ticker_count() for s in f.sessions),
                "upstream_messages": f.router.messages, "routed_messages": f.router.routed,
                "closing_when_idle": f.idle_task is not None,
                **f.stream.status(),
            }
        return {"idle_close_sec": self.idle_close_sec, "exchanges": out}
