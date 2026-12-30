import asyncio
import json
import traceback
from collections.abc import Awaitable, Coroutine, Generator, Iterator
from functools import cached_property, partial
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from openai.types.chat import ChatCompletionMessageFunctionToolCall, ChatCompletionMessageToolCall
from time import time

from .Models import LLMModel, EmbeddingModel, LLMError, create_embedding_with_usage, LLMResponse
from .Runtime import provider_worker
from .Logger import (
    ModelUsageStats,
    PromptUsageStats,
    log,
    log_llm_usage,
    observe,
    tracer,
    show_chat_message,
)
from .Config import Config
from .CharacterManager import CharacterManager, ResolvedCharacter
from .Event import ConversationEvent, Event, GameEvent, StatusEvent, ToolEvent, PluginEvent, ProjectedEvent, MemoryEvent
from .EventManager import EventManager
from .ActionManager import ActionManager
from .PluginHooks import PluginHooks
from .Reply import ReplyContext, StatusContext, ToolCall
from .OpenAICompatibleLLMAdapter import reply_provider
from .PromptGenerator import PromptGenerator
from .TTS import TTS, TTSLine
from typing import Any, Callable, TYPE_CHECKING, final
from .actions.Actions import engine_boost, set_speed, fire_weapons, get_visuals
from .Projections import get_state_dict, ProjectedStates

if TYPE_CHECKING:
    from .PluginBase import PluginBase


