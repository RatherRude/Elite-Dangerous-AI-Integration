"""Small thread-to-loop bridges for the synchronous game and audio adapters."""
import asyncio
from collections.abc import Callable, Iterator
from queue import Empty, Queue
from threading import Lock


class NotifyingQueue[T](Queue[T]):
    """Keep synchronous producers compatible while waking an attached consumer."""

    on_ready: Callable[[], None] | None = None

    def put(self, item: T, block: bool = True, timeout: float | None = None) -> None:
        super().put(item, block, timeout)
        callback = self.on_ready
        if callback is not None:
            callback()

    def drain(self) -> Iterator[T]:
        # Bound a pass so busy producers cannot starve the other sources.
        for _ in range(self.qsize()):
            try:
                yield self.get_nowait()
            except Empty:
                return


class SessionSignal:
    """Coalesce bursts without losing notifications during a processing pass."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.ready = asyncio.Event()
        self.lock = Lock()
        self.pending = False
        self.closed = False

    def notify(self) -> None:
        with self.lock:
            if not self.closed and not self.pending:
                self.pending = True
                self.loop.call_soon_threadsafe(self.ready.set)

    async def wait(self) -> None:
        await self.ready.wait()
        with self.lock:
            self.ready.clear()
            self.pending = False

    def close(self) -> None:
        with self.lock:
            self.closed = True
