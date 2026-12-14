import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.lib import Database
from src.lib.SystemDatabase import SystemDatabase
from src.lib.SystemLookups import SystemClient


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
    session = MagicMock()
    session.request.side_effect = TimeoutError("offline")

    def scenario():
        db._merge_system_info("Sol", 42, lambda info: info.update(stations=["Galileo"], bodies=["Earth"]))
        asyncio.run(SystemClient(db, session)._stations("Sol"))
        return db._get_system_record("Sol")["system_info"]

    assert owner.submit(scenario).result() == {"stations": ["Galileo"], "bodies": ["Earth"]}


def test_single_and_bulk_fetch_share_reservations_and_allow_retry(systems, monkeypatch):
    db, owner = systems
    started, release, completed = Event(), Event(), Event()
    calls = []

    async def single(self, name):
        calls.append(name)
        started.set()
        release.wait(timeout=5)

    async def bulk(self, names, size, complete):
        calls.append((names, size))
        completed.set()

    monkeypatch.setattr(SystemClient, "single", single)
    monkeypatch.setattr(SystemClient, "bulk", bulk)
    threads = []
    from threading import Thread

    def track_thread(**kwargs):
        threads.append(Thread(**kwargs))
        return threads[-1]

    monkeypatch.setattr("src.lib.SystemLookups.threading.Thread", track_thread)
    try:
        db.fetch_system_data_nonblocking("Sol")
        assert started.wait(timeout=5)
        owner.submit(db.fetch_multiple_systems_nonblocking, ["Sol", "Lave", "Lave"], 10).result()
        assert completed.wait(timeout=5)
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=5)
    assert calls == ["Sol", (["Lave"], 10)]
    assert not db.lookups._fetching
    db.fetch_system_data_nonblocking("Sol")
    threads[-1].join(timeout=5)
    assert calls == ["Sol", (["Lave"], 10), "Sol"]


def test_body_refresh_preserves_journal_scans_and_local_only_bodies(systems):
    db, owner = systems

    def scenario():
        db._merge_metadata("Sol", {"id64": 42})
        for body in (0, 7):
            db.record_scan_organic({
                "SystemAddress": 42, "Body": body, "ScanType": "Analyse",
                "Genus": "$Test;", "Genus_Localised": "Test", "Species": "Recorded",
            })
        incoming = [{"bodyId": "0", "name": "Updated", "genuses": []}, {"bodyId": 2}]
        db._merge_system_info("Sol", 42, lambda info: db._merge_bodies(info, incoming))
        db._merge_spansh_bodies("Sol", [{"body_id": 0, "genuses": [{"name": "Test"}, {"name": "Other"}]}])
        return db._get_system_record("Sol")["system_info"]["bodies"]

    bodies = {body["bodyId"]: body for body in owner.submit(scenario).result()}
    assert set(bodies) == {0, 2, 7}
    assert bodies[0]["name"] == "Updated"
    assert len(bodies[0]["genuses"]) == 2
    for body in (0, 7):
        genus = bodies[body]["genuses"][0]
        assert genus["scanned"] is True
        assert genus["Species"] == "Recorded"


def test_station_refresh_preserves_journal_and_spansh_data(systems):
    db, _ = systems
    info = {"stations": [{"name": "Journal only"}, {
        "name": "Galileo", "hasLargePad": True, "services": ["market"], "economy": "Tourism"
    }]}
    db._merge_stations(info, [
        {"name": "GALILEO", "services": [], "economy": "None"},
        {"name": "Galileo", "services": ["market", "shipyard"]},
    ])
    assert info["stations"] == [{"name": "Journal only"}, {
        "name": "Galileo", "hasLargePad": True, "services": ["market", "shipyard"], "economy": "Tourism"
    }]


