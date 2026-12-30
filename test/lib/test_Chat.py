from pathlib import Path
import asyncio
import io
import threading
import sys
from unittest.mock import AsyncMock, MagicMock, call

import pytest

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import Chat as ChatModule
from lib.Event import ConversationEvent, GameEvent, PluginEvent, QuestEvent
from lib.Runtime import NotifyingQueue, SessionSignal
from lib.projections.current_status import CurrentStatusState


def test_quest_speech_uses_actor_settings_and_environment():
    chat = ChatModule.Chat.__new__(ChatModule.Chat)
    chat.config = {'tts_provider': 'plugin:demo:tts'}
    chat.characters = ChatModule.CharacterManager(chat.config)
    chat.tts = MagicMock()
    line = dict(transcription='Welcome', actor_id='pilot', actor_name='Pilot', voice='old', tts_provider='other',
                tts_voice_settings={'plugin:demo:tts': {'voice': 'pilot', 'style': 'calm'}},
                tts_speed=1.2, tts_postprocessing={'volume': 0.75}, tts_environment_srv_effects_var=True)
    chat._schedule_quest_audio_event('npc_message', line, {'CurrentStatus': {'flags': {'InSRV': True}}})
    playback = chat.tts.say.call_args.kwargs
    assert playback['voice_settings'] == {'voice': 'pilot', 'style': 'calm'}
    assert playback['speed'] == 1.2 and playback['voice'] == 'pilot'
    assert playback['postprocessing_layers'][0]['volume'] == 0.75
    assert len(playback['postprocessing_layers']) == 2


def test_bundled_quest_speaks_as_current_main_character(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    show = MagicMock()
    monkeypatch.setattr(ChatModule, 'show_chat_message', show)
    chat = ChatModule.Chat.__new__(ChatModule.Chat)
    chat.event_manager = MagicMock()
    chat.tts = MagicMock()
    chat.characters = ChatModule.CharacterManager(dict(
        active_character_index=1, multicrew_enabled=True, active_characters=[0, 1],
        characters=[dict(name='Pilot', tts_voice='pilot'), dict(
            name='Nova', color='#abcd12', avatar='nova.png', character='Private prompt',
            tts_speed='1.3', tts_voice_settings={'demo': {'voice': 'nova'}},
            tts_postprocessing={'volume': 0.6})], tts_provider='demo'))
    manager = ChatModule.QuestCatalogManager(chat.event_manager)
    assert 'covas' not in {a['id'] for a in manager.get_catalog()['catalog']['actors']}
    quests = manager.quests
    quests.apply(dict(action='initialize', quest_id='ebreach_snack_run', stage_id='outro'))
    line = quests.process(GameEvent(content={'event': 'Docked'}, historic=False))[0]
    assert 'actor_id' not in line.content and not line.content.get('actor_name')
    assert not line.content.get('prompt') and 'tts_voice_settings' not in line.content
    prompt = ChatModule.PromptGenerator('CMDR', chat.characters, [])
    assert 'Main character said:' in prompt.quest_conversation_message(line)['content']
    chat._schedule_quest_audio_event('npc_message', line.content, {})
    playback = chat.tts.say.call_args.kwargs
    assert playback['voice'] == 'nova' and playback['speed'] == 1.3
    assert playback['postprocessing_layers'][0]['volume'] == 0.6
    playback['on_start']()
    assert show.call_args.args[0] == 'covas'
    assert show.call_args.kwargs['display_name'] == 'Nova'
    assert show.call_args.kwargs['display_color'] == '#abcd12'
    assert show.call_args.kwargs['avatar_url'] == 'nova.png'

    chat.characters.config['active_character_index'] = 0
    chat._schedule_quest_audio_event('npc_message', line.content, {})
    assert chat.tts.say.call_args.kwargs['voice'] == 'pilot'
    chat.tts.say.call_args.kwargs['on_start']()
    assert show.call_args.kwargs['display_name'] == 'Pilot'

    clip = tmp_path / 'quests' / 'audio' / 'intro.wav'
    clip.parent.mkdir(parents=True)
    clip.touch()
    chat._schedule_quest_audio_event('play_sound', dict(file_name=clip.name, transcription='Intro'), {})
    chat.tts.play_audio_file.call_args.kwargs['on_start']()
    assert show.call_args.kwargs['display_name'] == 'Pilot'
    assert chat.tts.say.call_count == 2


def test_quest_stage_change_is_visible_only_in_the_current_chat(monkeypatch, tmp_path):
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
    quest = {
        "id": "test_quest",
        "title": "Test Quest",
        "stages": [
            {"id": "start", "description": "First stage"},
            {"id": "finish", "description": "Final stage"},
        ],
    }
    monkeypatch.setattr(ChatModule.QuestCatalogManager, "get_catalog", lambda self: {"catalog": {"quests": [quest]}, "local": {}})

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
            [event], states, [event], [], context=chat.get_status_context(states),
        )
        return any(f"Stage: {stage}" in message["content"] for message in messages)

    for chat in (chat_a, chat_b):
        chat.quest_catalog_manager.quests.process(QuestEvent(content=dict(action='initialize', quest_id='test_quest', stage_id='start')))
        assert chat.get_quest_overview()["quests"][0]["stage_id"] == "start"
        assert prompt_contains_stage(chat, "First stage")

    chat_a.quest_catalog_manager.quests.process(QuestEvent(content=dict(action='advance_stage', quest_id='test_quest', stage_id='finish')))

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
    for method in ("_start_session", "_start_inputs", "_start_plugins", "run_async", "_consume", "_process_ready", "_shutdown", "stop"):
        setattr(chat, method, getattr(ChatModule.Chat, method).__get__(chat))
    chat._stopping = threading.Event()
    chat._signal = MagicMock(stopped=asyncio.Event())
    chat.jn.events = NotifyingQueue()
    chat.status_parser.status_queue = NotifyingQueue()
    chat.event_manager.incoming = NotifyingQueue()
    chat.config = {
        "commander_name": "Test Commander",
        "ptt_var": "toggle",
        "ptt_key": "Key.space",
    }
    chat.character = {"tts_speed": "1.0"}
    chat.backstory = "Test backstory"
    chat.assistant.reply_pending = False
    chat.assistant.reply = AsyncMock()
    chat.assistant.background = []
    chat.listening = False
    chat.submit_input.side_effect = lambda text: ChatModule.Chat.submit_input(chat, text)
    chat.stt = object.__new__(ChatModule.STT)
    chat.stt.continuous_listening_paused = False
    chat.stt.continuous_listening_paused_for_response = False
    chat.stt.recording = False
    chat.stt.resultQueue = NotifyingQueue()
    chat.stt.resultQueue.on_ready = chat.stt._notify_state
    chat.stt.listen_continuous = MagicMock()
    chat.stt.listen_once_start = MagicMock()
    chat.stt.listen_once_end = MagicMock()
    chat.stt.quit = MagicMock()
    return chat


