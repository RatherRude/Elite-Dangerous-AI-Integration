"""Thread-to-loop bridges for the synchronous adapters."""
import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import copy_context
from functools import partial
from queue import Empty, Queue, SimpleQueue
from threading import Lock, Thread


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
        self.stopped = asyncio.Event()
        self.lock = Lock()
        self.pending = False
        self.closed = False

    def notify(self) -> None:
        with self.lock:
            if not self.closed and not self.pending:
                self.pending = True
                self.loop.call_soon_threadsafe(self.ready.set)

    def stop(self) -> None:
        with self.lock:
            if not self.closed:
                self.loop.call_soon_threadsafe(self.stopped.set)
        self.notify()

    async def wait(self) -> None:
        await self.ready.wait()
        with self.lock:
            self.ready.clear()
            self.pending = False

    def close(self) -> None:
        with self.lock:
            self.closed = True


@contextmanager
def blocking_worker(name: str):
    """Submit synchronous calls in order on one thread with the session context.

    Queued calls can be cancelled. A blocked SDK or stdin read cannot be
    stopped by Python, so it must not prevent the event loop from closing.
    """
    jobs = SimpleQueue()

    def run():
        while (job := jobs.get()) is not None:
            future, operation = job
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(operation())
                except BaseException as error:
                    future.set_exception(error)

    def call(method, *args, **kwargs):
        future = Future()
        jobs.put((future, partial(method, *args, **kwargs)))
        return asyncio.wrap_future(future)

    Thread(target=copy_context().run, args=(run,), name=name, daemon=True).start()
    try:
        yield call
    finally:
        jobs.put(None)