def test_missing_body_ids_and_duplicates_are_matched_on_refresh(systems):
    db, _ = systems
    info = {"bodies": [{"bodyId": None, "body_id": 0, "name": "Sol"}]}
    page = [{"bodyId": "0", "name": "Sun"}, {"bodyId": None, "name": "Earth"},
            {"name": "EARTH"}, {"bodyId": 2, "name": "Mars"}, {"bodyId": 2, "type": "Planet"}]
    db._merge_bodies(info, page)
    db._merge_bodies(info, page)
    assert len(info["bodies"]) == 3
    assert info["bodies"][0]["bodyId"] == 0
    assert info["bodies"][2]["type"] == "Planet"


def test_edsm_and_spansh_keep_local_body_and_ring_signals(systems):
    db, owner = systems

    def scenario():
        def update(info):
            signals = [{"Type": "$Journal;", "Type_Localised": "Journal", "Count": 3}]
            info["bodies"] = [{"bodyId": 0, "signals": signals, "rings": [{"name": "A", "signals": signals}]}]
            db._merge_bodies(info, [{"bodyId": 0, "signals": [], "rings": [{"name": "A", "mass": 5}]}])

        db._merge_system_info("Sol", 42, update)
        signals = [{"name": "Journal", "count": 1}, {"name": "Spansh", "count": 2}]
        db._merge_spansh_bodies("Sol", [{"body_id": 0, "signals": signals,
                                         "rings": [{"name": "A", "signals": signals}]}])
        return db._get_system_record("Sol")["system_info"]["bodies"][0]

    body = owner.submit(scenario).result()
    assert body["rings"][0]["mass"] == 5
    for target in [body, body["rings"][0]]:
        assert [(s["Type"], s["Count"]) for s in target["signals"]] == [("$Journal;", 3), ("Spansh", 2)]


@pytest.mark.parametrize("kind", ["stations", "bodies"])
def test_failed_cache_write_does_not_skip_fallback(systems, monkeypatch, kind):
    db, _ = systems
    monkeypatch.setattr(db, "_merge_system_info", MagicMock(side_effect=RuntimeError("busy")))
    client = SystemClient(db, MagicMock())
    client._request = AsyncMock(side_effect=[TimeoutError("offline"), {"results": []}])
    asyncio.run(getattr(client, f"_{kind}")("Sol"))
    assert client._request.await_args.args == ("POST", f"https://spansh.co.uk/api/{kind}/search")


def test_chat_lookups_share_http_and_cancel_nested_requests(systems, monkeypatch):
    db, owner = systems
    sessions, cancelled = [], []

    async def scenario():
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()

        async def hold(self, name):
            assert asyncio.get_running_loop() is loop
            sessions.append((self.http, name))
            if len(sessions) == 5:
                ready.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.append(name)

        # One single lookup (metadata, stations, bodies) and one bulk lookup
        # (metadata response followed by stations and bodies for Lave).
        monkeypatch.setattr(SystemClient, "_metadata", hold)
        monkeypatch.setattr(SystemClient, "_stations", hold)
        monkeypatch.setattr(SystemClient, "_bodies", hold)

        def submit(operation):
            return loop.run_in_executor(owner, operation)

        async with db.lookups.session(submit) as session:
            response = MagicMock()
            response.json = AsyncMock(return_value=[{"name": "Lave", "id64": 42}])
            get = MagicMock()
            get.return_value.__aenter__.return_value = response
            monkeypatch.setattr(type(session), "request", get)
            await submit(lambda: db.fetch_system_data_nonblocking("Sol"))
            await submit(lambda: db.fetch_multiple_systems_nonblocking(["Sol", "Lave", "Lave"]))
            await asyncio.wait_for(ready.wait(), 2)
            assert get.call_args.kwargs["params"]["systemName[]"] == ["Lave"]
            assert all(client is session for client, _ in sessions)
            assert not session.closed
            assert (await submit(lambda: db.get_cached_system_info("Lave")))["id64"] == 42
            db.fetch_system_data_nonblocking("QueuedAtShutdown")

        assert sorted(cancelled) == ["Lave", "Lave", "Sol", "Sol", "Sol"]
        assert session.closed
        assert not db.lookups._fetching

    asyncio.run(scenario())
    db.fetch_system_data_nonblocking("AfterShutdown")
    assert not db.lookups._fetching


