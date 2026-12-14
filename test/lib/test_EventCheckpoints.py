import pytest

from src.lib.DatabaseWorker import DatabaseWorker
from src.lib.Event import ProjectedEvent
from src.lib.EventManager import CheckpointBusy, EventManager
from src.lib.projections.event_counter import EventCounter


def test_checkpoint_rollback_suppresses_notifications_and_restores_state(tmp_path, monkeypatch):
    worker = DatabaseWorker(str(tmp_path / "chat.db"))
    events = EventManager([], start_timer=False, storage=worker)
    try:
        counter = EventCounter()
        events.register_projection(counter)
        observed = []
        events.register_sideeffect(lambda event, states: observed.append(states["EventCounter"].count))
        events.add_conversation_event("user", "First")
        events.add_conversation_event("user", "Second")
        events.process()
        assert observed == [1, 2]

        save = events.save_projections

        def fail():
            save()
            raise ValueError("simulated checkpoint failure")

        monkeypatch.setattr(events, "save_projections", fail)
        events.add_conversation_event("user", "Third")
        with pytest.raises(ValueError, match="checkpoint failure"):
            events.process()
        assert observed == [1, 2]
        assert counter.state.count == 2
        assert [event.content for event in events.get_short_term_memory()] == ["Second", "First"]
        assert events.projection_store.get("EventCounter")["state"]["count"] == 2
        monkeypatch.setattr(events, "save_projections", save)
        events.add_conversation_event("user", "Fourth")
        events.process()
        events.process()
        assert observed == [1, 2, 3, 4]
        assert [event.content for event in events.get_short_term_memory()] == ["Fourth", "Third", "Second", "First"]
    finally:
        events.close()
        worker.close()


def test_timer_rolls_back_state_and_events_before_notifying(tmp_path, monkeypatch):
    class Idle(EventCounter):
        StateModel = EventCounter.StateModel

        def process_timer(self):
            self.state.count += 1
            return [ProjectedEvent(content={"event": "Idle"})]

    worker = DatabaseWorker(str(tmp_path / "chat.db"))
    events = EventManager([], start_timer=False, storage=worker)
    try:
        idle = Idle()
        events.register_projection(idle)
        observed = []
        events.register_sideeffect(lambda event, states: observed.append(states["Idle"].count))
        with monkeypatch.context() as patch:
            def fail():
                raise ValueError("timer checkpoint failure")

            patch.setattr(events, "save_projections", fail)
            with pytest.raises(ValueError, match="timer checkpoint failure"):
                events.process_timer_tick()
        assert observed == []
        assert idle.state.count == 0
        assert idle.last_processed == 0
        assert events.get_short_term_memory() == []
        events.process_timer_tick()
        assert observed == [1]
        assert len(events.get_short_term_memory()) == 1
    finally:
        events.close()
        worker.close()


@pytest.fixture
def manager(tmp_path):
    worker = DatabaseWorker(str(tmp_path / "events.db"))
    events = EventManager([], start_timer=False, storage=worker)
    try:
        yield events
    finally:
        events.close()
        worker.close()


def test_retry_busy_checkpoint_without_processing_twice(manager, monkeypatch):
    import pysqlite3 as sqlite3
    counter = EventCounter()
    manager.register_projection(counter)
    save = manager.save_projections
    attempts = []

    def busy_once():
        save()
        attempts.append(True)
        if len(attempts) == 1:
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error

    monkeypatch.setattr(manager, "save_projections", busy_once)
    manager.add_conversation_event("user", "Once")
    with pytest.raises(CheckpointBusy):
        manager.process()
    manager.process()
    assert len(attempts) == 2
    assert counter.state.count == 1
    assert len(manager.get_short_term_memory()) == 1


def test_replay_checkpoints_derived_events_once(manager):
    class Replay(EventCounter):
        StateModel = EventCounter.StateModel

        def process(self, event):
            self.state.count += 1
            return [ProjectedEvent(content={"event": "Replay"})]

    manager.add_conversation_event("user", "Original")
    manager.process()
    manager.register_projection(Replay())
    assert [event.kind for event in manager.get_short_term_memory()] == ["projected", "user"]
    assert manager.projection_store.get("Replay")["state"]["count"] == 1
    assert not manager.pending


