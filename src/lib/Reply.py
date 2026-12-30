"""Opt-in synchronous provider interface for conversation turns."""

from abc import abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, TypedDict

from .Event import Event, MemoryEvent
from .Logger import ModelUsageStats
from .Models import LLMModel, LLMResponse
from .projections.common import ProjectedStates


@dataclass
class StatusContext:
    systems: dict[str, dict[str, Any]] = field(default_factory=dict)
    quests: list[dict[str, Any]] = field(default_factory=list)


class ReplyTool(TypedDict):
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(kw_only=True)
class ReplyContext:
    """One turn. Events are oldest first. Character pairs are (name, prompt), primary first."""

    commander_name: str
    characters: tuple[tuple[str | None, str], ...]
    events: list[Event]
    pending_events: list[Event]
    memories: list[MemoryEvent]
    projected_states: ProjectedStates
    status: StatusContext
    plugin_status: list[tuple[str, Any]]
    tools: list[ReplyTool]
    # Temporary quest speakers, separate from crew and event responders.
    npcs: tuple[tuple[str, str], ...] = ()
    # Active comms call mode: only call NPCs participate, without ship AI prompt or game reactions.
    call_mode: bool = False
    # Captured plugin text keyed by position in events, including repeated events.
    plugin_prompts: dict[int, list[str]] = field(default_factory=dict)
    # Crew names eligible to react to each pending event, keyed by position in events.
    event_responders: dict[int, list[str]] = field(default_factory=dict)


@dataclass(kw_only=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


class ContextLLMModel(LLMModel):
    """Implement generate() for auxiliary calls such as memory summaries."""

    @abstractmethod
    def generate_reply(self, context: ReplyContext) -> Iterator[LLMResponse | ToolCall | ModelUsageStats]:
        """Build your own prompt. Yield complete lines, calls and per-request usage in any order.

        Parse your model's dialogue into one LLMResponse per utterance, setting
        character_name for the speaker. Tool results arrive in subsequent history.
        Exhaustion ends the turn.
        """
        ...
