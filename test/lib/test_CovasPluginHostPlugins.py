import hashlib
import json
from pathlib import Path
import sys
from typing import Any

from covaslabs_client import AuthPrompt, has_leading_zero_bits
from covaslabs_client.client import DEFAULT_REFRESH_WINDOW_SEC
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
    COVASLABS_AUTH_METHODS,
    COVASLABS_PLUGIN_GUID,
    CovasLabsPlugin,
)
from plugins.CovasPluginHostBase import (
    CovasClientRunner,
    CovasPluginHostBasePlugin,
    CovasPluginHostEmbeddingModel,
    CovasPluginHostSTTModel,
    CovasPluginHostTTSModel,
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

    real_thread = base_module.threading.Thread

    class FakeThread:
        def __new__(cls, *, target, args=(), name="", **kwargs):
            if str(name).endswith("catalog"):
                instance = object.__new__(cls)
                instance._run = lambda: target(*args)
                workers.append(instance._run)
                return instance
            return real_thread(target=target, args=args, name=name, **kwargs)

        def start(self):
            pass

    monkeypatch.setattr(base_module.threading, "Timer", FakeTimer)
    monkeypatch.setattr(base_module.threading, "Thread", FakeThread)
    monkeypatch.setattr(base_module.time, "time", lambda: now[0])
    return now, timers, workers


@pytest.fixture
def manager(isolated_appdata, monkeypatch) -> PluginManager:
    import lib.PluginManager as manager_module

    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager_module, "save_config", lambda *args, **kwargs: None)
    return PluginManager({"plugin_settings": {}})  # type: ignore[arg-type]


def test_stable_defaults_exclude_beta_providers(manager) -> None:
    manager.load_default_plugins()
    manager.register_settings()

    for guid in (COVAS_PLUGIN_HOST_PLUGIN_GUID, COVASLABS_PLUGIN_GUID):
        assert guid not in manager.builtin_plugin_guids
        assert guid not in manager.plugin_list
        for kind in ("stt", "tts", "embedding"):
            assert manager.get_plugin_provider(guid, kind) is None


def test_explicitly_registered_beta_plugins_share_base_and_expose_providers(manager, isolated_appdata) -> None:
    for guid, name, plugin_type in (
        (COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin", CovasPluginHostPlugin),
        (COVASLABS_PLUGIN_GUID, "COVASLabs Plugin", CovasLabsPlugin),
    ):
        manager.builtin_plugin_guids.add(guid)
        manager.plugin_list[guid] = manager._initialize_plugin_settings(plugin_type(manifest(guid, name)))
    manager.register_settings()

    host_plugin = manager.plugin_list[COVAS_PLUGIN_HOST_PLUGIN_GUID]
    labs_plugin = manager.plugin_list[COVASLABS_PLUGIN_GUID]
    assert isinstance(host_plugin, CovasPluginHostBasePlugin)
    assert isinstance(labs_plugin, CovasPluginHostBasePlugin)
    assert host_plugin.settings_config is None
    assert labs_plugin.settings_config is None
    assert not (isolated_appdata / ".cache" / "covaslabs-auth.json").exists()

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
            field_types = [f["type"] for f in settings_fields(provider["settings_config"][0]["fields"])]
            assert "notification" not in field_types
            assert "button" not in field_types


def test_covaslabs_and_plugin_host_auth_and_endpoint_policies(isolated_appdata) -> None:
    assert COVASLABS_API_URL == "https://ai.covaslabs.com"

    labs = CovasLabsPlugin(manifest(COVASLABS_PLUGIN_GUID, "COVASLabs Plugin"))
    host = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))

    labs_keys = setting_keys(labs)
    assert "endpoint" not in labs_keys
    assert "api_key" not in labs_keys
    assert {"tts_model", "stt_model", "embedding_model"} <= labs_keys

    for plugin in (labs, host):
        for provider in plugin.model_providers or []:
            model_field = next(
                f for f in settings_fields(provider["settings_config"][0]["fields"])
                if f["key"].endswith("_model")
            )
            assert model_field["default_value"] == ""
            assert model_field["select_options"] == []

    # COVASLabs ignores stale endpoint overrides and uses fixed edge URL + edge auth methods.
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
    assert labs_tts.client_runner.auth_methods == COVASLABS_AUTH_METHODS

    # Self-hosted Plugin Host supports static JWT (`api_key`) AND open (`none`) auth via covaslabs-client.
    host_tts = host.create_model(
        "tts",
        {"endpoint": "http://10.0.0.5:8000/", "api_key": "my-jwt", "tts_model": "pocket-tts/pocket-tts"},
    )
    assert isinstance(host_tts, CovasPluginHostTTSModel)
    assert host_tts.base_url == "http://10.0.0.5:8000"
    assert host_tts.model_name == "pocket-tts/pocket-tts"
    assert host_tts.provider_name == "covas-plugin-host"
    assert host_tts.client_runner.api_key == "my-jwt"
    assert host_tts.client_runner.auth_methods == ("none",)

    host_anon = host.create_model("tts", {"tts_model": "phonon-tts/phonon-tts"})
    assert host_anon.base_url == COVAS_PLUGIN_HOST_DEFAULT_URL
    assert host_anon.client_runner.api_key is None
    assert host_anon.client_runner.auth_methods == ("none",)