def test_bad_predicate_does_not_skip_other_waiters_or_sideeffects(manager):
    from threading import Event

    manager.register_projection(EventCounter())
    waiting, matched = Event(), Event()
    manager._conditions_registry["EventCounter"].extend([
        (lambda _: 1 / 0, waiting, [None]),
        (lambda state: state.count == 1, matched, [None]),
    ])
    observed = []
    manager.register_sideeffect(lambda event, _: observed.append(event.content))
    manager.add_conversation_event("user", "Hello")
    manager.process()
    assert observed == ["Hello"]
    assert matched.is_set()
    assert not waiting.is_set()
    assert len(manager._conditions_registry["EventCounter"]) == 1


def test_condition_timeout_includes_processing_lock(manager):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as pool:
        with manager._processing_lock:
            future = pool.submit(manager.wait_for_condition, "EventCounter", bool, 0.02)
            with pytest.raises(TimeoutError, match="Condition not met"):
                future.result(timeout=2)


def test_exhausted_lock_retries_hold_timer_until_batch_commits(manager, monkeypatch):
    import pysqlite3 as sqlite3
    from src.lib.EventManager import CheckpointBusy

    class Idle(EventCounter):
        StateModel = EventCounter.StateModel

        def process_timer(self):
            pytest.fail("timer overtook the retained batch")

    manager.register_projection(Idle())
    manager.add_conversation_event("user", "First")
    with monkeypatch.context() as patch:
        def locked():
            error = sqlite3.OperationalError("locked")
            error.sqlite_errorcode = sqlite3.SQLITE_LOCKED
            raise error

        patch.setattr(manager, "save_projections", locked)
        with pytest.raises(CheckpointBusy):
            manager.process()
    manager.process_timer_tick()
    manager.add_conversation_event("user", "Second")
    manager.process()
    manager.process()
    assert [event.content for event in manager.get_short_term_memory()] == ["Second", "First"]


def test_replay_notifies_registered_waiters_only_after_commit(manager, monkeypatch):
    from threading import Event
    manager.add_conversation_event("user", "Before registration")
    manager.process()
    notified = Event()
    manager._conditions_registry["EventCounter"].append((lambda state: state.count == 1, notified, [None]))
    with monkeypatch.context() as patch:
        def fail():
            raise ValueError("commit failed")

        patch.setattr(manager, "save_projections", fail)
        with pytest.raises(ValueError):
            manager.register_projection(EventCounter())
    assert not notified.is_set()
    manager.register_projection(EventCounter())
    assert notified.is_set()


def test_plugin_dialogue_keeps_attribution_and_does_not_answer_commander(manager):
    manager.add_conversation_event("user", "Question")
    manager.process()
    question, = manager.get_short_term_memory()
    with manager.processing_lock:
        manager.add_conversation_event(
            "assistant", "Traffic update", processed_at=question.processed_at,
            character_name="Tower", plugin_guid="traffic", plugin_character_id="tower",
            plugin_event_name="Arrival",
        )
        manager.process()

    line, original = manager.get_short_term_memory()
    assert (line.character_name, line.plugin_guid, line.plugin_character_id, line.plugin_event_name) == (
        "Tower", "traffic", "tower", "Arrival",
    )
    assert original.responded_at is None


def test_sqlite_contention_releases_worker_and_retries_only_transaction(manager, tmp_path, monkeypatch):
    import pysqlite3 as sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import MagicMock
    from src.lib.SystemDatabase import SystemDatabase

    worker = manager.storage
    cache = SystemDatabase(connection_provider=worker.provider, run_database_operation=worker.call)
    cache._merge_metadata("Sol", {"name": "Sol"})
    counter = EventCounter()
    manager.register_projection(counter)
    project = MagicMock(wraps=manager.update_projections)
    monkeypatch.setattr(manager, "update_projections", project)
    manager.add_conversation_event("user", "Once")
    lock = sqlite3.connect(str(tmp_path / "events.db"))
    with ThreadPoolExecutor(max_workers=1) as session:
        try:
            lock.execute("BEGIN IMMEDIATE")
            with pytest.raises(CheckpointBusy):
                session.submit(manager.process).result(timeout=1)
            assert counter.state.count == 0
            assert session.submit(cache.get_cached_system_info, "Sol").result(timeout=1) == {"name": "Sol"}
        finally:
            lock.rollback()
            lock.close()
        session.submit(cache._merge_metadata, "Sol", {"id64": 42}).result(timeout=1)
        session.submit(manager.process).result(timeout=1)
    assert project.call_count == 1
    assert counter.state.count == 1
    assert cache.get_cached_system_info("Sol")["id64"] == 42
