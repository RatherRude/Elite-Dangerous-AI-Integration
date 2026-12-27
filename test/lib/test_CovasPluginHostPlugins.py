import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import httpx
import pytest
import speech_recognition as sr


ROOT_DIR = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import plugins.CovasLabsPlugin as covaslabs_module
import plugins.CovasPluginHostBase as base_module
from lib.Models import LLMError
from lib.PluginBase import PluginManifest
from lib.PluginManager import PluginManager
from lib.PluginSettingDefinitions import resolve_voice_settings, settings_fields
from plugins.CovasLabsPlugin import (
    COVASLABS_API_URL,
    COVASLABS_PLUGIN_GUID,
    CovasLabsPlugin,
)
from plugins.CovasPluginHostBase import (
    CovasEdgeAuthClient,
    CovasPluginHostBasePlugin,
    CovasPluginHostEmbeddingModel,
    CovasPluginHostSTTModel,
    CovasPluginHostTTSModel,
    REFRESH_WINDOW_SEC,
    has_leading_zero_bits,
)
from plugins.CovasPluginHostPlugin import (
    COVAS_PLUGIN_HOST_DEFAULT_URL,
    COVAS_PLUGIN_HOST_PLUGIN_GUID,
    CovasPluginHostPlugin,
)


def manifest(guid: str, name: str) -> PluginManifest:
    return PluginManifest(json.dumps({
        "guid": guid,
        "name": name,
        "author": "COVAS:NEXT",
        "version": "1.0.0",
        "repository": "",
    }))


def sample_catalog() -> dict[str, Any]:
    return {
        "defaults": {
            "tts": "phonon-tts/phonon-tts",
            "stt": "cohere-transcribe-stt/cohere-transcribe-stt",
            "embedding": "granite-embedding/granite-embedding",
        },
        "providers": [
            {
                "id": "phonon-tts/phonon-tts",
                "plugin": "phonon-tts",
                "plugin_guid": "5834c7fc-0f03-4820-ab32-b9ebe46b2ad7",
                "plugin_name": "Phonon TTS",
                "model": "phonon-tts",
                "kind": "tts",
                "label": "Phonon (Local)",
                "concurrency": 6,
                "voice_settings_config": [
                    {
                        "key": "voice",
                        "label": "Phonon Voice",
                        "fields": [
                            {
                                "key": "language",
                                "label": "Language",
                                "type": "select",
                                "readonly": False,
                                "placeholder": None,
                                "default_value": "en",
                                "select_options": [
                                    {"key": "en", "label": "English", "value": "en", "disabled": False},
                                    {"key": "de", "label": "German", "value": "de", "disabled": False},
                                ],
                                "multi_select": False,
                            },
                            {
                                "key": "voice",
                                "label": "Voice",
                                "type": "select",
                                "readonly": False,
                                "placeholder": None,
                                "default_value": "default",
                                "select_options": [
                                    {"key": "default", "label": "Default", "value": "default", "disabled": False},
                                    {"key": "Zoey", "label": "Zoey", "value": "Zoey", "disabled": False},
                                ],
                                "multi_select": False,
                            },
                            {
                                "key": "duration_delta",
                                "label": "Duration Delta",
                                "type": "number",
                                "readonly": False,
                                "placeholder": None,
                                "default_value": 0.0,
                                "min_value": -0.5,
                                "max_value": 0.5,
                                "step": 0.05,
                            },
                        ],
                    }
                ],
            },
            {
                "id": "pocket-tts/pocket-tts",
                "plugin": "pocket-tts",
                "plugin_guid": "11111111-1111-4111-8111-111111111111",
                "plugin_name": "Pocket TTS",
                "model": "pocket-tts",
                "kind": "tts",
                "label": "Pocket TTS",
                "concurrency": 2,
                "voice_settings_config": [
                    {
                        "key": "voice",
                        "label": "Pocket Voice",
                        "fields": [
                            {
                                "key": "voice",
                                "label": "Voice",
                                "type": "select",
                                "readonly": False,
                                "placeholder": None,
                                "default_value": "alba",
                                "select_options": [
                                    {"key": "alba", "label": "Alba", "value": "alba", "disabled": False},
                                    {"key": "marius", "label": "Marius", "value": "marius", "disabled": False},
                                ],
                                "multi_select": False,
                            },
                        ],
                    }
                ],
            },
            {
                "id": "cohere-transcribe-stt/cohere-transcribe-stt",
                "plugin": "cohere-transcribe-stt",
                "plugin_guid": "b9d69a37-d116-40a1-98db-8177175540c9",
                "plugin_name": "Cohere Transcribe",
                "model": "cohere-transcribe-stt",
                "kind": "stt",
                "label": "Cohere Transcribe",
                "concurrency": 2,
            },
            {
                "id": "granite-embedding/granite-embedding",
                "plugin": "granite-embedding",
                "plugin_guid": "66c132b7-e691-4c9b-b36d-45826a5bc9fa",
                "plugin_name": "Granite Embedding",
                "model": "granite-embedding",
                "kind": "embedding",
                "label": "Granite Embedding",
                "concurrency": 1,
            },
        ],
    }


