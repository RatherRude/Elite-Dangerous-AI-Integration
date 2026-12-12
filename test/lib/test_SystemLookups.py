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
    fallback = AsyncMock()
    monkeypatch.setattr(db, f"_update_{kind}_from_spansh_async", fallback)
    monkeypatch.setattr(db, "_merge_system_info", MagicMock(side_effect=RuntimeError("busy")))
    session = MagicMock()
    session.get.side_effect = TimeoutError("offline")
    asyncio.run(getattr(db, f"_fetch_{kind}_async")(session, "Sol"))
    fallback.assert_awaited_once_with(session, "Sol")
