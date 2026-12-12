"""One connection and one serial executor per running chat."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from inspect import getattr_static
from threading import Lock, current_thread
from typing import Any, cast

from .Database import ConnectionProvider


class DatabaseWorker:
    def __init__(self, path: str | None = None):
        self._lock = Lock()
        self._closed = False
        self.provider = ConnectionProvider(path)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite")
        self._owner = self._executor.submit(current_thread).result()

    def call[T](self, operation: Callable[[], T]) -> T:
        if current_thread() is self._owner:
            return operation()
        with self._lock:
            if self._closed:
                raise RuntimeError("Database worker is closed")
            future = self._executor.submit(operation)
        return future.result()

    def store[T](self, factory: Callable[..., T], *args: Any) -> T:
        """Expose a synchronous repository to legacy callers on other threads."""
        store = self.call(lambda: factory(*args, connection_provider=self.provider))
        return cast(T, _Repository(self, store))

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            # Queue behind any previously accepted work, even when called by the worker.
            close = self._executor.submit(self.provider.close)
        on_worker = current_thread() is self._owner
        self._executor.shutdown(wait=not on_worker)
        if not on_worker:
            close.result()


class _Repository:
    """Only store methods cross threads. SQLite objects stay on the worker."""

    def __init__(self, worker: DatabaseWorker, store: object):
        self._worker = worker
        self._store = store

    def __getattr__(self, name: str):
        if name.startswith("_") or not callable(getattr_static(self._store, name)):
            raise AttributeError(name)

        def invoke(*args, **kwargs):
            return self._worker.call(lambda: getattr(self._store, name)(*args, **kwargs))

        return invoke