def setting_keys(plugin: Any) -> set[str]:
    return {
        field["key"]
        for provider in plugin.model_providers or []
        for grid in provider["settings_config"]
        for field in settings_fields(grid["fields"])
        if field["type"] not in {"paragraph", "notification", "error", "button"}
    }


@pytest.fixture
def isolated_appdata(tmp_path, monkeypatch):
    monkeypatch.setattr(base_module, "get_cn_appdata_path", lambda: str(tmp_path))
    monkeypatch.setattr(covaslabs_module, "get_cn_appdata_path", lambda: str(tmp_path))
    return tmp_path


@pytest.fixture
def fake_scheduler(monkeypatch):
    timers, workers = [], []
    now = [1_800_000_000.0]

    class FakeTimer:
        def __init__(self, delay, callback):
            self.delay = delay
            self.callback = callback
            self.cancelled = False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    class FakeThread:
        def __init__(self, *, target, args=(), **kwargs):
            workers.append(lambda: target(*args))

        def start(self):
            pass

    monkeypatch.setattr(base_module.threading, "Timer", FakeTimer)
    monkeypatch.setattr(base_module.threading, "Thread", FakeThread)
    monkeypatch.setattr(base_module.time, "time", lambda: now[0])
    return now, timers, workers


def test_both_plugins_are_registered_as_builtin_and_share_base(isolated_appdata, monkeypatch) -> None:
    import lib.PluginManager as manager_module

    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager_module, "save_config", lambda *args, **kwargs: None)
    manager = PluginManager({"plugin_settings": {}})  # type: ignore[arg-type]
    manager.load_default_plugins()
    manager.register_settings()

    assert COVAS_PLUGIN_HOST_PLUGIN_GUID in manager.builtin_plugin_guids
    assert COVASLABS_PLUGIN_GUID in manager.builtin_plugin_guids

    host_plugin = manager.plugin_list[COVAS_PLUGIN_HOST_PLUGIN_GUID]
    labs_plugin = manager.plugin_list[COVASLABS_PLUGIN_GUID]
    assert isinstance(host_plugin, CovasPluginHostBasePlugin)
    assert isinstance(labs_plugin, CovasPluginHostBasePlugin)
    # No cluttered separate Plugin Settings tabs.
    assert host_plugin.settings_config is None
    assert labs_plugin.settings_config is None

    for guid, expected_label in (
        (COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host"),
        (COVASLABS_PLUGIN_GUID, "COVASLabs"),
    ):
        for kind in ("stt", "tts", "embedding"):
            provider = manager.get_plugin_provider(guid, kind)
            assert provider is not None
            assert provider["label"] == expected_label
            assert provider["is_builtin"] is True
            assert provider["slots"] == [kind]
            # No noisy status notifications or refresh buttons while healthy.
            field_types = [f["type"] for f in settings_fields(provider["settings_config"][0]["fields"])]
            assert "notification" not in field_types
            assert "button" not in field_types


def test_covaslabs_has_no_hardcoded_models_and_fixed_edge_url(isolated_appdata) -> None:
    assert COVASLABS_API_URL == "https://covaslabs-edge-router.git-419.workers.dev"

    labs = CovasLabsPlugin(manifest(COVASLABS_PLUGIN_GUID, "COVASLabs Plugin"))
    host = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))

    labs_keys = setting_keys(labs)
    assert "endpoint" not in labs_keys
    assert "api_key" not in labs_keys
    assert {"tts_model", "stt_model", "embedding_model"} <= labs_keys

    # Neither plugin hardcodes any models before the catalog is fetched.
    for plugin in (labs, host):
        for provider in plugin.model_providers or []:
            model_field = next(
                f for f in settings_fields(provider["settings_config"][0]["fields"])
                if f["key"].endswith("_model")
            )
            assert model_field["default_value"] == ""
            assert model_field["select_options"] == []

    # COVASLabs ignores stale endpoint overrides and uses its fixed edge URL.
    labs_tts = labs.create_model(
        "tts",
        {
            "endpoint": "https://evil.example",
            "tts_endpoint": "https://evil.example",
            "tts_model": "any-plugin/any-tts",
        },
    )
    assert isinstance(labs_tts, CovasPluginHostTTSModel)
    assert labs_tts.base_url == COVASLABS_API_URL
    assert labs_tts.model_name == "any-plugin/any-tts"
    assert labs_tts.provider_name == "covaslabs"

    # Self-hosted Plugin Host honors custom endpoint & optional API key.
    host_tts = host.create_model(
        "tts",
        {"endpoint": "http://10.0.0.5:8000/", "api_key": "my-jwt", "tts_model": "pocket-tts/pocket-tts"},
    )
    assert isinstance(host_tts, CovasPluginHostTTSModel)
    assert host_tts.base_url == "http://10.0.0.5:8000"
    assert host_tts.model_name == "pocket-tts/pocket-tts"
    assert host_tts.provider_name == "covas-plugin-host"
    assert host_tts.token_provider.get_headers()["Authorization"] == "Bearer my-jwt"

    host_anon = host.create_model("tts", {"tts_model": "phonon-tts/phonon-tts"})
    assert host_anon.base_url == COVAS_PLUGIN_HOST_DEFAULT_URL
    assert "Authorization" not in host_anon.token_provider.get_headers()


