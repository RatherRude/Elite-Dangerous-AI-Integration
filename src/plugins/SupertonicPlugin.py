from collections.abc import Iterable
from functools import cached_property
from pathlib import Path
from typing import Any, override

import numpy as np
import samplerate
from supertonic import TTS, Style
from supertonic.config import (
    DEFAULT_MAX_CHUNK_LENGTH,
    DEFAULT_MAX_CHUNK_LENGTH_KO,
    DEFAULT_SILENCE_DURATION,
    MAX_SPEED,
    MIN_SPEED,
    SUPPORTED_LANGUAGES,
)
from supertonic.utils import chunk_text

from lib.Config import get_cn_appdata_path
from lib.LocalModelFiles import download_model_files
from lib.Models import TTSModel
from lib.PluginBase import PluginBase, PluginManifest
from plugins.ProviderPluginHelpers import float_setting, number_field, paragraph, select_field, string_setting


SUPERTONIC_PLUGIN_GUID = "01920747-ef47-4879-9a61-c84ad5a9169f"
MODEL_NAME = "supertonic-3"
MODEL_URL = (
    "https://huggingface.co/supertone-oss-archive/supertonic-3/"
    "resolve/aafc6e32416a594460b32413efc49d7fe4ce6d46/"
)
VOICES = {
    "F1": "Sarah",
    "F2": "Lily",
    "F3": "Jessica",
    "F4": "Olivia",
    "F5": "Emily",
    "M1": "Alex",
    "M2": "James",
    "M3": "Robert",
    "M4": "Sam",
    "M5": "Daniel",
}
MODEL_FILES = (
    "LICENSE",
    "onnx/duration_predictor.onnx",
    "onnx/text_encoder.onnx",
    "onnx/vector_estimator.onnx",
    "onnx/vocoder.onnx",
    "onnx/tts.json",
    "onnx/unicode_indexer.json",
    *(f"voice_styles/{voice}.json" for voice in VOICES),
)
DEFAULT_VOICE = "F4"
DEFAULT_LANGUAGE = "en"
DEFAULT_QUALITY_STEPS = 8
MAX_QUALITY_STEPS = 12
OUTPUT_RATE = 24_000


class SupertonicTTSModel(TTSModel):
    def __init__(self, model_dir: Path) -> None:
        super().__init__(MODEL_NAME, provider_name="supertonic")
        self.model_dir = model_dir
        self.speed = 1.15
        self.voice_styles: dict[str, Style] = {}

    @cached_property
    def engine(self) -> TTS:
        download_model_files(
            self.model_dir, MODEL_URL, MODEL_FILES,
            "Downloading Supertonic 3 voice model (about 400 MB).",
        )
        return TTS(model=MODEL_NAME, model_dir=self.model_dir, auto_download=False)

    @override
    def synthesize(self, text: str, voice: str) -> Iterable[bytes]:
        return self.synthesize_with_settings(text, {"voice": voice})

    @override
    def synthesize_with_settings(self, text: str, settings: dict[str, Any]) -> Iterable[bytes]:
        if not text.strip():
            return

        voice = string_setting(settings, "voice", DEFAULT_VOICE)
        if voice not in VOICES:
            raise ValueError(f"Unknown Supertonic voice: {voice}")
        language = string_setting(settings, "language", DEFAULT_LANGUAGE)
        quality_steps = int(float_setting(settings, "quality_steps", DEFAULT_QUALITY_STEPS))
        speed = min(MAX_SPEED, max(MIN_SPEED, self.speed))

        engine = self.engine
        if voice not in self.voice_styles:
            self.voice_styles[voice] = engine.get_voice_style(voice)
        style = self.voice_styles[voice]

        max_length = DEFAULT_MAX_CHUNK_LENGTH_KO if language == "ko" else DEFAULT_MAX_CHUNK_LENGTH
        for index, text_chunk in enumerate(chunk_text(text, max_length)):
            audio, duration = engine.synthesize(
                text_chunk, style, total_steps=quality_steps, speed=speed, lang=language,
            )
            samples = audio[0, :round(duration[0].item() * engine.sample_rate)]
            samples = samplerate.resample(samples, OUTPUT_RATE / engine.sample_rate, "sinc_fastest")
            pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2").tobytes()

            if index:
                yield bytes(round(DEFAULT_SILENCE_DURATION * OUTPUT_RATE) * 2)
            for offset in range(0, len(pcm), 1024):
                yield pcm[offset:offset + 1024]


class SupertonicPlugin(PluginBase):
    @override
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        voice_field = select_field("voice", "Voice", DEFAULT_VOICE, list(VOICES))
        for option in voice_field["select_options"]:
            option["label"] = VOICES[option["value"]]

        language_field = select_field("language", "Language", DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES)
        for option in language_field["select_options"]:
            if option["value"] == "ru":
                option["label"] = "Russian"
            elif option["value"] == "en":
                option["label"] = "English"

        self.model_providers = [{
            "kind": "tts",
            "id": "tts",
            "label": "Supertonic 3",
            "slots": ["tts"],
            "settings_config": [{
                "key": "model",
                "label": "Supertonic 3",
                "fields": [paragraph("The first voice response downloads about 400 MB of model files. Speech synthesis runs locally on the CPU.")],
            }],
            "voice_settings_config": [{
                "key": "voice",
                "label": "Supertonic 3 Voice",
                "fields": [
                    voice_field,
                    language_field,
                    number_field("quality_steps", "Quality Steps", DEFAULT_QUALITY_STEPS, 1, MAX_QUALITY_STEPS, 1),
                ],
            }],
        }]  # type: ignore[assignment]

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]) -> TTSModel:
        if provider_id != "tts":
            raise ValueError(f"Unknown Supertonic model provider: {provider_id}")
        model_dir = Path(get_cn_appdata_path()) / "plugin_data" / MODEL_NAME
        return SupertonicTTSModel(model_dir)
