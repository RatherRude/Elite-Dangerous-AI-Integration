import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Any, Iterable, override

import httpx
import pytest


ROOT_DIR = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from lib.CharacterManager import CharacterManager
from lib.Models import TTSModel
from lib.PluginBase import PluginBase, PluginManifest
from lib.PluginManager import PluginManager
from lib.PluginSettingDefinitions import (
    FileValidationError,
    PluginFile,
    hydrate_file_settings,
    load_plugin_file,
    validate_file_constraints,
)
from plugins.CovasPluginHostBase import CovasClientRunner, CovasPluginHostTTSModel
from plugins.ProviderPluginHelpers import file_field


def test_hydrate_file_nested_in_shared_grid_content(tmp_path: Path) -> None:
    path = tmp_path / "voice.wav"
    path.write_bytes(b"voice")
    field = file_field("voice", "Voice")
    grids = [{
        "key": "voice",
        "label": "Voice",
        "fields": [],
        "content": [{"type": "section", "children": [field]}],
    }]

    result = hydrate_file_settings(grids, {"voice": str(path)})

    assert isinstance(result["voice"], PluginFile)
    assert result["voice"].read_bytes() == b"voice"


class _FileDemoTTSModel(TTSModel):
    def __init__(self, init_file: PluginFile | None):
        super().__init__("file-demo-tts")
        self.init_file = init_file
        self.last_voice_file: PluginFile | None = None

    @override
    def synthesize(self, text: str, voice: str) -> Iterable[bytes]:
        yield b"\x00\x00"

    @override
    def synthesize_with_settings(self, text: str, settings: dict[str, Any]) -> Iterable[bytes]:
        self.last_voice_file = settings.get("voice_file")
        yield b"\x00\x00"


class _FileDemoPlugin(PluginBase):
    @override
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self.model_providers = [
            {
                "kind": "tts",
                "id": "tts",
                "label": "File Demo",
                "slots": ["tts"],
                "settings_config": [
                    {
                        "key": "global",
                        "label": "Global",
                        "fields": [
                            file_field(
                                "model_config_file",
                                "Model Config",
                                max_size_bytes=1024,
                                allowed_extensions=[".json"],
                                allowed_mime_types=["application/json"],
                            )
                        ],
                    }
                ],
                "voice_settings_config": [
                    {
                        "key": "voice",
                        "label": "Voice",
                        "fields": [
                            file_field(
                                "voice_file",
                                "Custom Voice",
                                max_size_bytes=2048,
                                allowed_extensions=[".safetensors"],
                                filename_patterns=["voice_*.safetensors"],
                            )
                        ],
                    }
                ],
            }
        ]  # type: ignore[assignment]

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]):
        return _FileDemoTTSModel(settings.get("model_config_file"))


def test_plugin_file_handle_operations_and_restrictions(tmp_path: Path) -> None:
    local_file = tmp_path / "voice_alpha.safetensors"
    local_file.write_bytes(b"SAFETENSORS_DATA")

    handle = PluginFile.from_path(local_file)
    assert handle.name == "voice_alpha.safetensors"
    assert handle.size == 16
    assert handle.read_bytes() == b"SAFETENSORS_DATA"
    with handle.open("rb") as fh:
        assert fh.read() == b"SAFETENSORS_DATA"
    with pytest.raises(ValueError, match="read-only"):
        handle.open("wb")  # type: ignore[arg-type]
    with handle.as_temp_path() as path:
        assert path == local_file
    assert len(handle.sha256) == 64
    assert deepcopy(handle) == handle

    # In-memory handle creates & cleans up temp path automatically.
    mem = PluginFile.from_bytes(b"WAVBYTES", name="voice_mem.wav", mime_type="audio/wav")
    with mem.as_temp_path() as temp_path:
        assert temp_path.is_file()
        assert temp_path.suffix == ".wav"
        assert temp_path.read_bytes() == b"WAVBYTES"
    assert not temp_path.exists()

    # Restriction checks: size, extension, mime, exact name, glob/regex patterns.
    validate_file_constraints(
        filename="voice_01.wav",
        size=100,
        mime_type="audio/wav",
        min_size_bytes=10,
        max_size_bytes=200,
        allowed_extensions=["wav"],
        allowed_mime_types=["audio/*"],
        filename_patterns=["voice_*.wav"],
    )
    validate_file_constraints(
        filename="exact.bin",
        size=5,
        allowed_filenames=["EXACT.BIN"],
        filename_patterns=["re:exact\\.[a-z]{3}"],
    )

    with pytest.raises(FileValidationError, match="too small"):
        validate_file_constraints(filename="a.wav", size=2, min_size_bytes=10)
    with pytest.raises(FileValidationError, match="exceeds maximum size"):
        validate_file_constraints(filename="a.wav", size=500, max_size_bytes=100)
    with pytest.raises(FileValidationError, match="extension"):
        validate_file_constraints(filename="a.mp3", size=10, allowed_extensions=[".wav"])
    with pytest.raises(FileValidationError, match="MIME type"):
        validate_file_constraints(filename="a.wav", size=10, mime_type="text/plain", allowed_mime_types=["audio/*"])
    with pytest.raises(FileValidationError, match="Filename"):
        validate_file_constraints(filename="other.wav", size=10, allowed_filenames=["expected.wav"])
    with pytest.raises(FileValidationError, match="pattern"):
        validate_file_constraints(filename="bad.safetensors", size=10, filename_patterns=["voice_*.safetensors"])
    with pytest.raises(FileValidationError, match="Invalid filename"):
        PluginFile.from_bytes(b"x", name="../escape.wav")


