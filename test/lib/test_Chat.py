from pathlib import Path
import queue
import sys
from unittest.mock import MagicMock, call

import pytest

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import Chat as ChatModule
from lib.Event import ConversationEvent, PluginEvent
from lib.projections.current_status import CurrentStatusState


def test_quest_stage_change_is_visible_only_in_the_current_chat(monkeypatch, tmp_path):
    class QuestStore:
        def __init__(self):
            self.set("test_quest", "start", True, "1")

        def get(self, quest_id):
            return self.state if self.state["quest_id"] == quest_id else None

        def get_all(self):
            return [self.state]

        def set(self, quest_id, stage_id, active, version):
            self.state = {
                "quest_id": quest_id,
                "stage_id": stage_id,
                "active": active,
                "version": version,
            }

    for name in (
        "ControllerManager",
        "ActionManager",
        "EDJournal",
        "KeyValueStore",
        "SystemDatabase",
        "ModelUsageStore",
        "EDKeys",
        "StatusParser",
        "TTS",
        "STT",
        "EventManager",
        "PluginHelper",
    ):
        monkeypatch.setattr(ChatModule, name, MagicMock())
    quest_factory = MagicMock(side_effect=QuestStore)
    monkeypatch.setattr(ChatModule, "QuestDatabase", quest_factory)

    quest = {
        "id": "test_quest",
        "title": "Test Quest",
        "stages": [
            {"id": "start", "description": "First stage"},
            {"id": "finish", "description": "Final stage"},
        ],
    }
    monkeypatch.setattr(ChatModule.QuestCatalogManager, "get_catalog", lambda self: {"catalog": {"quests": [quest]}})

    def create_chat(commander_name):
        return ChatModule.Chat(
            {
                "api_key": "-",
                "commander_name": commander_name,
                "active_character_index": 0,
                "characters": [{"character": "Test character", "tts_speed": "1.0"}],
                "llm_provider": "plugin:test:llm",
                "agent_llm_provider": "plugin:test:llm",
                "embedding_provider": "none",
                "vision_var": False,
                "stt_provider": "none",
                "tts_provider": "none",
                "output_device_name": "",
                "input_device_name": "",
                "stt_required_word": "",
                "ed_journal_path": str(tmp_path),
                "ed_appdata_path": str(tmp_path),
            },
            MagicMock(),
        )

    chat_a = create_chat("Alpha")
    chat_b = create_chat("Bravo")
    event = ConversationEvent(kind="user", content="What's my quest?")
    states = {"CurrentStatus": CurrentStatusState()}

    def prompt_contains_stage(chat, stage):
        messages, _ = chat.prompt_generator.generate_prompt(
            [event], states, [event], [], context=chat.assistant.get_status_context(states),
        )
        return any(f"Stage: {stage}" in message["content"] for message in messages)

    assert quest_factory.call_count == 2
    for chat in (chat_a, chat_b):
        assert chat.assistant.quest_db is chat.quest_database
        assert chat.get_quest_overview()["quests"][0]["stage_id"] == "start"
        assert prompt_contains_stage(chat, "First stage")

    chat_a.assistant._advance_quest_stage(quest, "finish", quest["id"])

    assert chat_a.get_quest_overview()["quests"][0]["stage_id"] == "finish"
    assert prompt_contains_stage(chat_a, "Final stage")
    assert chat_b.get_quest_overview()["quests"][0]["stage_id"] == "start"
    assert prompt_contains_stage(chat_b, "First stage")


@pytest.fixture
def chat(monkeypatch):
    for name in (
        "show_chat_message",
        "log",
        "registerProjections",
        "register_actions",
        "load_hud_color_matrix",
    ):
        monkeypatch.setattr(ChatModule, name, MagicMock())

    chat = MagicMock()
    chat._run_session = ChatModule.Chat._run_session.__get__(chat)
    chat.config = {
        "commander_name": "Test Commander",
        "ptt_var": "toggle",
        "ptt_key": "Key.space",
    }
    chat.character = {"tts_speed": "1.0"}
    chat.backstory = "Test backstory"
    chat.assistant.reply_pending = False
    chat.listening = False
    chat.submit_input.side_effect = lambda text: ChatModule.Chat.submit_input(chat, text)
    chat.stt = object.__new__(ChatModule.STT)
    chat.stt.continuous_listening_paused = False
    chat.stt.continuous_listening_paused_for_response = False
    chat.stt.recording = False
    chat.stt.resultQueue = queue.Queue()
    chat.stt.listen_continuous = MagicMock()
    chat.stt.listen_once_start = MagicMock()
    chat.stt.listen_once_end = MagicMock()
    chat.stt.quit = MagicMock()
    return chat


