"""In-process pub/sub that feeds the SSE stream.

Each subscriber gets its own bounded queue. A slow client loses its oldest
messages instead of slowing the hub down; the frontend re-reads the REST
endpoints after reconnecting, so a gap only costs a refresh.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any


class Bus:
    def __init__(self, queue_size: int = 500) -> None:
        self._subscribers: set[asyncio.Queue[tuple[str, Any]]] = set()
        self._queue_size = queue_size

    def publish(self, topic: str, payload: Any) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait((topic, payload))

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[tuple[str, Any]]]:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(self._queue_size)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
