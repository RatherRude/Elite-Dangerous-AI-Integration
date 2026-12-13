"""Opt-in synchronous provider interface for conversation turns."""

import re
from abc import abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, TypedDict, TypeVar

from .Event import Event, MemoryEvent
from .Logger import ModelUsageStats
from .Models import LLMModel, LLMResponse, LLMTextDelta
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


@dataclass(kw_only=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


class ContextLLMModel(LLMModel):
    """Implement generate() for auxiliary calls such as memory summaries."""

    @abstractmethod
    def generate_reply(self, context: ReplyContext) -> Iterator[LLMResponse | LLMTextDelta | ToolCall | ModelUsageStats]:
        """Build your own prompt. Yield deltas, complete lines, calls and per-request usage in any order.

        Tool results arrive in subsequent history. Exhaustion ends the turn.
        """
        ...


# Wait for whitespace after a period so a split decimal or system name stays intact.
_BOUNDARY = re.compile(r"""[.!?…]+["'”’)]*(?=\s)|[。！？]+|\n""")
_Other = TypeVar("_Other")


def speech_outputs(
    outputs: Iterator[LLMTextDelta | LLMResponse | _Other], current: Callable[[], bool],
) -> Iterator[LLMResponse | _Other]:
    """Collect each speaker independently. Only normal exhaustion commits unfinished text."""
    pending: dict[str | None, str] = {}
    for output in outputs:
        if not current():
            return
        if isinstance(output, LLMTextDelta):
            speaker = output.character_name
            text = pending.get(speaker, "") + output.text
            start = 0
            for match in _BOUNDARY.finditer(text):
                sentence = text[start:match.end()].strip()
                start = match.end()
                if sentence:
                    yield LLMResponse(text=sentence, character_name=speaker)
            tail = text[start:]
            if output.end_of_line or not tail.strip():
                pending.pop(speaker, None)
                if tail.strip():
                    yield LLMResponse(text=tail.strip(), character_name=speaker)
            else:
                pending[speaker] = tail
        else:
            if isinstance(output, LLMResponse):
                previous = pending.pop(output.character_name, None)
                if previous:
                    yield LLMResponse(text=previous.strip(), character_name=output.character_name)
            yield output

    for speaker, text in pending.items():
        yield LLMResponse(text=text.strip(), character_name=speaker)
