"""Map game state and events onto the existing Electron protocol."""
import copy
from threading import RLock
from typing import Any, cast

from .Event import (
    ConversationEvent, Event, ExternalEvent, GameEvent, MemoryEvent, PluginEvent,
    ProjectedEvent, QuestEvent, StatusEvent, ToolEvent,
)
from .Logger import show_chat_message
from .UI import send_message


class ElectronPresenter:
    def __init__(self, send=send_message, chat=show_chat_message):
        self.send = send
        self.chat = chat
        self._lock = RLock()
        self._previous_states: dict[str, Any] = {}

    def reset(self) -> None:
        with self._lock:
            self._previous_states = {}

    def snapshot(self, states: dict[str, Any]) -> None:
        with self._lock:
            snapshot = copy.deepcopy(states)
            self.send({"type": "states", "states": snapshot})
            self._previous_states = snapshot

    def on_event(self, event: Event, projected_states: dict[str, Any]) -> None:
        # Runtime snapshots can arrive on stdin while the event loop publishes changes.
        with self._lock:
            snapshot = copy.deepcopy(projected_states)
            for key, value in snapshot.items():
                if key not in self._previous_states or self._previous_states[key] != value:
                    self.send({"type": "states", "states": {key: value}})
            self._previous_states = snapshot
            self.send({"type": "event", "event": event})
            self._show_event(event)

    def _show_event(self, event: Event) -> None:
        if event.kind == "assistant":
            event = cast(ConversationEvent, event)
            if event.plugin_guid or event.character_name:
                presentation = {
                    key: value for key, value in {
                        "display_name": event.character_name, "display_color": event.character_color,
                        "avatar_url": event.avatar_url, "plugin_guid": event.plugin_guid,
                        "plugin_character_id": event.plugin_character_id,
                        "plugin_event_name": event.plugin_event_name,
                    }.items() if isinstance(value, str) and value.strip()
                }
                self.chat("plugin" if event.plugin_guid else "covas", event.content, **presentation)
            else:
                self.chat("covas", event.content)
        if event.kind == "user":
            event = cast(ConversationEvent, event)
            self.chat("cmdr", event.content)
        if event.kind == "tool":
            event = cast(ToolEvent, event)
            self.chat(
                "action",
                "\n".join(
                    event.text
                    if event.text
                    else [
                        r.get("function", {}).get("name", "Unknown")
                        for r in event.request
                    ]
                ),
            )
        if event.kind == "game":
            event = cast(GameEvent, event)
            self.chat("event", event.content.get("event", "Unknown"))
        if event.kind == "status":
            event = cast(StatusEvent, event)
            if event.status.get("event", "Unknown") != "Status":
                self.chat("event", event.status.get("event", "Unknown"))
        if event.kind == "external":
            event = cast(ExternalEvent, event)
            self.chat("event", event.content.get("event", "Unknown"))
        if event.kind == "projected":
            event = cast(ProjectedEvent, event)
            self.chat("event", event.content.get("event", "Unknown"))
        if event.kind == "memory":
            event = cast(MemoryEvent, event)
            self.chat("memory", event.content)
        if isinstance(event, PluginEvent) and not event.has_conversation_line:
            plugin_content = event.plugin_event_content if isinstance(event.plugin_event_content, dict) else {}
            plugin_message = plugin_content.get("text")
            avatar_url = plugin_content.get("avatar_url")
            presentation = {
                key: value for key in ("display_name", "display_color")
                if isinstance(value := plugin_content.get(key), str) and value.strip()
            }
            self.chat(
                "plugin",
                plugin_message if isinstance(plugin_message, str) and plugin_message.strip() else event.plugin_event_name,
                plugin_event_name=event.plugin_event_name,
                avatar_url=avatar_url if isinstance(avatar_url, str) and avatar_url else None,
                **presentation,
            )
        if event.kind == "quest":
            event = cast(QuestEvent, event)
            if event.audio_action is None:
                self.chat("quest", event.content)
