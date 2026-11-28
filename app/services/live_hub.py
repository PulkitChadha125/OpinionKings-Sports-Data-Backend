"""In-process pub/sub that fans vendor updates out to our WebSocket clients.

For multiple API instances, swap this for Redis pub/sub - same interface.
"""

import asyncio
from collections import OrderedDict, defaultdict
from typing import Any


class LiveHub:
    def __init__(self, queue_size: int = 1000, max_snapshots: int = 2000):
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._queue_size = queue_size
        # topic -> last message (snapshot for new subscribers). LRU-capped: there is one topic per
        # fixture ever seen and odds payloads are large, so an unbounded dict grew for the life of
        # the process.
        self.latest: OrderedDict[str, dict] = OrderedDict()
        self._max_snapshots = max_snapshots

    def subscribe(self, topic: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        self._subs[topic].add(q)
        return q

    def unsubscribe(self, topic: str, q: asyncio.Queue) -> None:
        subs = self._subs.get(topic)
        if subs is None:
            return
        subs.discard(q)
        if not subs:
            self._subs.pop(topic, None)

    def forget(self, topic: str) -> None:
        """Drop the stored snapshot for a topic (e.g. a finished fixture)."""
        self.latest.pop(topic, None)

    def publish(self, topic: str, message: dict[str, Any]) -> None:
        self.latest[topic] = message
        self.latest.move_to_end(topic)
        while len(self.latest) > self._max_snapshots:
            self.latest.popitem(last=False)
        for t in (topic, "all"):
            for q in list(self._subs.get(t, ())):
                try:
                    q.put_nowait(message)
                except asyncio.QueueFull:  # slow consumer: drop oldest
                    try:
                        q.get_nowait()
                        q.put_nowait(message)
                    except (asyncio.QueueEmpty, asyncio.QueueFull):
                        pass

    @property
    def subscriber_count(self) -> int:
        return sum(len(s) for s in self._subs.values())
