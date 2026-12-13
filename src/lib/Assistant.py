import json
import traceback
from collections.abc import Generator, Iterator
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from datetime import datetime
from openai.types.chat import ChatCompletionMessageFunctionToolCall, ChatCompletionMessageToolCall
from time import time

from .Models import LLMModel, StreamingLLMModel, EmbeddingModel, LLMError, create_embedding_with_usage, LLMResponse, LLMTextDelta
from .Logger import bind_usage_recorder
from .Logger import (
    CacheUsageStats,
    ModelUsageStats,
    PromptUsageStats,
    log,
    log_action_cache_usage,
    log_llm_usage,
    observe,
    show_chat_message,
)
from .Config import Config
from .CharacterManager import CharacterManager, ResolvedCharacter
from .Database import QuestDatabase, QuestState
from .Event import ConversationEvent, Event, GameEvent, StatusEvent, ToolEvent, PluginEvent, ProjectedEvent, MemoryEvent, QuestEvent
from .EventManager import EventManager
from .ActionManager import ActionManager
from .PluginHooks import PluginHooks
from .Reply import ContextLLMModel, ReplyContext, StatusContext, ToolCall, speech_outputs
from .PromptGenerator import PromptGenerator
from .TTS import TTS, TTSLine
from typing import Any, Callable, TYPE_CHECKING, final
import yaml
from threading import Thread
from .actions.Actions import engine_boost, set_speed, fire_weapons, get_visuals
from .Projections import get_state_dict, ProjectedStates
from .QuestCatalogManager import remove_orphaned_quest_states

if TYPE_CHECKING:
    from .PluginBase import PluginBase

FALLBACK_STAGE_ID = "__fallback__"

