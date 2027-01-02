from abc import ABC, abstractmethod
import json
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, cast


from .PluginSettingDefinitions import (
    PluginFile,
    PluginSettings,
    ModelProviderDefinition,
    SelectOption,
    SettingsGrid,
    load_plugin_file,
    settings_fields,
)
from .PluginUIDefinitions import PluginUIView


from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .Config import Config
    from .PluginHelper import PluginHelper
    from .PluginManager import PluginManager
    from .Models import LLMModel, STTModel, TTSModel, EmbeddingModel


class PluginManifest(object):
    guid: str = ""
    name: str = ""
    author: str = ""
    version: str = ""
    repository: str = ""
    description: str = ""
    entrypoint: str = ""

    def __init__(self, j: str) -> None:
        self.__dict__.update(cast(dict[str, str], json.loads(j)))


@dataclass(kw_only=True)
class PluginCharacter:
    """Defaults and controls for one plugin-owned character."""
    name: str
    avatar: str = ''
    color: str = ''
    description: str = ''
    settings_config: list[SettingsGrid] = field(default_factory=list)


class PluginBase(ABC):
    """
    Base class for all plugins.
    """

    plugin_manifest: 'PluginManifest'
    """
    The manifest of the plugin.
    """

    settings_schema_version: ClassVar[int] = 0
    """Target version for this plugin's persisted settings schema."""
    
    settings_config: PluginSettings | None = None
    """
    Define the settings for this plugin. This is the settings that will be shown in the UI.
    """
    
    settings: dict[str, Any] = {}
    """
    The current settings for this plugin.
    """

    character_config: PluginCharacter | dict[str, PluginCharacter] | None = None
    """Declare one character, or a mapping of stable IDs to declarations."""

    characters: dict[str, dict[str, Any]]
    character: dict[str, Any] | None = None
    """Resolved single character. For multiple characters use characters[id]."""

    def get_character_settings(self, character_id: str) -> dict[str, Any]:
        return self.characters[character_id]['plugin_settings'][self.plugin_manifest.guid]

    @property
    def character_settings(self) -> dict[str, Any]:
        if self.character is None:
            raise ValueError('Use get_character_settings(character_id) for a character mapping')
        return self.get_character_settings('default')

    def initial_character_profile(self, character_id: str, config: 'Config') -> dict[str, Any]:
        """Supply initial presentation values only when the host creates a new profile."""
        return {}

    def is_character_active(self, character_id: str) -> bool:
        """Return whether this character appears in the Characters tab.

        The host checks after registration, settings changes, and chat start/stop.
        Hidden profiles keep their saved settings.
        """
        return True

    def on_character_changed(self, character_id: str) -> None:
        """Called after the host saves edits to this character."""

    model_providers: list[ModelProviderDefinition] | None = None
    """
    Define model providers this plugin contributes. These appear in Advanced Settings
    provider dropdowns (LLM, VLM, STT, TTS, Embedding). Override create_model() to instantiate them.
    """
    
    @abstractmethod
    def __init__(self, plugin_manifest: 'PluginManifest'):
        """
        Initializes the plugin.

        Args:
            plugin_manifest (PluginManifest): The manifest of the plugin. This is used to get metadata about the plugin.
            event_classes (list[type[Event]] | None, optional): The event classes for this plugin. This is used for deserializing stored events.
        """

        self.plugin_manifest = plugin_manifest
        self.characters = {}
        self.active_model_providers: dict[str, str] = {}
        self.notify_settings_updated: Callable[[], None] = lambda: None
        self.settings: dict[str, Any] = {}
        self._manager: 'PluginManager | None' = None
        
    def on_chat_start(self, helper: 'PluginHelper'):
        """
        Executed when the chat is started
        """
        pass

    def on_chat_stop(self, helper: 'PluginHelper'):
        """
        Executed when the chat is stopped
        """
        pass

    def on_settings_button(self, key: str, value: str | None = None):
        """Handle a click on a button declared in this plugin's settings UI.

        Row actions of list fields pass an optional value (e.g. the new title
        of an inline-edited row)."""
        pass

    def search_settings_options(self, callback: str, query: str, limit: int) -> list[SelectOption]:
        """Return ranked choices for a search_select callback, using cached data.

        Queries are debounced by the UI. Do not fetch a remote catalog per query.
        Values must be strings; return labels for display and stable IDs as values.
        """
        return []

    def on_settings_changed(self) -> None:
        """Called at registration and after configuration changes.

        self.settings contains current plugin settings. self.active_model_providers
        maps configured application slots to this plugin's selected provider IDs
        (for example {"llm": "llm", "stt": "stt"}); empty means none selected.
        This describes configuration, including before chat starts, not live
        inference. Cache discovery results and skip requests for unused providers.
        Changes to model_providers are published to the settings UI automatically.
        """
        pass

    def on_ui_changed(self, key: str, value: Any, state: dict[str, Any]) -> None:
        """Handle an input edit in settings or a view.

        The default preserves automatic persistence for declared settings.
        Overrides may keep transient input or explicitly call update_setting().
        """
        if self._manager is None:
            raise RuntimeError('Plugin is not registered')
        if key in self._manager._setting_input_keys(self):
            if not self.update_setting(key, value):
                raise RuntimeError('common.actionError')

    def get_ui_state(self) -> dict[str, Any]:
        """Return a detached snapshot of all declared input values."""
        if self._manager is None:
            raise RuntimeError('Plugin is not registered')
        return self._manager._get_ui_state(self)

    def set_ui_value(self, key: str, value: Any) -> None:
        """Set a declared input without persisting it or invoking its callback."""
        if self._manager is None:
            raise RuntimeError('Plugin is not registered')
        self._manager._set_ui_value(self, key, value)

    def on_registered(self) -> None:
        pass

    def get_plugin_data_path(self) -> str:
        if self._manager is None:
            raise RuntimeError('Plugin is not registered')
        return self._manager._get_owned_data_path(self)

    def get_ui_views(self) -> list[PluginUIView]:
        return []

    def get_ui_settings(self) -> PluginSettings | None:
        return self.settings_config

    def get_ui_translations(self) -> dict[str, dict[str, Any]]:
        return {}

    def on_ui_action(self, action: str, payload: dict[str, Any]) -> Any:
        if action == 'settings_button':
            key = payload.get('key')
            value = payload.get('value')
            if not isinstance(key, str) or (value is not None and not isinstance(value, str)):
                raise ValueError('common.invalidAction')
            return self.on_settings_button(key) if value is None else self.on_settings_button(key, value)
        raise ValueError('common.invalidAction')

    def publish_ui(self) -> None:
        if self._manager is not None:
            self._manager.publish_plugin_ui(self)

    def publish_settings(self) -> None:
        """Deprecated alias for publish_ui()."""
        self.publish_ui()

    def update_setting(self, key: str, value: Any) -> bool:
        if self._manager is None:
            raise RuntimeError('Plugin settings are not registered')
        return self._manager._update_owned_setting(self, key, value)

    def get_app_config(self) -> dict[str, Any]:
        return self._manager._get_owned_app_config(self) if self._manager is not None else {}

    def migrate_settings(self, settings: dict[str, Any], from_version: int) -> None:
        """Migrate settings from one schema version to the next."""
        pass

    def get_file_setting(self, key: str) -> PluginFile | None:
        """Return a validated PluginFile handle for a declared `file` setting (or None)."""
        grids: list[SettingsGrid] = []
        if self.settings_config is not None:
            grids.extend(self.settings_config.get("grids", []))
        for provider in self.model_providers or []:
            grids.extend(provider.get("settings_config", []))
            grids.extend(provider.get("voice_settings_config", []))
        field = next(
            (
                item
                for grid in grids
                for item in settings_fields(grid.get("fields", []) + grid.get("content", []))
                if item.get("type") == "file" and item.get("key") == key
            ),
            None,
        )
        return load_plugin_file(self.settings.get(key), dict(field) if field is not None else None)

    def create_model(self, provider_id: str, settings: dict[str, Any]) -> 'LLMModel | STTModel | TTSModel | EmbeddingModel':
        """
        Create a model instance for the given provider.
        
        Override this method to instantiate your plugin's model providers.
        Called by the application when a plugin provider is selected in settings.
        
        Args:
            provider_id: The `id` field from your ModelProviderDefinition
            settings: The plugin's full settings dict (from plugin_settings[guid])
            
        Returns:
            An instance of LLMModel, STTModel, TTSModel, or EmbeddingModel. VLM
            providers use the LLMModel interface. Subclass ContextLLMModel to
            build conversation prompts in generate_reply(context). The existing
            generate(messages, tools, tool_choice) handles auxiliary requests.
            
        Raises:
            ValueError: If provider_id is not recognized
            NotImplementedError: If not overridden but model_providers is defined
        """
        raise NotImplementedError(
            f"Plugin {self.plugin_manifest.name} defines model_providers but does not implement create_model()"
        )