def test_cache_work_does_not_block_chat_loop_and_failed_lookups_can_retry(systems, monkeypatch):
    db, owner = systems
    started, release = Event(), Event()
    calls = []

    def slow_write(*args):
        started.set()
        if not release.wait(2):
            raise TimeoutError("Chat loop stalled")

    async def scenario():
        loop = asyncio.get_running_loop()

        finished = asyncio.Queue()

        async def lookup(self, name):
            calls.append(name)
            await self._write(slow_write)
            finished.put_nowait(name)
            raise TimeoutError("offline")

        monkeypatch.setattr(SystemClient, "single", lookup)
        async with db.lookups.session(lambda fn: loop.run_in_executor(owner, fn)):
            db.fetch_system_data_nonblocking("Sol")
            try:
                assert await asyncio.to_thread(started.wait, 1)
                assert set(db.lookups._fetching) == {"Sol"}
            finally:
                release.set()
            assert await asyncio.wait_for(finished.get(), 2) == "Sol"
            assert not db.lookups._fetching
            db.fetch_system_data_nonblocking("Sol")
            assert await asyncio.wait_for(finished.get(), 2) == "Sol"
            assert calls == ["Sol", "Sol"]

    asyncio.run(scenario())


def test_getters_return_cache_while_one_background_refresh_is_pending(systems, monkeypatch):
    db, owner = systems

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release, ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
        requests = []

        def submit(fn):
            return loop.run_in_executor(owner, fn)

        async def request(self, method, url, **kwargs):
            requests.append(url)
            started.set()
            await release.wait()
            if method == "POST":
                return {"results": []}
            if url.endswith("/stations"):
                return {"stations": [{"name": "Galileo", "haveMarket": True}]}
            if url.endswith("/bodies"):
                return {"bodies": [{"name": "Earth", "bodyId": 3}]}
            return {"name": "Sol", "id64": 42}

        def bodies_ready(name):
            assert db.get_cached_system_info(name)["bodies"][0]["name"] == "Earth"
            loop.call_soon_threadsafe(ready.set)

        monkeypatch.setattr(SystemClient, "_request", request)
        await submit(lambda: db._merge_metadata("Sol", {"name": "Sol"}))
        async with db.lookups.session(submit, bodies_ready):
            assert await submit(lambda: db.get_stations("Sol")) == []
            await started.wait()
            assert await submit(lambda: db.get_system_info("Sol", async_fetch=False)) == {"name": "Sol"}
            assert await submit(lambda: db.get_bodies("Sol")) == []
            release.set()
            await ready.wait()
            while db.lookups._fetching:
                await asyncio.sleep(0)
            assert (await submit(lambda: db.get_stations("Sol")))[0]["services"] == ["market"]
            assert (await submit(lambda: db.get_bodies("Sol")))[0]["name"] == "Earth"
            assert len(requests) == 5

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_wait_for_one_route_system_does_not_wait_for_other_stops(systems, monkeypatch):
    db, owner = systems

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), asyncio.Event()

        async def bodies(self, name):
            if name == "Lave":
                started.set()
                await release.wait()

        monkeypatch.setattr(SystemClient, "_request", AsyncMock(return_value=[{"name": "Sol"}, {"name": "Lave"}]))
        monkeypatch.setattr(SystemClient, "_stations", AsyncMock())
        monkeypatch.setattr(SystemClient, "_bodies", bodies)
        async with db.lookups.session(lambda fn: loop.run_in_executor(owner, fn)):
            owner.submit(db.fetch_multiple_systems_nonblocking, ["Sol", "Lave", "Missing"]).result()
            await started.wait()
            for name in ("Sol", "Missing"):
                await db.lookups.wait_for(name, timeout=10)
            while "Sol" in db.lookups._fetching:
                await asyncio.sleep(0)
            assert set(db.lookups._fetching) == {"Lave"}
            release.set()
            while db.lookups._fetching:
                await asyncio.sleep(0)

    asyncio.run(asyncio.wait_for(scenario(), 2))