@final
class Assistant:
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
        get_status_context: Callable[[ProjectedStates], StatusContext],
        quest_db: QuestDatabase | None = None,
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
        self.is_replying = False
        self.reply_pending = False
        self.pending: list[Event] = []
        self.plugin_hooks = plugin_hooks
        self.is_summarizing = False
        self.short_term_memories = []
        self.quest_db = quest_db if quest_db is not None else QuestDatabase()
        self.quest_catalog: dict[str, dict[str, Any]] = {}
        self.quest_actors: dict[str, dict[str, Any]] = {}
        self.quests_loaded = False
        self.quest_version = "0"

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
                Thread(target=engine_boost, args=({}, projected_states, True), daemon=True).start()
        except Exception as e:
            log('error', 'Auto boost on SupercruiseDestinationDrop failed', e, traceback.format_exc())

        # Auto action on Screenshot: get visual description
        try:
            if (isinstance(event, GameEvent) and event.content.get('event') == 'Screenshot' and
                    self.config.get("vision_provider", '') != 'none') and self.characters.primary_profile.get('event_reactions', {}).get('Screenshot') == 'on':

                visual_args = {"query": "Describe what you see in the game."}
                visual_result = get_visuals(visual_args, projected_states)

                request = [{"id": "auto-screenshot-1", "type": "function", "function": {"name": "getVisuals", "arguments": json.dumps(visual_args)}}]
                results = [{"tool_call_id": "auto-screenshot-1", "role": "tool", "name": "getVisuals", "content": visual_result}]
                descriptions = ["Analyzing screenshot"]
                
                self.event_manager.add_tool_call(request, results, descriptions)
        except Exception as e:
            log('error', 'Auto action on Screenshot failed', e, traceback.format_exc())

        if isinstance(event, ConversationEvent) and event.kind == 'assistant':
            short_term = self.event_manager.get_short_term_memory(1000)
            # Rate-limit by wall-clock time since the last MemoryEvent summary
            last_memory_time = self.short_term_memories[-1].processed_at if len(self.short_term_memories) else 0.0
            conversational_messages = [1 for e in short_term if isinstance(e, ConversationEvent) or isinstance(e, ToolEvent)]
            
            log(prefix='info', message=f'Short-term memory length: {len(short_term)} events ({len(conversational_messages)} conversational) since {last_memory_time}, already summarizing: {self.is_summarizing}')
            if (len(conversational_messages) > 40 or len(short_term) > 120) and not self.is_summarizing and (time() - last_memory_time) >= 300:
                log('info', f'Starting summarization of {len(short_term[30:])} events into long-term memory')
                self.is_summarizing = True
                Thread(target=bind_usage_recorder(self.summarize_memory), args=(short_term[30:],), daemon=True).start()

        if (isinstance(event, GameEvent) and event.content.get('event') == 'LoadGame'):
            self._load_quests()

        try:
            self._process_active_quests(event, projected_states)
        except Exception as e:
            log('error', 'Quest processing failed', e, traceback.format_exc())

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
            self._last_reset = self._generation
        self.is_replying = False
        self.reply_pending = False
        self.pending = []
        self.tts.abort(preserve_retained=preserve_retained)

    def _get_quests_path(self) -> Path:
        return Path(__file__).resolve().parent.parent / "data" / "quests.yaml"

    def _get_quest_audio_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "data" / "audio"

    def queue_model_line(self, response: LLMResponse, projected_states: ProjectedStates | None = None, *,
                         reasons: list[str] | None = None, processed_at: float = 0.0) -> TTSLine | None:
        if not response.text or not response.text.strip():
            return None
        with self._turn_lock:
            character = self.characters.resolve_model(response.character_name)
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
        settings = self.characters.playback(self.characters.primary, states)
        return self.tts.say(text, context=context, **settings.kwargs())

    def _resolve_quest_audio_path(self, file_name: str) -> Path | None:
        normalized_name = file_name.replace("\\", "/")
        if "/" in normalized_name:
            return None
        if not normalized_name.lower().endswith((".mp3", ".wav")):
            return None
        return self._get_quest_audio_dir() / normalized_name

    def _load_quests(self) -> None:
        try:
            quests_path = self._get_quests_path()
            if not quests_path.exists():
                log('warn', f"Quest file not found: {quests_path}")
                self.quest_catalog = {}
                self.quests_loaded = False
                return
            with quests_path.open('r', encoding='utf-8') as handle:
                data = yaml.safe_load(handle) or {}
            self.quest_version = str(data.get('version', '0'))
            raw_actors = data.get('actors', [])
            if not isinstance(raw_actors, list):
                raw_actors = []
            actors: list[dict[str, Any]] = []
            for actor in raw_actors:
                if not isinstance(actor, dict):
                    continue
                actor_id = actor.get('id')
                if isinstance(actor_id, str):
                    normalized_actor = dict(actor)
                    normalized_actor.setdefault('prompt', '')
                    normalized_actor.setdefault('name_color', '#2196F3')
                    actors.append(normalized_actor)
            self.quest_actors = {actor["id"]: actor for actor in actors}
            raw_quests = data.get('quests', [])
            if not isinstance(raw_quests, list):
                log('warn', 'Quest file format invalid: quests is not a list')
                self.quest_catalog = {}
                self.quest_actors = {}
                self.quests_loaded = False
                return
            quests: list[dict[str, Any]] = []
            for quest in raw_quests:
                if not isinstance(quest, dict):
                    continue
                quest_id = quest.get('id')
                if isinstance(quest_id, str):
                    quests.append(quest)
            self.quest_catalog = {quest["id"]: quest for quest in quests}
            self._sync_quests_to_db()
            self.quests_loaded = True
            log('info', f"Loaded {len(self.quest_catalog)} quests from {quests_path}")
            # self.event_manager.add_quest_event({
            #     "event": "QuestEvent",
            #     "action": "load_quests",
            #     "version": self.quest_version,
            #     "quest_count": len(self.quest_catalog),
            # })
        except Exception as e:
            log('error', 'Failed to load quests', e, traceback.format_exc())
            self.quest_catalog = {}
            self.quest_actors = {}
            self.quests_loaded = False

    def _sync_quests_to_db(self) -> None:
        remove_orphaned_quest_states(self.quest_db, set(self.quest_catalog.keys()))
        for quest_id, quest in self.quest_catalog.items():
            existing = self.quest_db.get(quest_id)
            stage_id = self._get_initial_stage_id(quest)
            if not stage_id:
                log('warn', f"Quest '{quest_id}' has no valid initial stage id, skipping")
                continue
            active = bool(quest.get('active', False))
            if existing is None:
                self.quest_db.set(quest_id, stage_id, active, self.quest_version)
                log('info', f"Quest '{quest_id}' initialized at stage '{stage_id}', active={active}")
                continue
            existing_version = existing.get('version')
            if self._is_newer_version(self.quest_version, existing_version):
                self.quest_db.set(quest_id, stage_id, active, self.quest_version)
                log('info', f"Quest '{quest_id}' updated to version {self.quest_version}")

    def _process_active_quests(self, event: Event, projected_states: ProjectedStates) -> None:
        if not self.quests_loaded:
            self._load_quests()

        if not self.quests_loaded or not self.quest_catalog:
            return
        quest_states = self.quest_db.get_all()
        for state in quest_states:
            if not state["active"]:
                continue
            quest_id = state["quest_id"]
            stage_id = state["stage_id"]
            log('debug', f"Quest '{quest_id}' active at stage '{stage_id}'")
            quest_def = self.quest_catalog.get(quest_id)
            if not quest_def:
                log('warn', f"Quest '{quest_id}' missing from catalog")
                continue
            stage_def = self._get_stage_def(quest_def, stage_id)
            if not stage_def:
                log('warn', f"Quest '{quest_id}' stage '{stage_id}' missing from catalog")
                continue
            self._evaluate_quest_stage(quest_def, stage_def, state, event, projected_states)
            fallback_stage_def = self._get_fallback_stage_def(quest_def)
            if fallback_stage_def:
                self._evaluate_quest_stage(
                    quest_def,
                    fallback_stage_def,
                    state,
                    event,
                    projected_states,
                )

    def _get_stage_def(self, quest_def: dict[str, Any], stage_id: str | None) -> dict[str, Any] | None:
        if not stage_id:
            return None
        for stage in quest_def.get('stages', []):
            if stage.get('id') == stage_id:
                return stage
        return None

    def _get_fallback_stage_def(self, quest_def: dict[str, Any]) -> dict[str, Any] | None:
        fallback_stage = quest_def.get('fallback_stage')
        if isinstance(fallback_stage, dict):
            return fallback_stage
        return None

    def _get_first_non_fallback_stage(self, stages: list[Any]) -> dict[str, Any] | None:
        for stage in stages:
            if isinstance(stage, dict):
                return stage
        return None

    def _get_initial_stage_id(self, quest_def: dict[str, Any]) -> str | None:
        stages = quest_def.get('stages', [])
        if not isinstance(stages, list):
            return None
        initial_stage_id = quest_def.get('initial_stage_id')
        if isinstance(initial_stage_id, str):
            for stage in stages:
                if isinstance(stage, dict) and stage.get('id') == initial_stage_id:
                    return initial_stage_id
            log('warn', f"Quest '{quest_def.get('id', 'unknown')}' initial_stage_id '{initial_stage_id}' not found in stages")
        first_stage = self._get_first_non_fallback_stage(stages)
        if not isinstance(first_stage, dict):
            return None
        stage_id = first_stage.get('id')
        return stage_id if isinstance(stage_id, str) else None

    def _evaluate_quest_stage(
        self,
        quest_def: dict[str, Any],
        stage_def: dict[str, Any],
        state: QuestState,
        event: Event,
        projected_states: ProjectedStates,
    ) -> None:
        conditions = stage_def.get('conditions', [])
        if conditions and not self._conditions_met(conditions, event, projected_states):
            return
        plan = stage_def.get('plan', [])
        if not plan:
            return
        self._trigger_quest_stage_plan(quest_def, stage_def, state, event, projected_states)

    def _conditions_met(self, conditions: list[dict[str, Any]], event: Event, projected_states: ProjectedStates) -> bool:
        for condition in conditions:
            if not isinstance(condition, dict):
                return False
            source = condition.get('source')
            if not isinstance(source, str):
                return False
            path = condition.get('path', '')
            if not isinstance(path, str):
                return False
            operator = condition.get('operator', 'equals')
            if not isinstance(operator, str):
                operator = 'equals'
            expected = condition.get('value')
            actual = self._resolve_condition_value(source, path, event)
            if not self._compare_condition(actual, expected, operator):
                log('debug', f"Quest condition failed: source={source} path={path} operator={operator} expected={expected} actual={actual}")
                return False
        return True

    def _resolve_condition_value(self, source: str, path: str, event: Event) -> Any:
        if source == 'event':
            return self._resolve_event_value(path, event)
        return None

    def _resolve_event_value(self, path: str, event: Event) -> Any:
        if not path:
            return None
        event_data: dict[str, Any] | None = None
        if isinstance(event, GameEvent):
            event_data = dict(event.content)
        elif isinstance(event, StatusEvent):
            event_data = event.status
        if event_data is None:
            return None
        normalized = path
        if normalized.startswith('event.'):
            normalized = normalized[len('event.'):]
        return self._get_nested_value(event_data, normalized)

    def _get_nested_value(self, data: Any, path: str) -> Any:
        if path == '':
            return data
        current = data
        for part in path.split('.'):
            if isinstance(current, dict):
                if part not in current:
                    return None
                current = current.get(part)
            elif hasattr(current, part):
                current = getattr(current, part)
            else:
                return None
        return current

    def _compare_condition(self, actual: Any, expected: Any, operator: str) -> bool:
        if operator in ('equals', '=='):
            return self._values_equal(actual, expected)
        log('debug', f"Quest condition operator not supported: {operator}")
        return False

    def _values_equal(self, actual: Any, expected: Any) -> bool:
        if actual is None:
            return False
        if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
            return float(actual) == float(expected)
        if isinstance(actual, str) and isinstance(expected, (int, float)):
            try:
                return float(actual) == float(expected)
            except ValueError:
                return False
        if isinstance(actual, (int, float)) and isinstance(expected, str):
            try:
                return float(actual) == float(expected)
            except ValueError:
                return False
        return actual == expected

    def _trigger_quest_stage_plan(self, quest_def: dict[str, Any], stage_def: dict[str, Any], state: QuestState, event: Event, projected_states: ProjectedStates) -> None:
        quest_id = quest_def.get('id', 'unknown')
        stage_id = stage_def.get('id', 'unknown')
        plan = stage_def.get('plan', [])
        log('debug', f"Quest '{quest_id}' stage '{stage_id}' conditions met. Plan: {plan}")
        for step in plan:
            if not isinstance(step, dict):
                continue
            if not self._quest_step_conditions_met(step, event, projected_states):
                continue
            action_entries = step.get('actions')
            if not isinstance(action_entries, list) or not action_entries:
                continue
            for action_entry in action_entries:
                if not isinstance(action_entry, dict):
                    continue
                self._execute_quest_action(action_entry, quest_def, state, event, projected_states)

    def _quest_step_conditions_met(self, step: dict[str, Any], event: Event, projected_states: ProjectedStates) -> bool:
        step_conditions = step.get('conditions')
        if not isinstance(step_conditions, list):
            return False
        return self._conditions_met(step_conditions, event, projected_states)

    def _execute_quest_action(self, step: dict[str, Any], quest_def: dict[str, Any], state: QuestState, event: Event, projected_states: ProjectedStates) -> None:
        action = step.get('action')
        if action == 'log':
            message = step.get('message', '')
            if message:
                log('debug', message)
            return
        if action == 'advance_stage':
            target_stage_id = step.get('target_stage_id') or step.get('stage_id')
            self._advance_quest_stage(quest_def, target_stage_id, state["quest_id"])
            return
        if action == 'set_active':
            target_quest_id = step.get('quest_id')
            if not isinstance(target_quest_id, str) or not target_quest_id:
                return
            active_value = step.get('active')
            if active_value is None:
                active_value = True
            if not isinstance(active_value, bool):
                return
            existing = self.quest_db.get(target_quest_id)
            if existing is None:
                target_def = self.quest_catalog.get(target_quest_id)
                initial_stage_id = self._get_initial_stage_id(target_def) if isinstance(target_def, dict) else None
                if isinstance(initial_stage_id, str):
                    self.quest_db.set(target_quest_id, initial_stage_id, active_value, self.quest_version)
                    log('info', f"Quest '{target_quest_id}' set active={active_value} (initialized)")
            else:
                self.quest_db.set_active(target_quest_id, active_value)
                log('info', f"Quest '{target_quest_id}' set active={active_value}")
            target_def = self.quest_catalog.get(target_quest_id, {})
            quest_title = target_def.get('title') if isinstance(target_def, dict) else None
            self.event_manager.add_quest_event({
                "event": "QuestEvent",
                "action": "set_active",
                "quest_id": target_quest_id,
                "quest_title": quest_title,
                "active": active_value,
            })
            return
        if action == 'play_sound':
            file_name = step.get('file_name')
            transcription = step.get('transcription')
            actor_id = step.get('actor_id')
            actor_voice = None
            actor_name = None
            actor_name_color = None
            avatar_url = None
            actor_prompt = None
            if not isinstance(file_name, str) or not file_name:
                log('warn', "Quest action play_sound missing or invalid file_name")
                return
            audio_path = self._resolve_quest_audio_path(file_name)
            if audio_path is None:
                log('warn', f"Quest action play_sound has unsafe or invalid file_name: {file_name}")
                return
            if not audio_path.exists():
                log('warn', f"Quest action play_sound file not found: {audio_path}")
                return
            if not isinstance(transcription, str):
                log('warn', f"Quest action play_sound missing or invalid transcription")
                return
            if actor_id is not None and not isinstance(actor_id, str):
                log('warn', "Quest action play_sound has invalid actor_id")
                actor_id = None
            if actor_id:
                actor = self.quest_actors.get(actor_id)
                if isinstance(actor, dict):
                    voice = actor.get('voice')
                    if isinstance(voice, str) and voice:
                        actor_voice = voice
                    actor_name_value = actor.get('name')
                    if isinstance(actor_name_value, str) and actor_name_value:
                        actor_name = actor_name_value
                    actor_name_color_value = actor.get('name_color')
                    if isinstance(actor_name_color_value, str) and actor_name_color_value:
                        actor_name_color = actor_name_color_value
                    avatar_url_value = actor.get('avatar_url')
                    if isinstance(avatar_url_value, str) and avatar_url_value:
                        avatar_url = avatar_url_value
                    prompt_value = actor.get('prompt')
                    if isinstance(prompt_value, str) and prompt_value:
                        actor_prompt = prompt_value
            self.event_manager.add_play_sound(
                file_name,
                transcription,
                actor_id,
                actor_voice,
                actor_name,
                actor_name_color,
                avatar_url,
                actor_prompt,
            )
            return
        if action == 'npc_message':
            actor_id = step.get('actor_id')
            transcription = step.get('transcription')
            if not isinstance(actor_id, str) or not actor_id:
                log('warn', "Quest action npc_message missing or invalid actor_id")
                return
            if not isinstance(transcription, str) or not transcription:
                log('warn', "Quest action npc_message missing or invalid transcription")
                return
            actor = self.quest_actors.get(actor_id)
            if not isinstance(actor, dict):
                log('warn', f"Quest action npc_message actor '{actor_id}' not found")
                return
            actor_voice = actor.get('voice')
            if not isinstance(actor_voice, str) or not actor_voice:
                actor_voice = None
            actor_prompt = actor.get('prompt')
            actor_name = actor.get('name')
            actor_name_color = actor.get('name_color')
            avatar_url = actor.get('avatar_url')
            self.event_manager.add_npc_message(
                actor_id=actor_id,
                voice=actor_voice,
                transcription=transcription,
                actor_name=actor_name if isinstance(actor_name, str) else None,
                actor_name_color=actor_name_color if isinstance(actor_name_color, str) else None,
                avatar_url=avatar_url if isinstance(avatar_url, str) else None,
                prompt=actor_prompt if isinstance(actor_prompt, str) else None,
            )
            return

    def _advance_quest_stage(self, quest_def: dict[str, Any], target_stage_id: str | None, quest_id: str | None) -> None:
        if not quest_id or not target_stage_id:
            return
        if target_stage_id == FALLBACK_STAGE_ID:
            log('warn', f"Quest '{quest_id}' cannot advance to fallback stage '{FALLBACK_STAGE_ID}'")
            return
        stages = quest_def.get('stages', [])
        stage_ids = [stage.get('id') for stage in stages]
        if target_stage_id not in stage_ids:
            return
        stage_def = self._get_stage_def(quest_def, target_stage_id)
        stage_description = stage_def.get('description') if isinstance(stage_def, dict) else None
        stage_instructions = stage_def.get('instructions') if isinstance(stage_def, dict) else None
        stage_name = None
        if isinstance(stage_def, dict):
            stage_name = stage_def.get('title') or stage_def.get('name') or stage_def.get('id')
        version_state = self.quest_db.get(quest_id)
        stored_version = (version_state.get('version') if version_state else None) or self.quest_version
        self.quest_db.set(quest_id, target_stage_id, True, stored_version)
        log('info', f"Quest '{quest_id}' advanced to stage '{target_stage_id}'")
        self.event_manager.add_quest_event({
            "event": "QuestEvent",
            "action": "advance_stage",
            "quest_id": quest_id,
            "quest_title": quest_def.get('title'),
            "stage_id": target_stage_id,
            "stage_name": stage_name or target_stage_id,
            "stage_description": stage_description,
            "stage_instructions": stage_instructions,
        })

    def _is_newer_version(self, candidate: str, current: str | None) -> bool:
        if current is None:
            return True
        candidate_parts = self._parse_version(candidate)
        current_parts = self._parse_version(current)
        return candidate_parts > current_parts

    def _parse_version(self, value: str) -> tuple[int, ...]:
        parts: list[int] = []
        for item in value.split('.'):
            try:
                parts.append(int(item))
            except ValueError:
                parts.append(0)
        return tuple(parts)
    @observe()
    def summarize_memory(self, memory: list[Event]):
        try:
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

            (model_name, embedding) = create_embedding_with_usage(
                self.embeddingModel, response_text or "", context="memory_create",
            )

            self.event_manager.add_memory_event(
                model_name=model_name,
                last_processed_at=memory_until,
                content=response_text or 'Error',
                metadata={"original_text": chat_text, "event_count": len(memory), "time_until": memory_until, "time_since": memory_since},
                embedding=embedding
            )
            log('info', f'Summarized {len(memory)} events into long-term memory up to {memory_until}')
        except Exception as e:
            log("error", "Error during memory summarization:", e, traceback.format_exc())
        finally:
            self.is_summarizing = False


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


    def verify_action(self, user_input: str, action: ChatCompletionMessageToolCall, prompt: list, tools: list,
                      *, generation: int | None = None):
        """ Verify the action prediction by sending the user input without any context to the model and check if the action is still predicted """
        log("debug", "Cache: Verifying action", user_input, action)
        
        with self._turn_lock:
            if not self._is_current(generation):
                return
            cache_state = self.action_manager.has_action_in_cache(user_input, action, tools)
            if cache_state is False:
                self.action_manager.suggest_action_for_cache(user_input, action, tools)
                return
        
        if cache_state == "confirmed":
            log("debug", "Cache: Action already confirmed in cache, skipping verification")
            return
        
        # confirm the action by sending the user input to the model without any context

        try:
            _, response_actions, model_usage = self.llmModel.generate(
                messages=[prompt[0]] + [{"role": "user", "content": user_input}],
                tools=tools
            )

            prompt_usage = PromptUsageStats(system_chars=len(prompt[0].get('content', '') or ""), conversation_chars=len(user_input))
            log_llm_usage("action_verification", model_usage=model_usage, prompt_usage=prompt_usage, llm_model=self.llmModel)
            
            with self._turn_lock:
                if response_actions and self._is_current(generation):
                    self.action_manager.confirm_action_in_cache(user_input, response_actions[0], tools)
        except LLMError as e:
            log("error", "Cache: error during action verification:", e, traceback.format_exc())
            return


    def _is_current(self, generation: int | None) -> bool:
        return generation is None or generation == self._generation

    def _reserve_reply(self) -> tuple[int, list[Event]] | None:
        with self._turn_lock:
            if self.is_replying or not self.reply_pending:
                return None
            events = list(reversed(self.event_manager.get_short_term_memory(150)))
            self.is_replying = True
            self.reply_pending = False
            self.pending = []
            return self._generation, events

    def reply(self, projected_states: ProjectedStates) -> Thread | None:
        turn = self._reserve_reply()
        if turn is None:
            return None
        thread = Thread(target=bind_usage_recorder(self._run_reply), args=(projected_states, *turn), daemon=True)
        thread.start()
        return thread

    def reply_thread(self, projected_states: ProjectedStates) -> None:
        turn = self._reserve_reply()
        if turn is not None:
            self._run_reply(projected_states, *turn)

    def _reply_tools(self, states: ProjectedStates) -> list[dict]:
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
        )

    def _reply_outputs(
        self, events: list[Event], pending: list[Event], states: ProjectedStates, tools: list[dict], generation: int,
    ) -> Generator[LLMResponse | LLMTextDelta | ToolCall | ModelUsageStats | list[ChatCompletionMessageToolCall], None, None]:
        if isinstance(self.llmModel, ContextLLMModel):
            context = deepcopy(ReplyContext(
                commander_name=self.config["commander_name"], characters=self.characters.active_prompts,
                events=events, pending_events=pending, memories=self.event_manager.get_latest_memories(limit=5),
                projected_states=states, status=self.get_status_context(states),
                plugin_status=list(self.plugin_hooks.status_entries(states)), tools=[tool["function"] for tool in tools],
            ))
            with self._turn_lock:
                if not self._is_current(generation):
                    return
            yield from self.llmModel.generate_reply(context)
            return

        # The existing action cache verifies predictions against the legacy system prompt.
        user_input = [event.content for event in pending if isinstance(event, ConversationEvent) and event.kind == "user"]
        use_cache = bool(tools and user_input and self.config["use_action_cache_var"])
        if use_cache and not any(isinstance(event, ToolEvent) for event in pending):
            predicted = self.action_manager.predict_action(user_input[-1], tools)
            if predicted:
                log_action_cache_usage(
                    "assistant", provider=self.llmModel.provider_name, model_name=self.llmModel.model_name,
                    cache_usage=CacheUsageStats(llm_calls_saved=1),
                )
                yield predicted
                return

        prompt, prompt_usage = self.prompt_generator.generate_prompt(
            events=events, projected_states=states, pending_events=pending,
            memories=self.event_manager.get_latest_memories(limit=5), context=self.get_status_context(states),
        )
        with self._turn_lock:
            if not self._is_current(generation):
                return
        start = time()
        line = None
        if isinstance(self.llmModel, StreamingLLMModel):
            actions, usage = yield from self.llmModel.generate_stream(messages=prompt, tools=tools)
        else:
            text, actions, usage = self.llmModel.generate(messages=prompt, tools=tools)
            if not actions:
                line = LLMResponse(text=text or "...")
        log_llm_usage("assistant", model_usage=usage, prompt_usage=prompt_usage, llm_model=self.llmModel)
        log('debug', 'Response time LLM', time() - start)
        if line is not None:
            yield line
        if actions:
            yield actions
            if use_cache and len(actions) == 1:
                self.verify_action(user_input[-1], actions[0], prompt, tools, generation=generation)

    @observe()
    def _run_reply(self, projected_states: ProjectedStates, generation: int, events: list[Event]):
        try:
            with self._turn_lock:
                if not self._is_current(generation):
                    return
            new_events = [event for event in events if event.responded_at is None]
            max_conversation_processed = max((event.processed_at for event in events), default=0.0)
            use_tools = any(event.kind in ("user", "tool") for event in new_events)
            reasons = []
            for event in new_events:
                if event.kind in ['user', 'game', 'tool', 'status']:
                    if isinstance(event, GameEvent):
                        reasons.append(event.content.get('event', event.kind))
                    else:
                        reasons.append(event.kind)
            
            tool_list = self._reply_tools(projected_states) if use_tools else []
            last_line = None
            with closing(self._reply_outputs(events, new_events, projected_states, tool_list, generation)) as outputs:
                for output in speech_outputs(outputs, lambda: self._is_current(generation)):
                    with self._turn_lock:
                        if not self._is_current(generation):
                            return
                        if isinstance(output, LLMResponse):
                            line = self.queue_model_line(output, projected_states, reasons=reasons,
                                                         processed_at=max_conversation_processed)
                            if line is not None:
                                last_line = line
                            continue

                    if isinstance(output, ModelUsageStats):
                        log_llm_usage("assistant", model_usage=output, prompt_usage=PromptUsageStats(), llm_model=self.llmModel)
                        continue
                    if isinstance(output, ToolCall):
                        actions = [ChatCompletionMessageFunctionToolCall(
                            id=output.id, type="function",
                            function={"name": output.name, "arguments": json.dumps(output.arguments)},
                        )]
                    elif isinstance(output, list) and not isinstance(self.llmModel, ContextLLMModel):
                        actions = output
                    else:
                        raise LLMError(f"Unexpected reply output: {type(output).__name__}")
                    # A toggle may have changed since the model was offered these tools.
                    enabled = self._reply_tools(projected_states) if tool_list else []
                    available = [tool for tool in tool_list if tool in enabled]
                    self._execute_actions(actions, projected_states, available, generation=generation,
                                          processed_at=max_conversation_processed)
                    with self._turn_lock:
                        if not self._is_current(generation):
                            return
            if last_line is not None:
                last_line.wait_for_completion()
        except LLMError as e:
            with self._turn_lock:
                if self._is_current(generation):
                    show_chat_message('error', 'LLM Error:', str(e))
        except Exception as e:
            log("debug", "LLM error during reply:", e, traceback.format_exc())
            with self._turn_lock:
                if self._is_current(generation):
                    show_chat_message("error", "LLM error: An unknown error occurred during reply")
        finally:
            with self._turn_lock:
                if self._is_current(generation):
                    self.is_replying = False

    def should_reply(self, states:dict[str, Any]):
        character = self.characters.primary_profile
        if len(self.pending) == 0:
            return False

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

            if isinstance(event, GameEvent) and event.content.get("event") in self.enabled_game_events:
                if event.content.get("event") == "ReceiveText":
                    if event.content.get("Channel") not in ['wing', 'voicechat', 'friend', 'player'] and (
                        (not character["react_to_text_local_var"] and event.content.get("Channel") == 'local') or
                        (not character["react_to_text_starsystem_var"] and event.content.get("Channel") == 'starsystem') or
                        (not character["react_to_text_npc_var"] and event.content.get("Channel") == 'npc') or
                        (not character["react_to_text_squadron_var"] and event.content.get("Channel") == 'squadron')):
                        continue

                if event.content.get("event") == "ProspectedAsteroid":
                    chunks = [chunk.strip() for chunk in character["react_to_material"].split(",")]
                    contains_material = False
                    for chunk in chunks:
                        for material in event.content.get("Materials"):
                            if chunk.lower() in material["Name"].lower():
                                contains_material = True
                        if event.content.get("MotherlodeMaterial", False):
                            if chunk.lower() in event.content['MotherlodeMaterial'].lower():
                                contains_material = True

                    if not contains_material:
                        continue

                if event.content.get("event") == "ScanOrganic":
                    continue

                return True

            if isinstance(event, StatusEvent) and event.status.get("event") in self.enabled_game_events:
                if event.status.get("event") in ["InDanger", "OutOfDanger"]:
                    ship_info = get_state_dict(states, "ShipInfo")
                    location = get_state_dict(states, "Location")
                    current_status = get_state_dict(states, "CurrentStatus")
                    nav_info = get_state_dict(states, "NavInfo", {"NavRoute": []})
                    flags = current_status.get("flags", {}) if isinstance(current_status, dict) else {}
                    flags2 = current_status.get("flags2", {}) if isinstance(current_status, dict) else {}
                    nav_route = nav_info.get("NavRoute", []) if isinstance(nav_info, dict) else []

                    if not character["react_to_danger_mining_var"]:
                        if ship_info.get("IsMiningShip", False) and location.get("PlanetaryRing", False):
                            continue
                    if not character["react_to_danger_onfoot_var"]:
                        if flags2 and flags2.get("OnFoot"):
                            continue
                    if not character["react_to_danger_supercruise_var"]:
                        if flags.get("Supercruise") and len(nav_route):
                            continue
                return True

            # if isinstance(event, ExternalEvent):
            #     if event.content.get("event") == "ExternalTwitchMessage":
            #         continue
            #     return True

            if isinstance(event, ProjectedEvent):
                if event.content.get("event").startswith('ScanOrganic') and 'ScanOrganic' in self.enabled_game_events:
                    return True
                if event.content.get("event") in self.enabled_game_events:
                    return True

            if isinstance(event, QuestEvent):
                if 'quest' in self.enabled_game_events:
                    return True

            if isinstance(event, PluginEvent) and self.plugin_hooks.should_reply(event):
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
