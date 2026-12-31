from pydantic.main import BaseModel
from copy import copy, deepcopy
from dataclasses import replace
import os
from typing import Any, Callable, TypeVar

from .Models import LLMModel, LLMResponse, STTModel, TTSModel, EmbeddingModel
from .Logger import ModelUsageStats, log
from .Reply import ContextLLMModel, ReplyContext, ReplyTool, ToolCall
from .EDKeys import EDKeys
from .EventManager import EventManager, Projection as _Projection
from .ActionManager import ActionManager
from .SystemDatabase import SystemDatabase
from .Config import Config, save_config
from .Event import Event, PluginEvent as _PluginEvent
from .PluginHooks import PluginHooks
from .Assistant import Assistant
from .TTS import TTSLine
from .PluginNamespace import PluginNamespace

# Type alias for projected states dictionary
ProjectedStates = dict[str, BaseModel]

# reexport Projection and PluginEvent for plugins
Projection = _Projection
PluginEvent = _PluginEvent

# reexport Model base classes for plugins to extend
LLMModel = LLMModel
STTModel = STTModel
TTSModel = TTSModel
EmbeddingModel = EmbeddingModel

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .PluginManager import PluginManager
    from .PluginBase import PluginBase, PluginManifest

class _OwnedPluginManager:
    def __init__(self, manager: 'PluginManager', namespace: PluginNamespace):
        self.__manager = manager
        self.__namespace = namespace

    def update_plugin_setting(self, plugin_guid: str, key: str, value: Any) -> bool:
        if plugin_guid != self.__namespace.guid:
            raise ValueError('Plugin settings must belong to their owner')
        return self.__manager.update_plugin_setting(self.__namespace.guid, key, value)

    def republish_settings(self) -> None:
        self.__manager.republish_settings()