def test_selecting_covaslabs_auto_registers_and_loads_catalog_once(
    isolated_appdata, fake_scheduler, monkeypatch
) -> None:
    import lib.PluginManager as manager_module

    now, timers, workers = fake_scheduler
    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)

    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "registration_method": "pow"})
        if request.url.path == "/v1/register/challenge":
            return httpx.Response(
                200,
                json={"challenge": "seed", "difficulty_bits": 8, "expires_at": now[0] + 120, "sig": "sig"},
            )
        if request.url.path == "/v1/register":
            return httpx.Response(
                200,
                json={"token": "edge-jwt", "token_type": "Bearer", "subject": "covas-next:1", "expires_at": now[0] + 30 * 86_400},
            )
        if request.url.path == "/api/v1/catalog":
            assert request.headers.get("Authorization") == "Bearer edge-jwt"
            return httpx.Response(200, json=sample_catalog())
        return httpx.Response(404)

    http_client = httpx.Client(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle))
    plugin = CovasLabsPlugin(manifest(COVASLABS_PLUGIN_GUID, "COVASLabs Plugin"))
    assert isinstance(plugin._token_provider, CovasEdgeAuthClient)
    plugin._token_provider._client = http_client
    plugin._catalog._client = http_client

    # Inactive at startup: zero network calls, zero workers.
    config: Any = {"tts_provider": "none", "plugin_settings": {}}
    manager = PluginManager(config)
    manager.plugin_list[COVASLABS_PLUGIN_GUID] = manager._initialize_plugin_settings(plugin)
    manager.register_settings()
    assert not workers and not calls

    # Selecting COVASLabs immediately queues auto-registration + catalog fetch.
    config["tts_provider"] = f"plugin:{COVASLABS_PLUGIN_GUID}:tts"
    manager.on_settings_changed(config)
    assert len(workers) == 1
    workers.pop()()
    assert calls == [
        "GET /health",
        "GET /v1/register/challenge",
        "POST /v1/register",
        "GET /api/v1/catalog",
    ]

    # Models and voice settings are now populated automatically from /api/v1/catalog.
    tts = manager.get_plugin_provider(COVASLABS_PLUGIN_GUID, "tts")
    assert tts is not None
    tts_model_field = next(f for f in settings_fields(tts["settings_config"][0]["fields"]) if f["key"] == "tts_model")
    assert tts_model_field["default_value"] == "phonon-tts/phonon-tts"
    assert [opt["value"] for opt in tts_model_field["select_options"]] == [
        "phonon-tts/phonon-tts",
        "pocket-tts/pocket-tts",
    ]
    assert {f["key"] for g in tts["voice_settings_config"] for f in settings_fields(g["fields"])} == {
        "language", "voice", "duration_delta"
    }

    # Deselecting and re-selecting while token + catalog are up to date makes zero extra network calls.
    calls.clear()
    config["tts_provider"] = "none"
    manager.on_settings_changed(config)
    config["tts_provider"] = f"plugin:{COVASLABS_PLUGIN_GUID}:tts"
    manager.on_settings_changed(config)
    assert not workers and not calls


