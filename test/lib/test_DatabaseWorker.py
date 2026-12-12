from concurrent.futures import ThreadPoolExecutor
from threading import current_thread

import pytest

from src.lib.Database import KeyValueStore
from src.lib.DatabaseWorker import DatabaseWorker


def test_worker_serializes_nested_store_calls_and_closes(tmp_path):
    worker = DatabaseWorker(str(tmp_path / "session.db"))
    try:
        store = worker.store(KeyValueStore, "session")
        with ThreadPoolExecutor(max_workers=4) as callers:
            list(callers.map(lambda i: store.set(str(i), i), range(12)))
        assert worker.call(current_thread) is not current_thread()
        assert worker.call(lambda: [store.get(str(i)) for i in range(12)]) == list(range(12))
        with pytest.raises(ValueError):
            def fail():
                with worker.provider.transaction():
                    store.set("0", 42)
                    raise ValueError("rollback")
            worker.call(fail)
        assert store.get("0") == 0
    finally:
        worker.close()
    with pytest.raises(RuntimeError):
        store.get("0")
