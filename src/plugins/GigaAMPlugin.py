from functools import cached_property
from pathlib import Path
from typing import Any, override

import numpy as np
import sherpa_onnx
import speech_recognition as sr

from lib.Config import get_cn_appdata_path
from lib.LocalModelFiles import download_model_files
from lib.Models import STTModel
from lib.PluginBase import PluginBase, PluginManifest
from plugins.ProviderPluginHelpers import paragraph


GIGAAM_PLUGIN_GUID = "1bce5582-0ee6-4e1c-801e-deb8825d8d13"
MODEL_NAME = "gigaam-v4"
MODEL_URL = (
    "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-transducer-punct-giga-am-v4-ru-en-2026-11-28/"
    "resolve/963201ca6ea635f0c37efa8b1d1ab62f9b47cdb1/"
)
MODEL_FILES = ("LICENSE", "encoder.int8.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")
SAMPLE_RATE = 16_000


class GigaAMSTTModel(STTModel):
    def __init__(self, model_dir: Path) -> None:
        super().__init__(MODEL_NAME, provider_name="gigaam")
        self.model_dir = model_dir

    @cached_property
    def recognizer(self) -> sherpa_onnx.OfflineRecognizer:
        download_model_files(
            self.model_dir, MODEL_URL, MODEL_FILES,
            "Downloading GigaAM v4 speech recognition model (about 247 MB).",
        )
        return sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(self.model_dir / "encoder.int8.onnx"),
            decoder=str(self.model_dir / "decoder.onnx"),
            joiner=str(self.model_dir / "joiner.onnx"),
            tokens=str(self.model_dir / "tokens.txt"),
            sample_rate=SAMPLE_RATE,
            feature_dim=64,
            provider="cpu",
            num_threads=3,
            model_type="nemo_transducer",
        )

    @override
    def transcribe(self, audio: sr.AudioData) -> str:
        pcm = audio.get_raw_data(convert_rate=SAMPLE_RATE, convert_width=2)
        if not pcm:
            return ""

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        recognizer = self.recognizer
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        return stream.result.text.strip()


class GigaAMPlugin(PluginBase):
    @override
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self.model_providers = [{
            "kind": "stt",
            "id": "stt",
            "label": "GigaAM v4",
            "slots": ["stt"],
            "settings_config": [{
                "key": "model",
                "label": "GigaAM v4",
                "fields": [paragraph(
                    "Transcribes Russian and English locally on the CPU. "
                    "The first transcription downloads about 247 MB of model files."
                )],
            }],
        }]  # type: ignore[assignment]

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]) -> STTModel:
        if provider_id != "stt":
            raise ValueError(f"Unknown GigaAM model provider: {provider_id}")
        model_dir = Path(get_cn_appdata_path()) / "plugin_data" / MODEL_NAME
        return GigaAMSTTModel(model_dir)
