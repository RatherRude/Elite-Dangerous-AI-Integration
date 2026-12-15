import sys
import asyncio
from copy import deepcopy
from typing import Any, cast, final
import os
import threading
import json
import io
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from openai.types.chat import ChatCompletionMessageFunctionToolCall

from lib.Models import (
    LLMModel,
    EmbeddingModel,
    STTModel,
    TTSModel,
    create_embedding_with_usage,
)

from lib.PluginHelper import PluginHelper
from lib.Config import (
    Config,
    assign_ptt,
    get_ed_appdata_path,
    get_ed_journals_path,
    get_system_info,
    load_config,
    load_hud_color_matrix,
    save_config,
    update_config,
    update_event_config,
    validate_config,
    update_character,
    reset_game_events,
)
from lib.PluginManager import PluginManager
from lib.CharacterManager import CharacterManager
from lib.ActionManager import ActionManager


def parse_plugin_provider(provider: str) -> tuple[str, str] | None:
    """
    Parse a plugin provider string in format 'plugin:<guid>:<id>'.

    Returns:
        Tuple of (plugin_guid, provider_id) or None if not a plugin provider
    """
    if not provider.startswith("plugin:"):
        return None
    parts = provider.split(":", 2)
    if len(parts) != 3:
        return None
    return (parts[1], parts[2])


from lib.actions.Actions import register_actions
from lib.actions.actions_genui import handle_genui_command
from lib.ControllerManager import ControllerManager
from lib.EDKeys import EDKeys
from lib.ElectronPresenter import ElectronPresenter
from lib.Event import (
    Event,
    GameEvent,
    ProjectedEvent,
    QuestEvent,
)
from lib.Logger import show_chat_message, configure_stdio, use_usage_recorder
from lib.Projections import ProjectedStates, get_state_dict, registerProjections
from lib.projections.nav_info import NavInfo
from lib.PluginHooks import PluginHooks
from lib.PromptGenerator import NAV_ROUTE_LIMIT, PromptGenerator, StatusContext
from lib.Runtime import SessionSignal, blocking_worker
from lib.STT import STT
from lib.TTS import TTS
from lib.StatusParser import StatusParser
from lib.EDJournal import *
from lib.EventManager import CheckpointBusy, EventManager
from lib.UI import send_message, emit_message
from lib.QuestCatalogManager import QuestCatalogManager
from lib.SystemDatabase import SystemDatabase
from lib.SystemLookups import SystemLookups
from lib.DatabaseWorker import DatabaseWorker
from lib.Database import KeyValueStore, ModelUsageStore, QuestDatabase, VectorStore
from lib.Assistant import Assistant


