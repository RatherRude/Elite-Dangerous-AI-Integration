from typing import Any, override

from lib.Models import OpenAIEmbeddingModel, OpenAISTTModel, OpenAITTSModel
from lib.PluginBase import PluginBase, PluginManifest
from plugins.EdgeTTSPlugin import EDGE_TTS_PLUGIN_GUID
from plugins.ProviderPluginHelpers import (
    ToolToggleOpenAILLMModel, api_key as _shared_api_key, bool_setting, float_setting,
    number_field, paragraph, select_field, string_setting, text_field, toggle_field,
)


OPENROUTER_PLUGIN_GUID = "a9d9fb7a-18df-4602-bf7d-53f3486f7d18"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/"
# IDs from OpenRouter's chat, speech, transcription and embedding catalogs. The first
# pick in each slot is also its default.
MODEL_PICKS = {
    "llm": ["google/gemma-4-31b-it:free", "openai/gpt-4.1-mini", "anthropic/claude-sonnet-4.6"],
    "agent_llm": ["google/gemma-4-31b-it:free", "openai/gpt-5.4-mini", "anthropic/claude-sonnet-4.6"],
    "vlm": ["openai/gpt-4.1-mini", "google/gemma-4-31b-it:free", "anthropic/claude-sonnet-4.6"],
    "stt": ["openai/whisper-large-v3-turbo", "openai/gpt-4o-mini-transcribe", "deepgram/nova-3"],
    "embedding": ["openai/text-embedding-3-small", "qwen/qwen3-embedding-8b", "google/gemini-embedding-2"],
    "tts": ["google/gemini-3.8-flash-lite-tts", "google/gemini-3.8-flash-tts"],
}


def model_fields(prefix: str) -> list[dict[str, Any]]:
    picks = MODEL_PICKS[prefix]
    model = select_field(f"{prefix}_model", "Model", picks[0], picks)
    for option in model["select_options"]:
        option["label"] = option["value"]
    model["custom_value_label"] = "Exact model ID"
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
        self.model_providers = providers  # type: ignore[assignment]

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