def test_selecting_covaslabs_auto_registers_via_covaslabs_client_and_loads_catalog(
    isolated_appdata, fake_scheduler, monkeypatch
) -> None:
    import lib.PluginManager as manager_module

    now, _, workers = fake_scheduler
    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)

    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "registration_methods": ["pow"]})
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

    async_client = httpx.AsyncClient(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle))
    plugin = CovasLabsPlugin(manifest(COVASLABS_PLUGIN_GUID, "COVASLabs Plugin"))
    plugin._client_runner._http_client = async_client
    plugin._client_runner._clock = lambda: now[0]

    try:
        config: Any = {"tts_provider": "none", "plugin_settings": {}}
        manager = PluginManager(config)
        manager.plugin_list[COVASLABS_PLUGIN_GUID] = manager._initialize_plugin_settings(plugin)
        manager.register_settings()
        assert not workers and not calls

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

        calls.clear()
        config["tts_provider"] = "none"
        manager.on_settings_changed(config)
        config["tts_provider"] = f"plugin:{COVASLABS_PLUGIN_GUID}:tts"
        manager.on_settings_changed(config)
        assert not workers and not calls
    finally:
        plugin._client_runner.close()


def test_self_hosted_plugin_host_catalog_open_and_jwt_modes_via_covaslabs_client(
    isolated_appdata, fake_scheduler, monkeypatch
) -> None:
    import lib.PluginManager as manager_module

    _, _, workers = fake_scheduler
    monkeypatch.setattr(manager_module, "emit_message", lambda *args, **kwargs: None)

    seen_auth_headers: list[str | None] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/catalog"
        seen_auth_headers.append(request.headers.get("authorization"))
        return httpx.Response(200, json=sample_catalog())

    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._client_runner._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))

    try:
        # 1. Self-hosted with static JWT (`api_key`).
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
        assert seen_auth_headers == ["Bearer secret-jwt"]

        # Switching tts_model updates voice_settings_config immediately to Pocket's schema.
        config["plugin_settings"][COVAS_PLUGIN_HOST_PLUGIN_GUID]["tts_model"] = "pocket-tts/pocket-tts"
        manager.on_settings_changed(config)

        updated_tts = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
        assert updated_tts is not None
        assert {
            f["key"]
            for grid in updated_tts["voice_settings_config"]
            for f in settings_fields(grid["fields"])
        } == {"voice"}

        # 2. Self-hosted open host (`none` auth, no Authorization header, no /health call).
        seen_auth_headers.clear()
        config["plugin_settings"][COVAS_PLUGIN_HOST_PLUGIN_GUID]["endpoint"] = "http://127.0.0.1:8000"
        config["plugin_settings"][COVAS_PLUGIN_HOST_PLUGIN_GUID]["api_key"] = ""
        manager.on_settings_changed(config)
        assert len(workers) == 1
        workers.pop()()
        assert seen_auth_headers == [None]

        # Cache persisted and reloaded for same endpoint without network calls.
        reloaded = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
        reloaded._catalog.configure("http://127.0.0.1:8000")
        assert len(reloaded._catalog.providers) == 4
    finally:
        plugin._client_runner.close()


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
    plugin._client_runner._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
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

        fail[0] = False
        manager.on_settings_button(COVAS_PLUGIN_HOST_PLUGIN_GUID, "refresh_catalog")
        workers.pop()()
        recovered = manager.get_plugin_provider(COVAS_PLUGIN_HOST_PLUGIN_GUID, "tts")
        assert recovered is not None
        recovered_types = [f["type"] for f in settings_fields(recovered["settings_config"][0]["fields"])]
        assert "notification" not in recovered_types and "button" not in recovered_types
    finally:
        plugin._client_runner.close()


def test_tts_stt_embedding_models_use_covaslabs_client_and_filter_voice_settings(isolated_appdata) -> None:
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

    plugin._client_runner.reconfigure("https://host.example", api_key="tok-123")
    plugin._client_runner._http_client = httpx.AsyncClient(
        base_url="https://host.example",
        transport=httpx.MockTransport(handle),
    )

    try:
        tts = plugin.create_model(
            "tts",
            {"endpoint": "https://host.example", "api_key": "tok-123", "tts_model": "phonon-tts/phonon-tts"},
        )
        assert isinstance(tts, CovasPluginHostTTSModel)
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
        audio = sr.AudioData(b"\x00\x00" * 160, 16000, 2)
        assert stt.transcribe(audio) == "Request docking clearance."
        assert b"RIFF" in captured[-1]["body"]
        assert b"Elite Dangerous" in captured[-1]["body"]

        emb = plugin.create_model(
            "embedding",
            {"endpoint": "https://host.example", "api_key": "tok-123", "embedding_model": "granite-embedding/granite-embedding"},
        )
        assert isinstance(emb, CovasPluginHostEmbeddingModel)
        model_name, vec = emb.create_embedding("Sol system")
        assert model_name == "granite-embedding"
        assert vec == [0.25, -0.5]
        assert captured[-1]["payload"] == {"input": "Sol system"}
    finally:
        plugin._client_runner.close()


