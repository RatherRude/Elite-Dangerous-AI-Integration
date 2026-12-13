from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Generic, Literal, TypedDict, TypeVar


EventKind = Literal[
    'game',
    'user',
    'user_speaking',
    'assistant_speaking',
    'assistant',
    'assistant_acting',
    'assistant_completed',
    'tool',
    'tool_processing',
    'status',
    'projected',
    'external',
    'quest',
    'memory',
    'plugin',
]

ConversationEventKind = Literal[
    'user_speaking',
    'user',
    'assistant_speaking',
    'assistant',
    'assistant_acting',
    'assistant_completed',
]


KindT = TypeVar('KindT', bound=str)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(kw_only=True)
class Event(Generic[KindT]):
    """Base type shared by all persisted events."""

    kind: KindT
    timestamp: str = field(default_factory=_utc_timestamp)
    processed_at: float = 0.0
    memorized_at: float | None = 0.0
    responded_at: float | None = 0.0


class GameEventContent(TypedDict):
    event: str
    timestamp: str


@dataclass(kw_only=True)
class GameEvent(Event[Literal['game']]):
    content: GameEventContent
    historic: bool
    kind: Literal['game'] = 'game'


@dataclass(kw_only=True)
class StatusEvent(Event[Literal['status']]):
    status: dict[str, object]
    kind: Literal['status'] = 'status'


@dataclass(kw_only=True)
class ProjectedEvent(Event[Literal['projected']]):
    content: dict[str, object]
    kind: Literal['projected'] = 'projected'


@dataclass(kw_only=True)
class ExternalEvent(Event[Literal['external']]):
    content: dict[str, object]
    kind: Literal['external'] = 'external'


@dataclass(kw_only=True)
class QuestEvent(Event[Literal['quest']]):
    content: dict[str, object]
    kind: Literal['quest'] = 'quest'

    @property
    def audio_action(self) -> str | None:
        action = self.content.get("action") if isinstance(self.content, dict) else None
        if isinstance(action, str) and action in ("play_sound", "npc_message"):
            return action
        return None


@dataclass(kw_only=True)
class PluginEvent(Event[Literal['plugin']]):
    plugin_event_content: Any
    plugin_event_name: str
    kind: Literal['plugin'] = 'plugin'
    plugin_guid: str | None = None
    plugin_character_id: str | None = None
    has_conversation_line: bool = False


@dataclass(kw_only=True)
class ConversationEvent(Event[ConversationEventKind]):
    content: str
    reasons: list[str] | None = None
    kind: ConversationEventKind
    character_name: str | None = None
    character_color: str | None = None
    avatar_url: str | None = None
    plugin_guid: str | None = None
    plugin_character_id: str | None = None
    plugin_event_name: str | None = None


@dataclass(kw_only=True)
class ToolEvent(Event[Literal['tool']]):
    request: list[dict[str, object]]
    results: list[dict[str, object]]
    text: list[str] | None = None
    kind: Literal['tool'] = 'tool'


@dataclass(kw_only=True)
class ToolProcessingEvent(Event[Literal['tool_processing']]):
    tool_call_id: str
    name: str
    content: object
    text: str | None = None
    kind: Literal['tool_processing'] = 'tool_processing'


@dataclass(kw_only=True)
class MemoryEvent(Event[Literal['memory']]):
    content: str
    metadata: dict[str, object]
    embedding: list[float]
    kind: Literal['memory'] = 'memory'


EventLike = (
    GameEvent
    | StatusEvent
    | ProjectedEvent
    | ExternalEvent
    | QuestEvent
    | PluginEvent
    | ConversationEvent
    | ToolEvent
    | ToolProcessingEvent
    | MemoryEvent
)

EventClasses: list[type[Event]] = [
    GameEvent,
    ConversationEvent,
    ToolEvent,
    ToolProcessingEvent,
    StatusEvent,
    ProjectedEvent,
    ExternalEvent,
    QuestEvent,
    MemoryEvent,
    PluginEvent,
]
