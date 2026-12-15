"""Plugin callbacks for one chat session."""

from collections import defaultdict
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

from .Event import PluginEvent
from .Logger import log
from .projections.common import ProjectedStates


class _EventHooks(NamedTuple):
    should_reply: Callable[[PluginEvent], bool]
    prompt: Callable[[PluginEvent], str]


class PluginHooks:
    def __init__(self):
        self._events: dict[str, list[_EventHooks]] = defaultdict(list)
        self.status_generators: list[Callable[[ProjectedStates], list[tuple[str, Any]]]] = []

    def register_event(self, name: str, should_reply: Callable[[PluginEvent], bool], prompt: Callable[[PluginEvent], str]):
        self._events[name].append(_EventHooks(should_reply, prompt))

    def should_reply(self, event: PluginEvent) -> bool:
        for hooks in self._events.get(event.plugin_event_name, ()):
            try:
                if hooks.should_reply(event):
                    return True
            except Exception as e:
                log("error", f"Plugin reply check for {event.plugin_event_name} failed: {e}")
        return False

    def event_prompts(self, event: PluginEvent) -> Iterator[str]:
        for hooks in self._events.get(event.plugin_event_name, ()):
            try:
                text = hooks.prompt(event)
                if text:
                    yield text
            except Exception as e:
                log("error", f"Plugin prompt for {event.plugin_event_name} failed: {e}")

    def status_entries(self, states: ProjectedStates) -> Iterator[tuple[str, Any]]:
        for generate in self.status_generators:
            try:
                yield from generate(states)
            except Exception as e:
                log("error", f"Plugin status generator failed: {e}")