def test_covaslabs_pow_registration_silent_refresh_and_401_retry(isolated_appdata) -> None:
    now = [1_800_000_000.0]
    state_path = isolated_appdata / ".cache" / "covaslabs-auth.json"
    calls: list[str] = []
    valid_tokens = {"tok-v1"}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "registration_methods": ["pow"]})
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

    runner = CovasClientRunner(
        COVASLABS_API_URL,
        auth_methods=COVASLABS_AUTH_METHODS,
        state_file=state_path,
        http_client=httpx.AsyncClient(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle)),
        _clock=lambda: now[0],
    )
    try:
        assert not runner.has_valid_token()
        assert runner.ensure_token() == "tok-v1"
        assert state_path.exists()
        assert runner.has_valid_token()
        assert calls == ["GET /health", "GET /v1/register/challenge", "POST /v1/register"]

        calls.clear()
        assert runner.ensure_token() == "tok-v1"
        assert calls == []

        now[0] += 30 * 86_400 - (DEFAULT_REFRESH_WINDOW_SEC - 3600)
        assert runner.ensure_token() == "tok-v2"
        assert calls == ["POST /v1/token/refresh"]

        calls.clear()
        emb = CovasPluginHostEmbeddingModel(
            runner,
            "granite-embedding",
            "granite-embedding",
            provider_name="covaslabs",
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
    finally:
        runner.close()


def test_covaslabs_interactive_oauth_via_covaslabs_client(isolated_appdata) -> None:
    now = [1_800_000_000.0]
    opened_urls: list[str] = []
    prompts: list[AuthPrompt] = []
    poll_count = [0]

    async def fake_sleep(_seconds: float) -> None:
        return None

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "registration_methods": ["oauth"],
                    "oauth_configured": True,
                    "oauth_providers": [{"id": "frontier", "preset": "frontier", "label": "Frontier"}],
                },
            )
        if request.url.path == "/v1/register/oauth/start":
            return httpx.Response(
                200,
                json={
                    "session_id": "sess-42",
                    "verify_url": f"{COVASLABS_API_URL}/v1/register/verify?session=sess-42",
                    "poll_secret": "poll-secret-xyz",
                    "poll_interval_ms": 500,
                    "user_code": "ABCD-1234",
                    "provider": "frontier",
                    "expires_at": now[0] + 120,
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
                json={
                    "status": "ready",
                    "token": "oauth-jwt",
                    "subject": "covas-next:x",
                    "oauth_provider": "frontier",
                    "expires_at": now[0] + 86_400,
                },
            )
        return httpx.Response(404)

    runner = CovasClientRunner(
        COVASLABS_API_URL,
        auth_methods=COVASLABS_AUTH_METHODS,
        state_file=isolated_appdata / ".cache" / "covaslabs-auth.json",
        browser_opener=lambda url: opened_urls.append(url) or True,
        on_auth_prompt=lambda prompt: prompts.append(prompt),
        http_client=httpx.AsyncClient(base_url=COVASLABS_API_URL, transport=httpx.MockTransport(handle)),
        _clock=lambda: now[0],
        _sleep=fake_sleep,
    )
    try:
        assert runner.ensure_token() == "oauth-jwt"
        assert opened_urls == [f"{COVASLABS_API_URL}/v1/register/verify?session=sess-42"]
        assert len(prompts) == 1
        assert prompts[0].method == "oauth"
        assert prompts[0].user_code == "ABCD-1234"
        assert poll_count[0] == 2
    finally:
        runner.close()


def test_http_errors_surface_as_llm_error_and_missing_catalog_errors_cleanly(isolated_appdata) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "Host concurrency limit reached"})

    plugin = CovasPluginHostPlugin(manifest(COVAS_PLUGIN_HOST_PLUGIN_GUID, "COVAS Plugin Host Plugin"))
    plugin._client_runner._http_client = httpx.AsyncClient(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(handle),
    )
    try:
        with pytest.raises(ValueError, match="No TTS model available"):
            plugin.create_model("tts", {"endpoint": "http://127.0.0.1:8000"})

        tts = plugin.create_model("tts", {"endpoint": "http://127.0.0.1:8000", "tts_model": "phonon-tts/phonon-tts"})
        assert isinstance(tts, CovasPluginHostTTSModel)

        with pytest.raises(LLMError, match="Host concurrency limit reached"):
            list(tts.synthesize("hello", "default"))
    finally:
        plugin._client_runner.close()
