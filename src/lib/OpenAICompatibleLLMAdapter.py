"""Compatibility for synchronous providers that expect OpenAI-style messages."""
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
import json
import re
from threading import RLock

from .ActionManager import ActionManager
from .Event import ConversationEvent, ToolEvent
from .Logger import CacheUsageStats, ModelUsageStats, PromptUsageStats, log, log_action_cache_usage, log_llm_usage
from .Models import LLMError, LLMModel, LLMResponse
from .PromptGenerator import PromptGenerator
from .Reply import ContextLLMModel, ReplyContext, ToolCall


def reply_provider(model: LLMModel, formatter: PromptGenerator, actions: ActionManager, *,
                   use_cache: bool, lock: RLock, is_current: Callable[[], bool]):
    if isinstance(model, ContextLLMModel):
        return model
    return OpenAICompatibleLLMAdapter(model, formatter, actions, use_cache, lock, is_current)


@dataclass
class OpenAICompatibleLLMAdapter:
    model: LLMModel
    formatter: PromptGenerator
    actions: ActionManager
    use_cache: bool
    lock: RLock
    is_current: Callable[[], bool]

    def generate_reply(self, context: ReplyContext) -> Iterator[LLMResponse | ToolCall | ModelUsageStats]:
        tools = [{"type": "function", "function": tool} for tool in context.tools]
        inputs = [e.content for e in context.pending_events if isinstance(e, ConversationEvent) and e.kind == "user"]
        use_cache = bool(self.use_cache and tools and inputs)
        if use_cache and not any(isinstance(e, ToolEvent) for e in context.pending_events):
            predicted = self.actions.predict_action(inputs[-1], tools)
            if predicted:
                log_action_cache_usage(
                    "assistant", provider=self.model.provider_name, model_name=self.model.model_name,
                    cache_usage=CacheUsageStats(llm_calls_saved=1),
                )
                for action in predicted:
                    yield self._tool_call(action)
                return

        prompt, stats = self.formatter.render_reply(context)
        if not self.is_current():
            return
        text, actions, usage = self.model.generate(messages=prompt, tools=tools)
        if not self.is_current():
            return
        if usage is not None:
            yield replace(usage, prompt_usage=stats)
        if not actions:
            yield from self._dialogue(text or "...")
            return
        for action in actions:
            yield self._tool_call(action)
        if use_cache and len(actions) == 1:
            self._verify(inputs[-1], actions[0], prompt, tools)

    @staticmethod
    def _dialogue(text: str) -> Iterator[LLMResponse]:
        """Decode the speaker labels requested by the OpenAI-compatible prompt."""
        parts = re.split(r'\[Speaker\s*:\s*([^\]\r\n]+)\]', text, flags=re.IGNORECASE)
        for i in range(0, len(parts), 2):
            if line := parts[i].strip():
                speaker = parts[i - 1].strip() if i else None
                yield LLMResponse(text=line, character_name=speaker)

    @staticmethod
    def _tool_call(action) -> ToolCall:
        return ToolCall(id=action.id, name=action.function.name, arguments=json.loads(action.function.arguments or "{}"))

    def _verify(self, user_input, action, prompt, tools):
        with self.lock:
            if not self.is_current():
                return
            state = self.actions.has_action_in_cache(user_input, action, tools)
            if state is False:
                self.actions.suggest_action_for_cache(user_input, action, tools)
                return
            if state == "confirmed":
                return

        try:
            _, actions, usage = self.model.generate(
                messages=[prompt[0], {"role": "user", "content": user_input}], tools=tools,
            )
            stats = PromptUsageStats(system_chars=len(prompt[0].get("content") or ""), conversation_chars=len(user_input))
            log_llm_usage("action_verification", model_usage=usage, prompt_usage=stats, llm_model=self.model)
            with self.lock:
                if actions and self.is_current():
                    self.actions.confirm_action_in_cache(user_input, actions[0], tools)
        except LLMError as error:
            log("error", "Cache: error during action verification", error)
