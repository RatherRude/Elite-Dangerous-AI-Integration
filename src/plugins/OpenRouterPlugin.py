from typing import Any, override
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import time

from lib.Config import get_cn_appdata_path
from lib.Models import OpenAIEmbeddingModel, OpenAISTTModel, OpenAITTSModel
from lib.PluginBase import PluginBase, PluginManifest
from plugins.EdgeTTSPlugin import EDGE_TTS_PLUGIN_GUID
from plugins.OpenRouterModelCatalog import OpenRouterModelCatalog
from plugins.ProviderPluginHelpers import (
    ToolToggleOpenAILLMModel, api_key as _shared_api_key, bool_setting, float_setting,
    notification, number_field, paragraph, search_options, select_field, string_setting, text_field, toggle_field,
)


OPENROUTER_PLUGIN_GUID = "a9d9fb7a-18df-4602-bf7d-53f3486f7d18"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/"
# IDs from OpenRouter's chat, speech, transcription and embedding catalogs. The first
# pick in each slot is also its default.
MODEL_PICKS = {
    "llm": ["openrouter/free", "openrouter/auto", "openrouter/auto-code"],
    "agent_llm": ["openrouter/free", "openrouter/auto", "openrouter/auto-code"],
    "vlm": ["openrouter/free", "openrouter/auto"],
    "stt": ["openai/whisper-large-v3-turbo", "openai/gpt-4o-mini-transcribe", "deepgram/nova-3"],
    "embedding": ["openai/text-embedding-3-small", "qwen/qwen3-embedding-8b", "google/gemini-embedding-2"],
    "tts": ["google/gemini-3.8-flash-lite-tts", "google/gemini-3.8-flash-tts"],
}


def model_fields(prefix: str) -> list[dict[str, Any]]:
    picks = MODEL_PICKS[prefix]
    model = select_field(f"{prefix}_model", "Presets", picks[0], picks)
    for option in model["select_options"]:
        option["label"] = option["value"]
    model["custom_option_label"] = "Custom"
    model["custom_value_label"] = "Full model ID"
    return [text_field("api_key", "OpenRouter API Key", "", hidden=True), model]


def api_key(settings: dict[str, Any], prefix: str) -> str:
    baseline = settings.get('legacy_shared_api_key')
    if isinstance(baseline, str):
        if settings.get('api_key') == baseline:
            return str(settings.get(f'{prefix}_api_key') or settings.get('api_key') or '-')
        return str(settings.get('api_key') or '-')
    return _shared_api_key(settings, prefix)


