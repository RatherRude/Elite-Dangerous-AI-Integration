from typing import Any, override
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import time
import json

from lib.Config import get_cn_appdata_path
from lib.Models import OpenAIEmbeddingModel, OpenAISTTModel, OpenAITTSModel
from lib.PluginBase import PluginBase, PluginManifest
from lib.PluginSettingDefinitions import settings_fields
from plugins.EdgeTTSPlugin import EDGE_TTS_PLUGIN_GUID
from plugins.OpenRouterModelCatalog import OpenRouterModelCatalog
from plugins.OpenRouterFreeSTT import FreeSTTSelector, FreeSTTTranscription, is_free_model
from plugins.ProviderPluginHelpers import (
    ToolToggleOpenAILLMModel, api_key as _shared_api_key, bool_setting, float_setting,
    notification, number_field, paragraph, search_options, select_field, string_setting, text_field, toggle_field,
)


OPENROUTER_PLUGIN_GUID = "a9d9fb7a-18df-4602-bf7d-53f3486f7d18"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/"
FREE_STT_PRESET = "free-low-latency"
# Curated presets only; individual speech models come from catalog search.
MODEL_PICKS = {
    "llm": ["openrouter/free", "openrouter/auto"],
    "agent_llm": ["openrouter/free", "openrouter/auto", "openrouter/auto-code"],
    "vlm": ["openrouter/free", "openrouter/auto", "openrouter/auto-code"],
    "stt": [FREE_STT_PRESET],
    "embedding": ["openai/text-embedding-3-small", "qwen/qwen3-embedding-8b", "google/gemini-embedding-2"],
    "tts": [],
}
DEFAULT_PRESETS = {prefix: picks[0] if picks else 'custom' for prefix, picks in MODEL_PICKS.items()}
CUSTOM_MODEL_DEFAULTS = {prefix: picks[0] if picks and prefix != 'stt' else '' for prefix, picks in MODEL_PICKS.items()}
PRESET_LABELS = {
    'openrouter/free': 'Free', 'openrouter/auto': 'Auto', 'openrouter/auto-code': 'Auto-coding',
    FREE_STT_PRESET: 'Free', 'custom': 'Custom',
    'openai/text-embedding-3-small': 'OpenAI Text Embedding 3 Small',
    'qwen/qwen3-embedding-8b': 'Qwen3 Embedding 8B',
    'google/gemini-embedding-2': 'Gemini Embedding 2',
}
REASONING_DEFAULTS = {"llm": "none", "agent_llm": "high", "vlm": "high"}


def model_fields(prefix: str) -> list[dict[str, Any]]:
    picks = MODEL_PICKS[prefix]
    preset = select_field(f"{prefix}_preset", "Presets", DEFAULT_PRESETS[prefix], picks + ["custom"])
    for option in preset['select_options']:
        value = option['value']
        label = PRESET_LABELS.get(value, value)
        if value != 'custom':
            if prefix in {'llm', 'stt'}:
                label += ' (prefer lowest latency)'
            elif prefix in {'agent_llm', 'vlm'}:
                label += ' (prefer reasoning)'
        option['label'] = label
    return [text_field("api_key", "OpenRouter API Key", "", hidden=True), preset, {
        'key': f'{prefix}_custom', 'type': 'condition',
        'condition': {'key': f'{prefix}_preset', 'operator': 'eq', 'value': 'custom',
                      'default_show': DEFAULT_PRESETS[prefix] == 'custom'},
        'fields': [
            {'key': f'{prefix}_model', 'label': 'Full model ID', 'type': 'search_select',
             'readonly': False, 'placeholder': 'Search models', 'default_value': CUSTOM_MODEL_DEFAULTS[prefix],
             'search_callback': f'{prefix}_model_search', 'multi_select': False,
             'result_limit': 10, 'allow_custom': True},
            {'key': f'{prefix}_request_parameters', 'label': 'Extra request parameters (JSON)',
             'type': 'json', 'readonly': False, 'placeholder': '{}', 'default_value': '{}', 'rows': 6},
        ],
    }]