def test_catalog_refresh_updates_models_and_dynamic_voice_settings(
    isolated_appdata, fake_scheduler, monkeypatch
) -> None:
    import lib.PluginManager as manager_module

    _, _, workers = fake_scheduler
    emitted: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(manager_module, "emit_message", lambda kind, **kwargs: emitted.append((kind, kwargs)))

    requests_seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        assert request.url.path == "/api/v1/catalog"
        assert request.headers.get("Authorization") == "Bearer secret-jwt"
        return httpx.Response(200, json=sample_catalog())

    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._catalog._client = httpx.Client(transport=httpx.MockTransport(handle))

    config: Any = {
        "tts_provider": f"plugin:{COVAS_PLUGIN_HOST_PLUGIN_GUID}:tts",
        "plugin_settings": {
            COVAS_PLUGIN_HOST_PLUGIN_GUID: {
                "endpoint": "https://host.example",
                "api_key": "secret-jwt",
            }
        },
    }
    manager = PluginManager(config)
    manager.plugin_list[COVAS_PLUGIN_HOST_PLUGIN_GUID] = manager._initialize_plugin_settings(plugin)
    manager.register_settings()

    assert len(workers) == 1
    workers.pop()()

    assert len(requests_seen) == 1
    tts_provider = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
    assert tts_provider is not None

    # Switching tts_model updates voice_settings_config immediately to Pocket's schema.
    config["plugin_settings"][COVAS_PLUGIN_HOST_PLUGIN_GUID]["tts_model"] = "pocket-tts/pocket-tts"
    manager.on_settings_changed(config)

    updated_tts = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
    assert updated_tts is not None
    updated_voice_keys = {
        f["key"]
        for grid in updated_tts["voice_settings_config"]
        for f in settings_fields(grid["fields"])
    }
    assert updated_voice_keys == {"voice"}
    voice_field = next(
        f for f in settings_fields(updated_tts["voice_settings_config"][0]["fields"]) if f["key"] == "voice"
    )
    assert [opt["value"] for opt in voice_field["select_options"]] == ["alba", "marius"]

    # Cache persisted and reloaded for same endpoint without network calls.
    reloaded = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    reloaded._catalog.configure("https://host.example")
    assert len(reloaded._catalog.providers) == 4


