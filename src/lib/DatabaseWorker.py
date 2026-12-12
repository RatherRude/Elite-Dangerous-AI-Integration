"""One connection and one serial executor per running chat."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import current_thread
from typing import Any, cast

from .Database import ConnectionProvider


class DatabaseWorker:
    def __init__(self, path: str | None = None):
        self.provider = ConnectionProvider(path)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite")
        self._owner = self._executor.submit(current_thread).result()

    def call[T](self, operation: Callable[[], T]) -> T:
        if current_thread() is self._owner:
            return operation()
        return self._executor.submit(operation).result()

    def store[T](self, factory: Callable[..., T], *args: Any) -> T:
        """Expose a synchronous repository to legacy callers on other threads."""
        store = self.call(lambda: factory(*args, connection_provider=self.provider))
        return cast(T, _Repository(self, store))

    def close(self):
        try:
            self.call(self.provider.close)
        finally:
            self._executor.shutdown()


class _Repository:
    """Only store methods cross threads. SQLite objects stay on the worker."""

    def __init__(self, worker: DatabaseWorker, store: object):
        self._worker = worker
        self._store = store

    def __getattr__(self, name: str):
        method = getattr(self._store, name)
        if not callable(method) or name.startswith("_"):
            raise AttributeError(name)

        def invoke(*args, **kwargs):
            return self._worker.call(lambda: method(*args, **kwargs))

        return invoke