def test_failed_session_start_stops_capture_and_playback(chat):
    chat._start_session = AsyncMock(side_effect=RuntimeError("startup failure"))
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
    for _ in range(2):
        asyncio.run(chat._process_ready(asyncio.to_thread))
        assert not chat.stt.continuous_listening_paused_for_response
    chat.stt.recording = False
    chat.stt.resultQueue.put(MagicMock(text="New orders"))
    asyncio.run(chat._process_ready(asyncio.to_thread))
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
    asyncio.run(chat._start_session(asyncio.to_thread))
    for index, playing in enumerate(playing_states):
        chat.tts.get_is_playing.return_value = playing
        asyncio.run(chat._process_ready(asyncio.to_thread))
        observed_states.append((
            chat.stt.continuous_listening_paused,
            chat.stt.continuous_listening_paused_for_response,
        ))
        if index in (0, 2, 4):
            on_press, on_release = chat.controller_manager.register_hotkey.call_args.args[1:]
            on_press(None)
            on_release(None)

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

    asyncio.run(chat._start_session(asyncio.to_thread))
    on_press, on_release = chat.controller_manager.register_hotkey.call_args.args[1:]
    for index, playing in enumerate((False, True, False, False)):
        chat.tts.get_is_playing.return_value = playing
        asyncio.run(chat._process_ready(asyncio.to_thread))
        observed_states.append(chat.stt.continuous_listening_paused)
        if index == 0:
            on_press(None)
        if index == 2:
            on_release(None)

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
        chat.system_lookups = ChatModule.SystemLookups()
        for name in ("assistant", "stt", "tts", "controller_manager", "jn", "status_parser", "ed_keys", "event_manager"):
            setattr(chat, name, MagicMock())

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