def test_inline_error_and_retry_only_appear_on_catalog_failure(
    isolated_appdata, fake_scheduler, monkeypatch
) -> None:
    import lib.PluginManager as manager_module

    _, _, workers = fake_scheduler
    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)

    fail = [True]

    def handle(request: httpx.Request) -> httpx.Response:
        if fail[0]:
            return httpx.Response(503, json={"detail": "server unavailable"})
        return httpx.Response(200, json=sample_catalog())

    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._catalog._client = httpx.Client(transport=httpx.MockTransport(handle))
    config: Any = {
        "tts_provider": f"plugin:{COVAS_PLUGIN_HOST_PLUGIN_GUID}:tts",
        "plugin_settings": {COVAS_PLUGIN_HOST_PLUGIN_GUID: {"endpoint": "https://host.example"}},
    }
    manager = PluginManager(config)
    manager.plugin_list[COVAS_PLUGIN_HOST_PLUGIN_GUID] = manager._initialize_plugin_settings(plugin)
    manager.register_settings()

    workers.pop()()
    tts = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
    assert tts is not None
    types = [f["type"] for f in settings_fields(tts["settings_config"][0]["fields"])]
    assert "notification" in types and "button" in types

    # Clicking Retry succeeds and removes the warning + button.
    fail[0] = False
    manager.on_settings_button(COVAS_PLUGIN_HOST_PLUGIN_GUID, "refresh_catalog")
    workers.pop()()
    recovered = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
    assert recovered is not None
    recovered_types = [f["type"] for f in settings_fields(recovered["settings_config"][0]["fields"])]
    assert "notification" not in recovered_types and "button" not in recovered_types


def test_tts_stt_embedding_models_use_custom_endpoints_and_filter_voice_settings(isolated_appdata) -> None:
    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._catalog.endpoint = "https://host.example"
    plugin._catalog._persist_and_apply(
        "https://host.example",
        sample_catalog()["defaults"],
        sample_catalog()["providers"],
        1_800_000_000.0,
    )

    captured: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/tts/phonon-tts/phonon-tts":
            payload = json.loads(request.content)
            captured.append({"path": request.url.path, "headers": dict(request.headers), "payload": payload})
            return httpx.Response(200, content=b"\x01\x02\x03\x04\x05\x06")
        if request.url.path == "/api/v1/stt/cohere-transcribe-stt/cohere-transcribe-stt":
            body = request.content
            captured.append({"path": request.url.path, "headers": dict(request.headers), "body": body})
            return httpx.Response(200, json={"text": "Request docking clearance.", "audio_duration_sec": 1.2})
        if request.url.path == "/api/v1/embeddings/granite-embedding/granite-embedding":
            payload = json.loads(request.content)
            captured.append({"path": request.url.path, "headers": dict(request.headers), "payload": payload})
            return httpx.Response(
                200,
                json={"provider": "granite-embedding/granite-embedding", "model": "granite-embedding", "embeddings": [[0.25, -0.5]]},
            )
        return httpx.Response(404, json={"detail": "not found"})

    http_client = httpx.Client(base_url="https://host.example", transport=httpx.MockTransport(handle))

    # --- TTS: filters out global plugin settings & coerces invalid legacy voice ---
    tts = plugin.create_model(
        "tts",
        {"endpoint": "https://host.example", "api_key": "tok-123", "tts_model": "phonon-tts/phonon-tts"},
    )
    assert isinstance(tts, CovasPluginHostTTSModel)
    tts.client = http_client
    tts.speed = 1.25

    merged = resolve_voice_settings(
        sample_catalog()["providers"][0]["voice_settings_config"],
        {"endpoint": "https://host.example", "api_key": "tok-123", "tts_model": "phonon-tts/phonon-tts"},
        {"voice": "nova", "language": "de", "duration_delta": -0.1, "unknown_stale_key": "drop-me"},
    )
    pcm = b"".join(tts.synthesize_with_settings("Frameshift drive charging.", merged))
    assert pcm == b"\x01\x02\x03\x04\x05\x06"
    assert captured[-1]["headers"]["authorization"] == "Bearer tok-123"
    assert captured[-1]["headers"]["x-priority"] == "realtime"
    assert captured[-1]["payload"] == {
        "text": "Frameshift drive charging.",
        "response_format": "pcm",
        "speed": 1.25,
        "voice_settings": {
            "language": "de",
            "voice": "default",
            "duration_delta": -0.1,
        },
    }

    assert b"".join(tts.synthesize_with_settings("Hello.", {"voice": "Zoey", "language": "en"})) == b"\x01\x02\x03\x04\x05\x06"
    assert captured[-1]["payload"]["voice_settings"] == {"language": "en", "voice": "Zoey"}

    # --- STT ---
    stt = plugin.create_model(
        "stt",
        {
            "endpoint": "https://host.example",
            "api_key": "tok-123",
            "stt_model": "cohere-transcribe-stt/cohere-transcribe-stt",
            "stt_language": "en",
            "stt_prompt": "Elite Dangerous",
        },
    )
    assert isinstance(stt, CovasPluginHostSTTModel)
    stt.client = http_client
    audio = sr.AudioData(b"\x00\x00" * 160, 16000, 2)
    assert stt.transcribe(audio) == "Request docking clearance."
    assert b"RIFF" in captured[-1]["body"]
    assert b"Elite Dangerous" in captured[-1]["body"]

    # --- Embeddings ---
    emb = plugin.create_model(
        "embedding",
        {"endpoint": "https://host.example", "api_key": "tok-123", "embedding_model": "granite-embedding/granite-embedding"},
    )
    assert isinstance(emb, CovasPluginHostEmbeddingModel)
    emb.client = http_client
    model_name, vec = emb.create_embedding("Sol system")
    assert model_name == "granite-embedding"
    assert vec == [0.25, -0.5]
    assert captured[-1]["payload"] == {"input": "Sol system"}


