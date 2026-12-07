"""Upstream OddsPapi WebSocket connections for /ws/contract.

One upstream connection per (fixture, exchange), logged in with `fixtureIds=[fixture]` and
`bookmakers=[exchange]`, so it carries only that match. Clients watching the same match share it;
it closes when the last one leaves. OddsPapi allows 8 connections per API key, so the number of
upstreams is capped (CONTRACT_WS_MAX_UPSTREAMS) to leave room for the background stream and scripts.
Works whether BACKGROUND_JOBS_ENABLED is true or false.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Callable

from app.services.latency import LatencyTracker
from app.services.live_hub import LiveHub
from app.services.oddspapi_ws import OddsPapiStream

log = logging.getLogger(__name__)

CHANNELS = ["fixtures", "scores", "clocks", "odds", "bookmakers"]


class UpstreamBusy(Exception):
    pass


@dataclass
class Upstream:
    key: str
    fixture_id: str
    exchange: str
    stream: OddsPapiStream
    hub: LiveHub
    task: asyncio.Task
    subscribers: int = 0

    @property
    def topic(self) -> str:
        return f"fixture:{self.fixture_id}"


class ContractStreamManager:
    def __init__(self, url: str, api_key: str, tracker: LatencyTracker, max_upstreams: int = 5,
                 stream_factory: Callable[..., OddsPapiStream] = OddsPapiStream):
        self.url = url
        self.api_key = api_key
        self.tracker = tracker
        self.max_upstreams = max_upstreams
        self._factory = stream_factory
        self._ups: dict[str, Upstream] = {}
        self._lock = asyncio.Lock()

    async def subscribe(self, fixture_id: str, exchange: str) -> tuple[asyncio.Queue, Upstream]:
        key = f"{fixture_id}|{exchange}"
        async with self._lock:
            up = self._ups.get(key)
            if up is None:
                if len(self._ups) >= self.max_upstreams:
                    raise UpstreamBusy(
                        f"{len(self._ups)} matches are already being streamed (limit {self.max_upstreams}, "
                        f"CONTRACT_WS_MAX_UPSTREAMS). Close one: {sorted(self._ups)}")
                hub = LiveHub(queue_size=5000, max_snapshots=10)
                stream = self._factory(self.url, self.api_key, CHANNELS, self.tracker, hub,
                                       filters={"fixtureIds": [fixture_id], "bookmakers": [exchange]})
                task = asyncio.create_task(stream.run(), name=f"contract-ws:{key}")
                up = Upstream(key, fixture_id, exchange, stream, hub, task)
                self._ups[key] = up
                log.info("contract stream: upstream opened for %s", key)
            up.subscribers += 1
            return up.hub.subscribe(up.topic), up

    async def unsubscribe(self, up: Upstream, queue: asyncio.Queue) -> None:
        async with self._lock:
            up.hub.unsubscribe(up.topic, queue)
            up.subscribers -= 1
            if up.subscribers > 0 or self._ups.get(up.key) is not up:
                return
            del self._ups[up.key]
        up.task.cancel()
        await asyncio.gather(up.task, return_exceptions=True)
        log.info("contract stream: upstream closed for %s", up.key)

    async def close(self) -> None:
        ups, self._ups = list(self._ups.values()), {}
        for up in ups:
            up.task.cancel()
        await asyncio.gather(*(u.task for u in ups), return_exceptions=True)

    def status(self) -> dict:
        return {"max_upstreams": self.max_upstreams,
                "upstreams": {k: {"subscribers": u.subscribers, **u.stream.status()} for k, u in self._ups.items()}}
