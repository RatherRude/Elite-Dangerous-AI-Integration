"""Value records sent to a model for one generation."""

from collections.abc import Callable
from dataclasses import dataclass, fields
from datetime import datetime
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic_core import to_jsonable_python

from .projections.common import ProjectedStates, get_state_dict
from .Event import (
    ExternalEvent, ProjectedEvent,
    ConversationEvent,
    Event,
    EventClasses,
    GameEvent,
    MemoryEvent,
    PluginEvent,
    QuestEvent,
    StatusEvent,
    ToolEvent,
)


class ContextValue(BaseModel):
    model_config = ConfigDict(frozen=True)


class CharacterPrompt(ContextValue):
    name: str | None = None
    prompt: str


class ToolDefinition(ContextValue):
    name: str
    description: str
    parameters: dict[str, JsonValue]


class ToolResult(ContextValue):
    name: str | None = None
    call_id: str | None = None
    content: JsonValue = None


class ToolCall(ContextValue):
    call_id: str | None = None
    name: str | None = None
    arguments: JsonValue = None
    # Preserve the exact encoding for legacy history and prompt cache reuse.
    arguments_text: str | None = None

    @classmethod
    def capture(cls, call: dict[str, object]) -> "ToolCall":
        function = call.get("function")
        if not isinstance(function, dict):
            function = {}
        arguments = function.get("arguments")
        arguments_text = arguments if isinstance(arguments, str) else None
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                # Retain malformed historical arguments for inspection.
                pass
        call_id = call.get("id")
        name = function.get("name")
        return cls(
            call_id=call_id if isinstance(call_id, str) else None,
            name=name if isinstance(name, str) else None,
            arguments=json_value(arguments),
            arguments_text=arguments_text,
        )


class EventSnapshot(ContextValue):
    id: str
    kind: str
    timestamp: str
    character_name: str | None = None
    plugin_guid: str | None = None
    plugin_character_id: str | None = None
    plugin_event_name: str | None = None
    has_conversation_line: bool = False
    content: JsonValue = None
    attributes: dict[str, JsonValue] = Field(default_factory=dict)
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()

    @classmethod
    def capture(cls, event_id: str, event: Event) -> "EventSnapshot":
        attributes = {
            field.name: getattr(event, field.name)
            for field in fields(event)
            if field.name not in {"kind", "timestamp", "content", "embedding"}
        }
        content = getattr(event, "content", None)
        character_name = attributes.pop("character_name", None)
        timestamp = event.timestamp
        if isinstance(event, StatusEvent):
            content = attributes.pop("status")
        elif isinstance(event, PluginEvent):
            content = attributes.pop("plugin_event_content")
        elif isinstance(event, GameEvent):
            timestamp = event.content.get("timestamp") or event.timestamp
        elif isinstance(event, QuestEvent) and isinstance(content, dict):
            actor_name = event.content.get("actor_name")
            if isinstance(actor_name, str):
                character_name = actor_name

        tool_calls = ()
        tool_results = ()
        if isinstance(event, ToolEvent):
            attributes.pop("request")
            attributes.pop("results")
            tool_calls = tuple(ToolCall.capture(call) for call in event.request)
            tool_results = tuple(
                ToolResult(
                    name=result.get("name") if isinstance(result.get("name"), str) else None,
                    call_id=call_id if isinstance(call_id := result.get("tool_call_id"), str) else None,
                    content=json_value(result.get("content")),
                )
                for result in event.results
            )

        return cls(
            id=event_id,
            kind=event.kind,
            timestamp=timestamp,
            character_name=character_name,
            plugin_guid=attributes.pop("plugin_guid", None),
            plugin_character_id=attributes.pop("plugin_character_id", None),
            plugin_event_name=attributes.pop("plugin_event_name", None),
            has_conversation_line=attributes.pop("has_conversation_line", False),
            content=json_value(content),
            attributes=json_value(attributes),
            tool_calls=tool_calls,
            tool_results=tool_results,
        )

    def to_legacy_event(self) -> Event:
        attributes = self.attributes.copy()
        for event_class in EventClasses:
            if event_class is ConversationEvent:
                if self.kind not in _CONVERSATION_KINDS:
                    continue
            elif event_class.kind != self.kind:
                continue

            if event_class in (ConversationEvent, PluginEvent):
                attributes.update(
                    plugin_guid=self.plugin_guid, plugin_character_id=self.plugin_character_id,
                    plugin_event_name=self.plugin_event_name,
                )
            if event_class is ConversationEvent:
                attributes.update(content=self.content, character_name=self.character_name)
            elif event_class is StatusEvent:
                attributes["status"] = self.content
            elif event_class is PluginEvent:
                attributes.update(plugin_event_content=self.content, has_conversation_line=self.has_conversation_line)
            elif event_class is MemoryEvent:
                attributes.update(content=self.content, embedding=[])
            elif event_class is ToolEvent:
                attributes["request"] = [
                    {"id": call.call_id, "type": "function", "function": {
                        "name": call.name,
                        "arguments": call.arguments_text if call.arguments_text is not None else json.dumps(call.arguments),
                    }} for call in self.tool_calls
                ]
                attributes["results"] = [
                    {"tool_call_id": result.call_id, "role": "tool", "content": result.content,
                     **({"name": result.name} if result.name else {})}
                    for result in self.tool_results
                ]
            else:
                attributes["content"] = self.content
            return event_class(kind=self.kind, timestamp=self.timestamp, **attributes)

        return Event(kind=self.kind, timestamp=self.timestamp, **attributes)


