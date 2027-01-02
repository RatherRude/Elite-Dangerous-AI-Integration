import traceback
import importlib
import json
import os
import threading
from copy import deepcopy

import sys
from typing import Self, cast

from lib.Config import Character, Config, save_config

from .PluginSettingDefinitions import (
    PluginSettings, ModelProviderDefinition, ParagraphSetting, SettingsGrid, ErrorSetting,
    hydrate_file_settings, settings_fields,
)
from .Logger import log
from .UI import emit_message

from .PluginBase import PluginBase, PluginManifest, PluginCharacter
from .Models import LLMModel, STTModel, TTSModel, EmbeddingModel

from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .PluginHelper import PluginHelper


class PluginModelProvider(ModelProviderDefinition):
    """Extended provider definition that includes the plugin's guid for routing."""
    plugin_guid: str
    is_builtin: bool


class PluginManager:
    # Constructor
    def __init__(self, config: Config):
        self.plugin_list: dict[str, 'PluginBase'] = {}
        self.plugin_settings_configs: dict[str, PluginSettings] = {}
        self.plugin_model_providers: list[PluginModelProvider] = []
        self.builtin_plugin_guids: set[str] = set()
        self.failed_plugins: list[dict] = []
        self.settings_migrated = False
        self.PLUGIN_FOLDER: str = "plugins"
        self.PLUGIN_DEPENDENCIES_FOLDER: str = "deps"
        self.config = config
        self._metadata_lock = threading.RLock()

        # Add the plugin folder to sys.path
        # This allows us to import plugins as packages.
        plugin_folder = os.path.abspath(os.path.join('.', self.PLUGIN_FOLDER))
        log('debug', f"Plugins folder ({plugin_folder}) added to path.")
        sys.path.insert(0, plugin_folder)

    def _initialize_plugin_settings(self, plugin: PluginBase) -> PluginBase:
        """Load and migrate one plugin's settings without changing its public API."""
        guid = plugin.plugin_manifest.guid
        stored = self.config.get('plugin_settings', {}).get(guid, {})
        plugin.settings = dict(stored) if isinstance(stored, dict) else {}
        previous_settings = dict(plugin.settings)
        try:
            settings_version = max(0, int(plugin.settings.get('settings_version', 0)))
        except (TypeError, ValueError):
            settings_version = 0
        target_version = max(0, int(plugin.settings_schema_version))
        while settings_version < target_version:
            plugin.migrate_settings(plugin.settings, settings_version)
            settings_version += 1
            plugin.settings['settings_version'] = settings_version
        if plugin.character_config is not None:
            self._initialize_plugin_characters(plugin)
        if plugin.settings != previous_settings:
            self.config.setdefault('plugin_settings', {})[guid] = plugin.settings
            self.settings_migrated = True
        return plugin

    @staticmethod
    def _declarations(plugin: PluginBase) -> dict[str, PluginCharacter]:
        declared = plugin.character_config
        if isinstance(declared, PluginCharacter):
            return {'default': declared}
        return declared or {}

    def _initialize_plugin_characters(self, plugin: PluginBase) -> None:
        guid = plugin.plugin_manifest.guid
        declarations = self._declarations(plugin)
        if not guid.strip() or any(
            not isinstance(key, str) or not key.strip() or not isinstance(value, PluginCharacter)
            for key, value in declarations.items()
        ):
            raise ValueError('Plugin characters require a plugin GUID and non-empty character IDs')
        rows = self.config.setdefault('characters', [])
        resolved = {}
        for key, definition in declarations.items():
            stored = next((row for row in rows if row.get('plugin_guid') == guid
                           and row.get('plugin_character_id') == key), None)
            defaults = {
                field['key']: deepcopy(field['default_value'])
                for grid in definition.settings_config for field in settings_fields(grid['fields'])
                if 'default_value' in field
            }
            profile = {
                'name': definition.name, 'avatar': definition.avatar, 'color': definition.color,
                'tts_voice_settings': {}, 'tts_postprocessing': {}, 'tts_speed': '1.0',
                **(stored if stored is not None else plugin.initial_character_profile(key, self.config)),
                'plugin_guid': guid, 'plugin_character_id': key,
            }
            settings = profile.get('plugin_settings', {})
            profile['plugin_settings'] = {**settings, guid: {**defaults, **settings.get(guid, {})}}
            if stored is None:
                rows.append(cast(Character, profile))
                self.settings_migrated = True
            elif stored != profile:
                stored.update(cast(Character, profile))
                self.settings_migrated = True
            resolved[key] = deepcopy(profile)
        plugin.characters = resolved
        plugin.character = resolved.get('default') if isinstance(plugin.character_config, PluginCharacter) else None

    def _character_configs(self) -> list[dict]:
        result = []
        for plugin in self.plugin_list.values():
            for key, definition in self._declarations(plugin).items():
                if key not in plugin.characters:
                    continue
                try:
                    active = plugin.is_character_active(key)
                except Exception as error:
                    log('error', f'Failed to check character availability for {key}: {error}')
                    active = False
                result.append({
                    'plugin_guid': plugin.plugin_manifest.guid, 'plugin_character_id': key,
                    'active': active, 'settings_config': definition.settings_config,
                    'default_avatar': definition.avatar, 'description': definition.description,
                })
        return result

    def update_plugin_character(self, guid: str, character_id: str, patch: dict) -> bool:
        if not isinstance(guid, str) or not isinstance(character_id, str) or not isinstance(patch, dict):
            return False
        plugin = next((p for p in self.plugin_list.values() if p.plugin_manifest.guid == guid), None)
        if plugin is None or character_id not in plugin.characters:
            return False
        rows = self.config['characters']
        index = next((i for i, row in enumerate(rows) if row.get('plugin_guid') == guid
                      and row.get('plugin_character_id') == character_id), None)
        if index is None:
            return False
        previous = rows[index]
        shared = (
            'name', 'avatar', 'color', 'tts_voice_settings', 'tts_postprocessing', 'tts_speed',
            'tts_environment_damage_effects_var', 'tts_environment_helmet_effects_var',
            'tts_environment_srv_effects_var',
        )
        updated = {**previous, **{k: patch[k] for k in shared if k in patch}}
        if 'plugin_settings' in patch:
            settings = patch['plugin_settings']
            if not isinstance(settings, dict) or not isinstance(settings.get(guid), dict):
                return False
            definition = self._declarations(plugin)[character_id]
            keys = {field['key'] for grid in definition.settings_config for field in settings_fields(grid['fields'])}
            values = {k: v for k, v in settings[guid].items() if k in keys}
            old = previous['plugin_settings']
            updated['plugin_settings'] = {**old, guid: {**old[guid], **values}}
        if updated == previous:
            return True
        new_rows = rows.copy()
        new_rows[index] = cast(Character, updated)
        candidate = self.config.copy()
        candidate['characters'] = new_rows
        try:
            save_config(candidate)
        except Exception as error:
            log('error', f'Failed to save character {character_id}: {error}')
            return False
        self.config['characters'] = new_rows
        plugin.characters[character_id] = deepcopy(updated)
        if isinstance(plugin.character_config, PluginCharacter):
            plugin.character = plugin.characters['default']
        emit_message('config', config=self.config)
        try:
            plugin.on_character_changed(character_id)
        except Exception as error:
            log('error', f'Failed to notify plugin of character update: {error}')
        # A character setting can also control another speaker's availability.
        self._broadcast_settings()
        return True

    def load_plugin_module(self, manifest: 'PluginManifest', file_path: str) -> 'PluginBase':
        # Get the module name from file name
        module_name = os.path.splitext(os.path.basename(file_path))[0]
        
        # Add deps folder to sys.path, if it exists
        plugin_folder = os.path.abspath(os.path.dirname(file_path))
        plugin_name = os.path.basename(plugin_folder)
        dotted_module = f"{plugin_name}.{module_name}"

        # sys.path.insert(0, plugin_folder)
        deps_folder = os.path.join(plugin_folder, self.PLUGIN_DEPENDENCIES_FOLDER)
        if os.path.exists(deps_folder):
            log('debug', f"Adding {deps_folder} to sys.path")
            sys.path.insert(0, deps_folder)

        # Import module as package. This is better than the old way because it allows for relative imports.
        module = importlib.import_module(dotted_module)

        # Find a subclass of PluginBase
        from .PluginBase import PluginBase
        for attr in dir(module):
            obj = getattr(module, attr)
            if isinstance(obj, type) and issubclass(obj, PluginBase) and obj is not PluginBase:
                return self._initialize_plugin_settings(obj(manifest))

        raise TypeError("No valid PluginBase subclass found.")
    def load_plugins(self) -> Self:
        """Load all .py files in PLUGIN_FOLDER as plugins."""
        
        self.load_default_plugins()
        self.failed_plugins = []
        
        # Create PLUGIN_FOLDER if it doesn't exist
        # Create PLUGIN_FOLDER if it doesn't exist
        if not os.path.exists(self.PLUGIN_FOLDER):
            os.makedirs(self.PLUGIN_FOLDER)
        for file in os.listdir(self.PLUGIN_FOLDER):
            manifest = None
            try:
                # Check if the file is a folder
                # Check if the file is a folder
                subfolder_path = os.path.join(self.PLUGIN_FOLDER, file)
                if os.path.isdir(subfolder_path):
                    # Check if manifest.json exists
                    if not os.path.exists(os.path.join(subfolder_path, "manifest.json")):
                        continue

                    log('debug', f"Found manifest.json in {subfolder_path}")

                    # Load manifest.json
                    with open(os.path.join(subfolder_path, "manifest.json"), "r") as f:
                        json_str = f.read()
                        manifest = PluginManifest(json_str)

                    log('debug', f"Loaded manifest for {manifest.name}")
                    log('debug', f"Entry point: {manifest.entrypoint}")

                    # Check if the entrypoint is a .py file
                    if not manifest.entrypoint.endswith(".py"):
                        log('error', f"Plugin entrypoint {file} is not a .py file")
                        continue
                    
                    # Check if entrypoint file exists
                    entrypoint_path = os.path.join(subfolder_path, manifest.entrypoint)
                    if not os.path.exists(entrypoint_path):
                        log('error', f"Entrypoint file {entrypoint_path} does not exist")
                        continue

                    module_name = f"{manifest.guid}.{manifest.entrypoint[:-3]}"
                    module = self.load_plugin_module(manifest, entrypoint_path)
                    self.plugin_list[module_name] = module
            except Exception as e:
                log('error', f"Failed to load plugin {file}:", e, traceback.format_exc())
                self.failed_plugins.append({
                    "file": file,
                    "error": str(e),
                    "traceback": traceback.format_exc(),
                    "manifest": manifest
                })
        return self
    
    def load_default_plugins(self):
        """Load default built-in plugins."""

        log('debug', f"Loading built-in plugins")
        
        # EDCoPilot Plugin
        from plugins.EDCoPilotPlugin import EDCoPilotPlugin
        edcopilot_guid = 'ec3eee66-8c4c-4ede-be36-b8612b14a5c0'
        self.builtin_plugin_guids.add(edcopilot_guid)
        self.plugin_list[edcopilot_guid] = self._initialize_plugin_settings(EDCoPilotPlugin(PluginManifest(json.dumps({
            "guid": edcopilot_guid,
            "name": "EDCoPilot Plugin",
            "author": "Elite Dangerous AI Integration",
            "version": "1.0.0",
            "repository": ""
        }))))

        from plugins.MistralPlugin import MISTRAL_PLUGIN_GUID, MistralPlugin
        self.builtin_plugin_guids.add(MISTRAL_PLUGIN_GUID)
        self.plugin_list[MISTRAL_PLUGIN_GUID] = self._initialize_plugin_settings(MistralPlugin(PluginManifest(json.dumps({
            "guid": MISTRAL_PLUGIN_GUID,
            "name": "Mistral Plugin",
            "author": "Elite Dangerous AI Integration",
            "version": "1.0.0",
            "repository": ""
        }))))

        from plugins.CovasLabsPlugin import COVASLABS_PLUGIN_GUID, CovasLabsPlugin
        from plugins.CovasPluginHostPlugin import COVAS_PLUGIN_HOST_PLUGIN_GUID, CovasPluginHostPlugin
        from plugins.EdgeTTSPlugin import EDGE_TTS_PLUGIN_GUID, EdgeTTSPlugin
        from plugins.GoogleAIStudioPlugin import GOOGLE_AI_STUDIO_PLUGIN_GUID, GoogleAIStudioPlugin
        from plugins.OpenAICompatiblePlugin import OPENAI_COMPATIBLE_PLUGIN_GUID, OpenAICompatiblePlugin
        from plugins.OpenAIPlugin import OPENAI_PLUGIN_GUID, OpenAIPlugin
        from plugins.OpenRouterPlugin import OPENROUTER_PLUGIN_GUID, OpenRouterPlugin

        bundled_providers = [
            (COVASLABS_PLUGIN_GUID, "COVASLabs Plugin", CovasLabsPlugin),
            (COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin", CovasPluginHostPlugin),
            (EDGE_TTS_PLUGIN_GUID, "Edge TTS Plugin", EdgeTTSPlugin),
            (GOOGLE_AI_STUDIO_PLUGIN_GUID, "Google AI Studio Plugin", GoogleAIStudioPlugin),
            (OPENAI_COMPATIBLE_PLUGIN_GUID, "OpenAI-compatible Plugin", OpenAICompatiblePlugin),
            (OPENAI_PLUGIN_GUID, "OpenAI Plugin", OpenAIPlugin),
            (OPENROUTER_PLUGIN_GUID, "OpenRouter Plugin", OpenRouterPlugin),
        ]
        for guid, name, plugin_type in bundled_providers:
            self.builtin_plugin_guids.add(guid)
            manifest = PluginManifest(json.dumps({
                "guid": guid,
                "name": name,
                "author": "COVAS:NEXT",
                "version": "1.0.0",
                "repository": "",
            }))
            self.plugin_list[guid] = self._initialize_plugin_settings(plugin_type(manifest))
    
    def register_settings(self):
        """Register all settings and model providers for each plugin."""
        self.plugin_model_providers = []
        
        for module in self.plugin_list.values():
            log('debug', f"Registering Settings for {module.plugin_manifest.name}")
            module.notify_settings_updated = lambda plugin=module: self._publish_plugin_settings(plugin)
            
            # Register plugin settings config
            try:
                if module.settings_config is not None:
                    self.plugin_settings_configs[module.plugin_manifest.guid] = module.settings_config
            except Exception as e:
                log('error', f"Failed to read settings_config for {module.plugin_manifest.name}: {e}")
            
            # Register model providers
            try:
                if module.model_providers is not None:
                    for provider in module.model_providers:
                        plugin_provider: PluginModelProvider = {
                            **provider,
                            'plugin_guid': module.plugin_manifest.guid,
                            'is_builtin': module.plugin_manifest.guid in self.builtin_plugin_guids,
                        }
                        self.plugin_model_providers.append(plugin_provider)
                        log('debug', f"Registered {provider['kind']} provider '{provider['id']}' from {module.plugin_manifest.name}")
            except Exception as e:
                log('error', f"Failed to read model_providers for {module.plugin_manifest.name}: {e}")
        
        # Add failed plugins to settings
        for failed in self.failed_plugins:
            manifest = failed.get("manifest")
            file = failed.get("file")
            error = failed.get("error")
            tb = failed.get("traceback")
            
            if manifest:
                guid = manifest.guid
                name = manifest.name
            else:
                guid = f"failed_{file}"
                name = f"Failed Plugin: {file}"
            
            # Create error settings page
            error_settings: PluginSettings = {
                "key": guid,
                "label": name,
                "icon": "alert-circle",
                "grids": [
                    {
                        "key": "error_info",
                        "label": "Plugin Load Error",
                        "fields": [
                            {
                                "key": "error_msg",
                                "label": "Error Message",
                                "type": "error",
                                "content": f"This plugin failed to load.\n\nError: {error}\n\nTraceback:\n{tb}",
                                "readonly": True,
                                "placeholder": None
                            }
                        ]
                    }
                ]
            }
            self.plugin_settings_configs[guid] = error_settings

        self._persist_migrated_settings()

        self._broadcast_settings()
        self._notify_settings_changed()
        self.broadcast_model_providers()

    @staticmethod
    def _manifest_metadata(manifest: PluginManifest, *, is_builtin: bool) -> dict[str, str | bool]:
        def _str_field(attr: str) -> str:
            value = getattr(manifest, attr, "")
            return value if isinstance(value, str) else ""

        return {
            "guid": _str_field("guid"),
            "name": _str_field("name"),
            "author": _str_field("author"),
            "version": _str_field("version"),
            "repository": _str_field("repository"),
            "description": _str_field("description"),
            "is_builtin": is_builtin,
        }

    def _plugin_manifests(self) -> dict[str, dict[str, str | bool]]:
        manifests: dict[str, dict[str, str | bool]] = {}
        for module in self.plugin_list.values():
            manifest = module.plugin_manifest
            guid = getattr(manifest, "guid", "")
            if not isinstance(guid, str) or not guid:
                continue
            manifests[guid] = self._manifest_metadata(
                manifest,
                is_builtin=(guid in self.builtin_plugin_guids),
            )
        for failed in self.failed_plugins:
            manifest = failed.get("manifest")
            if manifest is None:
                continue
            guid = getattr(manifest, "guid", "")
            if isinstance(guid, str) and guid and guid not in manifests:
                manifests[guid] = self._manifest_metadata(manifest, is_builtin=False)
        return manifests

    def _broadcast_settings(self) -> None:
        emit_message(
            "plugin_settings_configs",
            plugin_settings_configs=self.plugin_settings_configs,
            plugin_manifests=self._plugin_manifests(),
            character_configs=self._character_configs(),
            has_plugin_settings=(len(self.plugin_settings_configs) > 0),
        )
        
    def broadcast_model_providers(self) -> None:
        emit_message("plugin_model_providers", providers=self.plugin_model_providers)

    def _publish_plugin_settings(self, plugin: PluginBase):
        """Publish asynchronously refreshed plugin UI metadata without config hooks."""
        with self._metadata_lock:
            guid = plugin.plugin_manifest.guid
            if plugin.settings_config is not None:
                self.plugin_settings_configs[guid] = deepcopy(plugin.settings_config)
            self.plugin_model_providers = [p for p in self.plugin_model_providers if p['plugin_guid'] != guid] + [
                {**deepcopy(provider), 'plugin_guid': guid, 'is_builtin': guid in self.builtin_plugin_guids}
                for provider in plugin.model_providers or []
            ]
            self._broadcast_settings()
            self.broadcast_model_providers()

    def _notify_settings_changed(self) -> bool:
        """Expose selected provider IDs before notifying plugins of configuration."""
        before = deepcopy(self.plugin_model_providers)
        plugins = {plugin.plugin_manifest.guid: plugin for plugin in self.plugin_list.values()}
        for plugin in plugins.values():
            plugin.active_model_providers = {}
        for slot, kind in (
            ('llm', 'llm'), ('agent_llm', 'llm'), ('vision', 'vlm'),
            ('stt', 'stt'), ('tts', 'tts'), ('embedding', 'embedding'),
        ):
            reference = self.config.get(f'{slot}_provider', '')
            for provider in self.plugin_model_providers:
                if (reference == f"plugin:{provider['plugin_guid']}:{provider['id']}"
                        and provider['kind'] == kind
                        and ('slots' not in provider or slot in provider['slots'])):
                    plugin = plugins.get(provider['plugin_guid'])
                    if plugin is not None:
                        plugin.active_model_providers[slot] = provider['id']
        for plugin in plugins.values():
            try:
                plugin.on_settings_changed()
            except Exception as e:
                log('error', f"Failed to notify settings change for {plugin.plugin_manifest.name}: {e}")

        with self._metadata_lock:
            # Hooks may replace provider dictionaries or update nested settings fields.
            for index, provider in enumerate(self.plugin_model_providers):
                plugin = plugins.get(provider['plugin_guid'])
                if plugin is not None:
                    updated = next((p for p in plugin.model_providers or [] if p['id'] == provider['id']), None)
                    if updated is not None:
                        self.plugin_model_providers[index] = {
                            **updated, 'plugin_guid': provider['plugin_guid'], 'is_builtin': provider['is_builtin'],
                        }
        return before != self.plugin_model_providers

    def _persist_migrated_settings(self) -> None:
        if self.settings_migrated:
            save_config(self.config)
            emit_message("config", config=self.config)
            self.settings_migrated = False

    def on_settings_changed(self, new_config: Config):
        """
        Executed when the plugin settings are changed, and will call the on_settings_changed hook for each plugin.
        """
        self.config = new_config
        for module in self.plugin_list.values():
            log('debug', f"Executing on_settings_changed hook for {module.plugin_manifest.name}")
            try:
                # Backup imports may contain older plugin schemas even while the
                # application is running. Apply the same versioned initialization
                # as at startup, and clear stale state for removed settings.
                self._initialize_plugin_settings(module)
            except Exception as e:
                log('error', f"Failed to execute on_settings_changed hook for {module.plugin_manifest.name}: {e}")
        self._persist_migrated_settings()
        self._publish_character_availability()
        if self._notify_settings_changed():
            self.broadcast_model_providers()

    def _publish_character_availability(self) -> None:
        """Publish current availability without changing saved profiles."""
        if any(plugin.character_config for plugin in self.plugin_list.values()):
            self._broadcast_settings()

    def on_settings_button(self, plugin_guid: str, key: str):
        """Route a plugin settings button click to its owning plugin."""
        plugin = None
        for p in self.plugin_list.values():
            if p.plugin_manifest.guid == plugin_guid:
                plugin = p
                break
        if plugin is None:
            log('warning', f"Ignoring settings button click for unknown plugin {plugin_guid}")
            return
        try:
            plugin.on_settings_button(key)
            if plugin.character_config:
                self._broadcast_settings()
        except Exception as e:
            log('error', f"Plugin settings button '{key}' raised an exception: {e}")

    def search_settings_options(self, data: dict):
        """Validate callback ownership and bound both the query and response size."""
        request_id = data.get('request_id')
        options, error = [], None
        try:
            guid, callback, query = data.get('plugin_guid'), data.get('callback'), data.get('query')
            if not all(isinstance(value, str) for value in (request_id, guid, callback, query)) or len(query) > 256:
                raise ValueError('Invalid search request')
            plugin = next((p for p in self.plugin_list.values() if p.plugin_manifest.guid == guid), None)
            if plugin is None:
                raise ValueError('Unknown plugin')
            grids = list(plugin.settings_config['grids'] if plugin.settings_config else [])
            for provider in plugin.model_providers or []:
                grids.extend(provider['settings_config'])
                grids.extend(provider.get('voice_settings_config', []))
            field = next((field for grid in grids for field in settings_fields(grid['fields'])
                          if ((field['type'] == 'search_select' and field['search_callback'] == callback)
                              or (field['type'] == 'select' and field.get('custom_search_callback') == callback))), None)
            if field is None:
                raise ValueError('Unknown search callback')
            limit = max(1, min(50, int(field.get('result_limit', 10))))
            seen = set()
            for option in plugin.search_settings_options(callback, query, limit):
                if (isinstance(option, dict) and isinstance(option.get('value'), str)
                        and isinstance(option.get('label'), str) and option['value'] not in seen):
                    seen.add(option['value'])
                    options.append({'key': option['value'], 'value': option['value'],
                                    'label': option['label'], 'disabled': bool(option.get('disabled', False))})
                if len(options) >= limit:
                    break
        except Exception:
            options, error = [], 'Unable to search options.'
        emit_message('plugin_search_results', request_id=request_id, options=options, error=error)

    def on_chat_start(self, helper: 'PluginHelper'):
        """
        Executed when the chat is started, and will call the on_chat_start hook for each plugin.
        """
        for module in self.plugin_list.values():
            log('debug', f"Executing on_chat_start hook for {module.plugin_manifest.name}")
            try:
                module.on_chat_start(helper)
            except Exception as e:
                log('error', f"Failed to execute on_chat_start hook for {module.plugin_manifest.name}: {e}")
        self._publish_character_availability()

    def on_chat_stop(self, helper: 'PluginHelper'):
        """
        Executed when the chat is stopped, and will call the on_chat_stop hook for each plugin.
        """
        for module in self.plugin_list.values():
            log('debug', f"Executing on_chat_stop hook for {module.plugin_manifest.name}")
            try:
                module.on_chat_stop(helper)
            except Exception as e:
                log('error', f"Failed to execute on_chat_stop hook for {module.plugin_manifest.name}: {e}")
        self._publish_character_availability()

    def create_plugin_model(self, plugin_guid: str, provider_id: str, expected_kind: str) -> LLMModel | STTModel | TTSModel | EmbeddingModel | None:
        """
        Create a model instance from a plugin provider.
        
        Args:
            plugin_guid: The GUID of the plugin providing the model
            provider_id: The provider's id within the plugin
            expected_kind: The expected model type ('llm', 'vlm', 'stt', 'tts', 'embedding')
            
        Returns:
            The model instance, or None if creation failed
        """
        provider = self.get_plugin_provider(plugin_guid, provider_id)
        if provider is None:
            log('error', f"Plugin provider '{plugin_guid}:{provider_id}' is not registered")
            return None
        if provider['kind'] != expected_kind:
            log('error', f"Plugin provider '{plugin_guid}:{provider_id}' has kind {provider['kind']}, expected {expected_kind}")
            return None

        # Find the plugin
        plugin: PluginBase | None = None
        for p in self.plugin_list.values():
            if p.plugin_manifest.guid == plugin_guid:
                plugin = p
                break
        
        if plugin is None:
            log('error', f"Plugin with guid '{plugin_guid}' not found")
            return None
        
        # Get plugin settings
        settings = self.config.get('plugin_settings', {}).get(plugin_guid, {})
        grids: list[SettingsGrid] = []
        if plugin.settings_config is not None:
            grids.extend(plugin.settings_config.get('grids', []))
        grids.extend(provider.get('settings_config', []))
        grids.extend(provider.get('voice_settings_config', []))
        has_file_fields = any(
            field.get('type') == 'file'
            for grid in grids
            for field in settings_fields(grid.get('fields', []))
        )

        # Call the plugin's create_model method
        try:
            effective_settings = hydrate_file_settings(grids, settings, strict=True) if has_file_fields else settings
            model = plugin.create_model(provider_id, effective_settings)
        except Exception as e:
            log('error', f"Plugin {plugin.plugin_manifest.name} failed to create model '{provider_id}': {e}")
            return None
        
        # Validate the returned model type
        expected_types = {
            'llm': LLMModel,
            'vlm': LLMModel,
            'stt': STTModel,
            'tts': TTSModel,
            'embedding': EmbeddingModel
        }
        expected_type = expected_types.get(expected_kind)
        if expected_type and not isinstance(model, expected_type):
            log('error', f"Plugin {plugin.plugin_manifest.name} returned wrong model type for '{provider_id}': expected {expected_kind}, got {type(model).__name__}")
            return None
        
        if isinstance(model, (LLMModel, STTModel, TTSModel, EmbeddingModel)):
            model.plugin_name = plugin.plugin_manifest.name

        log('info', f"Created {expected_kind} model '{provider_id}' from plugin {plugin.plugin_manifest.name}")
        return model

    def get_plugin_provider(self, plugin_guid: str, provider_id: str) -> PluginModelProvider | None:
        """
        Get a plugin model provider definition by guid and id.
        
        Args:
            plugin_guid: The GUID of the plugin
            provider_id: The provider's id within the plugin
            
        Returns:
            The provider definition, or None if not found
        """
        for provider in self.plugin_model_providers:
            if provider['plugin_guid'] == plugin_guid and provider['id'] == provider_id:
                return provider
        return None