def test_chat_retries_busy_checkpoints_only():
    events = MagicMock()
    stopping = asyncio.Event()
    events.process.side_effect = [ChatModule.CheckpointBusy("locked"), None]
    asyncio.run(ChatModule._process_events(events, asyncio.to_thread, stopping))
    assert events.process.call_count == 2
    events.process.side_effect = ValueError("invalid event")
    with pytest.raises(ValueError, match="invalid event"):
        asyncio.run(ChatModule._process_events(events, asyncio.to_thread, stopping))


def test_status_reads_cached_systems_once_and_leaves_location_intact(chat):
    chat.get_status_context = ChatModule.Chat.get_status_context.__get__(chat)
    chat.prompt_generator = ChatModule.PromptGenerator("Alex", "Fly.", [])
    chat.quest_catalog_manager.active_quests.return_value = []
    cached = chat.system_database.get_cached_system_info
    records = {
        "Sol": {
            "name": "Sol", "stations": [{"name": "Galileo"}],
            "bodies": [{"name": "Earth", "subType": "Earth-like world"}],
        },
        "Sirius": {"information": {"government": "Corporate"}},
    }
    cached.side_effect = records.get
    states = {
        "CurrentStatus": CurrentStatusState(),
        "Location": {"StarSystem": "Sol", "Station": "Galileo", "Powers": ["Hudson"]},
        "NavInfo": {"NavRoute": [{"StarSystem": "Sol"}] * 19 + [{"StarSystem": "Sirius"}, {"StarSystem": "Far"}]},
    }

    status = ChatModule.Chat.generate_status_message(chat, states)

    assert chat.system_database.method_calls == [
        call.get_cached_system_info("Sol"), call.get_cached_system_info("Sirius"),
    ]
    assert "Government: Corporate" in status
    assert "Earth" in status and "Galileo" in status.split("# Stations in local system")[1]
    assert states["Location"] == {"StarSystem": "Sol", "Station": "Galileo", "Powers": ["Hudson"]}


def test_missing_quest_definition_falls_back_to_id_only_in_ui(monkeypatch):
    catalog = ChatModule.QuestCatalogManager()
    monkeypatch.setattr(catalog, "get_catalog", lambda: {"catalog": {"quests": []}})
    catalog.quests.process(QuestEvent(content=dict(action='initialize', quest_id='missing', stage_id='start')))
    states = catalog.quests.state
    assert catalog.active_quests(states) == []
    assert catalog.active_quests(states, include_unknown=True)[0]["title"] == "missing"


def test_async_session_drains_startup_and_cross_thread_inputs_in_priority_order(chat):
    seen = []
    chat.status_parser.status_queue.put("status")
    chat.stt.resultQueue.put(MagicMock(text="transcript"))
    chat.jn.events.put("journal")
    chat.event_manager.add_status_event.side_effect = seen.append
    chat.event_manager.add_conversation_event.side_effect = lambda role, text: seen.append(text)
    chat.event_manager.add_game_event.side_effect = seen.append

    def process():
        seen.append("checkpoint")
        if len(seen) == 4:
            # Notifications during a pass must schedule another pass even after a burst.
            chat.jn.events.put("later")
            chat.jn.events.put("last")
        else:
            chat.stop()

    chat._start_session = AsyncMock(side_effect=lambda submit: setattr(chat, "_plugins_started", True))
    chat.event_manager.process.side_effect = process

    async def session():
        await asyncio.wait_for(chat.run_async(), 3)

    asyncio.run(session())
    assert seen == ["status", "transcript", "journal", "checkpoint", "later", "last", "checkpoint"]
    assert chat.jn.events.on_ready is None and chat.event_manager.incoming.on_ready is None
    assert chat.stt._state_callback is None
    chat.tts.set_state_callback.assert_called_with(None)
    chat.plugin_manager.on_chat_stop.assert_called_once_with(chat.plugin_helper)


@pytest.mark.parametrize("source", ["event", "status", "journal", "microphone", "transcript", "playback"])
def test_idle_chat_wakes_on_each_source_without_polling(chat, source):
    chat._start_session = AsyncMock()
    processed = threading.Event()
    chat.tts.get_is_playing.return_value = False
    chat.event_manager.get_current_state.return_value = ([], {"tick": 1})
    chat.assistant.reply.side_effect = lambda states: chat.stop()
    chat.event_manager.process.side_effect = processed.set

    async def session():
        task = asyncio.create_task(chat.run_async())
        try:
            assert await asyncio.to_thread(processed.wait, 2)
            await asyncio.sleep(0.15)
            chat.event_manager.process.assert_called_once()
            chat.assistant.reply_pending = True
            notify = {
                "event": lambda: chat.event_manager.incoming.put("event"),
                "status": lambda: chat.status_parser.status_queue.put("status"),
                "journal": lambda: chat.jn.events.put("journal"),
                "microphone": chat.stt._notify_state,
                "transcript": lambda: chat.stt.resultQueue.put(MagicMock(text="Hello")),
                "playback": chat.tts.set_state_callback.call_args.args[0],
            }[source]
            await asyncio.to_thread(notify)
            await asyncio.wait_for(task, 2)
        finally:
            chat.stop()
            await task

    asyncio.run(session())
    chat.assistant.reply.assert_called_once_with({"tick": 1})