def test_plugin_manager_and_character_manager_hydrate_file_handles(tmp_path: Path, monkeypatch) -> None:
    import lib.PluginManager as manager_module

    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)

    cfg_file = tmp_path / "model.json"
    cfg_file.write_text('{"ok": true}', encoding="utf-8")
    voice_file = tmp_path / "voice_zoey.safetensors"
    voice_file.write_bytes(b"VOICE_PAYLOAD")

    guid = "file-demo-guid"
    config: Any = {
        "tts_provider": f"plugin:{guid}:tts",
        "plugin_settings": {
            guid: {
                "model_config_file": {
                    "name": "model.json",
                    "path": str(cfg_file),
                    "mime_type": "application/json",
                    "size": cfg_file.stat().st_size,
                }
            }
        },
        "characters": [
            {
                "name": "COVAS",
                "tts_voice_settings": {
                    f"plugin:{guid}:tts": {
                        "voice_file": {
                            "name": "voice_zoey.safetensors",
                            "path": str(voice_file),
                            "size": voice_file.stat().st_size,
                        }
                    }
                },
            }
        ],
    }
    manager = PluginManager(config)
    plugin = _FileDemoPlugin(PluginManifest(json.dumps({"guid": guid, "name": "File Demo"})))
    manager.plugin_list[guid] = manager._initialize_plugin_settings(plugin)
    manager.register_settings()

    # Persisted config remains JSON-serializable.
    json.dumps(config)

    model = manager.create_plugin_model(guid, "tts", "tts")
    assert isinstance(model, _FileDemoTTSModel)
    assert isinstance(model.init_file, PluginFile)
    assert model.init_file.read_text() == '{"ok": true}'

    # PluginBase.get_file_setting() also returns a validated handle.
    direct = plugin.get_file_setting("model_config_file")
    assert isinstance(direct, PluginFile)
    assert direct.name == "model.json"

    # CharacterManager hydrates character voice file settings into PluginFile handles.
    cm = CharacterManager(config, manager)
    voice_settings = cm._voice_settings(config["characters"][0])
    assert isinstance(voice_settings["voice_file"], PluginFile)
    assert voice_settings["voice_file"].read_bytes() == b"VOICE_PAYLOAD"

    # Missing file on disk fails softly in CharacterManager without crashing playback.
    voice_file.unlink()
    degraded = cm._voice_settings(config["characters"][0])
    assert degraded["voice_file"] is None


@pytest.mark.parametrize("api_format", ["object", "base64", "data_url", "multipart"])
def test_remote_plugin_host_tts_serializes_file_in_advertised_api_format(api_format: str) -> None:
    file_grid = [
        {
            "key": "voice",
            "label": "Voice",
            "fields": [
                {
                    **file_field(
                        "voice_file",
                        "Custom Voice",
                        max_size_bytes=1024,
                        allowed_extensions=[".safetensors"],
                    ),
                    "api_format": api_format,
                }
            ],
        }
    ]
    handle = PluginFile.from_bytes(b"REMOTE_VOICE", name="custom.safetensors", mime_type="application/octet-stream")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"\x01\x02")

    runner = CovasClientRunner(
        "https://host.example",
        api_key="tok",
        auth_methods=("none",),
        http_client=httpx.AsyncClient(base_url="https://host.example", transport=httpx.MockTransport(handler)),
    )
    tts = CovasPluginHostTTSModel(
        runner,
        "phonon-tts",
        "phonon-tts",
        provider_name="covas-plugin-host",
        voice_settings_config=file_grid,  # type: ignore[arg-type]
    )
    try:
        assert b"".join(tts.synthesize_with_settings("Hello.", {"voice_file": handle})) == b"\x01\x02"
    finally:
        runner.close()
    req = seen[-1]
    expected_b64 = base64.b64encode(b"REMOTE_VOICE").decode("ascii")

    if api_format == "multipart":
        assert req.headers["content-type"].startswith("multipart/form-data")
        assert b"REMOTE_VOICE" in req.content
        assert b"custom.safetensors" in req.content
    else:
        body = json.loads(req.content)
        sent = body["voice_settings"]["voice_file"]
        if api_format == "object":
            assert sent == {
                "filename": "custom.safetensors",
                "content_base64": expected_b64,
                "mime_type": "application/octet-stream",
            }
        elif api_format == "base64":
            assert sent == expected_b64
        elif api_format == "data_url":
            assert sent == f"data:application/octet-stream;name=custom.safetensors;base64,{expected_b64}"