class PluginHelper():
    """Contains all built-inservices and managers that can be used by plugins"""

    _plugin_manager: 'PluginManager | _OwnedPluginManager'
    _assistant: Assistant
    _hooks: PluginHooks
    _keys: EDKeys
    _vision_model: LLMModel | None = None
    _llm_model: LLMModel
    _vision_model_name: str | None = None
    _event_manager: EventManager
    _action_manager: ActionManager
    _config: Config
    _system_db: SystemDatabase
    # Unbound helpers keep the upstream unscoped behavior; PluginManager gives plugins bound copies.
    _namespace: PluginNamespace | None = None
    PLUGIN_DATA_PATH: str = "plugin_data"

    def __init__(self, plugin_manager: 'PluginManager', hooks: PluginHooks, config: Config, action_manager: ActionManager, event_manager: EventManager, llm_model: LLMModel, vision_model: LLMModel | None,
                     system_db: SystemDatabase, ed_keys: EDKeys, assistant: Assistant):
        self._plugin_manager = plugin_manager
        self._hooks = hooks
        self._keys = ed_keys
        self._system_db = system_db
        self._vision_model = vision_model
        self._llm_model = llm_model
        self._event_manager = event_manager
        self._action_manager = action_manager
        self._config = config
        self._assistant = assistant
        self._namespace: PluginNamespace | None = None

    def _for_plugin(self, namespace: PluginNamespace) -> 'PluginHelper':
        helper = copy(self)
        helper._namespace = namespace
        helper._plugin_manager = _OwnedPluginManager(self._plugin_manager, namespace)
        helper._config = deepcopy(self._config)
        helper._config['plugin_settings'] = {namespace.guid: helper._config.get('plugin_settings', {}).get(namespace.guid, {})}
        return helper

    def get_plugin_data_path(self, plugin_manifest: 'PluginManifest | None' = None) -> str:
        """Get a plugin data path, from the plugin data folder"""
        if self._namespace is None:
            if plugin_manifest is None:
                raise RuntimeError('Plugin helper is not bound to a registered plugin')
            guid = plugin_manifest.guid
        elif plugin_manifest is not None and plugin_manifest.guid != self._namespace.guid:
            raise ValueError('Plugin data paths must belong to their owner')
        else:
            guid = self._namespace.guid
        plugin_data_path = os.path.abspath(os.path.join(self.PLUGIN_DATA_PATH, guid))
        if not os.path.exists(plugin_data_path):
            os.makedirs(plugin_data_path, exist_ok=True)
        return plugin_data_path

    def get_current_state(self) -> tuple[list[Event], ProjectedStates]:
        return self._event_manager.get_current_state()

    _ActionModelT = TypeVar('_ActionModelT', bound=BaseModel)

    def register_action(self, name: str, description: str, parameters: type[_ActionModelT], method: Callable[[_ActionModelT, dict], str], action_type="ship", input_template: Callable[[dict, dict], str]|None=None, is_enabled: Callable[[], bool] | None = None):
        """Register an action, optionally checking live availability through is_enabled."""
        def _wrapper(args: dict, context: dict) -> str:
            try:
                model = parameters(**args)
                return method(model, context)
            except Exception as e:
                log('error', f"Plugin action '{name}' raised an exception: {e}")
                return f"Error executing action {name}: {str(e)}"

        self._action_manager.registerAction(name=name, description=description, parameters=parameters.model_json_schema(), method=_wrapper, action_type=action_type, input_template=input_template, is_enabled=is_enabled)

    def register_projection(self, projection: Projection):
        """Register a projection to maintain state over time
        
        :param projection: The projection to register,
        """
        self._event_manager.register_projection(projection, raise_error = False)
        
    def register_sideeffect(self, sideeffect: Callable[[Event, dict[str, Any]], None]):
        """Register a sideeffect to react to events programmatically
        
        :param sideeffect: A callable that takes any incoming Event and the current projected states dict
        """
        def _sideeffect_wrapper(event: Event, context: dict[str, Any]):
            try:
                sideeffect(event, context)
            except Exception as e:
                log('error', f"Plugin sideeffect raised an exception: {e}")
        self._event_manager.register_sideeffect(_sideeffect_wrapper)

    def dispatch_event(self, event: PluginEvent):
        """Dispatch an event from an outside source
        
        :param event: The event to dispatch
        """
        if not isinstance(event, PluginEvent):
            raise ValueError("Event must be of type PluginEvent")
        if self._namespace is None:
            self._event_manager.incoming.put(event)
            return
        self._event_manager.incoming.put(replace(event, plugin_event_name=self._namespace.event_name(event.plugin_event_name)))

    def queue_utterance(self, plugin: 'PluginBase', response: LLMResponse, *, reaction_event: PluginEvent | None = None,
                        speak: bool = True, interrupt: bool = False, use_profile_voice: bool = True,
                        character_id: str | None = None, retain_on_interrupt: bool = False) -> TTSLine | None:
        """Submit one line from a plugin without waiting for playback or another line."""
        return self._assistant.queue_plugin_line(
            plugin, response, reaction_event=reaction_event, speak=speak, interrupt=interrupt,
            use_profile_voice=use_profile_voice, character_id=character_id, retain_on_interrupt=retain_on_interrupt,
        )

    def send_key(self, key_name: str, *args, **kwargs):
        """Send a key"""
        self._keys.send(key_name, *args, **kwargs)

    def register_event(self, name: str, should_reply_check: Callable[[PluginEvent], bool], prompt_generator: Callable[[PluginEvent], str]):
        """Register an event type

        :param name: The name of the plugin event to register
        :param should_reply_check: A callable that takes a PluginEvent and returns True if the assistant should reply to it, False otherwise
        :param prompt_generator: A callable that takes a PluginEvent and returns a string prompt to add to the assistant conversation
        """
        if self._namespace is None:
            self._hooks.register_event(name, should_reply_check, prompt_generator)
            return
        scoped_name = self._namespace.event_name(name)
        local_name = scoped_name.removeprefix(f'{self._namespace.guid}.')

        self._hooks.register_event(
            scoped_name,
            lambda event: should_reply_check(replace(event, plugin_event_name=local_name)),
            lambda event: prompt_generator(replace(event, plugin_event_name=local_name)),
        )

    def register_status_generator(self, status_generator: Callable[[ProjectedStates], list[tuple[str, Any]]]):
        """
        Register a status generator callback, for adding stuff to the models status context (Like ship info).
            
        :param status_generator: A callable that takes the current projected states and returns a list of (title, content) tuples.
        """
        self._hooks.status_generators.append(status_generator)

    def wait_for_condition(self, projection_name: str, condition_fn, timeout=None):
        """Block until `condition_fn` is satisfied by the current or future
        state of the specified projection.

        :param projection_name: Name/identifier of the projection to watch.
        :param condition_fn: A callable that takes a dict (the current projection state)
                             and returns True/False.
        :param timeout: Optional timeout (seconds).
        :return: The state dict that satisfied the condition.
        :raises TimeoutError: If the condition isn't met within `timeout`.
        """
        def _condition_fn_wrapper(state: dict) -> bool:
            try:
                return condition_fn(state)
            except Exception as e:
                log('error', f"Plugin wait_for_condition condition_fn raised an exception: {e}")
                return False
        return self._event_manager.wait_for_condition(projection_name, _condition_fn_wrapper, timeout)