@final
class Assistant:
    _reply_task: asyncio.Task | None = None
    _memory_generation = 0

    @cached_property
    def _model_slots(self):
        # Allow one replacement while an interrupted synchronous request drains.
        return asyncio.Semaphore(2)

    @cached_property
    def _vision_slots(self):
        return asyncio.Semaphore(2)

    def __init__(
        self,
        config: Config,
        enabled_game_events: list[str],
        event_manager: EventManager,
        action_manager: ActionManager,
        llmModel: LLMModel,
        tts: TTS,
        prompt_generator: PromptGenerator,
        embeddingModel: EmbeddingModel | None = None,
        disabled_game_events: list[str] | None = None,
        characters: CharacterManager | None = None,
        *,
        plugin_hooks: PluginHooks,
        get_status_context: Callable[[ProjectedStates], Awaitable[StatusContext]],
    ):
        self.characters = characters if characters is not None else CharacterManager(config)
        self.config = config
        self.enabled_game_events = enabled_game_events
        self.disabled_game_events = disabled_game_events if disabled_game_events is not None else []
        self.event_manager = event_manager
        self.action_manager = action_manager
        self.llmModel = llmModel
        self.tts = tts
        self.prompt_generator = prompt_generator
        self.get_status_context = get_status_context
        self.embeddingModel = embeddingModel
        self._turn_lock = event_manager.processing_lock
        self._generation = 0
        self._last_reset = 0
        self.reply_pending = False
        self.pending: list[Event] = []
        self.plugin_hooks = plugin_hooks
        self.is_summarizing = False
        self.background: list[Callable[[], Coroutine]] = []
        self.short_term_memories = []

    def on_event(self, event: Event, projected_states: ProjectedStates):
        # Skip disabled game events from entering the pending state
        if isinstance(event, GameEvent) or isinstance(event, StatusEvent):
            event_type = event.content.get('event') if isinstance(event, GameEvent) else event.status.get('event')
            if event_type in self.disabled_game_events:
                return

        with self._turn_lock:
            generation = self._generation
            self.pending.append(event)
            should_reply = self.should_reply(projected_states)
            if self._is_current(generation):
                self.reply_pending = should_reply

        if isinstance(event, MemoryEvent):
            self.short_term_memories.append(event)
            self.short_term_memories = self.short_term_memories[-5:]

        # Auto actions after a hyperspace jump: optional autobrake and/or autoscan
        try:
            if (isinstance(event, GameEvent) and event.content.get('event') == 'FSDJump' and
                    (self.config.get("qol_autoscan", False) or self.config.get("qol_autobrake", False))):
                if self.config.get("qol_autobrake"):
                    speed_args = {"speed": "Zero", "qol": True}
                    set_speed(speed_args, projected_states)

                if self.config.get("qol_autoscan"):
                    fire_args = {
                        "weaponType": "discovery_scanner",
                        "action": "fire",
                        "discoveryPrimary": self.config.get("discovery_primary_var", True),
                        "discoveryFiregroup": self.config.get("discovery_firegroup_var", 1),
                        "qol": True
                    }
                    fire_weapons(fire_args, projected_states)
            # if isinstance(event, ProjectedEvent) and event.content.get('event') == 'CarrierJumpCooldownComplete':
            #     log('debug', 'here could be a carrer jump')

        except Exception as e:
            log('error', 'Auto actions on FSDJump failed', e, traceback.format_exc())

        # Auto boost after dropping from supercruise at a station.
        try:
            if (isinstance(event, GameEvent) and event.content.get('event') == 'SupercruiseDestinationDrop' and
                    'MarketID' in event.content and self.config.get('qol_autoboost', False)):
                self.background.append(partial(asyncio.to_thread, engine_boost, {}, projected_states, True))
        except Exception as e:
            log('error', 'Auto boost on SupercruiseDestinationDrop failed', e, traceback.format_exc())

        if (isinstance(event, GameEvent) and event.content.get('event') == 'Screenshot' and
                not self.characters.is_in_active_call(projected_states) and
                self.config.get("vision_provider", '') != 'none' and
                self.characters.primary_profile.get('event_reactions', {}).get('Screenshot') == 'on'):
            self.background.append(partial(self._describe_screenshot, projected_states, self._last_reset))

        if isinstance(event, ConversationEvent) and event.kind == 'assistant':
            short_term = self.event_manager.get_short_term_memory(1000)
            # Rate-limit by wall-clock time since the last MemoryEvent summary
            last_memory_time = self.short_term_memories[-1].processed_at if len(self.short_term_memories) else 0.0
            conversational_messages = [1 for e in short_term if isinstance(e, ConversationEvent) or isinstance(e, ToolEvent)]
            
            log(prefix='info', message=f'Short-term memory length: {len(short_term)} events ({len(conversational_messages)} conversational) since {last_memory_time}, already summarizing: {self.is_summarizing}')
            if (len(conversational_messages) > 40 or len(short_term) > 120) and not self.is_summarizing and (time() - last_memory_time) >= 300:
                log('info', f'Starting summarization of {len(short_term[30:])} events into long-term memory')
                self.is_summarizing = True
                self.background.append(partial(self.summarize_memory, short_term[30:], self._memory_generation))

    async def _describe_screenshot(self, states: ProjectedStates, reset: int):
        args = {"query": "Describe what you see in the game."}
        async with provider_worker(self._vision_slots) as call:
            result = await call(get_visuals, args, states)
        if reset != self._last_reset:
            return
        self.event_manager.add_tool_call(
            [{"id": "auto-screenshot-1", "type": "function",
              "function": {"name": "getVisuals", "arguments": json.dumps(args)}}],
            [{"tool_call_id": "auto-screenshot-1", "role": "tool", "name": "getVisuals", "content": result}],
            ["Analyzing screenshot"],
        )

    def clear_conversation_state(self):
        with self._turn_lock:
            self._invalidate_response(preserve_retained=False)

    def reset_runtime_state(self):
        with self._turn_lock:
            self._invalidate_response(preserve_retained=False)
            self.short_term_memories = []

    def interrupt_response(self) -> None:
        """Discard obsolete output, but leave unanswered history for the next trigger."""
        with self._turn_lock:
            self._invalidate_response(preserve_retained=True)

    def _invalidate_response(self, *, preserve_retained: bool) -> None:
        self._generation += 1
        if not preserve_retained:
            self._memory_generation += 1
            self._last_reset = self._generation
        task, self._reply_task = self._reply_task, None
        if task is not None and not task.cancelling():
            task.get_loop().call_soon_threadsafe(task.cancel)
        self.reply_pending = False
        self.pending = []
        self.tts.abort(preserve_retained=preserve_retained)

    def queue_model_line(self, response: LLMResponse, projected_states: ProjectedStates | None = None, *,
                         reasons: list[str] | None = None, processed_at: float = 0.0) -> TTSLine | None:
        if not response.text or not response.text.strip():
            return None
        with self._turn_lock:
            character = self.characters.resolve_model(response.character_name, projected_states)
            if character is None:
                log('warn', f'Skipping utterance for inactive or unknown speaker: {response.character_name!r}')
                return None
            return self._queue_line(response.text, character, projected_states, reasons=reasons, processed_at=processed_at)

    def queue_plugin_line(self, plugin: 'PluginBase', response: LLMResponse, *, reaction_event: PluginEvent | None = None,
                          speak: bool = True, interrupt: bool = False, use_profile_voice: bool = True,
                          character_id: str | None = None, retain_on_interrupt: bool = False) -> TTSLine | None:
        if not response.text or not response.text.strip():
            return None
        if not plugin.plugin_manifest.guid.strip():
            log('warn', 'Skipping plugin utterance without a plugin GUID')
            return None
        with self._turn_lock:
            character = self.characters.resolve_plugin(plugin, character_id)
            if character is None:
                log('warn', f'Unknown or missing character ID {character_id!r} for {plugin.plugin_manifest.guid}')
                return None
            if speak and interrupt:
                self.interrupt_response()
            _, states = self.event_manager.get_current_state() if speak else (None, None)
            return self._queue_line(response.text, character, states, reaction_event=reaction_event,
                                    speak=speak, use_profile_voice=use_profile_voice, retain_on_interrupt=retain_on_interrupt)

    def _queue_line(self, text: str, character: ResolvedCharacter, states: ProjectedStates | None, *,
                    reasons: list[str] | None = None, processed_at: float = 0.0,
                    reaction_event: PluginEvent | None = None, speak: bool = True,
                    use_profile_voice: bool = True, retain_on_interrupt: bool = False) -> TTSLine | None:
        generation = self._generation
        recorded = False

        def was_interrupted() -> bool:
            return generation < self._last_reset if retain_on_interrupt else generation != self._generation

        def drop_if() -> bool:
            with self._turn_lock:
                return was_interrupted()

        def record() -> None:
            nonlocal recorded
            with self._turn_lock:
                if recorded or was_interrupted():
                    return
                recorded = True
                if speak:
                    self.event_manager.add_assistant_speaking()
                self.event_manager.add_conversation_event(
                    'assistant', text, processed_at=processed_at, reasons=reasons, character_name=character.name,
                    character_color=character.profile.get('color'), avatar_url=character.profile.get('avatar') if speak else None,
                    plugin_guid=character.plugin_guid, plugin_character_id=character.plugin_character_id,
                    plugin_event_name=reaction_event.plugin_event_name if reaction_event else None,
                )
                if reaction_event is not None:
                    self.event_manager.incoming.put(replace(
                        reaction_event, plugin_guid=character.plugin_guid,
                        plugin_character_id=character.plugin_character_id, has_conversation_line=True,
                    ))

        if not speak:
            record()
            return None

        def complete() -> None:
            with self._turn_lock:
                if recorded and generation >= self._last_reset and not self.tts.has_queued_items():
                    self.event_manager.add_assistant_complete_event()

        settings = self.characters.playback(character, states, use_profile_voice=use_profile_voice)
        plugin_options = {'retain_on_interrupt': retain_on_interrupt} if character.plugin_guid else {}
        return self.tts.say(text, context='speech' if character.plugin_guid else 'assistant',
                            on_start=record, on_complete=complete, drop_if=drop_if, **settings.kwargs(), **plugin_options)

    def _play_special(self, text: str, states: ProjectedStates, *, context: str) -> TTSLine:
        call = self.characters.call_npcs(states)
        speaker = call[0] if call else self.characters.primary
        settings = self.characters.playback(speaker, states)
        return self.tts.say(text, context=context, **settings.kwargs())

    def delete_logbook(self):
        with self._turn_lock:
            self._memory_generation += 1
            self.event_manager.long_term_memory.delete_all()
            self.short_term_memories.clear()

    def _commit_summary(self, generation, **summary):
        with self._turn_lock:
            if generation == self._memory_generation:
                self.event_manager.add_memory_event(**summary)

    async def summarize_memory(self, memory: list[Event], generation: int):
        try:
            async with provider_worker(self._model_slots) as call:
                if generation != self._memory_generation:
                    return
                result = await call(self._summarize, memory)
                if result is None or generation != self._memory_generation:
                    return
                response_text, metadata = result
                model_name, embedding = await call(
                    create_embedding_with_usage, self.embeddingModel, response_text, context="memory_create",
                )
                await call(
                    self._commit_summary, generation, model_name=model_name,
                    last_processed_at=metadata["time_until"], content=response_text or "Error",
                    metadata=metadata, embedding=embedding,
                )
        except Exception as error:
            log("error", "Error during memory summarization:", error, traceback.format_exc())
        finally:
            self.is_summarizing = False

    @observe()
    def _summarize(self, memory: list[Event]):
        memory_until = 0.0
        memory_since = float("inf")
        for event in memory:
            memory_since = min(memory_since, event.processed_at) if event.processed_at > 0 else memory_since
            memory_until = max(memory_until, event.processed_at)
        if memory_since > memory_until:
            memory_since = memory_until
        chat = []
        for event in memory:
            if isinstance(event, GameEvent) or isinstance(event, ProjectedEvent):
                if event.content.get('event') in self.disabled_game_events:
                    continue
                event_description = self.prompt_generator.get_event_template(event)
                if event_description:
                    chat.append(f"{event.content.get('timestamp', '')}: {event_description}")
            elif isinstance(event, StatusEvent):
                if event.status.get('event') in self.disabled_game_events:
                    continue
                if event.status.get('event','').lower() == 'status':
                    continue
                event_description = self.prompt_generator.get_status_event_template(event)
                if event_description:
                    chat.append(f"{event.status.get('timestamp', '')}: {event_description}")
            elif isinstance(event, ConversationEvent):
                if event.kind not in ['user', 'assistant']:
                    continue
                message = PromptGenerator.conversation_message(event)
                speaker = (event.character_name or '').strip() if event.kind == 'assistant' else ''
                prefix = '' if event.kind == 'assistant' and event.plugin_guid else f'{speaker or event.kind}: '
                chat.append(f"{event.timestamp} {prefix}{message['content']}")
        for mem in self.short_term_memories:
            chat.append(mem.timestamp +' [Previous Memory]: '+ mem.content)
        chat_text = '\n'.join(reversed(chat))

        if not self.llmModel:
            log('warn', 'LLM model not configured, cannot summarize memories.')
            return

        if not self.embeddingModel:
            log('warn', 'Embeddings model not configured, cannot summarize memories.')
            return
        system_prompt = (
            "You are a helpful assistant in Elite Dangerous that summarizes events and conversation into short concise notes for long-term memory storage. "
            "Only include important information that is not already stored in long-term memory. "
            "Do not include unimportant information, irrelevant details or repeated information. "
            "Do not include any timestamps in the summary.\n"
            "Keep it short to about 5 sentences."
        )
        user_prompt = "Summarize the following events into short concise notes for long-term memory storage:\n<conversation>\n" + (chat_text) + "\n</conversation>"
        response_text, _, model_usage = self.llmModel.generate(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        prompt_usage = PromptUsageStats(system_chars=len(system_prompt), memory_chars=len(user_prompt))
        log_llm_usage("memory_create", model_usage=model_usage, prompt_usage=prompt_usage, llm_model=self.llmModel)
        return response_text or "", {
            "original_text": chat_text, "event_count": len(memory),
            "time_until": memory_until, "time_since": memory_since,
        }

    @observe()
    def execute_actions(self, actions: list[ChatCompletionMessageToolCall], projected_states: ProjectedStates, available_tools: list[dict] | None = None):
        self._execute_actions(actions, projected_states, available_tools)

    def _execute_actions(self, actions: list[ChatCompletionMessageToolCall], projected_states: ProjectedStates,
                         available_tools: list[dict] | None, *, generation: int | None = None,
                         processed_at: float | None = None):
        def report_processing(tool_call_id: str, name: str, content: object) -> None:
            with self._turn_lock:
                if self._is_current(generation):
                    self.event_manager.add_tool_processing(tool_call_id, name, content)

        announced_acting = False
        for action in actions:
            with self._turn_lock:
                if not self._is_current(generation):
                    return
            if available_tools is not None and not any(
                tool.get("function", {}).get("name") == action.function.name for tool in available_tools
            ):
                log('error', f"Model requested unavailable tool: {action.function.name}")
                continue
            action_input_desc = self.action_manager.getActionDesc(action, projected_states)
            with self._turn_lock:
                if not self._is_current(generation):
                    return
                if generation is not None and not announced_acting:
                    self.event_manager.add_assistant_acting()
                    announced_acting = True
                if action_input_desc:
                    spoken_action_desc = (
                        "Searching"
                        if self.config.get("mute_search", False) and action.function.name == "web_search_agent"
                        else action_input_desc
                    )
                    self._play_special(spoken_action_desc, projected_states, context="assistant_acting")
            action_result = self.action_manager.runAction(
                action,
                projected_states,
                processing_callback=report_processing,
            )
            with self._turn_lock:
                if not self._is_current(generation):
                    return
                self.event_manager.add_tool_call(
                    [action.model_dump()], [action_result], [action_input_desc] if action_input_desc else None,
                    processed_at=processed_at,
                )


    def _is_current(self, generation: int | None) -> bool:
        return generation is None or generation == self._generation

    @property
    def is_replying(self) -> bool:
        return self._reply_task is not None

    def _reserve_reply(self, task: asyncio.Task):
        with self._turn_lock:
            if self._reply_task is not task or not self.reply_pending:
                return None
            self.reply_pending = False
            events = list(reversed(self.event_manager.get_short_term_memory(150)))
            self.pending = []
            return self._generation, events

    def _reply_tools(self, states: ProjectedStates) -> list[dict]:
        in_call = self.characters.is_in_active_call(states)
        status = get_state_dict(states, "CurrentStatus")
        flags = status.get("flags") or {}
        mode = None
        if (status.get("flags2") or {}).get("OnFoot"):
            mode = "humanoid"
        elif flags.get("InMainShip"):
            mode = "mainship"
        elif flags.get("InSRV") and get_state_dict(states, "ShipInfo").get("fighter_loadout") == "base":
            mode = "nomad"
        elif flags.get("InFighter"):
            mode = "fighter"
        elif flags.get("InSRV"):
            mode = "buggy"
        return self.action_manager.getToolsList(
            mode, self.config["game_actions_var"], self.config["web_search_actions_var"],
            self.config["ui_actions_var"], self.config.get("allowed_actions", {}), bool(flags.get("Docked")),
            call_mode=in_call,
        )

    def _reply_outputs(
        self, events: list[Event], pending: list[Event], states: ProjectedStates, tools: list[dict], generation: int,
        status: StatusContext,
    ) -> Generator[LLMResponse | ToolCall | ModelUsageStats, None, None]:
        call_npcs = self.characters.call_npcs(states)
        in_call = bool(call_npcs)
        characters = (
            tuple((npc.name, npc.prompt) for npc in call_npcs)
            if in_call else self.characters.active_prompts
        )
        npcs = (
            () if in_call
            else tuple((npc.name, npc.prompt) for npc in self.characters.conversation_npcs(states) if npc.name)
        )
        event_responders = (
            {} if in_call else {
                index: names for index, event in enumerate(events)
                if event.responded_at is None and (names := self.characters.responders(event, states))
            }
        )
        context = deepcopy(ReplyContext(
            commander_name=self.config["commander_name"], characters=characters,
            npcs=npcs, call_mode=in_call,
            events=events, pending_events=pending, memories=self.event_manager.get_latest_memories(limit=5),
            projected_states=states, status=status,
            plugin_status=list(self.plugin_hooks.status_entries(states)), tools=[tool["function"] for tool in tools],
            event_responders=event_responders,
            plugin_prompts={
                index: list(self.plugin_hooks.event_prompts(event))
                for index, event in enumerate(events)
                if isinstance(event, PluginEvent) and not event.has_conversation_line
            },
        ))
        with self._turn_lock:
            if not self._is_current(generation):
                return
        provider = reply_provider(
            self.llmModel, self.prompt_generator, self.action_manager,
            use_cache=self.config["use_action_cache_var"], lock=self._turn_lock,
            is_current=lambda: self._is_current(generation),
        )
        yield from provider.generate_reply(context)

    def _publish_line(self, generation, output, states, reasons, processed_at):
        with self._turn_lock:
            if self._is_current(generation):
                return self.queue_model_line(output, states, reasons=reasons, processed_at=processed_at)

    def _dispatch_tools(self, output, states, tools, generation, processed_at):
        if isinstance(output, ToolCall):
            actions = [ChatCompletionMessageFunctionToolCall(
                id=output.id, type="function",
                function={"name": output.name, "arguments": json.dumps(output.arguments)},
            )]
        else:
            raise LLMError(f"Unexpected reply output: {type(output).__name__}")
        # A toggle may have changed since the model was offered these tools.
        enabled = self._reply_tools(states) if tools else []
        available = [tool for tool in tools if tool in enabled]
        self._execute_actions(actions, states, available, generation=generation, processed_at=processed_at)

    @tracer.start_as_current_span("assistant.reply")
    async def reply(self, projected_states: ProjectedStates) -> None:
        """Consume attributed lines, usage and actions in provider order."""
        task = asyncio.current_task()
        assert task is not None
        if self.is_replying or not self.reply_pending:
            return
        self._reply_task = task
        try:
            async with provider_worker(self._model_slots) as call:
                turn = await call(self._reserve_reply, task)
                if turn is None:
                    return
                generation, events = turn
                pending = [event for event in events if event.responded_at is None]
                processed_at = max((event.processed_at for event in events), default=0.0)
                reasons = [
                    event.content.get("event", event.kind) if isinstance(event, GameEvent) else event.kind
                    for event in pending if event.kind in ("user", "game", "tool", "status")
                ]
                use_tools = any(event.kind in ("user", "tool") for event in pending)
                tools = await call(self._reply_tools, projected_states) if use_tools else []
                status = await self.get_status_context(projected_states)
                outputs = self._reply_outputs(events, pending, projected_states, tools, generation, status)
                last_line = None
                end = object()
                try:
                    while self._is_current(generation):
                        output = await call(next, outputs, end)
                        if output is end or not self._is_current(generation):
                            break
                        if isinstance(output, LLMResponse):
                            line = await call(self._publish_line, generation, output, projected_states, reasons, processed_at)
                            if line is not None:
                                last_line = line
                        elif isinstance(output, ModelUsageStats):
                            await call(log_llm_usage, "assistant", model_usage=output,
                                       prompt_usage=output.prompt_usage or PromptUsageStats(), llm_model=self.llmModel)
                        else:
                            await call(self._dispatch_tools, output, projected_states, tools, generation, processed_at)
                finally:
                    close = call(outputs.close)
                    if not task.cancelling():
                        await asyncio.shield(close)
            if last_line is not None and self._is_current(generation):
                await last_line.wait_completed()
        except asyncio.CancelledError:
            if self._reply_task is task:
                await asyncio.to_thread(self.interrupt_response)
                raise
            if task.uncancel():  # Only consume the interruption for this turn.
                raise
        except Exception as error:
            log("debug", "LLM error during reply:", error, traceback.format_exc())
            if self._reply_task is task:
                message = str(error) if isinstance(error, LLMError) else "An unknown error occurred during reply"
                show_chat_message("error", "LLM Error:", message)
        finally:
            if self._reply_task is task:
                self._reply_task = None

    def should_reply(self, states:dict[str, Any]):
        if len(self.pending) == 0:
            return False

        in_call = self.characters.is_in_active_call(states)
        crew = self.characters.active_crew
        for event in self.pending:
            # check if pending contains conversational events
            if isinstance(event, ConversationEvent) and event.kind == "user":
                if getattr(event, 'do_not_reply', False):
                    continue
                return True

            if isinstance(event, ToolEvent):
                if getattr(event, 'do_not_reply', False):
                    continue
                return True

            if not in_call and any(member.reacts_to(event, states) for member in crew):
                return True

            if not in_call and isinstance(event, PluginEvent) and self.plugin_hooks.should_reply(event):
                return True

        return False

    @observe()
    def web_search(self, query: str, projected_states: ProjectedStates):
        action_name = 'web_search_agent'
        action_descriptor = self.action_manager.actions.get(action_name)
        
        if not action_descriptor:
            log('error', f"Action {action_name} not found")
            return


        method = action_descriptor.get('method')
        args = {'query': query}
        spoken_search_text = "Searching" if self.config.get("mute_search", False) else f"Searching: {query}"
        request = [{
            "id": f"call_{int(datetime.now().timestamp())}",
            "type": "function",
            "function": {
                "name": action_name,
                "arguments": json.dumps(args)
            }
        }]
        self._play_special(
            spoken_search_text,
            projected_states,
            context="web_search",
        )
        
        try:
            result_content = method(args, projected_states)
            if isinstance(result_content, Iterator):
                while True:
                    try:
                        processing_result = next(result_content)
                    except StopIteration as stop:
                        result_content = stop.value
                        break
                    self.event_manager.add_tool_processing(request[0]['id'], action_name, processing_result)
        except Exception as e:
            log('error', f"Error executing {action_name}", e)
            result_content = f"Error: {e}"

        results = [{
            "tool_call_id": request[0]['id'],
            "role": "tool",
            "name": action_name,
            "content": result_content
        }]
        
        # Add tool event, also not triggering a reply
        self.event_manager.add_conversation_event('user', query)
        self.event_manager.add_tool_call(request, results, [f"Searching: {query}"])