def test_signal_coalesces_bursts_and_accepts_late_notifications_after_close():
    async def scenario():
        signal = SessionSignal()
        await asyncio.to_thread(lambda: [signal.notify() for _ in range(20)])
        await asyncio.wait_for(signal.wait(), 1)
        assert not signal.ready.is_set()
        signal.close()
        return signal

    asyncio.run(scenario()).notify()


def test_stdin_eof_stops_the_session(chat, monkeypatch):
    monkeypatch.setattr(ChatModule.sys, "stdin", io.StringIO(""))
    emit = MagicMock()
    monkeypatch.setattr(ChatModule, "emit_message", emit)
    asyncio.run(ChatModule.read_stdin(chat))
    emit.assert_any_call("running_config", config=chat.config)
    assert chat._stopping.is_set()


def test_projection_deadline_wakes_quiet_session_on_same_worker(chat, monkeypatch):
    monkeypatch.setattr(ChatModule.EventManager, "TIMER_INTERVAL", 0.02)
    calls = []

    def record(name):
        calls.append((name, threading.get_ident()))

    chat._start_session = lambda submit: submit(lambda: record("start"))
    chat.event_manager.process.side_effect = lambda: record("process")

    def tick():
        record("timer")
        chat.stop()

    chat.event_manager.process_timer_tick.side_effect = tick

    async def session():
        await asyncio.wait_for(chat.run_async(), 2)

    asyncio.run(session())
    assert [name for name, _ in calls] == ["start", "process", "timer"]
    assert len({thread for _, thread in calls}) == 1
    assert calls[0][1] != threading.get_ident()


def test_async_cancellation_stops_checkpoint_retries_and_detaches_workers(chat):
    started = threading.Event()
    chat._start_session = AsyncMock()

    def busy():
        started.set()
        raise ChatModule.CheckpointBusy("locked")

    chat.event_manager.process.side_effect = busy

    async def session():
        task = asyncio.create_task(chat.run_async())
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)

    asyncio.run(session())
    assert chat._signal is None and chat.jn.events.on_ready is None
    chat.jn.close.assert_called_once()
    chat.status_parser.close.assert_called_once()
    chat.ed_keys.close.assert_called_once()
    chat.stt.quit.assert_called_once()
    chat.tts.quit.assert_called_once()
    chat.assistant.reply.assert_not_called()


def test_landmarks_use_cache_during_replay_and_report_only_new_bodies_after_jump(chat):
    chat._reported_landmarks = set()
    db = chat.system_database
    nav = ChatModule.NavInfo(db)
    jump = ChatModule.GameEvent(content={"event": "FSDJump", "StarSystem": "Sol", "SystemAddress": 42}, historic=False)
    bodies = [{"name": "Earth", "landmarks": [{"value": 10_000_000}, {"value": 50}]}]
    db.get_cached_system_info.return_value = {"bodies": bodies}
    cached = nav.process(jump)
    assert len(cached) == 1
    assert cached[0].content["TotalValue"] == 10_000_050
    db.get_system_info.assert_not_called()

    ChatModule.Chat.on_event(chat, jump, {})
    db.get_system_info.assert_called_once_with("Sol")
    ChatModule.Chat.on_event(chat, cached[0], {})
    bodies.append({"name": "Mars", "landmarks": [{"value": 11_000_000}]})
    ChatModule.Chat._on_bodies_ready(chat, "Sol")
    ChatModule.Chat._on_bodies_ready(chat, "Sol")
    assert [event.content for event in chat.event_manager.incoming.drain()] == [{
        "event": "HighValueLandmarksBody", "StarSystem": "Sol", "SystemAddress": 42,
        "BodyName": "Mars", "Value": 11_000_000, "TotalValue": 11_000_000,
    }]

    ChatModule.Chat.on_event(chat, jump, {})
    other = ChatModule.GameEvent(content={"event": "FSDJump", "StarSystem": "Sirius"}, historic=False)
    ChatModule.Chat.on_event(chat, other, {})
    ChatModule.Chat._on_bodies_ready(chat, "Sol")
    assert chat.event_manager.incoming.empty()


