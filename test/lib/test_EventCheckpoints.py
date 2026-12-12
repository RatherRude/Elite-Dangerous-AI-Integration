import pytest

from src.lib.DatabaseWorker import DatabaseWorker
from src.lib.Event import ProjectedEvent
from src.lib.EventManager import EventManager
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