def test_timeout_and_cancel_leave_shared_lookup_available_to_another_turn(systems, monkeypatch):
    db, owner = systems

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), asyncio.Event()

        async def single(self, name):
            started.set()
            await release.wait()
            await self._write(db._merge_metadata, name, {"name": name, "id64": 42})

        monkeypatch.setattr(SystemClient, "single", single)
        async with db.lookups.session(lambda fn: loop.run_in_executor(owner, fn)):
            db.fetch_system_data_nonblocking("Sol")
            await started.wait()
            await db.lookups.wait_for("Sol", timeout=0)
            waiter = asyncio.create_task(db.lookups.wait_for("Sol", timeout=10))
            await asyncio.sleep(0)
            assert not waiter.done()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            release.set()
            await db.lookups.wait_for("Sol", timeout=10)
            assert owner.submit(db.get_cached_system_info, "Sol").result()["id64"] == 42

    asyncio.run(asyncio.wait_for(scenario(), 2))


@pytest.mark.parametrize("route", [False, True])
def test_cancel_reopen_retries_through_normal_getter(tmp_path, monkeypatch, route):
    from src.lib.DatabaseWorker import DatabaseWorker

    path = str(tmp_path / "systems.db")

    async def scenario():
        started = asyncio.Event()

        async def stall(self, method, url, **kwargs):
            if url.endswith("/systems"):
                return [{"name": "Sol"}]
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(SystemClient, "_request", stall)
        worker = DatabaseWorker(path)
        try:
            db = SystemDatabase(connection_provider=worker.provider, run_database_operation=worker.call)
            async with db.lookups.session(asyncio.to_thread):
                if route:
                    db.fetch_multiple_systems_nonblocking(["Sol"])
                else:
                    db.get_system_info("Sol")
                await asyncio.wait_for(started.wait(), 2)
        finally:
            worker.close()

        worker = DatabaseWorker(path)
        try:
            db = SystemDatabase(connection_provider=worker.provider, run_database_operation=worker.call)
            db.lookups.schedule = MagicMock()
            assert db.get_system_info("Sol") == ({"name": "Sol"} if route else {})
            db.lookups.schedule.assert_called_once_with(db, ["Sol"])
        finally:
            worker.close()

    asyncio.run(scenario())


def test_warm_route_and_failed_lookup_use_same_freshness_as_getter(systems, monkeypatch):
    db, owner = systems
    db.lookups.schedule = MagicMock()

    async def request(method, url, **kwargs):
        if url.endswith("/systems"):
            return [{"name": name} for name in kwargs["params"]["systemName[]"]]
        return {"results": []}

    def scenario():
        client = SystemClient(db, MagicMock())
        client._request = request
        route = ["Sol", "Lave"]
        asyncio.run(client.bulk(route, 10, lambda name: None))
        db.fetch_multiple_systems_nonblocking(route)
        assert db.get_system_info("Sol")["name"] == "Sol"
        db.lookups.schedule.assert_not_called()

        client._request = AsyncMock(side_effect=TimeoutError("offline"))
        asyncio.run(client.single("Missing"))
        db.get_system_info("Missing")
        db.fetch_multiple_systems_nonblocking([*route, "Missing"])
        db.lookups.schedule.assert_not_called()
        failed = db._get_system_record("Missing")["last_failed"]
        db._upsert_system_fields("Missing", {"last_failed": failed - 61})
        db.fetch_multiple_systems_nonblocking([*route, "Missing"])
        db.lookups.schedule.assert_called_once_with(db, ["Missing"], 50)

    owner.submit(scenario).result()