def test_route_prefetch_only_runs_for_live_events(chat):
    db = chat.system_database
    nav = ChatModule.NavInfo(db)
    event = ChatModule.GameEvent(content={
        "event": "NavRoute", "Route": [{"StarSystem": "Sol"}, {"StarSystem": "Lave"}],
    }, historic=False)
    nav.process(event)
    db.fetch_multiple_systems_nonblocking.assert_not_called()
    ChatModule.Chat.on_event(chat, event, {"NavInfo": nav.state})
    db.fetch_multiple_systems_nonblocking.assert_called_once_with(["Lave"])

    route = [{"StarSystem": f"Stop {index}"} for index in range(100)]
    ChatModule.Chat.on_event(chat, event, {"NavInfo": {"NavRoute": route}})
    db.fetch_multiple_systems_nonblocking.assert_called_with([f"Stop {i}" for i in range(20)])


def test_silent_reply_wakes_pending_turn_and_shutdown_cancels_work(chat):
    chat._start_session = AsyncMock()
    chat.assistant.reply_pending = True
    chat.tts.get_is_playing.return_value = False
    chat.event_manager.get_current_state.return_value = ([], {"location": ["Sol"]})
    observed = []

    async def reply(states):
        observed.append(("reply", threading.get_ident()))
        states["location"].append("Lave")
        if len(observed) == 1:
            return  # A tool-only or empty reply has no playback transition.
        chat.stop()
        try:
            await asyncio.Future()
        finally:
            observed.append(("cancelled", threading.get_ident()))

    chat.assistant.reply = AsyncMock(side_effect=reply)
    asyncio.run(asyncio.wait_for(chat.run_async(), 2))
    assert observed == [(name, threading.get_ident()) for name in ("reply", "reply", "cancelled")]
    assert chat.event_manager.get_current_state.return_value[1] == {"location": ["Sol"]}


def test_session_worker_remains_available_during_checkpoint_backoff(chat):
    chat._start_session = AsyncMock()
    busy = threading.Event()

    def process():
        busy.set()
        raise ChatModule.CheckpointBusy("locked")

    chat.event_manager.process.side_effect = process

    async def scenario():
        task = asyncio.create_task(chat.run_async())
        try:
            assert await asyncio.to_thread(busy.wait, 2)
            submit = chat.system_lookups.session.call_args.args[0]
            assert await asyncio.wait_for(submit(lambda: "available"), 1) == "available"
            chat.event_manager.process.assert_called_once()
        finally:
            chat.stop()
            await asyncio.wait_for(task, 1)

    asyncio.run(scenario())


def test_desktop_cancels_pending_read_and_background_job_on_session_stop(chat, monkeypatch):
    reading, release, finished = threading.Event(), threading.Event(), threading.Event()

    def readline():
        reading.set()
        try:
            release.wait(5)
            return '{"type":"submit_input","input":"late"}'
        finally:
            finished.set()

    async def background():
        try:
            assert await asyncio.to_thread(reading.wait, 2)
            chat.stop()
            await asyncio.Future()
        finally:
            cancelled.set()

    cancelled = threading.Event()
    chat.assistant.background.append(background)
    monkeypatch.setattr(ChatModule.sys, "stdin", MagicMock(readline=readline))
    monkeypatch.setattr(ChatModule, "emit_message", MagicMock())
    chat._start_session = AsyncMock()
    try:
        asyncio.run(asyncio.wait_for(ChatModule.run_desktop(chat), 3))
        assert cancelled.is_set()
        assert not finished.is_set()
    finally:
        release.set()
    assert finished.wait(2)
    chat.submit_input.assert_not_called()


def test_desktop_processes_commands_in_order_after_invalid_input(chat, monkeypatch):
    lines = 'invalid\n{"type":"submit_input","input":"one"}\n{"type":"submit_input","input":"two"}\n'
    monkeypatch.setattr(ChatModule.sys, "stdin", io.StringIO(lines))
    monkeypatch.setattr(ChatModule, "emit_message", MagicMock())
    asyncio.run(ChatModule.read_stdin(chat))
    assert chat.submit_input.call_args_list == [call("one"), call("two")]
    assert chat._stopping.is_set()