def get_model_usage_history_payload(
    model_usage_store: ModelUsageStore,
    usage_kind: str | None = None,
    from_timestamp: str | None = None,
    to_timestamp: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    try:
        normalized_limit = min(max(int(limit), 1), 1000)
        normalized_offset = max(int(offset), 0)
    except (TypeError, ValueError):
        return {"error": "Invalid limit or offset"}

    try:
        rows, total = model_usage_store.get_history(
            usage_kind=usage_kind,
            start_time=from_timestamp,
            end_time=to_timestamp,
            limit=normalized_limit,
            offset=normalized_offset,
        )
        return {
            "rows": rows,
            "total": total,
            "limit": normalized_limit,
            "offset": normalized_offset,
            "usage_kind": usage_kind,
            "from": from_timestamp,
            "to": to_timestamp,
        }
    except Exception as e:
        log("error", f"Error fetching model usage history: {e}")
        log("error", traceback.format_exc())
        return {"error": str(e)}


async def _process_events(events: EventManager, submit, stopped: asyncio.Event) -> None:
    """Retry the same checkpoint without occupying the session worker during backoff."""
    delay = 0.05
    while not stopped.is_set():
        try:
            await submit(events.process)
            return
        except CheckpointBusy as error:
            log("warn", "Event checkpoint busy, retrying", error)
            try:
                await asyncio.wait_for(stopped.wait(), delay)
            except TimeoutError:
                delay = min(delay * 2, 2.0)


@final
class Chat:
    def __init__(self, config: Config, plugin_manager: PluginManager, *, storage: DatabaseWorker | None = None):
        self._stopping = threading.Event()
        self._signal: SessionSignal | None = None
        self.model_usage_store = storage.store(ModelUsageStore) if storage else ModelUsageStore()
        with use_usage_recorder(self.model_usage_store.insert):
            self._initialize(config, plugin_manager, storage)

    def _initialize(self, config: Config, plugin_manager: PluginManager, storage: DatabaseWorker | None):
        self.config = config  # todo: remove
        self.plugin_manager = plugin_manager
        if self.config["api_key"] == "":
            self.config["api_key"] = "-"
        self.characters = CharacterManager(config, plugin_manager)
        self.character = self.characters.primary_profile

        self.backstory = self.characters.primary.prompt.replace(
            "{commander_name}", self.config["commander_name"]
        )

        self.enabled_game_events: list[str] = []
        disabled_events: list[str] = []
        event_reactions = self.character.get("event_reactions", {})
        if self.character.get("event_reaction_enabled_var", False):
            for event, state in event_reactions.items():
                if state == "on":
                    self.enabled_game_events.append(event)
                if state == "hidden":
                    disabled_events.append(event)

        log("debug", "Initializing Controller Manager...")
        self.controller_manager = ControllerManager()

        log("debug", "Initializing Action Manager...")
        cache = storage.store(KeyValueStore, "action_cache") if storage else KeyValueStore("action_cache")
        self.action_manager = ActionManager(action_cache=cache)
        # Set enabled action permissions from config. Missing keys are disabled.
        try:
            self.action_manager.set_allowed_actions(
                self.config.get("allowed_actions", {})
            )
        except Exception:
            self.action_manager.set_allowed_actions({})

        log("debug", "Initializing EDJournal...")
        self.jn = EDJournal(get_ed_journals_path(config))

        # gets API Key from config.json
        # LLM model - check for plugin provider
        llm_plugin = parse_plugin_provider(self.config["llm_provider"])
        if llm_plugin:
            model = self.plugin_manager.create_plugin_model(
                llm_plugin[0], llm_plugin[1], "llm"
            )
            if model is None:
                show_chat_message(
                    "error",
                    f"Failed to create LLM from plugin provider. Check logs for details.",
                )
                raise RuntimeError(
                    f"Failed to create LLM from plugin provider {self.config['llm_provider']}"
                )
            self.llmModel = cast(LLMModel, model)
        else:
            raise RuntimeError(
                f"LLM provider is not a registered plugin: {self.config['llm_provider']}"
            )

        # Agent LLM model - check for plugin provider
        agent_llm_plugin = parse_plugin_provider(self.config["agent_llm_provider"])
        if agent_llm_plugin:
            model = self.plugin_manager.create_plugin_model(
                agent_llm_plugin[0], agent_llm_plugin[1], "llm"
            )
            if model is None:
                show_chat_message(
                    "error",
                    f"Failed to create Agent LLM from plugin provider. Check logs for details.",
                )
                raise RuntimeError(
                    f"Failed to create Agent LLM from plugin provider {self.config['agent_llm_provider']}"
                )
            self.agent_llm_model = cast(LLMModel, model)
        else:
            raise RuntimeError(
                f"Agent LLM provider is not a registered plugin: {self.config['agent_llm_provider']}"
            )

        # embeddings
        self.embeddingModel: EmbeddingModel | None = None
        embedding_provider = self.config.get("embedding_provider", "")
        embedding_plugin = parse_plugin_provider(embedding_provider)
        if embedding_plugin:
            model = self.plugin_manager.create_plugin_model(
                embedding_plugin[0], embedding_plugin[1], "embedding"
            )
            if model is None:
                show_chat_message(
                    "warning",
                    f"Failed to create Embedding model from plugin provider. Embeddings disabled.",
                )
            else:
                self.embeddingModel = cast(EmbeddingModel, model)
        elif embedding_provider != "none":
            show_chat_message("warning", f"Embedding provider is not a registered plugin: {embedding_provider}")

        # vision
        self.visionModel: LLMModel | None = None
        if self.config["vision_var"]:
            vision_provider = self.config.get("vision_provider", "none")
            vision_plugin = parse_plugin_provider(vision_provider)
            if vision_plugin:
                model = self.plugin_manager.create_plugin_model(
                    vision_plugin[0], vision_plugin[1], "vlm"
                )
                if model is None:
                    show_chat_message(
                        "warning",
                        f"Failed to create Vision model from plugin provider. Vision disabled.",
                    )
                else:
                    self.visionModel = cast(LLMModel, model)
            else:
                show_chat_message("warning", f"Vision provider is not a registered plugin: {vision_provider}")

        log("debug", "Initializing Speech processing...")
        self.sttModel: STTModel | None = None
        if self.config["stt_provider"] != "none":
            stt_plugin = parse_plugin_provider(self.config["stt_provider"])
            if stt_plugin:
                model = self.plugin_manager.create_plugin_model(
                    stt_plugin[0], stt_plugin[1], "stt"
                )
                if model is None:
                    show_chat_message(
                        "warning",
                        f"Failed to create STT model from plugin provider. STT disabled.",
                    )
                else:
                    self.sttModel = cast(STTModel, model)
            else:
                show_chat_message("warning", f"STT provider is not a registered plugin: {self.config['stt_provider']}")

        self.ttsModel: TTSModel | None = None
        primary_playback = self.characters.playback(self.characters.primary)
        if self.config["tts_provider"] != "none":
            tts_plugin = parse_plugin_provider(self.config["tts_provider"])
            if tts_plugin:
                model = self.plugin_manager.create_plugin_model(
                    tts_plugin[0], tts_plugin[1], "tts"
                )
                if model is None:
                    show_chat_message(
                        "warning",
                        f"Failed to create TTS model from plugin provider. TTS disabled.",
                    )
                else:
                    self.ttsModel = cast(TTSModel, model)
            else:
                show_chat_message("warning", f"TTS provider is not a registered plugin: {self.config['tts_provider']}")

        if self.ttsModel is not None:
            if hasattr(self.ttsModel, "speed"):
                self.ttsModel.speed = primary_playback.speed

        self.tts = TTS(
            tts_model=self.ttsModel,
            voice=primary_playback.voice,
            voice_settings=primary_playback.voice_settings,
            speed=primary_playback.speed,
            postprocessing_config=primary_playback.postprocessing_layers[0],
            output_device=self.config["output_device_name"],
            output_volume_multiplier=float(
                self.config.get("output_volume_multiplier", 1.0)
            ),
        )
        self.stt = STT(
            stt_model=self.sttModel,
            input_device_name=self.config["input_device_name"],
            required_word=self.config["stt_required_word"],
        )

        log("debug", "Initializing SystemDatabase...")
        self._landmark_jump: GameEvent | None = None
        self._reported_landmarks: set[object] = set()
        self.system_lookups = SystemLookups()
        self.system_database = SystemDatabase(
            connection_provider=storage.provider, run_database_operation=storage.call, lookups=self.system_lookups,
        ) if storage else SystemDatabase(lookups=self.system_lookups)
        log("debug", "Initializing QuestDatabase...")
        self.quest_database = storage.store(QuestDatabase) if storage else QuestDatabase()
        log("debug", "Initializing EDKeys...")
        self.ed_keys = EDKeys(
            get_ed_appdata_path(config),
            prefer_primary_bindings=self.config.get("prefer_primary_bindings", False),
        )
        log("debug", "Initializing status parser...")
        self.status_parser = StatusParser(get_ed_journals_path(config))
        log("debug", "Initializing prompt generator...")
        plugin_hooks = PluginHooks()
        self.prompt_generator = PromptGenerator(
            self.config["commander_name"],
            self.characters,
            important_game_events=self.enabled_game_events,
            plugin_hooks=plugin_hooks,
            weapon_types=cast(list[dict], self.config.get("weapon_types", [])),
            disabled_game_events=disabled_events,
        )

        log("debug", "Initializing event manager...")
        self.event_manager = EventManager(
            start_timer=False,
            storage=storage,
            game_events=self.enabled_game_events,
        )

        log("debug", message="Initializing assistant...")
        self.assistant = Assistant(
            config=self.config,
            enabled_game_events=self.enabled_game_events,
            event_manager=self.event_manager,
            action_manager=self.action_manager,
            llmModel=self.llmModel,
            tts=self.tts,
            prompt_generator=self.prompt_generator,
            get_status_context=self.get_reply_status_context,
            plugin_hooks=plugin_hooks,
            embeddingModel=self.embeddingModel,
            disabled_game_events=disabled_events,
            quest_db=self.quest_database,
            characters=self.characters,
        )
        self.quest_catalog_manager = QuestCatalogManager(
            reload_callback=self.assistant._load_quests,
        )
        self.listening = False

        log("debug", "Registering side effect...")
        self.presenter = ElectronPresenter(send=send_message, chat=show_chat_message)
        self.event_manager.register_sideeffect(self.presenter.on_event)
        self.event_manager.register_sideeffect(self.on_event)
        self.event_manager.register_sideeffect(self.assistant.on_event)

        self.plugin_helper = PluginHelper(
            self.plugin_manager,
            plugin_hooks,
            config,
            self.action_manager,
            self.event_manager,
            self.llmModel,
            self.visionModel,
            self.system_database,
            self.ed_keys,
            self.assistant,
        )
        log("debug", "Plugin helper is ready...")

    def emit_runtime_state(self):
        _, projected_states = self.event_manager.get_current_state()
        self.plugin_manager.broadcast_model_providers()
        emit_message("running_config", config=self.config)
        emit_message("system", system=get_system_info())
        self.presenter.snapshot(projected_states)

    def _on_bodies_ready(self, name: str):
        # The lookup and event callbacks run on the same serialized Chat worker.
        jump = self._landmark_jump
        if jump is None or jump.content.get("StarSystem") != name:
            return
        self._landmark_jump = None
        bodies = self.system_database.get_cached_system_info(name).get("bodies")
        if isinstance(bodies, list):
            for event in NavInfo.landmark_events(name, jump.content.get("SystemAddress"), bodies):
                if event.content["BodyName"] not in self._reported_landmarks:
                    self.event_manager.incoming.put(event)

    def on_event(self, event: Event, projected_states: dict[str, Any]):
        if isinstance(event, GameEvent):
            kind = event.content.get("event")
            if kind in ("FSDJump", "Location", "CarrierJump", "Shutdown"):
                self._landmark_jump = event if kind == "FSDJump" else None
                self._reported_landmarks.clear()
            if kind in ("FSDTarget", "FSDJump", "Location", "CarrierLocation"):
                name = event.content.get("Name" if kind == "FSDTarget" else "StarSystem")
                if isinstance(name, str) and name and name != "Unknown":
                    self.system_database.get_system_info(name)
            if kind == "NavRoute" and event.content.get("Route"):
                route = get_state_dict(projected_states, "NavInfo").get("NavRoute") or []
                if route:
                    self.system_database.fetch_multiple_systems_nonblocking([item["StarSystem"] for item in route[:NAV_ROUTE_LIMIT]])
        if isinstance(event, ProjectedEvent) and event.content.get("event") == "HighValueLandmarksBody":
            self._reported_landmarks.add(event.content["BodyName"])

        if event.kind == "user" and not self.listening:
            self.assistant.interrupt_response()

        if isinstance(event, QuestEvent):
            action_name = event.audio_action
            if action_name is not None:
                self._schedule_quest_audio_event(action_name, cast(dict[str, Any], event.content))

        if (
            isinstance(event, GameEvent)
            and event.content.get("event") == "FSSDiscoveryScan"
        ):
            self.system_database.record_discovery_scan(
                cast(dict[str, Any], event.content)
            )
        if (
            isinstance(event, GameEvent)
            and event.content.get("event") == "FSSSignalDiscovered"
        ):
            self.system_database.record_signal(cast(dict[str, Any], event.content))
        if isinstance(event, GameEvent) and event.content.get("event") == "Scan":
            self.system_database.record_scan(cast(dict[str, Any], event.content))
        if (
            isinstance(event, GameEvent)
            and event.content.get("event") == "ScanBaryCentre"
        ):
            bary_event = dict(event.content)
            body_id = bary_event.get("BodyID")
            if body_id is not None:
                bary_event.setdefault("BodyName", f"Barycentre {body_id}")
            bary_event.setdefault("BodyType", "Barycentre")
            self.system_database.record_scan(cast(dict[str, Any], bary_event))
        if (
            isinstance(event, GameEvent)
            and event.content.get("event") == "SAASignalsFound"
        ):
            self.system_database.record_saa_signals_found(
                cast(dict[str, Any], event.content)
            )
        if (
            isinstance(event, GameEvent)
            and event.content.get("event") == "FSSBodySignals"
        ):
            self.system_database.record_fss_body_signals(
                cast(dict[str, Any], event.content)
            )
        if isinstance(event, GameEvent) and event.content.get("event") == "ScanOrganic":
            self.system_database.record_scan_organic(
                cast(dict[str, Any], event.content)
            )

    def submit_input(self, input: str):
        if not input.strip():
            return
        self.event_manager.add_conversation_event("user", input)

    def query_memories(self, query: str, top_k: int = 5):
        """Query long-term memories without triggering LLM interaction"""
        if not self.embeddingModel:
            return {"error": "Embeddings model not configured"}

        try:
            # Create embedding for the query
            (model_name, embedding) = create_embedding_with_usage(
                self.embeddingModel, query, context="memory_search",
            )

            # Search the vector store
            results = self.event_manager.long_term_memory.search(
                query, model_name, embedding, n=min(max(1, top_k), 20)
            )

            if not results:
                return {"results": []}

            formatted = []
            for result in results:
                # Fetch inserted_at timestamp for this entry
                time_until: float = result["metadata"].get(
                    "time_until", result["inserted_at"]
                )
                time_since: float = result["metadata"].get(
                    "time_since", result["inserted_at"]
                )
                item = {
                    "score": round(result["score"], 3),
                    "summary": result["content"],
                    "inserted_at": result["inserted_at"],
                    "time_until": time_until,
                    "time_since": time_since,
                }

                formatted.append(item)

            return {"results": formatted}

        except Exception as e:
            log("error", f"Error querying memories: {e}")
            import traceback

            log("error", traceback.format_exc())
            return {"error": str(e)}

    def get_memories_by_date(self, date_str: str):
        """Fetch all memory entries for a specific date"""
        try:
            # Parse the date string (format: YYYY-MM-DD)
            target_date = datetime.fromisoformat(date_str).date()
            entries = self.event_manager.long_term_memory.get_entries_by_date(
                target_date
            )
            return {
                "entries": [
                    {
                        "id": e["id"],
                        "content": e["content"],
                        "inserted_at": e["inserted_at"],
                        "time_since": e["metadata"].get("time_since", e["inserted_at"]),
                        "time_until": e["metadata"].get("time_until", e["inserted_at"]),
                    }
                    for e in entries
                ],
                "date": date_str,
            }
        except ValueError:
            return {"error": "Invalid date format. Use YYYY-MM-DD."}
        except Exception as e:
            log("error", f"Error fetching memories by date: {e}")
            import traceback

            log("error", traceback.format_exc())
            return {"error": str(e)}

    def get_available_dates(self):
        """Fetch all dates that have memory entries"""
        try:
            dates = self.event_manager.long_term_memory.get_available_dates()
            return {"dates": dates}
        except Exception as e:
            log("error", f"Error fetching available dates: {e}")
            import traceback

            log("error", traceback.format_exc())
            return {"error": str(e)}

    def get_model_usage_history(
        self,
        usage_kind: str | None = None,
        from_timestamp: str | None = None,
        to_timestamp: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ):
        return get_model_usage_history_payload(
            model_usage_store=self.model_usage_store,
            usage_kind=usage_kind,
            from_timestamp=from_timestamp,
            to_timestamp=to_timestamp,
            limit=limit,
            offset=offset,
        )

    def get_system_event_data(self, system_address: int | str | None):
        """Fetch cached system event data for a given system address."""
        if system_address is None:
            return {"error": "system_address is required"}
        try:
            address_int = int(system_address)
        except (TypeError, ValueError):
            return {"error": "Invalid system_address"}

        try:
            record = self.system_database.get_system_by_address(address_int)
            if record is None:
                return {"data": None}
            return {"data": record}
        except Exception as e:
            log("error", f"Error fetching system event data: {e}")
            import traceback

            log("error", traceback.format_exc())
            return {"error": str(e)}

    async def get_reply_status_context(self, states: ProjectedStates) -> StatusContext:
        location = get_state_dict(states, "Location").get("StarSystem")
        if location and location != "Unknown":
            # Join a prefetch or start a missing/stale lookup. Read the cache
            # again after the wait to capture partial results even on timeout.
            cached = await asyncio.to_thread(self.system_database.get_system_info, location)
            if not cached.get("name"):
                await self.system_lookups.wait_for(location, timeout=2.0)
        return await asyncio.to_thread(self.get_status_context, states)

    def get_status_context(self, states: ProjectedStates) -> StatusContext:
        location = get_state_dict(states, "Location").get("StarSystem")
        route = get_state_dict(states, "NavInfo").get("NavRoute") or []
        names = [location, *(item.get("StarSystem") for item in route[:NAV_ROUTE_LIMIT])]
        systems = {
            name: self.system_database.get_cached_system_info(name)
            for name in dict.fromkeys(names) if name
        }
        quests = self.quest_catalog_manager.active_quests(self.quest_database.get_all())
        return StatusContext(systems=systems, quests=quests)

    def generate_status_message(self, states: ProjectedStates) -> str:
        return self.prompt_generator.generate_status_message(states, context=self.get_status_context(states))

    def get_quest_overview(self) -> dict[str, Any]:
        try:
            quests = self.quest_catalog_manager.active_quests(self.quest_database.get_all(), include_unknown=True)
            return {"quests": quests}
        except Exception as e:
            log("error", f"Error fetching quest overview: {e}")
            log("error", traceback.format_exc())
            return {"error": str(e)}

    def run(self):
        """Blocking entry point for the desktop process and existing callers."""
        asyncio.run(self.run_async())

    def stop(self):
        self._stopping.set()
        signal = self._signal
        if signal is not None:
            signal.stop()

    async def run_async(self):
        # Keep synchronous plugins, projections and checkpoints on one worker.
        with use_usage_recorder(self.model_usage_store.insert), blocking_worker("chat") as submit:
            self._plugins_started = False
            self._signal = SessionSignal()
            try:
                async with self.system_lookups.session(submit, self._on_bodies_ready):
                    await self._start_session(submit)
                    if not self._stopping.is_set():
                        await self._consume(submit)
            finally:
                self._stopping.set()
                self._signal.close()
                self._signal = None
                await submit(self._shutdown)

    def _shutdown(self):
        for close in (
            self.controller_manager.close, self.assistant.interrupt_response, self.stt.quit, self.tts.quit,
            self.jn.close, self.status_parser.close, self.ed_keys.close, self.event_manager.close,
        ):
            try:
                close()
            except Exception:
                log("error", "Session shutdown failed", traceback.format_exc())

        if self._plugins_started:
            self.plugin_manager.on_chat_stop(self.plugin_helper)

    async def _start_session(self, submit):
        await submit(self._start_inputs)
        await _process_events(self.event_manager, submit, self._signal.stopped)
        if not self._stopping.is_set():
            await submit(self._start_plugins)

    def _start_inputs(self):
        show_chat_message(
            "info",
            f"Initializing CMDR {self.config['commander_name']}'s personal AI...\n",
        )
        show_chat_message("info", "API Key: Loaded")
        show_chat_message("info", f"Mic Mode: {self.config['ptt_var']}")
        show_chat_message("info", f"Current model: {self.llmModel.model_name}")
        if self.tts.voice_settings is not None and "voice" not in self.tts.voice_settings:
            show_chat_message("info", "Current TTS provider has no configured voice")
        else:
            show_chat_message("info", f"Current TTS voice: {self.tts.voice}")
        show_chat_message("info", f"Current TTS Speed: {self.character['tts_speed']}")
        show_chat_message("info", "Current backstory: " + self.backstory)

        # TTS Setup
        show_chat_message("info", "Basic configuration complete.")
        show_chat_message("info", "Loading voice output...")

        # Microphone/Listening setup based on mode
        mode = self.config.get("ptt_var", "voice_activation")
        ptt_keys = [
            key
            for key in [
                self.config.get("ptt_key", ""),
                self.config.get("ptt_key_secondary", ""),
            ]
            if key
        ]
        if mode == "push_to_talk" and ptt_keys:
            log("info", f"Setting push-to-talk hotkeys {ptt_keys}.")
            self.controller_manager.register_hotkey(
                ptt_keys,
                lambda _: self.stt.listen_once_start(),
                lambda _: self.stt.listen_once_end(),
            )
        elif mode == "push_to_mute" and ptt_keys:
            log("info", f"Setting push-to-mute hotkeys {ptt_keys}.")
            self.stt.listen_continuous()
            self.controller_manager.register_hotkey(
                ptt_keys,
                lambda _: self.stt.pause_continuous_listening(True),
                lambda _: self.stt.pause_continuous_listening(False),
            )
        elif mode == "toggle" and ptt_keys:
            log("info", f"Setting hotkeys {ptt_keys} to toggle voice activation.")
            self.stt.pause_continuous_listening(
                self.config.get("ptt_inverted_var", False)
            )
            self.stt.listen_continuous()
            self.controller_manager.register_hotkey(
                ptt_keys,
                lambda _: _,
                lambda _: self.stt.pause_continuous_listening(
                    not self.stt.continuous_listening_paused
                ),
            )
        else:
            log("info", f"Setting automatic voice activation.")
            self.stt.listen_continuous()
        show_chat_message("info", "Voice interface ready.")

        show_chat_message("info", "Initializing states...")
        self.event_manager.add_historic_game_events(self.jn.historic_events)

        self.event_manager.add_status_event(self.status_parser.current_status)

        show_chat_message("info", "Register projections...")
        registerProjections(
            self.event_manager,
            self.system_database,
            self.character.get("idle_timeout_var", 300),
            self.character.get("bounty_scanned_min_bounty_var", 1),
        )

    def _start_plugins(self):
        log("info", "Register actions...")
        hud_color_matrix = load_hud_color_matrix(self.config)

        register_actions(
            actionManager=self.action_manager,
            eventManager=self.event_manager,
            generate_status_message=self.generate_status_message,
            llmModel=self.llmModel,
            visionModel=self.visionModel,
            visionModelName=self.visionModel.model_name if self.visionModel else "",
            embeddingModel=self.embeddingModel,
            edKeys=self.ed_keys,
            discovery_primary_var_flag=self.config.get(
                "discovery_primary_var", True
            ),
            discovery_firegroup_var_flag=self.config.get(
                "discovery_firegroup_var", 1
            ),
            chat_local_tabbed_flag=self.config.get("chat_local_tabbed_var", False),
            chat_wing_tabbed_flag=self.config.get("chat_wing_tabbed_var", False),
            chat_system_tabbed_flag=self.config.get("chat_system_tabbed_var", True),
            chat_squadron_tabbed_flag=self.config.get(
                "chat_squadron_tabbed_var", False
            ),
            chat_direct_tabbed_flag=self.config.get(
                "chat_direct_tabbed_var", False
            ),
            overlay_show_hud=self.config.get("overlay_show_hud", False),
            genui_is_enabled=lambda: bool(self.config.get("overlay_show_hud", False)) and not self.config.get("genui_locked", False),
            weapon_types_list=self.config.get("weapon_types", []),
            agent_llm_model=self.agent_llm_model,
            agent_llm_max_tries=self.config.get("agent_llm_max_tries", 7),
            hud_color_matrix=hud_color_matrix,
            in_system_navigation_flag=self.config.get(
                "in_system_navigation", False
            ),
        )

        log("info", "Actions ready.")
        show_chat_message("info", "Actions ready.")

        # Execute plugin helper ready hooks
        self._plugins_started = True
        self.plugin_manager.on_chat_start(self.plugin_helper)
        show_chat_message("info", "Plugins ready.")

        # Cue the user that we're ready to go.
        show_chat_message("info", "System Ready.")

    async def _consume(self, submit):
        signal = self._signal
        reply = None
        tasks = set()

        def finished(task):
            tasks.discard(task)
            if not task.cancelled() and (error := task.exception()) is not None:
                log("error", f"{task.get_name()} failed", error)
            if task is reply:
                signal.notify()

        def start(coroutine, name):
            task = asyncio.create_task(coroutine, name=name)
            tasks.add(task)
            task.add_done_callback(finished)
            return task

        queues = (self.status_parser.status_queue, self.jn.events, self.event_manager.incoming)
        for source in queues:
            source.on_ready = signal.notify
        self.stt.set_state_callback(signal.notify)
        self.tts.set_state_callback(signal.notify)
        try:
            loop = asyncio.get_running_loop()
            next_tick = loop.time() + EventManager.TIMER_INTERVAL
            signal.notify()  # Drain inputs that arrived during startup.
            while not self._stopping.is_set():
                try:
                    async with asyncio.timeout_at(next_tick):
                        await signal.wait()
                except TimeoutError:
                    # asyncio timers can fire up to one clock resolution early.
                    if loop.time() < next_tick:
                        continue
                if self._stopping.is_set():
                    break
                if loop.time() >= next_tick:
                    try:
                        await submit(self.event_manager.process_timer_tick)
                    except Exception as error:
                        log("error", "Error running projection timer", error, traceback.format_exc())
                    if self._stopping.is_set():
                        break
                    next_tick = loop.time() + EventManager.TIMER_INTERVAL
                await self._process_ready(submit)
                if self._stopping.is_set():
                    break
                for job in self.assistant.background:
                    start(job(), "assistant-background")
                self.assistant.background.clear()
                if ((reply is None or reply.done())
                        and self.assistant.reply_pending and not self.listening
                        and not self.stt.recording and not self.tts.get_is_playing()):
                    states = await submit(lambda: deepcopy(self.event_manager.get_current_state()[1]))
                    if not self._stopping.is_set() and not self.stt.recording:
                        reply = start(self.assistant.reply(states), "assistant-reply")
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for source in queues:
                source.on_ready = None
            self.stt.set_state_callback(None)
            self.tts.set_state_callback(None)

    async def _process_ready(self, submit):
        """Preserve input priority and make one reply decision per wakeup."""
        for status in self.status_parser.status_queue.drain():
            self.event_manager.add_status_event(status)

        recording = self.stt.recording
        self.stt.pause_continuous_listening_for_response(
            bool(self.config.get("mute_during_response_var")) and not recording and self.tts.get_is_playing()
        )
        if recording and not self.listening:
            self.listening = True
            self.tts.set_playback_paused(True)
            await submit(self.assistant.interrupt_response)
            self.event_manager.add_user_speaking()

        for result in self.stt.resultQueue.drain():
            self.submit_input(result.text)
        for event in self.jn.events.drain():
            self.event_manager.add_game_event(event)
        await _process_events(self.event_manager, submit, self._signal.stopped)

        if self.listening and not recording:
            self.listening = False
            self.tts.set_playback_paused(False)

    def web_search(self, query: str):
        """Perform a web search using the assistant's action manager"""
        _, projected_states = self.event_manager.get_current_state()
        self.assistant.web_search(query, projected_states)

    def run_action(self, action: str, arguments: dict[str, Any] | None = None):
        """Run a registered action requested directly by the UI."""
        _, projected_states = self.event_manager.get_current_state()
        tool_call = ChatCompletionMessageFunctionToolCall(
            type="function",
            id=f"ui_{uuid.uuid4().hex}",
            function={
                "name": action,
                "arguments": json.dumps(arguments or {}),
            },
        )
        self.assistant.execute_actions([tool_call], projected_states)

    def _resolve_quest_audio_file_path(self, file_name: str) -> Path | None:
        normalized_name = file_name.replace("\\", "/")
        if "/" in normalized_name:
            return None
        if not normalized_name.lower().endswith((".mp3", ".wav")):
            return None
        return Path(__file__).resolve().parent / "data" / "audio" / normalized_name

    def _schedule_quest_audio_event(self, action: str, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            log("warn", f"Invalid quest payload for action {action}: not an object")
            return
        transcription = payload.get("transcription")
        if not isinstance(transcription, str) or not transcription:
            log("warn", f"Invalid quest payload for action {action}: missing transcription")
            return
        voice = payload.get("voice")
        if not isinstance(voice, str) or not voice:
            voice = None
        actor_id = payload.get("actor_id")
        if not isinstance(actor_id, str) or not actor_id:
            actor_id = None
        actor_name = payload.get("actor_name")
        if not isinstance(actor_name, str) or not actor_name:
            actor_name = None
        actor_name_color = payload.get("actor_name_color")
        if not isinstance(actor_name_color, str) or not actor_name_color:
            actor_name_color = None
        avatar_url = payload.get("avatar_url")
        if not isinstance(avatar_url, str) or not avatar_url:
            avatar_url = None

        audio_file_path: Path | None = None
        if action == "play_sound":
            file_name = payload.get("file_name")
            if not isinstance(file_name, str) or not file_name:
                log("warn", "Invalid quest payload for action play_sound: missing file_name")
                return
            audio_file_path = self._resolve_quest_audio_file_path(file_name)
            if audio_file_path is None:
                log("warn", f"Invalid quest payload for action play_sound: unsafe file_name '{file_name}'")
                return
            if not audio_file_path.exists():
                log("warn", f"Quest audio file does not exist: {audio_file_path}")
                return

        def on_start() -> None:
            if action in ("npc_message", "play_sound"):
                show_chat_message(
                    "npc_message",
                    transcription,
                    actor_id=actor_id if isinstance(actor_id, str) else None,
                    actor_name=actor_name if isinstance(actor_name, str) else None,
                    display_color=actor_name_color if isinstance(actor_name_color, str) else None,
                    avatar_url=avatar_url if isinstance(avatar_url, str) else None,
                    display_name=actor_name if isinstance(actor_name, str) and actor_name else "NPC",
                )
            self.event_manager.add_assistant_speaking()

        def on_complete() -> None:
            # Avoid clearing avatar/state between back-to-back queued lines.
            # Only emit completion when this was the last queued utterance.
            if not self.tts.has_queued_items():
                self.event_manager.add_assistant_complete_event()

        if action == "play_sound" and audio_file_path is not None:
            self.tts.play_audio_file(
                str(audio_file_path),
                on_start=on_start,
                on_complete=on_complete,
                drop_if=lambda: self.stt.recording,
            )
        else:
            self.tts.say(
                transcription,
                voice=voice if isinstance(voice, str) and voice else None,
                on_start=on_start,
                on_complete=on_complete,
                drop_if=lambda: self.stt.recording,
            )


def change_character(config: Config, manager: PluginManager, data: dict) -> Config:
    if 'plugin_guid' not in data:
        return update_character(config, data)
    # Other settings commands can replace the config object between edits.
    manager.config = config
    saved = data.get('operation') == 'update' and manager.update_plugin_character(
        data.get('plugin_guid'), data.get('plugin_character_id'), data.get('character'),
    )
    if isinstance(data.get('request_id'), str):
        emit_message('character_saved', request_id=data['request_id'], saved=saved)
    return config


async def read_stdin(chat: Chat):
    emit_message("command_ready")
    emit_message("running_config", config=chat.config)
    with blocking_worker("stdin") as call:
        while not chat._stopping.is_set():
            line = await call(sys.stdin.readline)
            if not line:
                chat.stop()
                return
            await call(handle_command, chat, line)


def handle_command(chat: Chat, line: str):
    try:
        if line.strip():
            data = json.loads(line)
            if data.get("type") in ("get_genui", "export_genui", "import_genui"):
                _, projected_states = chat.event_manager.get_current_state()
                handle_genui_command(data, projected_states)
                return
            if data.get("type") == "change_config":
                partial = data.get("config")
                if isinstance(partial, dict):
                    chat.config = update_config(chat.config, partial)
                    chat.assistant.config = chat.config
                    chat.characters.config = chat.config
                    chat.plugin_helper._config = chat.config
                    chat.plugin_manager.on_settings_changed(chat.config)
                    if "output_volume_multiplier" in partial:
                        chat.tts.set_output_volume_multiplier(
                            float(chat.config.get("output_volume_multiplier", 1.0))
                        )
            if data.get("type") == "submit_input":
                chat.submit_input(data["input"])
            if data.get("type") == "change_character" and "plugin_guid" in data:
                change_character(chat.config, chat.plugin_manager, data)
            if data.get("type") == "run_action":
                chat.run_action(data["action"], data.get("arguments"))
            if data.get("type") == "plugin_search_options":
                chat.plugin_manager.search_settings_options(data)
            if data.get("type") == "plugin_settings_button":
                plugin_guid = data.get("plugin_guid")
                key = data.get("key")
                if isinstance(plugin_guid, str) and isinstance(key, str):
                    chat.plugin_manager.on_settings_button(plugin_guid, key)
            if data.get("type") == "query_memories":
                query = data.get("query", "")
                top_k = data.get("top_k", 5)
                if query:
                    results = chat.query_memories(query, top_k)
                    emit_message("memory_results", results=results)
            if data.get("type") == "get_memories_by_date":
                date_str = data.get("date", "")
                if date_str:
                    results = chat.get_memories_by_date(date_str)
                    emit_message("memories_by_date", data=results)
            if data.get("type") == "get_available_dates":
                results = chat.get_available_dates()
                emit_message("available_dates", data=results)
            if data.get("type") == "get_model_usage_history":
                results = chat.get_model_usage_history(
                    usage_kind=data.get("usage_kind"),
                    from_timestamp=data.get("from"),
                    to_timestamp=data.get("to"),
                    limit=data.get("limit", 100),
                    offset=data.get("offset", 0),
                )
                emit_message(
                    "model_usage_history",
                    request_id=data.get("request_id"),
                    data=results,
                )
            if data.get("type") == "get_system_events":
                system_address = data.get("system_address")
                results = chat.get_system_event_data(system_address)
                emit_message(
                    "system_events",
                    system_address=system_address,
                    data=results,
                )
            if data.get("type") == "clear_history":
                with chat.event_manager.processing_lock:
                    chat.assistant.clear_conversation_state()
                    chat.event_manager.clear_conversation_history()
                emit_message("history_cleared", scope="conversation")
            if data.get("type") == "reset_state_machine":
                with chat.event_manager.processing_lock:
                    chat.assistant.reset_runtime_state()
                    chat.event_manager.reset_state_machine()
                    chat.presenter.reset()
                emit_message("history_cleared", scope="state_machine")
            if data.get("type") == "delete_current_logbook":
                try:
                    chat.assistant.delete_logbook()
                    emit_message("logbook_deleted", success=True)
                except Exception as e:
                    log("error", f"Failed to delete current logbook: {e}")
                    emit_message("logbook_deleted", success=False, message=str(e))
            if data.get("type") == "get_quests":
                results = chat.get_quest_overview()
                emit_message(
                    "quests",
                    data=results,
                )
            if data.get("type") == "refresh_system_info":
                emit_message("system", system=get_system_info())
            if data.get("type") == "get_quest_catalog":
                results = chat.quest_catalog_manager.get_catalog()
                emit_message(
                    "quest_catalog",
                    data=results.get("catalog"),
                    raw=results.get("raw", ""),
                    error=results.get("error"),
                    path=results.get("path"),
                )
            if data.get("type") == "save_quest_catalog":
                save_result = chat.quest_catalog_manager.save_catalog(data.get("data"))
                emit_message(
                    "quest_catalog_saved",
                    success=save_result.get("success", False),
                    message=save_result.get("message"),
                    data=save_result.get("catalog"),
                    raw=save_result.get("raw", ""),
                )
            if data.get("type") == "reset_quest_progress":
                try:
                    chat.quest_database.delete_all()
                    emit_message("quest_progress_reset", success=True)
                except Exception as e:
                    log("error", f"Failed to reset quest progress: {e}")
                    emit_message("quest_progress_reset", success=False, message=str(e))
            if data.get("type") == "init_overlay":
                chat.emit_runtime_state()
            if data.get("type") == "web_search":
                query = data.get("query", "")
                if query:
                    chat.web_search(query)
    except Exception as error:
        log("error", "Could not process desktop command", error, traceback.format_exc())


async def watch_parent(chat: Chat):
    while os.getppid() != 1:
        await asyncio.sleep(5)
    log("info", "Parent process exited. Stopping Chat.")
    chat.stop()


async def run_desktop(chat: Chat):
    with use_usage_recorder(chat.model_usage_store.insert):
        async with asyncio.TaskGroup() as tasks:
            reader = tasks.create_task(read_stdin(chat))
            parent = tasks.create_task(watch_parent(chat)) if sys.platform.startswith(("linux", "darwin")) else None
            try:
                await chat.run_async()
            finally:
                reader.cancel()
                if parent is not None:
                    parent.cancel()


if __name__ == "__main__":
    startup_phase = "bootstrap"
    try:
        configure_stdio()
        sys.stdin = io.TextIOWrapper(
            sys.stdin.buffer, encoding="utf-8", write_through=True
        )
        emit_message("ready")
        # Wait for start signal on stdin
        startup_phase = "config_load"
        config = load_config()
        load_hud_color_matrix(config)
        emit_message("config", config=config)
        system = get_system_info()
        emit_message("system", system=system)

        startup_phase = "plugin_load"
        ed_keys = EDKeys(
            get_ed_appdata_path(config),
            prefer_primary_bindings=config.get("prefer_primary_bindings", False),
        )
        # Load plugins.
        log("debug", "Loading plugins...")
        plugin_manager = PluginManager(config=config)
        plugin_manager.load_plugins()
        log("debug", "Registering plugin settings for the UI...")
        plugin_manager.register_settings()
        quest_catalog_manager = QuestCatalogManager()
        model_usage_store = ModelUsageStore()
        startup_phase = "waiting_for_start_signal"
        emit_message("command_ready")
        while True:
            line = sys.stdin.readline()
            if not line:
                ed_keys.close()
                sys.exit(0)

            try:
                data = json.loads(line)
                if handle_genui_command(data):
                    continue
                if data.get("type") == "start":
                    if data.get("oldUi"):
                        config = load_config()
                        break
                    else:
                        new_config = validate_config(config)
                        if new_config:
                            config = new_config
                            break
                if data.get("type") == "assign_ptt":
                    index = data.get("index", 0)
                    config = assign_ptt(
                        config,
                        ControllerManager(),
                        index if isinstance(index, int) else 0,
                    )
                if data.get("type") == "change_config":
                    config = update_config(config, data["config"])
                    plugin_manager.on_settings_changed(config)
                if data.get("type") == "change_event_config":
                    config = update_event_config(
                        config, data["section"], data["event"], data["value"]
                    )
                if data.get("type") == "change_character":
                    config = change_character(config, plugin_manager, data)
                if data.get("type") == "reset_game_events":
                    config = reset_game_events(config, data["character_index"])
                if data.get("type") == "clear_history":
                    EventManager.clear_history()
                    # ActionManager.clear_action_cache()
                if data.get("type") == "reset_state_machine":
                    EventManager.reset_state_machine_store()
                if data.get("type") == "delete_current_logbook":
                    try:
                        VectorStore("memory").delete_all()
                        emit_message("logbook_deleted", success=True)
                    except Exception as e:
                        log("error", f"Failed to delete current logbook: {e}")
                        emit_message("logbook_deleted", success=False, message=str(e))
                if data.get("type") == "refresh_system_info":
                    emit_message("system", system=get_system_info())
                if data.get("type") == "init_overlay":
                    plugin_manager.broadcast_model_providers()
                    update_config(config, {}) # Ensure that the overlay gets a new config on start
                if data.get("type") == "get_quest_catalog":
                    results = quest_catalog_manager.get_catalog()
                    emit_message(
                        "quest_catalog",
                        data=results.get("catalog"),
                        raw=results.get("raw", ""),
                        error=results.get("error"),
                        path=results.get("path"),
                    )
                if data.get("type") == "save_quest_catalog":
                    save_result = quest_catalog_manager.save_catalog(data.get("data"))
                    emit_message(
                        "quest_catalog_saved",
                        success=save_result.get("success", False),
                        message=save_result.get("message"),
                        data=save_result.get("catalog"),
                        raw=save_result.get("raw", ""),
                    )
                if data.get("type") == "get_model_usage_history":
                    results = get_model_usage_history_payload(
                        model_usage_store=model_usage_store,
                        usage_kind=data.get("usage_kind"),
                        from_timestamp=data.get("from"),
                        to_timestamp=data.get("to"),
                        limit=data.get("limit", 100),
                        offset=data.get("offset", 0),
                    )
                    emit_message(
                        "model_usage_history",
                        request_id=data.get("request_id"),
                        data=results,
                    )
                if data.get("type") == "reset_quest_progress":
                    try:
                        QuestDatabase().delete_all()
                        emit_message("quest_progress_reset", success=True)
                    except Exception as e:
                        log("error", f"Failed to reset quest progress: {e}")
                        emit_message("quest_progress_reset", success=False, message=str(e))
                if data.get("type") == "plugin_search_options":
                    plugin_manager.search_settings_options(data)
                if data.get("type") == "plugin_settings_button":
                    plugin_guid = data.get("plugin_guid")
                    key = data.get("key")
                    if isinstance(plugin_guid, str) and isinstance(key, str):
                        plugin_manager.on_settings_button(plugin_guid, key)        
                if data.get("type") == "enable_remote_tracing":
                    from lib.Logger import enable_remote_tracing

                    enable_remote_tracing(
                        config["commander_name"], data.get("resourceAttributes", {})
                    )

            except json.JSONDecodeError:
                continue

        # The chat session owns its own bindings watcher.
        ed_keys.close()
        save_config(config)
        plugin_manager.on_settings_changed(config)
        emit_message("start")

        startup_phase = "assistant_initialization"
        storage = DatabaseWorker()
        try:
            chat = Chat(config, plugin_manager, storage=storage)
            log("debug", "Running chat...")
            startup_phase = "running"
            asyncio.run(run_desktop(chat))
        finally:
            storage.close()
    except Exception as e:
        details = traceback.format_exc()
        if startup_phase != "running":
            try:
                emit_message(
                    "startup_error",
                    phase=startup_phase,
                    message=str(e),
                    details=details,
                )
            except Exception:
                pass
        log("error", e, details)
        sys.exit(1)
