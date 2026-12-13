"""In-process event bus feeding the SSE stream.

Single process, single event loop: publish() is only ever called from async code
(endpoints and the async tick), never from a thread. Each subscriber gets a bounded
queue; when it is full the oldest item is dropped so a stuck browser tab cannot
grow memory.

Event types: call.incoming, call.ended, clock.changed, calls.reset, setup.changed, dose.changed ({slot_id, status}: a
dose slot moved), alert.created ({id, kind} plus message when the caregiver may see it), alert.acknowledged ({id}).
"""

import asyncio
from typing import Any

from app import debug_trace


class EventBus:
    QUEUE_SIZE = 100

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()
        self._next_id = 0

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self.QUEUE_SIZE)
        self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._queues.discard(queue)

    def publish(self, event_type: str, data: dict[str, Any] | None = None) -> int:
        self._next_id += 1
        debug_trace.event(event_type, data)  # dev trace only; a no-op unless NADI_DEBUG_TRACE=1
        event = {"id": self._next_id, "type": event_type, "data": data or {}}
        for queue in self._queues:
            if queue.full():
                queue.get_nowait()  # drop the oldest
            queue.put_nowait(event)
        return self._next_id
