from copy import deepcopy
from unittest.mock import Mock

import pytest

from src.lib.ElectronPresenter import ElectronPresenter
from src.lib.Event import ConversationEvent, PluginEvent, QuestEvent, StatusEvent, ToolEvent


def test_presenter_snapshot_nested_changes_wire_order_and_reset():
    output = []
    presenter = ElectronPresenter(lambda message: output.append(deepcopy(message)),
                                  lambda role, text: output.append((role, text)))
    states = {"Location": {"system": "A"}, "Counter": 1}
    presenter.snapshot(states)
    states["Location"]["system"] = "B"
    event = ConversationEvent(kind="user", content="Hello")
    presenter.on_event(event, states)
    presenter.on_event(event, states)
    assert output == [
        {"type": "states", "states": {"Location": {"system": "A"}, "Counter": 1}},
        {"type": "states", "states": {"Location": {"system": "B"}}},
        {"type": "event", "event": event}, ("cmdr", "Hello"),
        {"type": "event", "event": event}, ("cmdr", "Hello"),
    ]
    presenter.reset()
    presenter.on_event(event, states)
    assert output[-4:-2] == [
        {"type": "states", "states": {"Location": {"system": "B"}}},
        {"type": "states", "states": {"Counter": 1}},
    ]


@pytest.mark.parametrize("event", [
    QuestEvent(content={"action": "play_sound"}),
    QuestEvent(content={"action": "npc_message"}),
    StatusEvent(status={"event": "Status"}),
])
def test_silent_events_still_reach_electron(event):
    send, chat = Mock(), Mock()
    ElectronPresenter(send, chat).on_event(event, {})
    send.assert_called_once_with({"type": "event", "event": event})
    chat.assert_not_called()


def test_plugin_attribution_and_tool_fallback():
    chat = Mock()
    presenter = ElectronPresenter(Mock(), chat)
    event = PluginEvent(plugin_event_name="Radio", plugin_event_content={"text": "Hi", "avatar_url": "avatar"})
    presenter.on_event(event, {})
    chat.assert_called_once_with("plugin", "Hi", plugin_event_name="Radio", avatar_url="avatar")
    presenter.on_event(ToolEvent(request=[{"function": {"name": "lookup"}}], results=[]), {})
    chat.assert_called_with("action", "lookup")


@pytest.mark.parametrize("initial_snapshot", [True, False])
def test_mutation_during_send_is_in_next_delta(initial_snapshot):
    states = {"Location": {"system": "A"}}
    published = []

    def send(message):
        if message["type"] == "states":
            published.append(message["states"])
            states["Location"]["system"] = "B"

    presenter = ElectronPresenter(send, Mock())
    event = StatusEvent(status={"event": "Status"})
    if initial_snapshot:
        presenter.snapshot(states)
    else:
        presenter.on_event(event, states)
    presenter.on_event(event, states)
    presenter.reset()
    assert published == [{"Location": {"system": "A"}}, {"Location": {"system": "B"}}]


@pytest.mark.parametrize("content", [None, "legacy quest", {"action": ["play_sound"]}])
def test_invalid_quest_audio_payload_is_rendered_without_playback(content):
    event = QuestEvent(content=content)
    chat = Mock()
    ElectronPresenter(Mock(), chat).on_event(event, {})
    assert event.audio_action is None
    chat.assert_called_once_with("quest", content)


@pytest.mark.parametrize(("metadata", "expected"), [
    ({}, {}),
    ({"display_name": "Pilot", "display_color": "#123456"},
     {"display_name": "Pilot", "display_color": "#123456"}),
    ({"display_name": [], "display_color": " "}, {}),
])
def test_plugin_chat_presentation_is_optional(metadata, expected):
    chat = Mock()
    presenter = ElectronPresenter(Mock(), chat)
    event = PluginEvent(plugin_event_name="PluginNotice", plugin_event_content={"text": "Hello", **metadata})
    presenter.on_event(event, {})
    chat.assert_called_once_with(
        "plugin", "Hello", plugin_event_name="PluginNotice", avatar_url=None, **expected,
    )


def test_attributed_plugin_line_displays_once_with_its_origin():
    chat = Mock()
    presenter = ElectronPresenter(Mock(), chat)
    presenter.on_event(ConversationEvent(
        kind='assistant', content='Hello', character_name='Navigator', character_color='#123456',
        avatar_url='navigator.png', plugin_guid='navigation', plugin_character_id='nav', plugin_event_name='NavNotice',
    ), {})
    presenter.on_event(PluginEvent(
        plugin_event_name='NavNotice', plugin_event_content={'text': 'Hello'},
        plugin_guid='navigation', has_conversation_line=True,
    ), {})
    chat.assert_called_once_with(
        'plugin', 'Hello', display_name='Navigator', display_color='#123456',
        avatar_url='navigator.png', plugin_guid='navigation', plugin_character_id='nav', plugin_event_name='NavNotice',
    )


def test_silent_plugin_line_omits_avatar_from_chat():
    chat = Mock()
    presenter = ElectronPresenter(Mock(), chat)
    presenter.on_event(ConversationEvent(
        kind='assistant', content='Telemetry only', character_name='Navigator', plugin_guid='navigation',
    ), {})
    assert 'avatar_url' not in chat.call_args.kwargs