def test_covaslabs_pow_registration_silent_refresh_and_401_retry(isolated_appdata, monkeypatch) -> None:
    now = [1_800_000_000.0]
    monkeypatch.setattr(base_module.time, "time", lambda: now[0])

    state_path = isolated_appdata / ".cache" / "covaslabs-auth.json"
    calls: list[str] = []
    valid_tokens = {"tok-v1"}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "registration_method": "pow"})
        if request.url.path == "/v1/register/challenge":
            return httpx.Response(
                200,
                json={"challenge": "abc123", "difficulty_bits": 8, "expires_at": now[0] + 120, "sig": "sig-ok"},
            )
        if request.url.path == "/v1/register":
            body = json.loads(request.content)
            assert body["app"] == "covas-next"
            digest = hashlib.sha256(
                f"{body['challenge']}:{body['install_id']}:{body['nonce']}".encode("utf-8")
            ).digest()
            assert has_leading_zero_bits(digest, 8)
            token = f"tok-v{len(valid_tokens)}"
            return httpx.Response(
                200,
                json={"token": token, "token_type": "Bearer", "subject": f"covas-next:{body['install_id']}", "expires_at": now[0] + 30 * 86_400},
            )
        if request.url.path == "/v1/token/refresh":
            assert request.headers.get("Authorization") == "Bearer tok-v1"
            valid_tokens.add("tok-v2")
            return httpx.Response(
                200,
                json={"token": "tok-v2", "token_type": "Bearer", "subject": "covas-next:x", "expires_at": now[0] + 30 * 86_400},
            )
        if request.url.path == "/api/v1/embeddings/granite-embedding/granite-embedding":
            auth = request.headers.get("Authorization")
            if auth == "Bearer tok-v2":
                valid_tokens.add("tok-v3")
                return httpx.Response(401, json={"error": {"message": "Token expired"}})
            assert auth == "Bearer tok-v3"
            return httpx.Response(200, json={"model": "granite-embedding", "embeddings": [[1.0, 2.0]]})
        return httpx.Response(404, json={"detail": "not found"})

    client = httpx.Client(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle))
    auth = CovasEdgeAuthClient(COVASLABS_API_URL, state_path, client=client)

    assert auth.get_token() == "tok-v1"
    assert state_path.exists()
    assert calls == ["GET /health", "GET /v1/register/challenge", "POST /v1/register"]

    calls.clear()
    assert auth.get_token() == "tok-v1"
    assert calls == []

    now[0] += 30 * 86_400 - (REFRESH_WINDOW_SEC - 3600)
    assert auth.get_token() == "tok-v2"
    assert calls == ["POST /v1/token/refresh"]

    calls.clear()
    emb = CovasPluginHostEmbeddingModel(
        COVASLABS_API_URL,
        "granite-embedding",
        "granite-embedding",
        auth,
        provider_name="covaslabs",
        client=client,
    )
    model_name, vec = emb.create_embedding("test")
    assert model_name == "granite-embedding"
    assert vec == [1.0, 2.0]
    assert calls == [
        "POST /api/v1/embeddings/granite-embedding/granite-embedding",
        "GET /health",
        "GET /v1/register/challenge",
        "POST /v1/register",
        "POST /api/v1/embeddings/granite-embedding/granite-embedding",
    ]


