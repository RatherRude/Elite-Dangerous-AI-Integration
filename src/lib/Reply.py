"""Opt-in synchronous provider interface for conversation turns."""

import re
from abc import abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, TypedDict

from .Event import Event, MemoryEvent
from .Logger import ModelUsageStats
from .Models import LLMModel, LLMResponse
from .projections.common import ProjectedStates


_SPEAKER = re.compile(r'\[Speaker\s*:\s*([^\]\r\n]+)\]', re.IGNORECASE)


class SpeakerParser:
    """One per turn. Providers yield complete lines, but labels can cross yields."""

    def __init__(self):
        self.pending = ''
        self.speaker: str | None = None

    def feed(self, response: LLMResponse) -> Iterator[LLMResponse]:
        if response.character_name:
            self.speaker = None
            self.pending = ''
        text = self.pending + response.text
        self.pending = ''
        start = text.rfind('[')
        if start >= 0 and ']' not in text[start:] and '\n' not in text[start:]:
            suffix = text[start:].casefold()
            if '[speaker'.startswith(suffix) or re.match(r'^\[speaker\s*(?::|$)', suffix):
                self.pending, text = text[start:], text[:start]
        parts = _SPEAKER.split(text)
        for i in range(0, len(parts), 2):
            if i:
                self.speaker = parts[i - 1].strip()
            if line := parts[i].strip():
                yield LLMResponse(text=line, character_name=self.speaker or response.character_name)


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
    # Captured plugin text keyed by position in events, including repeated events.
    plugin_prompts: dict[int, list[str]] = field(default_factory=dict)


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

        Tool results arrive in subsequent history. Exhaustion ends the turn.
        """
        ...
