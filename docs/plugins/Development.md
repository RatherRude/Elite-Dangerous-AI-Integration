# Plugin development for COVAS:NEXT

Do you want to build a plugin, to expand on COVAS' features? This page will help you get started.

For plugin-provided views, translations, UI actions, and event-driven updates,
see [Plugin UI and Runtime Integration](ui-integration.md). It documents the
generic framework available in this checkout, with a complete working example.

## Prerequisites

- **COVAS:NEXT Project**: Ensure you have the project running from source, as described in [CONTRIBUTING.md](https://github.com/RatherRude/Elite-Dangerous-AI-Integration/blob/main/CONTRIBUTING.md).

# The easy way to get started

To quickly create a starting point, we suggest using [this cookiecutter template](http://github.com/COVAS-Labs/COVAS-NEXT-Plugin-Template).
Use the template to create a project in a sub-folder of the `plugins` folder.

## Plugin structure

Plugins are loaded from sub-folders of `./plugins`, up to one level deep.  
Create a new sub-folder for your plugin, and create a new Python script and a `manifest.json` file. Both of these are described below.
You can create a git repository, and even include other assets or libraries in this subfolder.

### Folder structure:

- `/plugins`
  - `/YourPlugin` <- Main folder for your plugin. Contains source code and assets.
    - `/manifest.json` <- The plugin manifest, which defines meta data and the entrypoint.
    - `/deps` <- Python dependencies.
    - `/YourPlugin.py` <- Contains at least one class implementing the `PluginBase` base class.
    - `/requirements.txt` <- Only used when packaging additional Python dependencies. Not needed when distributing.
    - `__init__.py` <- This is optional and empty, but required to use relative imports´(like `from .PackageName import ClassName`).
  - `/AnotherPlugin`
- `plugin_data` <- For user data. These folders are created at runtime and are not part of your plugin source code.
  - `5b68272b-9949-4cad-b7c4-14da97a7f1c2` <- Plugin guid from metadata. This is your plugins data folder, which is used for persistent user data.
    - `YourPluginData.db` <- This means all data in this folder persists when updating and replacing the plugin.
  - `fc8a17ce-91ba-4dc7-819e-e65b02326244` <- Use `helper.get_plugin_data_path()` to get the path to your plugins dedicated data folder.

Create a new class implementing `PluginBase` like this:

```python
from lib.PluginBase import PluginBase, PluginManifest
from lib.PluginHelper import PluginHelper
from lib.PluginSettingDefinitions import PluginSettings, SettingsGrid
from lib.PluginUIDefinitions import Toggle


class ExamplePlugin(PluginBase):
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self.settings_config = PluginSettings(
            key="settings", label="@title", icon="settings",
            grids=[SettingsGrid(
                key="general", label="@general",
                fields=[Toggle(
                    key="my_bool_setting", label="@enabled", type="toggle",
                    readonly=False, placeholder=None, default_value=False,
                )],
            )],
        )

    def get_ui_translations(self):
        return {
            "en": {"title": "Example plugin", "general": "General", "enabled": "Enabled"},
            "fr": {"title": "Plugin d’exemple", "general": "Général", "enabled": "Activé"},
        }

    def on_chat_start(self, helper: PluginHelper):
        # Register actions, events, projections, side effects, and status generators here.
        self.enabled = self.settings.get("my_bool_setting", False)

    def on_chat_stop(self, helper: PluginHelper):
        # Clean up runtime resources here.
        pass
```

And a manifest file like this: (**The GUID must be unique. Generate a new one for your project**)

```json
{
  "guid": "babe1f36-bc38-4b62-8cda-80a7a68835f6",
  "name": "Example Plugin",
  "version": "0.0.1",
  "author": "John Doe",
  "description": "A sample plugin",
  "entrypoint": "YourPlugin.py"
}
```

## Updating plugin settings from Python

For derived view/status data, update plugin-owned state and publish it without
persisting a configuration change:

```python
self.publish_ui()
```

`get_ui_views()` and `get_ui_settings()` return the latest presentation. See the
[UI guide](ui-integration.md#lifecycle-and-public-hooks) for their lifecycle.
`publish_ui()` refreshes both contexts, including dynamic options, text and
progress indicators. `publish_settings()` remains a deprecated alias.
The shared typed components from `lib.PluginUIDefinitions` work in settings
`fields` and view `content`. Historical names such as `ToggleSetting` and
`TextSetting` remain exact aliases at their original import path.

The public API for a persisted setting is bound to the registered plugin:

```python
self.update_setting("status", "@importCompleted")
```

The manager persists the value in `config.json`, emits the normal `config` message,
and calls the plugin's optional `on_settings_changed()` hook. The hook is also called
when settings are changed from the UI. Plugins should keep durable application data
in their dedicated `plugin_data/<guid>` directory rather than in plugin settings.
Setting keys are flat local keys, not configuration paths. The core selects the
owner from its registration registry and stores the value unchanged; local
translation references are qualified only when exporting presentation. For
example, `@importCompleted` becomes `plugin.<registered-guid>.importCompleted`
in a status paragraph. Normal plugin input edits use the shared
`on_ui_changed(key, value, state)` callback in both settings and views. Its default
implementation persists declared settings and calls `on_settings_changed()`,
preserving existing plugins. Override it to keep search/filter input transient
or explicitly persist selected preferences with `update_setting()`. The state
snapshot includes all current inputs; buttons can read it with `get_ui_state()`.
The historical configuration transport remains supported; UI publication
must not be used as a substitute for saving a setting or plugin database change.

The `PluginBase` base class has the following methods that can be overridden:

- `on_registered(self)`:
   Called once after the core assigns the plugin's namespace. Use
   `self.get_plugin_data_path()` here for configuration-state data initialization.

- `on_chat_start(self, helper: PluginHelper)`:  
   Called when the chat is started. This is where you should register all plugin functionality:

  - Register actions with `helper.register_action()`
  - Register custom events with `helper.register_event()`
  - Register projections with `helper.register_projection()`
  - Register sideeffects with `helper.register_sideeffect()`
  - Register status generators with `helper.register_status_generator()`
  - Perform any additional setup that requires the `PluginHelper`

- `on_chat_stop(self, helper: PluginHelper)`:  
   Called when the chat is stopped. Use this to perform any cleanup or finalization needed by your plugin.

- `on_settings_button(self, key: str, value: str | None = None)`:
    Called for settings buttons, grid header actions, and list row actions.
    Row actions use `<action>:<row-key>`; inline edits pass the edited value.
- `on_settings_changed(self)`:
    Called after configuration changes; refresh derived content as needed.
- `on_ui_changed(self, key, value, state)`:
    Called for an input edit in settings or views, with a detached snapshot of
    current inputs. Delegate to `super()` to retain default settings persistence.
- `get_ui_views()`, `get_ui_settings()`, `get_ui_translations()`, and `on_ui_action(action, payload)`:
    Optional generic UI contributions and structured interactions. See the
    [UI guide](ui-integration.md) for types and examples.

Use the public `PluginHelper` methods below for runtime integration. In particular,
use `get_current_state()` instead of reaching into `_event_manager`, and the
`PluginBase` publication hooks instead of mutating manager registries.

## Conditional settings

Use `ConditionSetting` to show nested fields only when another setting matches a
comparison. It works in plugin `settings_config`, model-provider `settings_config`,
and character-scoped `voice_settings_config`. Conditions can contain other conditions.

```python
from lib.PluginBase import PluginBase
from lib.PluginSettingDefinitions import (
    PluginSettings, SettingsGrid, ToggleSetting, NumericalSetting,
    ParagraphSetting, ConditionSetting,
)


class ExamplePlugin(PluginBase):
    settings_config = PluginSettings(
        key="example",
        label="Example Plugin",
        icon="settings",
        grids=[SettingsGrid(
            key="general",
            label="General",
            fields=[
                ToggleSetting(
                    key="enable_advanced", label="Enable advanced settings",
                    type="toggle", default_value=False,
                ),
                ConditionSetting(
                    key="advanced_options",
                    type="condition",
                    condition={
                        "key": "enable_advanced", "operator": "eq",
                        "value": True, "default_show": False,
                    },
                    fields=[
                        NumericalSetting(
                            key="temperature", label="Temperature", type="number",
                            default_value=0.7, min_value=0, max_value=2, step=0.1,
                        ),
                        ConditionSetting(
                            key="high_temperature_notice",
                            type="condition",
                            condition={
                                "key": "temperature", "operator": "geq",
                                "value": 1.5, "default_show": False,
                            },
                            fields=[ParagraphSetting(
                                key="temperature_notice", label="High temperature",
                                type="paragraph",
                                content="Responses may be less predictable.",
                            )],
                        ),
                    ],
                ),
            ],
        )],
    )

    def on_chat_start(self, helper):
        advanced = self.settings.get("enable_advanced", False)
        temperature = self.settings.get("temperature", 0.7) if advanced else 0.7
        # Use temperature in your plugin.
```

The container's `key` identifies the UI element; `condition.key` is the flat key
to read from the current settings namespace (the owning plugin, or the current
character/provider for voice settings, merged with its owning plugin's global
settings). `condition.default_show` is the visibility
result when that key is unset (missing or null), and defaults to `False`. It is
not an input to the comparison, and input defaults are not used for condition
evaluation. Saved values, including `False`, `0`, and an empty string, are compared
normally. Keep element keys unique within each list of fields.

Use `condition={"key": "custom_mode", "operator": "is_unset"}` to show help
until a value is saved. `is_set` and `is_unset` evaluate presence directly, so
`default_show` does not affect these two operators. `False`, `0`, and `""` all
count as set.

| Operator | Comparison |
| --- | --- |
| `eq`, `neq` | Strict equality / inequality (no string-to-number conversion) |
| `gt`, `geq` | Greater than / greater than or equal |
| `lt`, `leq` | Less than / less than or equal |
| `in`, `not_in` | Setting value is / is not in the list supplied as `value` |
| `contains`, `not_contains` | A list setting contains / does not contain `value`, or a string setting contains / does not contain a string substring |
| `is_set`, `is_unset` | Whether the key has a non-null value / is missing or null; `value` is not required |

For example, show fields in either of two modes with
`condition={"key": "mode", "operator": "in", "value": ["custom", "expert"], "default_show": False}`.
Equality and list membership compare primitive values by type and value; objects
are not compared structurally. Numeric comparisons require finite numbers.
Invalid operand types for numeric or containment comparisons hide the fields,
including for `not_in` and `not_contains`.

Visibility updates as settings change. Hidden values are preserved and nested
inputs still store their own flat keys; no value is stored for the condition
container. Conditions control UI visibility only: plugin code should decide
whether to use the hidden values, as the example does above. Nested buttons still
call `on_settings_button` with their own key.

## Model Providers

### Configuration migration ownership

`Config.py` handles the one-time conversion of old built-in provider selectors and
top-level settings into `plugin:<guid>:<provider-id>` references and flat
`plugin_settings[guid]` dictionaries. It leaves each plugin's `settings_version`
unchanged (or absent for newly migrated settings). It does not import plugins or
apply their current model defaults.

After that handoff, each plugin owns its migrations independently:

```python
class ExamplePlugin(PluginBase):
    settings_schema_version = 2

    def migrate_settings(self, settings, from_version):
        if from_version == 0:
            # Upgrade the initial settings copied from the old built-in provider.
            settings.setdefault("new_option", False)
        elif from_version == 1:
            # Upgrade this plugin's next schema without repeating earlier changes.
            if "old_option" in settings:
                settings.setdefault("renamed_option", settings.pop("old_option"))
```

`PluginManager` treats an absent version as `0`, runs migrations in order, and
stores the resulting `settings_version`. This happens at startup and when importing
an older backup while the application is running. Already-current schemas are not
migrated again, and versions newer than the installed plugin are preserved.
The application `config_version` does not need to change for a plugin-only update.

The bundled OpenAI, Google AI Studio, and OpenRouter plugins also preserve imported
per-role API-key overrides. Legacy non-empty role keys take precedence over the
old global key. If a backup uses different keys for different roles, those effective
credentials remain in use until the shared API-key setting is changed; a new shared
key then takes precedence for all roles. Existing explicit plugin values take
precedence over values copied by the legacy handoff.

Plugins can register model providers by assigning `self.model_providers` in their constructor. Each provider definition requires `kind`, `id`, `label`, and `settings_config`. The optional `slots` field limits where a provider appears; omitting it preserves the existing kind-based behavior.

```python
from typing import Any
from lib.PluginSettingDefinitions import ModelProviderDefinition

self.model_providers = [ModelProviderDefinition(
    kind="llm", id="llm", label="Example LLM", settings_config=[],
)]

def create_model(self, provider_id: str, settings: dict[str, Any]):
    if provider_id == "llm":
        return ExampleLLM(settings)
    raise ValueError(f"Unknown provider: {provider_id}")
```

Provider references use `plugin:<plugin-guid>:<provider-id>`. `create_model` receives the same provider ID and the plugin's flat `plugin_settings[plugin_guid]` dictionary. The existing `LLMModel`, `STTModel`, `TTSModel`, and `EmbeddingModel` interfaces remain the model contracts; in particular, LLM implementations receive `generate(messages, tools, tool_choice)`. Optional provider metadata such as `slots` and `api_key_detection` is not required for existing plugins.

Plugins can override `on_settings_changed()` to react to configuration changes.
It runs at settings registration (including saved selections before chat starts)
and after subsequent config updates. `self.settings` holds the current plugin
settings, and `self.active_model_providers` maps application slots to the selected
provider IDs belonging to this plugin, for example `{"llm": "llm", "stt": "stt"}`.
An empty map means none of this plugin's providers are selected. The mapping
reflects configured selections, not whether an inference request is running.

Use that mapping to skip catalog requests for unused providers. The hook runs on
unrelated config changes too, so cache discovery results and failures rather than
fetching on every notification. Keep constructors free of network discovery. Hooks
run synchronously; use bounded request timeouts. Updating or replacing entries in
`self.model_providers` automatically refreshes provider metadata in the settings UI.
Hook exceptions are logged without interrupting other plugins or configuration.

Background updaters can call `self.notify_settings_updated()` after replacing
`self.settings_config` or `self.model_providers`. The manager publishes the updated
global plugin settings and provider metadata without running config hooks again.

The bundled OpenRouter plugin uses this for its model list updater. It restores
`.cache/openrouter-models.json` on startup and refreshes the public catalog in the
background every six hours while any OpenRouter provider is selected. Its global
plugin settings include **Refresh model list now** and a status showing the last
successful update, next attempt, cached model count, and errors. Manual refresh
also works while OpenRouter is unused. Failed updates preserve the previous list
and retry after 15 minutes while selected. Catalog requests send no API key;
the cache contains catalog metadata and pricing, not credentials. Catalog search results
mark explicitly zero-priced entries as free and retain configured model IDs;
catalog membership does not guarantee current provider availability.

For large option lists, use a `search_select` field instead of sending every option
in the settings schema:

```python
{
    "key": "model", "label": "Model", "type": "search_select",
    "readonly": False, "placeholder": "Search models",
    "default_value": "example/default", "multi_select": False,
    "search_callback": "models", "result_limit": 10, "allow_custom": True,
}

def search_settings_options(self, callback: str, query: str, limit: int):
    if callback == "models":
        return search_options(self.cached_model_options, query, limit)
    return []
```

`search_options` is a fuzzy ranking helper in `plugins.ProviderPluginHelpers`;
plugins may supply their own ranking. Return standard select options with string
IDs in `value`, display text in `label`, and optional `disabled`. Callback names
are scoped to the owning plugin and must be declared in its global, provider, or
voice settings schema. The backend caps results at the field's limit (default 10,
maximum 50). Queries are debounced by 200 ms; stale responses are ignored.
Search callbacks should use cached data and avoid network requests on keystrokes.
Set `multi_select` to `True` and `default_value` to a list to store multiple IDs;
the UI shows removable selections. With `allow_custom`, users can explicitly
choose an exact typed ID. Typing in the search alone never changes the saved setting.

To keep a curated `select` dropdown and search the full catalog only under **Other**,
set `custom_value_label` and `custom_search_callback` on the select field. Its static
`select_options` remain in the upper dropdown; choosing **Other** opens a separate
searchable input using that callback. `result_limit` also
applies to these custom-input callbacks. Set `custom_option_label` to override the
default **Other** label.

OpenRouter persists a separate `<role>_preset` selection. Its static **Presets**
dropdown includes **Custom**, which reveals **Full model ID** catalog search and
**Extra request parameters (JSON)**. Existing saved model IDs migrate to the
matching preset or Custom. Custom fields are retained when selecting a static
preset, and request overrides apply only in Custom mode.

The reusable `json` field renders a free-text JSON object editor. It validates and
formats the object on blur, saving the formatted string only after successful
validation. Invalid drafts stay visible without replacing the saved value; an
empty editor becomes `{}`. OpenRouter uses `<role>_request_parameters` for these
objects and merges them into the final request body after generated parameters.
This supports both standard fields (such as `temperature`, `model`, or `tools`)
and OpenRouter fields (such as `provider`). Supplied top-level keys replace the
generated values, including complete nested objects. Each role has independent
overrides, covering chat, agent, vision, STT, TTS, and embedding requests.

OpenRouter's default STT preset is **Free (prefer lowest latency)**
(`free-low-latency`). It discovers transcription models whose published price
components are all explicitly zero, rather than pinning a specific model ID.
Explicit saved paid and Custom selections remain unchanged. The old fixed free
preset migrates to this dynamic preset. STT offers only this free
preset and Custom; OpenRouter TTS offers only Custom. Neither speech list contains
hard-coded individual model IDs, and both Custom searches start empty. Existing
speech model presets migrate to Custom with their model IDs preserved. Edge TTS
remains the recommended TTS provider. Preset labels consistently use readable
names, with `(prefer lowest latency)` or `(prefer reasoning)` where applicable.

API-key detection is applied by the application on first detection and explicit
key paste, but not on subsequent typing for the same provider. Plugins declare
only the roles they want to auto-configure in `provider_selections`; omitted roles
are filled by application policy. The app selects Edge TTS when its bundled
provider is available, otherwise None. Omitted vision, STT, and embedding roles
use None; omitted main/agent LLM roles retain their existing selection, or None
when unset. An explicit selection, including `"none"`, takes precedence over the
fallback. OpenRouter omits TTS and embedding selections, so it does not depend on
another plugin's identity. OpenAI and Google likewise leave the TTS fallback to
the application.

The app collects `default_value` from the detected plugin's provider
`settings_config` schemas, including hidden Custom fields, and applies them
atomically with the new credential and provider selections. Plugins do not need
to duplicate schema defaults in key-detection metadata. Optional `settings_defaults`
can override schema defaults for exceptional/global settings. Credential values
come from the pasted key; internal schema versions and character voice settings
are not reset. For OpenRouter this restores all presets, temperatures, reasoning
efforts, tool toggles, STT language, Custom IDs, and request JSON.

The main LLM offers **Free (prefer lowest latency)** and **Auto (prefer lowest
latency)**, using `openrouter/free` and `openrouter/auto` with
`provider.sort: "latency"`. Free is the default, with reasoning effort `none`.
Agent and vision both offer **Free** (default), **Auto**, and **Auto-coding**,
using `openrouter/free`, `openrouter/auto`, and `openrouter/auto-code`. Their
reasoning effort defaults to `high`, without forcing latency sorting. Custom
model search and request JSON remain available for each role. Removed preset IDs
migrate to Custom without losing the selected model.

These defaults also apply when an OpenRouter key is pasted. Explicit reasoning
settings are respected, and Custom request JSON can supply its own routing
preferences. Key detection selects Edge TTS, the free low-latency STT preset,
and **None** for embeddings. OpenRouter embeddings remain available for manual
configuration.

While the free preset is selected, endpoint latency metadata refreshes in the
background every five minutes and persists in `.cache/openrouter-stt-latency.json`.
Recent locally observed transcription latency takes precedence over endpoint
measurements. Measured candidates are ordered from lowest latency to highest;
unknown or expired measurements sort afterward with a stable ID tie-breaker.
Failed candidates are deprioritized for one minute. Latency polling stops when
the free preset is no longer selected; catalog polling retains its six-hour cycle.
The model list updater status reports the candidate priority and how many have
latency measurements. Its refresh button also requests a latency refresh while
this preset is active.

Each transcription re-evaluates the verified-free candidates, supplies the first
as `model`, and sends the remaining ordered IDs as `models` in the same JSON
request. Client-side failover follows that order as well, so models are still
retried if the transcription endpoint ignores the native list. If the endpoint
explicitly rejects `models`, the same primary is retried without it before local
failover. SDK retries are disabled for this route and each attempt has a bounded
timeout within a 20-second retry budget. Authentication errors stop immediately.
When no verified free model exists, the request fails with an actionable message;
it never substitutes a paid model or an unverified hard-coded model.

TTS providers may optionally add `voice_settings_config`, using the same `SettingsGrid` format as provider settings. These values are stored per character and provider rather than in the plugin's global settings. Use `voice` as the primary field key when the provider has one; its label and field type may represent a named voice, a description, or a reference-audio path. Providers without a voice concept may omit that field, while an explicit empty list declares that the provider has no character-level voice controls. Omitting `voice_settings_config` entirely retains the legacy `synthesize(text, voice)` behavior.

### Building conversation prompts in a provider

Return a `ContextLLMModel` from `create_model` to build your own conversation prompt.
The host calls `generate_reply(context)` synchronously on the reply worker. Keep implementing
`generate(messages, tools, tool_choice)` for auxiliary tasks such as summarizing memories.
Existing `LLMModel` providers keep receiving the built-in prompt.

This example wraps an existing model for auxiliary tasks. It replies through the primary
character and uses only the latest user message as a demonstration.

```python
from lib.PluginHelper import ContextLLMModel, LLMResponse, ReplyContext


class ExampleModel(ContextLLMModel):
    def __init__(self, backend):
        super().__init__(backend.model_name)
        self.backend = backend

    def generate(self, messages, tools=None, tool_choice=None):
        return self.backend.generate(messages, tools, tool_choice)

    def generate_reply(self, context: ReplyContext):
        name, instructions = context.characters[0]
        question = next((e.content for e in reversed(context.pending_events) if e.kind == "user"), None)
        if question:
            text, _, usage = self.generate([
                {"role": "system", "content": instructions.format(commander_name=context.commander_name)},
                {"role": "user", "content": question},
            ])
            yield usage
            if text:
                yield LLMResponse(text=text, character_name=name)
```

The provider receives a copy of the turn. `characters` contains active (name, prompt) pairs,
primary first. `events` contains chronological domain events, including raw plugin events
and past tool results. Skip plugin events with `has_conversation_line` when rendering
dialogue that already appears in history. `pending_events` identifies unanswered events.
The other inputs are `memories`, `projected_states`, `status.systems`, `status.quests`,
`plugin_status` and `tools`. Each tool has a name, description and parameters schema.

Yield complete `LLMResponse` lines, `ToolCall(id=..., name=..., arguments=...)` with a
dictionary of arguments, and one `ModelUsageStats` per model request in any order.
Import these types from `lib.PluginHelper`. The host checks that each tool is still
enabled before execution. Results arrive in subsequent history. The iterator ends the
turn when exhausted and can be closed on interruption. Context providers bypass the
built-in prompt's action cache.

### Voice settings namespace and conditions

Voice inputs and conditions read a merged settings namespace: the owning plugin's
global configuration, overlaid with the current character's provider-specific
configuration. **Character settings take precedence on matching keys**, including
explicit `False`, `0`, empty strings, and null values. Editing a voice input writes
only to the character configuration.

Keep logical setting keys unique across a plugin's global settings and character
voice settings, as well as across its providers: grids and condition containers do
not introduce a storage namespace. For example, use `tts_model` globally and
`voice` / `instructions` per character. Do not give unrelated global and character
inputs the same key. Alternative, mutually exclusive representations of the same
setting may share its key deliberately.

A character condition can therefore reference a global model selection:

```python
ConditionSetting(
    key="tts_style_options",
    type="condition",
    condition={
        "key": "tts_model",
        "operator": "in",
        "value": ["model-with-style", "another-model-with-style"],
        "default_show": True,  # Whether the provider's unsaved default supports style
    },
    fields=[TextAreaSetting(
        key="instructions", label="Voice style", type="textarea", default_value="",
    )],
)
```

At synthesis time, `synthesize_with_settings` receives the same merged namespace,
with declared voice defaults supplying values absent from both saved configurations.
Nested defaults are included even while their fields are hidden. A condition's
`default_show` still applies when its referenced key is unset; input defaults are
not substituted into UI condition comparisons.

```python
from lib.PluginSettingDefinitions import ModelProviderDefinition, SettingsGrid, TextSetting

self.model_providers = [ModelProviderDefinition(
    kind="tts", id="tts", label="Example TTS", settings_config=[],
    voice_settings_config=[SettingsGrid(
        key="voice",
        label="Voice",
        fields=[TextSetting(
            key="voice", label="Reference audio path", type="text",
            readonly=False, placeholder=None, default_value="",
            max_length=None, min_length=None,
        )],
    )],
)]
```

Existing implementations only need `synthesize(text, voice)`. Providers that require additional character voice fields may override `synthesize_with_settings(text, settings)`; its default implementation forwards `settings["voice"]` to `synthesize`.

## PluginHelper Methods

The `PluginHelper` class provides several methods for interacting with the COVAS:NEXT system:

### Plugin characters and speech

Declare a speaker in your plugin constructor after calling `super().__init__(plugin_manifest)`. The host supplies the character editor and stores the user's choices in `config.json`.

```python
from lib.PluginBase import PluginCharacter
from lib.PluginHelper import LLMResponse

self.character_config = PluginCharacter(
    name="Tower", avatar="assets/tower.png", color="#46bfd1",
    description="Station traffic announcements",
)
```

Once the host has initialized the plugin, read the current profile through `self.character` and your character-specific values through `self.character_settings`. Submit a complete line with `helper.queue_utterance(self, LLMResponse(text="Pad clear."))`. The single-character form uses the ID `default`.

#### Multiple characters

Use a mapping with stable IDs. The following example gives each speaker its own commentary toggle.

```python
from lib.PluginSettingDefinitions import SettingsGrid, ToggleSetting

def radio_character(name):
    return PluginCharacter(
        name=name,
        settings_config=[SettingsGrid(
            key="radio", label="Radio", fields=[
                ToggleSetting(
                    key="announce", label="Read announcements aloud",
                    type="toggle", default_value=True, readonly=False, placeholder=None,
                ),
            ],
        )],
    )

self.character_config = {
    "tower": radio_character("Tower"),
    "ground": radio_character("Ground Control"),
}
```

Read each resolved profile with `self.characters[character_id]`. Pass the same ID when speaking, even when only one entry in the mapping is active. The host drops lines with missing or unknown IDs for mapped characters.

```python
settings = self.get_character_settings("tower")
helper.queue_utterance(
    self, LLMResponse(text="Pad clear."), character_id="tower",
    speak=settings["announce"],
)
```

Each profile lives in `characters[]` under the pair `plugin_guid` and `plugin_character_id`. Keep IDs stable across releases. Display names can change or match another character. To retain a single speaker when adding more, use `default` as its mapping key.

- The host stores name, avatar, color, speed, voice settings and effects on the character. Each TTS provider has its own entry in `tts_voice_settings`.
- The plugin's grid values live in `character["plugin_settings"][guid]`. Global plugin options remain in `self.settings`. Read the current values when handling an event because the host replaces profiles after edits.
- The host calls `on_character_changed(self, character_id)` after saving an edit.
- The host always displays the standard character controls. Plugin grids can conditionally show their own fields. The plugin decides when to speak.

Playback is asynchronous. The host records the line when playback starts, or immediately for `speak=False`. To let the assistant react, pass a `reaction_event` registered with `register_event`. The helper dispatches it once with `plugin_guid` and `plugin_character_id`. A reply handler can use `self.get_character_settings(event.plugin_character_id)` to check the originating speaker's reply preference. The model sees the recorded speaker label and line once.

A TTS provider that owns presentation outside COVAS:NEXT can declare `handles_speech_presentation=True` in its provider definition. While selected, the host hides its chat/avatar overlay; main-window chat is unaffected. Other providers need not declare anything.

Spoken lines do not interrupt an active reply unless `interrupt=True`. Interrupting discards the obsolete reply; generation waits for a fresh reply-triggering event. Pass `retain_on_interrupt=True` only for plugin lines that should stay queued across later interruptions. This does not replay audio that has already started, and clearing or resetting history discards retained lines. These options do not change text-only playback (`speak=False`).

The plugin GUID identifies the source, and the profile name is the display label. A plugin's `LLMResponse.character_name` does not select a model crew member. The helper routes plugin lines through `Assistant.queue_plugin_line()`. For model callers, `CharacterManager.active_prompts` exposes the primary-first active roster; `Assistant.queue_model_line()` uses the primary for unnamed responses and warns and drops explicit labels not in that roster. The current model still generates only a primary response.

#### Character visibility

Override `is_character_active` to decide which characters appear in **Characters**. The host checks each ID at registration, after settings changes, and when chat starts or stops. A single character receives the ID `default`.

```python
def is_character_active(self, character_id: str) -> bool:
    return self.settings.get("enabled", False) and (
        character_id == "tower" or self.settings.get("ground_enabled", False)
    )
```

Hiding a character preserves its saved profile. Visibility affects the editor only. The plugin decides when to submit speech.

### Event Management

- `helper.register_event(name: str, should_reply_check: Callable[[PluginEvent], bool], prompt_generator: Callable[[PluginEvent], str])`:  
   Register a custom plugin event type. This is the preferred way to handle custom events from your plugin.
  - `name`: The name of the plugin event to register
  - `should_reply_check`: A callable that takes a PluginEvent and returns True if the assistant should reply to it, False otherwise
  - `prompt_generator`: A callable that takes a PluginEvent and returns a string prompt to add to the assistant conversation
- `helper.dispatch_event(event: PluginEvent)`:  
   Dispatch an event from an outside source. The event must be of type `PluginEvent`.

### State Management

- `helper.get_current_state()`:
    Return `(processed_events, projected_states)`. Projection values may be
    Pydantic models; treat shared state as read-only. Use the initial snapshot to
    populate a runtime view before receiving new events.

- `helper.register_projection(projection: Projection)`:  
   Register a projection to maintain state over time. Projections are used to track and update state in response to events.

- `helper.register_sideeffect(sideeffect: Callable[[Event, dict[str, Any]], None])`:  
   Register a sideeffect to react to events programmatically. The callable receives any incoming Event and the current projected states dict.

- `helper.wait_for_condition(projection_name: str, condition_fn, timeout=None)`:  
   Block until a condition is satisfied by the current or future state of a specified projection. Returns the state dict that satisfied the condition. Raises `TimeoutError` if the condition isn't met within the timeout period.
  ```python
  # Example usage:
  state = helper.wait_for_condition(
      "MyProjection",
      lambda state: state.get("ready") == True,
      timeout=5.0
  )
  ```

### Action & Status

- `helper.register_action(name, description, parameters, method, action_type="ship", input_template=None)`:
    Register an action that the AI can execute.
    `parameters` is a Pydantic model class. The callback receives the validated
    model and projection states; its returned string is consumed by the assistant.
    UI action callbacks are separate and may return JSON-serializable results.

- `helper.register_status_generator(status_generator: Callable[[dict[str, dict]], list[tuple[str, Any]]])`:  
   Register a status generator callback for adding information to the model's status context. The callable takes the current projected states and returns a list of (title, content) tuples.

### Input Simulation

- `helper.send_key(key_name: str, *args, **kwargs)`:  
   Send a key input to the game.

### Data & Assets

- `helper.get_plugin_data_path() -> str`:
   Get the absolute path to the registered plugin's data directory. The same
   directory is available before Run through `self.get_plugin_data_path()`.
   The legacy manifest argument is accepted only when it matches the owner.

### A note on events

The current base constructor accepts only the manifest:

```python
class HelloWorld(PluginBase):
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
```

Use `PluginEvent` for custom payloads and register its handling during Run. Live
events can update a view through `publish_ui()`. Historic `GameEvent`s update
projections but are skipped by the normal side-effect dispatch; use current
projection state to seed a runtime UI rather than expecting callback replay.

### Registering Custom Plugin Events

To handle custom plugin events, use the `helper.register_event()` method in `on_chat_start()`:

```python
def on_chat_start(self, helper: PluginHelper):
    helper.register_event(
        name="value_changed",
        should_reply_check=lambda event: True,  # or your custom logic
        prompt_generator=lambda event: f"The new value is now {event.plugin_event_content['key']}"
    )
```

Then dispatch your custom event using:

```python
from lib.Event import PluginEvent

helper.dispatch_event(PluginEvent(
    plugin_event_name="value_changed",
    plugin_event_content={"key": "value"}
))
```

**Note:** The `dispatch_event()` method validates that the event is of type `PluginEvent` and will raise a `ValueError` if it's not.

The manager supplies a separate bound helper to each plugin. Registration and
dispatch qualify the local event name with the registered namespace; event
callbacks receive the local name. Identical local names in different plugins do
not collide. Plugins must not prefix event names with their manifest GUID.

For further details or questions, [Join our Discord](https://discord.gg/9c58jxVuAT).

## Python Dependencies

If your plugin needs additional 3rd party Python modules, then you need to package them along with your plugin.  
I suggest creating a `requirements.txt` for your plugin, and using `pip install -r requirements.txt --target=./deps` to install the packages to the `deps` subfolder.  
Only modules already used in COVAS:NEXT, and those placed inside the `deps` subfolder will be made available.  
**The `deps` sub-folder should be included when you distribute your plugin.**

## Plugin Lifecycle

Below is a list of plugin functions and when they are called.  
Initialization is best done either in the constructor for stuff that should persist between chat sessions, or in the `on_chat_start()` function for registration and setup that requires the `PluginHelper`.  
Remember to clean up references etc. in `on_chat_stop()`.

| Function          | Execution time                                                                                                                                                                                                                         |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `__init__`        | The constructor is executed immediately upon loading the entrypoint file. Use this for initialization that doesn't require the `PluginHelper`.                                                                                         |
| `on_registered()` | Called once with a core-owned namespace and data path, before UI contributions are read. |
| `settings_config` | Settings may be defined on the instance; the default `get_ui_settings()` exports them during registration/publication. |
| `settings` | An instance dictionary populated from persisted configuration after construction and refreshed when configuration changes. |
| `on_chat_start()` | This function is executed when the chat assistant is started.<br>**All registration should happen here:** register actions, projections, sideeffects, custom events, and status generators using the provided `PluginHelper` instance. |
| `on_chat_stop()`  | This function runs when the user stops the chat assistant. Use this for any cleanup between chat sessions.                                                                                                                             |
| `get_ui_views()` / `get_ui_translations()` | Read at registration and UI publication; usable before Run without a runtime helper. |
| `get_ui_settings()` | Read when registering or republishing the exported settings schema. |
| `on_ui_action()` | Called for a GUID-routed UI command in configuration or runtime. |
| `publish_ui()` / `publish_settings()` | Explicitly publish changed presentation after events or background work; no configuration persistence. |