def test_reply_waits_only_for_current_location_then_snapshots_cached_route(chat):
    chat.get_status_context = ChatModule.Chat.get_status_context.__get__(chat)
    chat.quest_catalog_manager.active_quests.return_value = []
    cache = {"Sol": {}, "Lave": {"name": "Lave"}}
    chat.system_database.get_system_info.side_effect = cache.get
    chat.system_database.get_cached_system_info.side_effect = cache.get

    async def wait(name, timeout):
        cache[name] = {"stations": [{"name": "Galileo"}]}

    chat.system_lookups.wait_for = AsyncMock(side_effect=wait)
    states = {"Location": {"StarSystem": "Sol"}, "NavInfo": {"NavRoute": [{"StarSystem": "Lave"}]}}
    context = asyncio.run(ChatModule.Chat.get_reply_status_context(chat, states))
    chat.system_lookups.wait_for.assert_awaited_once_with("Sol", timeout=2.0)
    chat.system_database.get_system_info.assert_called_once_with("Sol")
    assert context.systems == cache
    assert context.systems["Sol"]["stations"][0]["name"] == "Galileo"


def test_reply_uses_metadata_while_route_and_current_details_are_stalled(chat, tmp_path, monkeypatch):
    from lib.DatabaseWorker import DatabaseWorker
    from lib.SystemLookups import SystemClient

    worker = DatabaseWorker(str(tmp_path / "systems.db"))
    chat.system_database = ChatModule.SystemDatabase(connection_provider=worker.provider, run_database_operation=worker.call)
    chat.system_lookups = chat.system_database.lookups
    chat.get_status_context = ChatModule.Chat.get_status_context.__get__(chat)
    chat.quest_catalog_manager.active_quests.return_value = []
    route = [f"Stop {i}" for i in range(20)]

    async def scenario():
        release, saturated = asyncio.Event(), asyncio.Event()
        waiting = []

        async def request(self, method, url, **kwargs):
            if url.endswith("/systems"):
                return [{"name": name} for name in reversed(route)]
            if url.endswith("/system"):
                return {"name": "Sol", "id64": 42}
            if method == "GET":
                waiting.append(kwargs["params"]["systemName"])
                if len(waiting) == 6:
                    saturated.set()
                await release.wait()
                return {"bodies": [{"name": "Earth", "bodyId": 1}]}
            return {"results": []}

        monkeypatch.setattr(SystemClient, "_request", request)
        async with chat.system_lookups.session(asyncio.to_thread):
            chat.system_database.fetch_multiple_systems_nonblocking(route)
            await saturated.wait()
            assert set(waiting) == set(route[:3])
            states = {"Location": {"StarSystem": "Sol"}}
            for _ in range(2):
                context = await asyncio.wait_for(ChatModule.Chat.get_reply_status_context(chat, states), 1)
                assert context.systems == {"Sol": {"name": "Sol", "id64": 42}}
            release.set()
            while "Sol" in chat.system_lookups._fetching:
                await asyncio.sleep(0.001)
            assert chat.system_database.get_cached_system_info("Sol")["bodies"][0]["name"] == "Earth"
            assert "bodies" not in context.systems["Sol"]

    try:
        asyncio.run(asyncio.wait_for(scenario(), 4))
    finally:
        worker.close()


def test_call_control_command_pauses_resumes_and_hangs_up(chat):
    from lib.projections.quests import Quests

    quests = Quests()
    quests.actors = {'vale': dict(id='vale', name='Inez Vale', name_color='#e8b76a', avatar_url='vale.png')}
    quests.process(QuestEvent(content=dict(action='start_call', quest_id='q1', actor_ids=['vale'])))
    chat.quest_catalog_manager.quests = quests
    chat.handle_call_control = ChatModule.Chat.handle_call_control.__get__(chat)

    ChatModule.handle_command(chat, '{"type": "call_control", "action": "pause_call"}')
    chat.assistant.interrupt_response.assert_called_once()
    chat.event_manager.add_assistant_complete_event.assert_called_once()
    chat.event_manager.add_quest_event.assert_called_with({"event": "QuestEvent", "action": "pause_call"})

    quests.process(QuestEvent(content=dict(action='pause_call')))
    ChatModule.handle_command(chat, '{"type": "call_control", "action": "resume_call"}')
    chat.event_manager.add_quest_event.assert_called_with({"event": "QuestEvent", "action": "resume_call"})

    ChatModule.handle_command(chat, '{"type": "call_control", "action": "hang_up_call"}')
    chat.event_manager.add_quest_event.assert_called_with({"event": "QuestEvent", "action": "hang_up_call"})
