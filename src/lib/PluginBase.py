from abc import ABC, abstractmethod
import json
from dataclasses import dataclass, field
from typing import Any, ClassVar, cast


from .PluginSettingDefinitions import PluginSettings, ModelProviderDefinition, SettingsGrid


from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .Config import Config
    from .PluginHelper import PluginHelper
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

    def on_settings_button(self, key: str):
        """Handle a click on a button declared in this plugin's settings UI."""
        pass

    def migrate_settings(self, settings: dict[str, Any], from_version: int) -> None:
        """Migrate settings from one schema version to the next."""
        pass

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