class RequestOverrides:
    request_overrides: dict[str, Any]

    def _prepare_request_params(self, params: dict[str, Any]) -> dict[str, Any]:
        # extra_body is merged by the SDK after standard request parameters.
        # Keeping unknown keys here also avoids SDK keyword-argument errors.
        if self.request_overrides:
            params['extra_body'] = {**params.get('extra_body', {}), **self.request_overrides}
        return params


class OpenRouterLLMModel(RequestOverrides, ToolToggleOpenAILLMModel):
    pass


class OpenRouterSTTModel(RequestOverrides, OpenAISTTModel):
    pass


class OpenRouterFreeSTTModel(FreeSTTTranscription, OpenRouterSTTModel):
    pass


class OpenRouterTTSModel(RequestOverrides, OpenAITTSModel):
    pass


class OpenRouterEmbeddingModel(RequestOverrides, OpenAIEmbeddingModel):
    pass


def api_key(settings: dict[str, Any], prefix: str) -> str:
    baseline = settings.get('legacy_shared_api_key')
    if isinstance(baseline, str):
        if settings.get('api_key') == baseline:
            return str(settings.get(f'{prefix}_api_key') or settings.get('api_key') or '-')
        return str(settings.get('api_key') or '-')
    return _shared_api_key(settings, prefix)