class OpenRouterPlugin(PluginBase):
    settings_schema_version = 1

    @override
    def migrate_settings(self, settings: dict[str, Any], from_version: int) -> None:
        if from_version != 0:
            return
        if not settings.get('api_key'):
            for prefix in ('llm', 'agent_llm'):
                key = settings.get(f'{prefix}_api_key')
                if isinstance(key, str) and key:
                    settings['api_key'] = key
                    break
        if any(settings.get(f'{prefix}_api_key') and settings[f'{prefix}_api_key'] != settings.get('api_key')
               for prefix in ('llm', 'agent_llm')):
            settings.setdefault('legacy_shared_api_key', settings.get('api_key', ''))

    @override
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        providers: list[dict[str, Any]] = []
        for provider_id, prefix, slot, kind, title in (
            ("llm", "llm", "llm", "llm", "OpenRouter LLM"),
            ("agent-llm", "agent_llm", "agent_llm", "llm", "OpenRouter Agent LLM"),
            ("vlm", "vlm", "vision", "vlm", "OpenRouter Vision"),
            ("stt", "stt", "stt", "stt", "OpenRouter Speech-to-Text"),
            ("embedding", "embedding", "embedding", "embedding", "OpenRouter Embeddings"),
            ("tts", "tts", "tts", "tts", "OpenRouter Text-to-Speech"),
        ):
            fields = model_fields(prefix)
            if kind in {"llm", "vlm"}:
                fields.extend([
                    number_field(f"{prefix}_temperature", "Temperature", 1.0, 0.0, 2.0, 0.01),
                    select_field(f"{prefix}_reasoning_effort", "Reasoning Effort", "default",
                                 ["default", "none", "minimal", "low", "medium", "high"]),
                ])
            if kind == "llm":
                fields.extend([
                    toggle_field(f"{prefix}_tools_enabled", "Enable Tool Use", True),
                    paragraph("Disable tool use if the selected routed model rejects tool definitions."),
                ])
            if kind == "stt":
                fields.append(text_field("stt_language", "Language code (optional)", ""))
            provider: dict[str, Any] = {
                "kind": kind, "id": provider_id, "label": "OpenRouter", "slots": [slot],
                "settings_config": [{"key": prefix, "label": title, "fields": fields}],
            }
            if kind == "tts":
                fields.append(paragraph("Custom speech models must support PCM output. Set a voice supported by the model in Character Settings."))
                provider["voice_settings_config"] = [{"key": "voice", "label": "OpenRouter Voice", "fields": [
                    text_field("voice", "Voice ID", "Kore"),
                ]}]
            providers.append(provider)
        providers[0]["api_key_detection"] = {
            "patterns": [r"^sk-or-v1-[0-9a-fA-F]{64}$"],
            "priority": 100,
            "setting_key": "api_key",
            "provider_selections": {
                "llm_provider": "llm", "agent_llm_provider": "agent-llm",
                "vision_provider": "vlm", "stt_provider": "stt",
                "tts_provider": f"plugin:{EDGE_TTS_PLUGIN_GUID}:tts",
                "embedding_provider": "embedding",
            },
        }
        self._model_options = {}
        for provider in providers:
            field = next(f for f in provider['settings_config'][0]['fields'] if f.get('key', '').endswith('_model'))
            callback = field['key'] + '_search'
            self._model_options[callback] = list(field['select_options'])
            field.update(custom_search_callback=callback, result_limit=10)
        self.model_providers = providers  # type: ignore[assignment]
        self.settings_config = {
            'key': OPENROUTER_PLUGIN_GUID, 'label': 'OpenRouter', 'icon': 'cloud',
            'grids': [{'key': 'model_list', 'label': 'Model list updater', 'fields': [
                notification('Not updated yet. Automatic updates run every 6 hours while OpenRouter is selected.',
                             'model_list_status'),
                {'key': 'refresh_models', 'label': 'Refresh model list now', 'type': 'button',
                 'readonly': False, 'placeholder': None},
            ]}],
        }
        self._catalog = OpenRouterModelCatalog(
            Path(get_cn_appdata_path()) / '.cache' / 'openrouter-models.json', self._catalog_changed,
        )
        self._catalog_changed()

    @override
    def on_settings_changed(self) -> None:
        self._catalog.set_active(bool(self.active_model_providers))

    @override
    def on_settings_button(self, key: str):
        if key == 'refresh_models':
            self._catalog.refresh()

    @override
    def search_settings_options(self, callback: str, query: str, limit: int):
        return search_options(self._model_options.get(callback, []), query, limit)

    def _catalog_changed(self):
        models, updated, refreshing, error, active, due = self._catalog.snapshot()
        def date(timestamp):
            return datetime.fromtimestamp(timestamp).astimezone().strftime('%Y-%m-%d %H:%M %Z')

        status = 'Updating model list…' if refreshing else ('Automatic updates every 6 hours.' if active else 'Automatic updates paused: OpenRouter is not selected.')
        status += f' Last successful update: {date(updated)}.' if updated else ' No successful update yet; using bundled suggestions.'
        if active and not refreshing:
            status += f' Next attempt: {date(due)}.' if due > time.time() else ' Update due now.'
        if error:
            status += f' {error}'
        if models:
            status += f' {len(models)} models cached.'
        settings_config = deepcopy(self.settings_config)
        settings_config['grids'][0]['fields'][0] = notification(  # type: ignore[index]
            status, 'model_list_status', level='warning' if error else 'info',
        )
        providers = deepcopy(self.model_providers)
        if models:
            for provider in providers or []:
                kind = provider['kind']
                def compatible(model):
                    architecture = model['architecture']
                    outputs = architecture['output_modalities']
                    if kind in {'llm', 'vlm'}:
                        return ('text' in outputs
                                and '/api/v1/chat/completions' in model.get('endpoints', [])
                                and (kind != 'vlm' or 'image' in architecture['input_modalities']))
                    return {'stt': 'transcription', 'tts': 'speech', 'embedding': 'embeddings'}[kind] in outputs

                def free(model):
                    pricing = model.get('pricing', {})
                    try:
                        return bool(pricing) and {'prompt', 'completion'} <= pricing.keys() and all(
                            Decimal(str(value)) == 0 for value in pricing.values()
                        )
                    except (InvalidOperation, ValueError):
                        return False

                available = sorted((m for m in models if compatible(m)), key=lambda m: (not free(m), m['id']))
                field = next(f for f in provider['settings_config'][0]['fields'] if f.get('key', '').endswith('_model'))
                options = [{'key': m['id'], 'value': m['id'], 'label': m['id'] + (' (Free)' if free(m) else ''),
                            'disabled': False} for m in available]
                # Preserve the default as well as an explicitly configured ID even
                # when the public catalog no longer lists it (e.g. private models).
                for value in (field['default_value'], self.settings.get(field['key'])):
                    if value and not any(option['value'] == value for option in options):
                        options.append({'key': value, 'value': value, 'label': f'{value} (not in public catalog)', 'disabled': False})
                self._model_options[field['custom_search_callback']] = options
        self.settings_config = settings_config
        self.model_providers = providers
        self.notify_settings_updated()

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]):
        prefix = "agent_llm" if provider_id == "agent-llm" else provider_id
        if provider_id not in {"llm", "agent-llm", "vlm", "stt", "tts", "embedding"}:
            raise ValueError(f"Unknown OpenRouter model provider: {provider_id}")
        model = string_setting(settings, f"{prefix}_model", MODEL_PICKS[prefix][0])
        key = api_key(settings, prefix)
        if provider_id == "embedding":
            return OpenAIEmbeddingModel(OPENROUTER_API_URL, key, model, extra_body={"encoding_format": "float"})
        if provider_id == "stt":
            return OpenAISTTModel(
                OPENROUTER_API_URL, key, model, language=settings.get("stt_language"),
                provider_name="openrouter", audio_format="wav",
            )
        if provider_id == "tts":
            return OpenAITTSModel(OPENROUTER_API_URL, key, model, speed=None, provider_name="openrouter")
        return ToolToggleOpenAILLMModel(
            OPENROUTER_API_URL, key, model,
            float_setting(settings, f"{prefix}_temperature", 1.0),
            reasoning_effort=string_setting(settings, f"{prefix}_reasoning_effort", "default"),
            provider_name="openrouter",
            tools_enabled=bool_setting(settings, f"{prefix}_tools_enabled", True),
        )