def test_covaslabs_turnstile_registration_flow(isolated_appdata, monkeypatch) -> None:
    opened_urls: list[str] = []
    monkeypatch.setattr(base_module.webbrowser, "open", lambda url: opened_urls.append(url) or True)
    monkeypatch.setattr(base_module.time, "sleep", lambda _: None)

    poll_count = [0]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "registration_method": "turnstile"})
        if request.url.path == "/v1/register/start":
            return httpx.Response(
                200,
                json={
                    "session_id": "sess-42",
                    "verify_url": f"{COVASLABS_API_URL}/v1/register/verify?session=sess-42",
                    "poll_secret": "poll-secret-xyz",
                    "poll_interval_ms": 500,
                    "expires_at": base_module.time.time() + 120,
                },
            )
        if request.url.path == "/v1/register/poll":
            assert request.url.params.get("session") == "sess-42"
            assert request.headers.get("X-Poll-Secret") == "poll-secret-xyz"
            poll_count[0] += 1
            if poll_count[0] == 1:
                return httpx.Response(202, json={"status": "pending"})
            return httpx.Response(
                200,
                json={"status": "ready", "token": "turnstile-jwt", "subject": "covas-next:x", "expires_at": base_module.time.time() + 86_400},
            )
        return httpx.Response(404)

    client = httpx.Client(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle))
    auth = CovasEdgeAuthClient(
        COVASLABS_API_URL,
        isolated_appdata / ".cache" / "covaslabs-auth.json",
        client=client,
    )
    assert auth.get_token() == "turnstile-jwt"
    assert opened_urls == [f"{COVASLABS_API_URL}/v1/register/verify?session=sess-42"]
    assert poll_count[0] == 2


def test_http_errors_surface_as_llm_error_and_missing_catalog_errors_cleanly(isolated_appdata) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "Host concurrency limit reached"})

    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._catalog._client = httpx.Client(transport=httpx.MockTransport(handle))

    with pytest.raises(ValueError, match="No TTS model available"):
        plugin.create_model("tts", {"endpoint": "http://127.0.0.1:8000"})

    tts = plugin.create_model("tts", {"endpoint": "http://127.0.0.1:8000", "tts_model": "phonon-tts/phonon-tts"})
    assert isinstance(tts, CovasPluginHostTTSModel)
    tts.client = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(handle))

    with pytest.raises(LLMError, match="Host concurrency limit reached"):
        list(tts.synthesize("hello", "default"))
