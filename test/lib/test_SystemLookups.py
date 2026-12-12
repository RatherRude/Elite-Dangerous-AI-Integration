import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.lib import Database
from src.lib.SystemDatabase import SystemDatabase


@pytest.fixture
def systems(tmp_path, monkeypatch):
    # Use fresh threads so the legacy thread-local connection opens the test DB.
    monkeypatch.setattr(Database, "get_db_path", lambda: str(tmp_path / "systems.db"))
    monkeypatch.setattr("threading.Timer.start", lambda self: None)
    with ThreadPoolExecutor(max_workers=1) as owner:
        yield owner.submit(SystemDatabase).result(), owner


def test_overlapping_cache_updates_keep_all_fields(systems):
    db, owner = systems
    ready = Barrier(3)

    def update(field):
        ready.wait(timeout=5)
        db._merge_system_info("Sol", 42, lambda info: info.update({field: [field]}))

    with ThreadPoolExecutor(max_workers=3) as callers:
        list(callers.map(update, ["stations", "bodies", "journal"]))
    owner.submit(db._merge_metadata, "Sol", {"name": "Sol", "id64": 42}).result()
    info = owner.submit(db._get_system_record, "Sol").result()["system_info"]
    assert info == {"stations": ["stations"], "bodies": ["bodies"], "journal": ["journal"],
                    "name": "Sol", "id64": 42}


def test_failed_station_request_keeps_cached_data(systems):
    db, owner = systems
    db._update_stations_from_spansh_async = AsyncMock()
    session = MagicMock()
    session.get.side_effect = TimeoutError("offline")

    def scenario():
        db._merge_system_info("Sol", 42, lambda info: info.update(stations=["Galileo"], bodies=["Earth"]))
        asyncio.run(db._fetch_stations_async(session, "Sol"))
        return db._get_system_record("Sol")["system_info"]

    assert owner.submit(scenario).result() == {"stations": ["Galileo"], "bodies": ["Earth"]}


def test_single_and_bulk_fetch_share_reservations_and_allow_retry(systems, monkeypatch):
    db, _ = systems
    started, release, completed = Event(), Event(), Event()
    calls = []

    async def single(name):
        calls.append(name)
        started.set()
        release.wait(timeout=5)

    async def bulk(names, size):
        calls.append((names, size))
        completed.set()

    monkeypatch.setattr(db, "_fetch_system_data_async", single)
    monkeypatch.setattr(db, "_fetch_multiple_systems_async", bulk)
    threads = []
    from threading import Thread

    def track_thread(**kwargs):
        threads.append(Thread(**kwargs))
        return threads[-1]

    monkeypatch.setattr("src.lib.SystemDatabase.threading.Thread", track_thread)
    try:
        db.fetch_system_data_nonblocking("Sol")
        assert started.wait(timeout=5)
        db.fetch_multiple_systems_nonblocking(["Sol", "Lave", "Lave"], 10)
        assert completed.wait(timeout=5)
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=5)
    assert calls == ["Sol", (["Lave"], 10)]
    assert not db._fetching
    db.fetch_system_data_nonblocking("Sol")
    threads[-1].join(timeout=5)
    assert calls == ["Sol", (["Lave"], 10), "Sol"]