class OpenRouterPlugin(PluginBase):
    settings_schema_version = 5

    @override
    def migrate_settings(self, settings: dict[str, Any], from_version: int) -> None:
        if from_version in (3, 4):
            for prefix, picks in MODEL_PICKS.items():
                preset = settings.get(f'{prefix}_preset')
                if isinstance(preset, str) and preset != 'custom' and preset not in picks:
                    settings[f'{prefix}_model'] = preset
                    settings[f'{prefix}_preset'] = 'custom'
                    # Previously inactive Custom overrides must not change the
                    # behavior of a removed preset when it becomes Custom.
                    settings[f'{prefix}_request_parameters'] = '{}'
            return
        if from_version == 2:
            if settings.get('stt_preset') == 'fish-audio/transcribe-2-pro:free':
                settings['stt_preset'] = FREE_STT_PRESET
            return
        if from_version == 1:
            for prefix, picks in MODEL_PICKS.items():
                model = settings.get(f'{prefix}_model') or DEFAULT_PRESETS[prefix]
                settings.setdefault(f'{prefix}_preset', model if model in picks else 'custom')
            return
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
                    select_field(f"{prefix}_reasoning_effort", "Reasoning Effort", REASONING_DEFAULTS[prefix],
                                 ["default", "none", "minimal", "low", "medium", "high"]),
                ])
            if kind == "llm":
                fields.extend([
                    toggle_field(f"{prefix}_tools_enabled", "Enable Tool Use", True),
                    paragraph("Disable tool use if the selected routed model rejects tool definitions."),
                ])
            if kind == "stt":
                fields.append(text_field("stt_language", "Language code (optional)", ""))
                fields.append(paragraph("The free preset discovers zero-priced STT models and tries them by measured latency. Models without latency data are tried afterward. It never falls back to paid models."))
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
            "settings_defaults": {
                field['key']: field['default_value']
                for provider in providers
                for grid in provider['settings_config']
                for field in settings_fields(grid['fields'])
                if 'default_value' in field and field['key'] != 'api_key'
            },
            "provider_selections": {
                "llm_provider": "llm", "agent_llm_provider": "agent-llm",
                "vision_provider": "vlm", "stt_provider": "stt",
                "tts_provider": f"plugin:{EDGE_TTS_PLUGIN_GUID}:tts",
                "embedding_provider": "none",
            },
        }
        self._model_options = {}
        for prefix, picks in MODEL_PICKS.items():
            self._model_options[f'{prefix}_model_search'] = [
                {'key': value, 'value': value, 'label': value, 'disabled': False} for value in picks if value != FREE_STT_PRESET
            ]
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
        self._stt_selector = FreeSTTSelector(
            self._catalog, Path(get_cn_appdata_path()) / '.cache' / 'openrouter-stt-latency.json', self._catalog_changed,
        )
        self._catalog_changed()

    @override
    def on_settings_changed(self) -> None:
        self._catalog.set_active(bool(self.active_model_providers))
        preset = self.settings.get('stt_preset')
        use_free = preset == FREE_STT_PRESET or (preset is None and not self.settings.get('stt_model'))
        self._stt_selector.set_active('stt' in self.active_model_providers and use_free)
        self._stt_selector.catalog_changed()

    @override
    def on_settings_button(self, key: str):
        if key == 'refresh_models':
            self._catalog.refresh()
            self._stt_selector.request_refresh()

    @override
    def search_settings_options(self, callback: str, query: str, limit: int):
        return search_options(self._model_options.get(callback, []), query, limit)

    def _catalog_changed(self):
        self._stt_selector.catalog_changed()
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
        status += ' ' + self._stt_selector.status()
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

                available = sorted((m for m in models if compatible(m)), key=lambda m: (not is_free_model(m), m['id']))
                field = next(f for f in settings_fields(provider['settings_config'][0]['fields']) if f.get('key', '').endswith('_model'))
                options = [{'key': m['id'], 'value': m['id'], 'label': m['id'] + (' (Free)' if is_free_model(m) else ''),
                            'disabled': False} for m in available]
                # Preserve the default as well as an explicitly configured ID even
                # when the public catalog no longer lists it (e.g. private models).
                for value in (field['default_value'], self.settings.get(field['key'])):
                    if value and not any(option['value'] == value for option in options):
                        options.append({'key': value, 'value': value, 'label': f'{value} (not in public catalog)', 'disabled': False})
                self._model_options[field['search_callback']] = options
        self.settings_config = settings_config
        self.model_providers = providers
        self.notify_settings_updated()

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]):
        prefix = "agent_llm" if provider_id == "agent-llm" else provider_id
        if provider_id not in {"llm", "agent-llm", "vlm", "stt", "tts", "embedding"}:
            raise ValueError(f"Unknown OpenRouter model provider: {provider_id}")
        preset = settings.get(f'{prefix}_preset')
        fallback = CUSTOM_MODEL_DEFAULTS[prefix] if preset == 'custom' else (
            MODEL_PICKS[prefix][0] if MODEL_PICKS[prefix] else ''
        )
        model = (preset if preset in MODEL_PICKS[prefix] else
                 string_setting(settings, f"{prefix}_model", fallback))
        if not model:
            raise ValueError(f'Select a full model ID under Custom for OpenRouter {provider_id.upper()}.')
        overrides = {}
        if provider_id == 'llm' and model in MODEL_PICKS['llm'] and preset != 'custom':
            overrides = {'provider': {'sort': 'latency'}}
        # Old configurations without a preset selection retain their model ID.
        if preset == 'custom' or (preset is None and model not in MODEL_PICKS[prefix]):
            raw = settings.get(f'{prefix}_request_parameters') or '{}'
            try:
                overrides = json.loads(raw) if isinstance(raw, str) else raw
                json.dumps(overrides, allow_nan=False)
            except (ValueError, TypeError) as exc:
                raise ValueError('Extra request parameters must be a valid JSON object') from exc
            if not isinstance(overrides, dict):
                raise ValueError('Extra request parameters must be a JSON object')
        key = api_key(settings, prefix)
        if provider_id == "embedding":
            result = OpenRouterEmbeddingModel(OPENROUTER_API_URL, key, model, extra_body={"encoding_format": "float"})
        elif provider_id == "stt":
            stt_type = OpenRouterFreeSTTModel if model == FREE_STT_PRESET and preset != 'custom' else OpenRouterSTTModel
            result = stt_type(
                OPENROUTER_API_URL, key, model, language=settings.get("stt_language"),
                provider_name="openrouter", audio_format="wav",
            )
        elif provider_id == "tts":
            result = OpenRouterTTSModel(OPENROUTER_API_URL, key, model, speed=None, provider_name="openrouter")
        else:
            result = OpenRouterLLMModel(
                OPENROUTER_API_URL, key, model,
                float_setting(settings, f"{prefix}_temperature", 1.0),
                reasoning_effort=string_setting(settings, f"{prefix}_reasoning_effort", REASONING_DEFAULTS[prefix]),
                provider_name="openrouter",
                tools_enabled=bool_setting(settings, f"{prefix}_tools_enabled", True),
            )
        result.request_overrides = overrides
        if isinstance(result, OpenRouterFreeSTTModel):
            result.selector = self._stt_selector
        return result