def test_failed_session_start_stops_capture_and_playback(chat):
    chat._run_session = MagicMock(side_effect=RuntimeError("startup failure"))
    with pytest.raises(RuntimeError, match="startup failure"):
        ChatModule.Chat.run(chat)
    chat.stt.quit.assert_called_once()
    chat.tts.quit.assert_called_once()


def test_typed_input_interrupts_when_user_event_is_processed(chat, monkeypatch):
    monkeypatch.setattr(ChatModule, 'send_message', MagicMock())
    ChatModule.Chat.submit_input(chat, ' ')
    ChatModule.Chat.submit_input(chat, 'New orders')
    chat.event_manager.add_conversation_event.assert_called_once_with('user', 'New orders')
    ChatModule.Chat.on_event(chat, ConversationEvent(kind='user', content='New orders'), {})
    chat.assistant.interrupt_response.assert_called_once_with()


def test_plugin_dialogue_does_not_interrupt_the_active_reply(chat):
    line = ConversationEvent(kind="assistant", content="Hello", plugin_guid="tower")
    reaction = PluginEvent(plugin_event_name="Radio", plugin_event_content={"text": "Hello"},
                           plugin_guid="tower", has_conversation_line=True)
    for event in (line, reaction):
        ChatModule.Chat.on_event(chat, event, {})
    chat.assistant.interrupt_response.assert_not_called()


def test_speaking_interrupts_once_and_holds_playback_until_transcription(chat, monkeypatch):
    monkeypatch.setattr(ChatModule, 'send_message', MagicMock())
    chat.event_manager.add_conversation_event.side_effect = lambda kind, content: ChatModule.Chat.on_event(
        chat, ConversationEvent(kind=kind, content=content), {},
    )
    chat.config['mute_during_response_var'] = True
    chat.stt.recording = True
    chat.tts.get_is_playing.return_value = True
    ticks = 0

    def tick(_duration):
        nonlocal ticks
        ticks += 1
        if ticks <= 2:
            assert not chat.stt.continuous_listening_paused_for_response
        if ticks == 2:
            chat.stt.recording = False
            chat.stt.resultQueue.put(MagicMock(text='New orders'))
        if ticks == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(ChatModule, 'sleep', tick)
    ChatModule.Chat.run(chat)
    chat.tts.set_playback_paused.assert_has_calls([call(True), call(False)])
    chat.assistant.interrupt_response.assert_called_once_with()
    chat.event_manager.add_user_speaking.assert_called_once_with()
    chat.event_manager.add_conversation_event.assert_called_once_with('user', 'New orders')


@pytest.mark.parametrize("start_muted", [False, True])
@pytest.mark.parametrize("mute_during_response", [False, True])
@pytest.mark.parametrize("secondary_only", [False, True])
def test_toggle_listening_preserves_manual_state_during_responses(
    chat, monkeypatch, start_muted, mute_during_response, secondary_only
):
    chat.config.update({
        "ptt_inverted_var": start_muted,
        "mute_during_response_var": mute_during_response,
    })
    if secondary_only:
        chat.config.update({"ptt_key": "", "ptt_key_secondary": "Button.x2"})

    startup_states = []
    chat.stt.listen_continuous.side_effect = lambda: startup_states.append(
        chat.stt.continuous_listening_paused
    )
    playing_states = [False, True, True, False, False, False, True, False]
    observed_states = []
    chat.tts.get_is_playing.return_value = playing_states[0]

    def tick(_duration):
        observed_states.append((
            chat.stt.continuous_listening_paused,
            chat.stt.continuous_listening_paused_for_response,
        ))
        tick_index = len(observed_states) - 1
        if tick_index in (0, 2, 4):
            on_press, on_release = chat.controller_manager.register_hotkey.call_args.args[1:]
            on_press(None)
            on_release(None)
        if len(observed_states) == len(playing_states):
            raise KeyboardInterrupt
        chat.tts.get_is_playing.return_value = playing_states[len(observed_states)]

    monkeypatch.setattr(ChatModule, "sleep", tick)

    ChatModule.Chat.run(chat)

    assert startup_states == [start_muted]
    manual_states = [
        start_muted, not start_muted, not start_muted, start_muted,
        start_muted, not start_muted, not start_muted, not start_muted,
    ]
    assert observed_states == [
        (manual_paused, mute_during_response and playing)
        for manual_paused, playing in zip(manual_states, playing_states)
    ]
    expected_key = "Button.x2" if secondary_only else "Key.space"
    assert chat.controller_manager.register_hotkey.call_args.args[0] == [expected_key]