_CONVERSATION_KINDS = {
    "user_speaking", "user", "assistant_speaking", "assistant",
    "assistant_acting", "assistant_completed",
}


class MemorySnapshot(ContextValue):
    content: str
    metadata: dict[str, JsonValue]


class QuestSnapshot(ContextValue):
    quest_id: str
    stage_id: str
    title: str
    description: str | None = None
    stage_title: str | None = None
    instructions: str | None = None


class SystemSnapshot(ContextValue):
    name: str
    information: JsonValue = None
    stations: JsonValue = None
    bodies: JsonValue = None


class PluginContext(ContextValue):
    kind: Literal["event", "status"]
    key: str
    content: JsonValue


class LLMRequest(ContextValue):
    generation_id: str | None = None
    event_revision: int | float | None = None
    captured_at: str
    commander_name: str
    characters: tuple[CharacterPrompt, ...] = Field(min_length=1)
    events: tuple[EventSnapshot, ...]
    pending_event_ids: tuple[str, ...]
    projected_states: dict[str, JsonValue]
    memories: tuple[MemorySnapshot, ...]
    quests: tuple[QuestSnapshot, ...]
    systems: tuple[SystemSnapshot, ...]
    contributions: tuple[PluginContext, ...]
    tools: tuple[ToolDefinition, ...] = ()
    tool_choice: str = "none"
    important_game_events: tuple[str, ...] = ()
    disabled_game_events: tuple[str, ...] = ()
    weapon_types: tuple[dict[str, JsonValue], ...] = ()


def json_value(value: Any) -> Any:
    """Copy JSON data and normalize Python values for transport."""
    return to_jsonable_python(value, serialize_unknown=True)


@dataclass(frozen=True, kw_only=True)
class ContextAssembler:
    """Collect a turn once. Formatting and provider calls operate on its result."""

    commander_name: str
    character_prompts: Callable[[], tuple[CharacterPrompt, ...]]
    important_game_events: list[str]
    disabled_game_events: list[str]
    weapon_types: list[dict]
    quests: Callable[[], tuple[QuestSnapshot, ...]]
    systems: Callable[[ProjectedStates], tuple[SystemSnapshot, ...]]
    event_text: Callable[[Event], list[str]]
    status_text: Callable[[ProjectedStates], list[tuple[str, Any]]]

    def prepare_request(
        self,
        events: list[Event],
        projected_states: ProjectedStates,
        pending_events: list[Event],
        memories: list[MemoryEvent],
        *,
        generation_id: str | None = None,
        event_revision: int | float | None = None,
        characters: tuple[CharacterPrompt, ...] | None = None,
        tools: tuple[ToolDefinition, ...] = (),
        tool_choice: str = "none",
    ) -> LLMRequest:
        captured_at = datetime.now().astimezone().isoformat()
        crew = self.character_prompts() if characters is None else characters
        history = list(events)
        history_objects = {id(event) for event in history}
        pending_objects: set[int] = set()
        for pending in pending_events:
            if id(pending) not in history_objects:
                matching_event = next((event for event in history if event == pending), None)
                if matching_event is None:
                    history.append(pending)
                    history_objects.add(id(pending))
                else:
                    pending = matching_event
            pending_objects.add(id(pending))
        if len(history) > len(events):
            history.sort(key=lambda event: event.processed_at)

        snapshots = tuple(EventSnapshot.capture(f"event-{index}", event) for index, event in enumerate(history))
        states = {
            key: json_value(get_state_dict(projected_states, key))
            for key in projected_states
        }
        quests = self.quests()
        systems = self.systems(projected_states)
        contributions = []
        for event, snapshot in zip(reversed(history), reversed(snapshots)):
            if isinstance(event, PluginEvent) and event.has_conversation_line:
                continue
            if isinstance(event, (GameEvent, ProjectedEvent, ExternalEvent, QuestEvent)) and isinstance(event.content, dict):
                if event.content.get("event") in self.disabled_game_events:
                    continue
            elif isinstance(event, StatusEvent) and event.status.get("event") in self.disabled_game_events:
                continue
            for contribution in self.event_text(event):
                contributions.append(PluginContext(kind="event", key=snapshot.id, content=contribution))
        contributions.extend(
            PluginContext(kind="status", key=key, content=json_value(value))
            for key, value in self.status_text(projected_states)
        )
        return LLMRequest(
            generation_id=generation_id,
            event_revision=event_revision,
            captured_at=captured_at,
            commander_name=self.commander_name,
            characters=tuple(crew),
            events=snapshots,
            pending_event_ids=tuple(
                snapshot.id for event, snapshot in zip(history, snapshots) if id(event) in pending_objects
            ),
            projected_states=states,
            memories=tuple(MemorySnapshot(content=event.content, metadata=json_value(event.metadata)) for event in memories),
            quests=quests,
            systems=systems,
            contributions=tuple(contributions),
            tools=tuple(tool.model_copy(deep=True) for tool in tools),
            tool_choice=tool_choice,
            important_game_events=tuple(self.important_game_events),
            disabled_game_events=tuple(self.disabled_game_events),
            weapon_types=json_value(self.weapon_types),
        )
