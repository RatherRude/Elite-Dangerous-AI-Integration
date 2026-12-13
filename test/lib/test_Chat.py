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


@pytest.mark.parametrize(("metadata", "expected"), [
    ({}, {}),
    ({"display_name": "Pilot", "display_color": "#123456"},
     {"display_name": "Pilot", "display_color": "#123456"}),
    ({"display_name": [], "display_color": " "}, {}),
])
def test_plugin_chat_presentation_is_optional(chat, monkeypatch, metadata, expected):
    monkeypatch.setattr(ChatModule, "send_message", MagicMock())
    event = PluginEvent(plugin_event_name="PluginNotice", plugin_event_content={"text": "Hello", **metadata})
    ChatModule.Chat.on_event(chat, event, {})
    ChatModule.show_chat_message.assert_called_once_with(
        "plugin", "Hello", plugin_event_name="PluginNotice", avatar_url=None, **expected,
    )


def test_attributed_plugin_line_displays_once_with_its_origin(chat, monkeypatch):
    monkeypatch.setattr(ChatModule, "send_message", MagicMock())
    ChatModule.Chat.on_event(chat, ConversationEvent(
        kind='assistant', content='Hello', character_name='Navigator', character_color='#123456',
        avatar_url='navigator.png', plugin_guid='navigation', plugin_character_id='nav', plugin_event_name='NavNotice',
    ), {})
    ChatModule.Chat.on_event(chat, PluginEvent(
        plugin_event_name='NavNotice', plugin_event_content={'text': 'Hello'},
        plugin_guid='navigation', has_conversation_line=True,
    ), {})
    ChatModule.show_chat_message.assert_called_once_with(
        'plugin', 'Hello', display_name='Navigator', display_color='#123456',
        avatar_url='navigator.png', plugin_guid='navigation', plugin_character_id='nav', plugin_event_name='NavNotice',
    )


def test_silent_plugin_line_omits_avatar_from_chat(chat, monkeypatch):
    monkeypatch.setattr(ChatModule, 'send_message', MagicMock())
    ChatModule.Chat.on_event(chat, ConversationEvent(
        kind='assistant', content='Telemetry only', character_name='Navigator', plugin_guid='navigation',
    ), {})
    assert 'avatar_url' not in ChatModule.show_chat_message.call_args.kwargs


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