def test_push_to_mute_stays_muted_until_release_during_responses(chat, monkeypatch):
    chat.config.update({"ptt_var": "push_to_mute", "mute_during_response_var": True})
    chat.tts.get_is_playing.return_value = False
    observed_states = []

    def tick(_duration):
        observed_states.append(chat.stt.continuous_listening_paused)
        on_press, on_release = chat.controller_manager.register_hotkey.call_args.args[1:]
        if len(observed_states) == 1:
            on_press(None)
            chat.tts.get_is_playing.return_value = True
        elif len(observed_states) == 2:
            chat.tts.get_is_playing.return_value = False
        elif len(observed_states) == 3:
            on_release(None)
        else:
            raise KeyboardInterrupt

    monkeypatch.setattr(ChatModule, "sleep", tick)

    ChatModule.Chat.run(chat)

    assert observed_states == [False, True, True, False]


def test_direct_chat_records_initialization_and_run_in_session_database(tmp_path, monkeypatch):
    from lib.DatabaseWorker import DatabaseWorker
    from lib.Logger import ModelUsageStats, PromptUsageStats, log_llm_usage

    def record(*args, **kwargs):
        log_llm_usage("generate", ModelUsageStats(input_tokens=2), PromptUsageStats())

    worker = DatabaseWorker(str(tmp_path / "chat.db"))
    try:
        monkeypatch.setattr(ChatModule.Chat, "_initialize", record)
        chat = ChatModule.Chat({}, MagicMock(), storage=worker)
        chat.stt, chat.tts = MagicMock(), MagicMock()

        def stop(*args, **kwargs):
            record()
            raise RuntimeError("session stopped")
        chat.config = {"commander_name": "Test"}
        monkeypatch.setattr(ChatModule, "show_chat_message", stop)
        with pytest.raises(RuntimeError, match="session stopped"):
            chat.run()
        assert chat.model_usage_store.get_history()[1] == 2
    finally:
        worker.close()


def test_chat_retries_busy_checkpoints_only(monkeypatch):
    events = MagicMock()
    pause = MagicMock()
    monkeypatch.setattr(ChatModule, "sleep", pause)
    events.process.side_effect = [ChatModule.CheckpointBusy("locked"), None]
    ChatModule._process_events(events)
    assert events.process.call_count == 2
    pause.assert_called_once_with(0.25)
    events.process.side_effect = ValueError("invalid event")
    with pytest.raises(ValueError, match="invalid event"):
        ChatModule._process_events(events)


def test_status_reads_cached_systems_once_and_leaves_location_intact(chat):
    chat.get_status_context = ChatModule.Chat.get_status_context.__get__(chat)
    chat.prompt_generator = ChatModule.PromptGenerator("Alex", "Fly.", [])
    chat.quest_catalog_manager.active_quests.return_value = []
    cached = chat.system_database.get_system_info
    records = {
        "Sol": {
            "name": "Sol", "stations": [{"name": "Galileo"}],
            "bodies": [{"name": "Earth", "subType": "Earth-like world"}],
        },
        "Sirius": {"information": {"government": "Corporate"}},
    }
    cached.side_effect = lambda name, async_fetch: records.get(name)
    states = {
        "CurrentStatus": CurrentStatusState(),
        "Location": {"StarSystem": "Sol", "Station": "Galileo", "Powers": ["Hudson"]},
        "NavInfo": {"NavRoute": [{"StarSystem": "Sol"}] * 19 + [{"StarSystem": "Sirius"}, {"StarSystem": "Far"}]},
    }

    status = ChatModule.Chat.generate_status_message(chat, states)

    assert chat.system_database.method_calls == [
        call.get_system_info("Sol", async_fetch=True), call.get_system_info("Sirius", async_fetch=True),
    ]
    assert "Government: Corporate" in status
    assert "Earth" in status and "Galileo" in status.split("# Stations in local system")[1]
    assert states["Location"] == {"StarSystem": "Sol", "Station": "Galileo", "Powers": ["Hudson"]}


def test_missing_quest_definition_falls_back_to_id_only_in_ui(monkeypatch):
    catalog = ChatModule.QuestCatalogManager()
    monkeypatch.setattr(catalog, "get_catalog", lambda: {"catalog": {"quests": []}})
    states = [{"active": True, "quest_id": "missing", "stage_id": "start"}]
    assert catalog.active_quests(states) == []
    assert catalog.active_quests(states, include_unknown=True)[0]["title"] == "missing"
