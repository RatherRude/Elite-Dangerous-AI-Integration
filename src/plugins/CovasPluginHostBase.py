"""Shared `covaslabs-client` bridge, catalog, models, and plugin base for COVAS Plugin Host & COVASLabs."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
from typing import Any, Awaitable, Callable, Iterable, Iterator, Literal, Mapping, Sequence, override
from urllib.parse import urlparse

from covaslabs_client import (
    AuthPrompt,
    CovasClient,
    CovasError,
    DEFAULT_AUTH_METHODS,
    FileTokenStore,
    MemoryTokenStore,
    Priority,
    TokenRecord,
    TokenStore,
)
import httpx
import speech_recognition as sr

from lib.Config import get_cn_appdata_path
from lib.Logger import log
from lib.Models import EmbeddingModel, LLMError, STTModel, TTSModel
from lib.PluginBase import PluginBase, PluginManifest
from lib.PluginSettingDefinitions import (
    PluginFile,
    SettingsElement,
    SettingsGrid,
    load_plugin_file,
    settings_fields,
)
from plugins.ProviderPluginHelpers import (
    notification,
    select_field,
    string_setting,
    text_field,
)


REFRESH_SECONDS = 6 * 60 * 60
RETRY_SECONDS = 15 * 60
DEFAULT_APP_NAME = "covas-next"
DEFAULT_APP_VERSION = "1.0.0"
SUPPORTED_KINDS: tuple[Literal["stt", "tts", "embedding"], ...] = ("stt", "tts", "embedding")
_DISPLAY_ONLY_FIELD_TYPES = frozenset({"paragraph", "notification", "error", "button"})
_SUPPORTED_FIELD_TYPES = frozenset({
    "paragraph",
    "notification",
    "text",
    "textarea",
    "json",
    "toggle",
    "number",
    "select",
    "search_select",
    "file",
    "button",
    "error",
})


def normalize_base_url(url: str, fallback: str = "") -> str:
    candidate = (url or "").strip() or (fallback or "").strip()
    candidate = candidate.rstrip("/")
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid endpoint URL: {url!r}")
    return candidate


def _atomic_write_json(path: Path, payload: dict[str, Any], *, chmod_0600: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}-", dir=str(path.parent))
    try:
        if chmod_0600:
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _sanitize_settings_elements(elements: Any) -> list[SettingsElement]:
    if not isinstance(elements, list):
        return []
    result: list[SettingsElement] = []
    for raw in elements:
        if not isinstance(raw, dict):
            continue
        field_type = raw.get("type")
        key = raw.get("key")
        if not isinstance(key, str) or not key:
            continue
        if field_type == "condition":
            condition = raw.get("condition")
            if not isinstance(condition, dict) or not isinstance(condition.get("key"), str):
                continue
            nested = _sanitize_settings_elements(raw.get("fields"))
            if not nested:
                continue
            result.append({
                "key": key,
                "type": "condition",
                "condition": deepcopy(condition),
                "fields": nested,
            })  # type: ignore[arg-type]
            continue
        if field_type not in _SUPPORTED_FIELD_TYPES:
            continue
        normalized = deepcopy(raw)
        normalized.setdefault("label", key)
        normalized.setdefault("readonly", field_type in {"paragraph", "notification", "error"})
        normalized.setdefault("placeholder", None)
        result.append(normalized)  # type: ignore[arg-type]
    return result


def sanitize_voice_settings_grids(grids: Any) -> list[SettingsGrid]:
    if not isinstance(grids, list):
        return []
    sanitized: list[SettingsGrid] = []
    for raw_grid in grids:
        if not isinstance(raw_grid, dict):
            continue
        key = raw_grid.get("key")
        if not isinstance(key, str) or not key:
            continue
        fields = _sanitize_settings_elements(raw_grid.get("fields"))
        if not fields:
            continue
        sanitized.append({
            "key": key,
            "label": str(raw_grid.get("label") or key),
            "fields": fields,
        })
    return sanitized


def extract_voice_field_rules(grids: list[SettingsGrid] | None) -> dict[str, dict[str, Any]] | None:
    if not grids:
        return None
    rules: dict[str, dict[str, Any]] = {}
    for grid in grids:
        for field in settings_fields(grid.get("fields", [])):
            field_type = field.get("type")
            key = field.get("key")
            if not isinstance(key, str) or not key or field_type in _DISPLAY_ONLY_FIELD_TYPES:
                continue
            valid_values: list[Any] = []
            if field_type == "select" and isinstance(field.get("select_options"), list):
                valid_values = [
                    option["value"]
                    for option in field["select_options"]
                    if isinstance(option, dict) and "value" in option and not option.get("disabled")
                ]
            rules[key] = {
                "type": field_type,
                "default_value": field.get("default_value"),
                "multi_select": bool(field.get("multi_select", False)),
                "allow_custom": bool(field.get("allow_custom") or field.get("custom_value_label")),
                "valid_values": valid_values,
                "api_format": str(field.get("api_format") or "object").strip().lower(),
                "field": deepcopy(dict(field)),
            }
    return rules or None


def serialize_voice_settings(
    settings: dict[str, Any],
    rules: dict[str, dict[str, Any]] | None,
) -> tuple[dict[str, Any], dict[str, PluginFile]]:
    """Filter merged character+plugin settings and serialize remote `file` settings."""
    if not isinstance(settings, dict):
        return {}, {}
    if rules is None:
        voice = settings.get("voice")
        if isinstance(voice, str) and voice.strip():
            return {"voice": voice.strip()}, {}
        return {}, {}

    filtered: dict[str, Any] = {}
    multipart_files: dict[str, PluginFile] = {}
    for key, rule in rules.items():
        if key not in settings or settings[key] is None:
            continue
        value = settings[key]
        if rule["type"] == "file":
            handle = load_plugin_file(value, rule["field"])
            if handle is None:
                continue
            api_format = rule["api_format"]
            if api_format == "base64":
                filtered[key] = handle.to_base64()
            elif api_format == "data_url":
                filtered[key] = handle.to_data_url()
            elif api_format == "multipart":
                multipart_files[key] = handle
            else:
                filtered[key] = handle.to_inline_object()
            continue
        if (
            rule["type"] == "select"
            and not rule["multi_select"]
            and not rule["allow_custom"]
            and rule["valid_values"]
            and value not in rule["valid_values"]
        ):
            default_value = rule["default_value"]
            if default_value in rule["valid_values"]:
                filtered[key] = default_value
            continue
        filtered[key] = value
    return filtered, multipart_files


def filter_voice_settings(
    settings: dict[str, Any],
    rules: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    """Filter merged character+plugin settings to only valid remote voice_settings keys."""
    filtered, _ = serialize_voice_settings(settings, rules)
    return filtered


class CovasClientRunner:
    """Lazy synchronous bridge over async `covaslabs_client.CovasClient`.

    Covers both self-hosted `covas-plugin-host` (`none` and static Bearer `api_key`
    modes) and hosted COVASLabs (`pow`, `turnstile`, `oauth`, `email` modes) while
    creating zero threads and touching zero state files until first use.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        auth_methods: Sequence[str] = DEFAULT_AUTH_METHODS,
        app_name: str = DEFAULT_APP_NAME,
        app_version: str = DEFAULT_APP_VERSION,
        state_file: Path | None = None,
        token_store: TokenStore | None = None,
        open_browser: bool = True,
        browser_opener: Callable[[str], Any] | None = None,
        on_auth_prompt: Callable[[AuthPrompt], Any] | None = None,
        timeout: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
        _clock: Callable[[], float] | None = None,
        _sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self.auth_methods = tuple(auth_methods)
        self.app_name = app_name
        self.app_version = app_version
        self.state_file = state_file
        self._token_store = token_store
        self._open_browser = open_browser
        self._browser_opener = browser_opener
        self._on_auth_prompt = on_auth_prompt or self._default_auth_prompt
        self._timeout = timeout
        self._http_client = http_client
        self._clock = _clock
        self._sleep = _sleep

        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._client: CovasClient | None = None

    @staticmethod
    def _default_auth_prompt(prompt: AuthPrompt) -> None:
        if prompt.user_code:
            log("info", f"COVASLabs {prompt.method} verification (code {prompt.user_code}): {prompt.verify_url}")
        else:
            log("info", f"COVASLabs {prompt.method} verification: {prompt.verify_url}")

    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.time()

    @property
    def _token_key(self) -> str:
        return f"{self.base_url}|{self.app_name.strip().lower()}"

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and self._loop.is_running():
                return self._loop
            loop = asyncio.new_event_loop()
            started = threading.Event()

            def _run_loop() -> None:
                asyncio.set_event_loop(loop)
                loop.call_soon(started.set)
                loop.run_forever()

            thread = threading.Thread(target=_run_loop, name="COVASLabs client loop", daemon=True)
            thread.start()
            started.wait()
            self._loop = loop
            self._loop_thread = thread
            return loop

    def _get_or_create_client(self) -> CovasClient:
        # Always invoked on the dedicated asyncio loop thread.
        if self._client is None:
            self._client = CovasClient(
                self.base_url,
                app=self.app_name,
                app_version=self.app_version,
                api_key=self.api_key,
                auth_methods=self.auth_methods,
                token_store=self._token_store,
                state_file=self.state_file if self._token_store is None else None,
                open_browser=self._open_browser,
                browser_opener=self._browser_opener,
                on_auth_prompt=self._on_auth_prompt,
                timeout=self._timeout,
                http_client=self._http_client,
                _clock=self._clock,
                _sleep=self._sleep,
            )
        return self._client

    def _run_async(self, coro: Awaitable[Any]) -> Any:
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result()

    def reconfigure(self, base_url: str, *, api_key: str | None = None) -> None:
        normalized = normalize_base_url(base_url)
        cleaned_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        if normalized == self.base_url and cleaned_key == self.api_key:
            return
        self.base_url = normalized
        self.api_key = cleaned_key
        with self._lock:
            loop = self._loop
        if loop is not None and loop.is_running() and self._client is not None:
            async def _close_old() -> None:
                if self._client is not None:
                    await self._client.aclose()
                    self._client = None

            try:
                asyncio.run_coroutine_threadsafe(_close_old(), loop).result(timeout=5.0)
            except Exception:
                self._client = None

    def has_valid_token(self) -> bool:
        if self.api_key is not None:
            return True
        normalized_methods = [m.strip().lower() for m in self.auth_methods if isinstance(m, str) and m.strip()]
        if normalized_methods == ["none"]:
            return True
        if self._client is not None:
            return self._client.is_authenticated
        if self._token_store is not None:
            rec = self._token_store.get_token(self._token_key)
            return rec is not None and not rec.is_expired(self._now())
        if self.state_file is None or not self.state_file.exists():
            return False
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(raw, dict):
            return False
        tokens = raw.get("tokens")
        if not isinstance(tokens, dict):
            return False
        entry = tokens.get(self._token_key)
        if not isinstance(entry, dict):
            return False
        record = TokenRecord.from_dict(entry)
        return record is not None and not record.is_expired(self._now())

    def ensure_token(self) -> str | None:
        async def _op() -> str | None:
            return await self._get_or_create_client().ensure_token()

        return self._run_async(_op())

    def reset_auth(self) -> None:
        if self._client is not None:
            async def _clear() -> None:
                if self._client is not None:
                    self._client.clear_token()

            self._run_async(_clear())
            return
        if self._token_store is not None:
            self._token_store.delete_token(self._token_key)
            return
        if self.state_file is not None and self.state_file.exists():
            FileTokenStore(self.state_file).delete_token(self._token_key)

    def catalog(self) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            return await self._get_or_create_client().catalog()

        return self._run_async(_op())

    def stt(
        self,
        audio_bytes: bytes,
        *,
        plugin: str,
        model: str,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        language: str | None = None,
        extra_fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            return await self._get_or_create_client().stt(
                audio_bytes,
                plugin=plugin,
                model=model,
                filename=filename,
                content_type=content_type,
                language=language,
                extra_fields=extra_fields,
            )

        return self._run_async(_op())

    def embeddings(self, input_text: str, *, plugin: str, model: str) -> dict[str, Any]:
        async def _op() -> dict[str, Any]:
            return await self._get_or_create_client().embeddings(
                input_text,
                plugin=plugin,
                model=model,
            )

        return self._run_async(_op())

    def iter_tts_stream(
        self,
        text: str,
        *,
        plugin: str,
        model: str,
        voice_settings: dict[str, Any] | None = None,
        response_format: str = "pcm",
        speed: float | None = None,
        priority: Priority = "realtime",
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
        chunk_size: int = 1024,
    ) -> Iterator[bytes]:
        loop = self._ensure_loop()
        chunk_queue: queue.Queue[tuple[Literal["chunk", "done", "error"], Any]] = queue.Queue(maxsize=8)
        cancel_event = threading.Event()

        def _put_item(item: tuple[Literal["chunk", "done", "error"], Any]) -> bool:
            while not cancel_event.is_set():
                try:
                    chunk_queue.put(item, timeout=0.05)
                    return True
                except queue.Full:
                    continue
            return False

        async def _produce() -> None:
            try:
                client = self._get_or_create_client()
                async with client.tts_stream(
                    text,
                    plugin=plugin,
                    model=model,
                    voice=None,
                    voice_settings=voice_settings,
                    response_format=response_format,
                    speed=speed,
                    priority=priority,
                    files=files,
                ) as stream:
                    async for chunk in stream.iter_bytes(chunk_size=chunk_size):
                        if cancel_event.is_set():
                            break
                        if chunk and not _put_item(("chunk", chunk)):
                            break
                if not cancel_event.is_set():
                    _put_item(("done", None))
            except asyncio.CancelledError:
                pass
            except BaseException as exc:
                if not cancel_event.is_set():
                    _put_item(("error", exc))

        future = asyncio.run_coroutine_threadsafe(_produce(), loop)
        try:
            while True:
                kind, payload = chunk_queue.get()
                if kind == "chunk":
                    yield payload
                elif kind == "done":
                    return
                else:
                    raise payload
        finally:
            cancel_event.set()
            if not future.done():
                future.cancel()
            try:
                future.result(timeout=2.0)
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            loop = self._loop
            thread = self._loop_thread
            self._loop = None
            self._loop_thread = None
        if loop is not None and loop.is_running():
            async def _shutdown() -> None:
                if self._client is not None:
                    await self._client.aclose()
                    self._client = None

            try:
                asyncio.run_coroutine_threadsafe(_shutdown(), loop).result(timeout=5.0)
            except Exception:
                pass
            loop.call_soon_threadsafe(loop.stop)
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)
            loop.close()


def validate_catalog_payload(payload: Any) -> tuple[dict[str, str], list[dict[str, Any]]]:
    if not isinstance(payload, dict):
        raise ValueError("Catalog response must be a JSON object")
    raw_providers = payload.get("providers")
    if not isinstance(raw_providers, list):
        raise ValueError("Catalog response missing 'providers' list")
    providers: list[dict[str, Any]] = []
    for entry in raw_providers:
        if not isinstance(entry, dict):
            raise ValueError("Catalog provider entry must be a JSON object")
        provider_id = entry.get("id")
        plugin = entry.get("plugin")
        model = entry.get("model")
        kind = entry.get("kind")
        if (
            not isinstance(provider_id, str)
            or not provider_id
            or not isinstance(plugin, str)
            or not plugin
            or not isinstance(model, str)
            or not model
            or kind not in SUPPORTED_KINDS
        ):
            raise ValueError(f"Invalid catalog provider entry: {entry!r}")
        normalized = deepcopy(entry)
        normalized["label"] = str(entry.get("label") or provider_id)
        if kind == "tts" and "voice_settings_config" in entry:
            normalized["voice_settings_config"] = sanitize_voice_settings_grids(
                entry.get("voice_settings_config")
            )
        providers.append(normalized)
    raw_defaults = payload.get("defaults")
    defaults: dict[str, str] = {}
    if isinstance(raw_defaults, dict):
        for kind in SUPPORTED_KINDS:
            value = raw_defaults.get(kind)
            if isinstance(value, str) and value.strip():
                defaults[kind] = value.strip()
    return defaults, providers


class CovasPluginHostCatalog:
    """Persistent remote /api/v1/catalog cache with lazy background refreshes via CovasClient."""

    def __init__(
        self,
        path: Path,
        endpoint: str,
        client_runner: CovasClientRunner,
        changed: Callable[[], None],
        *,
        name: str = "COVAS Plugin Host",
    ):
        self.path = path
        self.changed = changed
        self.name = name
        self.client_runner = client_runner
        self.lock = threading.RLock()
        self.ready = threading.Event()
        self.endpoint = normalize_base_url(endpoint)
        self.auth_fingerprint = ""
        self.defaults: dict[str, str] = {}
        self.providers: list[dict[str, Any]] = []
        self.updated_at = 0.0
        self.retry_at = 0.0
        self.error = ""
        self.active = False
        self.refreshing = False
        self.timer: threading.Timer | None = None
        self._load_cache_unlocked()

    def _load_cache_unlocked(self) -> None:
        try:
            cache = json.loads(self.path.read_text(encoding="utf-8"))
            timestamp = float(cache["updated_at"])
            cached_endpoint = str(cache.get("endpoint") or "").rstrip("/")
            if (
                cache.get("version") != 1
                or not math.isfinite(timestamp)
                or not 0 < timestamp <= time.time()
            ):
                raise ValueError("Invalid cache timestamp or version")
            if cached_endpoint != self.endpoint:
                return
            self.defaults, self.providers = validate_catalog_payload({
                "defaults": cache.get("defaults", {}),
                "providers": cache.get("providers", []),
            })
            self.updated_at = timestamp
            self.ready.set()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.error = "Saved catalog could not be loaded."

    def snapshot(self) -> tuple[dict[str, str], list[dict[str, Any]], float, bool, str, bool, float]:
        with self.lock:
            return (
                deepcopy(self.defaults),
                deepcopy(self.providers),
                self.updated_at,
                self.refreshing,
                self.error,
                self.active,
                self._due(),
            )

    def _due(self) -> float:
        return max(self.updated_at + REFRESH_SECONDS, self.retry_at)

    def configure(
        self,
        endpoint: str,
        *,
        api_key: str | None = None,
        auth_fingerprint: str = "",
    ) -> bool:
        """Update endpoint/auth credentials. Returns True if cached catalog changed."""
        normalized = normalize_base_url(endpoint)
        trigger_refresh = False
        changed = False
        self.client_runner.reconfigure(normalized, api_key=api_key)
        with self.lock:
            endpoint_changed = normalized != self.endpoint
            auth_changed = auth_fingerprint != self.auth_fingerprint
            if endpoint_changed:
                self.endpoint = normalized
                self.defaults = {}
                self.providers = []
                self.updated_at = 0.0
                self.retry_at = 0.0
                self.error = ""
                self.ready.clear()
                self._load_cache_unlocked()
                changed = True
                if self.active:
                    trigger_refresh = True
            if auth_changed:
                self.auth_fingerprint = auth_fingerprint
                if self.error:
                    self.retry_at = 0.0
                    self.error = ""
                    changed = True
                if self.active and not self.providers:
                    trigger_refresh = True
            if changed or trigger_refresh:
                self._schedule()
        if changed:
            self.changed()
        if trigger_refresh:
            self.refresh(automatic=True)
        return changed

    def _is_up_to_date_unlocked(self) -> bool:
        return bool(self.providers) and self.updated_at > 0 and (time.time() - self.updated_at) < REFRESH_SECONDS

    def set_active(self, active: bool) -> None:
        trigger_refresh = False
        with self.lock:
            if self.active == active:
                return
            self.active = active
            if active:
                if not self.client_runner.has_valid_token() or not self._is_up_to_date_unlocked():
                    self.retry_at = 0.0
                    trigger_refresh = True
            if not trigger_refresh:
                self._schedule()
        if trigger_refresh:
            self.refresh(automatic=True)

    def _schedule(self) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.active and not self.refreshing:
            self.timer = threading.Timer(max(0.0, self._due() - time.time()), self._automatic_refresh)
            self.timer.daemon = True
            self.timer.start()

    def _automatic_refresh(self) -> None:
        self.refresh(automatic=True)

    def _fetch_catalog(self) -> tuple[dict[str, str], list[dict[str, Any]]]:
        return validate_catalog_payload(self.client_runner.catalog())

    def refresh(self, *, automatic: bool = False) -> None:
        with self.lock:
            if self.refreshing or (automatic and not self.active):
                return
            self.refreshing = True
            if not self.providers:
                self.ready.clear()
            if self.timer:
                self.timer.cancel()
                self.timer = None
            target_endpoint = self.endpoint
        threading.Thread(
            target=self._refresh,
            args=(target_endpoint, not automatic),
            name=f"{self.name} catalog",
            daemon=True,
        ).start()

    def refresh_sync(self) -> bool:
        """Best-effort synchronous refresh used only when create_model needs defaults."""
        with self.lock:
            target_endpoint = self.endpoint
        try:
            defaults, providers = self._fetch_catalog()
            self._persist_and_apply(target_endpoint, defaults, providers, time.time())
            self.changed()
            return True
        except Exception:
            return False

    def _persist_and_apply(
        self,
        target_endpoint: str,
        defaults: dict[str, str],
        providers: list[dict[str, Any]],
        timestamp: float,
    ) -> None:
        _atomic_write_json(
            self.path,
            {
                "version": 1,
                "endpoint": target_endpoint,
                "updated_at": timestamp,
                "defaults": defaults,
                "providers": providers,
            },
        )
        with self.lock:
            if self.endpoint != target_endpoint:
                return
            self.defaults = defaults
            self.providers = providers
            self.updated_at = timestamp
            self.retry_at = 0.0
            self.error = ""

    def _refresh(self, target_endpoint: str, force_fetch: bool = False) -> None:
        changed = False
        try:
            if not self.client_runner.has_valid_token():
                self.client_runner.ensure_token()
            if not force_fetch and self._is_up_to_date_unlocked() and self.endpoint == target_endpoint:
                with self.lock:
                    if self.error:
                        self.error = ""
                        changed = True
            else:
                defaults, providers = self._fetch_catalog()
                self._persist_and_apply(target_endpoint, defaults, providers, time.time())
                changed = True
        except Exception as exc:
            with self.lock:
                if self.endpoint == target_endpoint:
                    self.error = f"Could not load {self.name} catalog ({exc})."
                    self.retry_at = time.time() + RETRY_SECONDS
                    changed = True
        finally:
            with self.lock:
                self.refreshing = False
                self.ready.set()
                self._schedule()
            if changed:
                self.changed()

    def providers_for_kind(self, kind: str) -> list[dict[str, Any]]:
        with self.lock:
            return [deepcopy(entry) for entry in self.providers if entry.get("kind") == kind]

    def find_provider(self, kind: str, model_ref: str | None) -> dict[str, Any] | None:
        with self.lock:
            candidates = [entry for entry in self.providers if entry.get("kind") == kind]
            if not candidates:
                return None
            ref = (model_ref or "").strip()
            if not ref:
                default_id = self.defaults.get(kind)
                if default_id:
                    exact = next((entry for entry in candidates if entry["id"] == default_id), None)
                    if exact is not None:
                        return deepcopy(exact)
                return deepcopy(candidates[0])
            exact = next((entry for entry in candidates if entry["id"] == ref), None)
            if exact is not None:
                return deepcopy(exact)
            bare_matches = [entry for entry in candidates if entry["model"] == ref]
            if len(bare_matches) == 1:
                return deepcopy(bare_matches[0])
            return None


def _parse_canonical_model_ref(
    model_ref: str,
    catalog_entry: dict[str, Any] | None,
) -> tuple[str, str]:
    if catalog_entry is not None:
        return str(catalog_entry["plugin"]), str(catalog_entry["model"])
    cleaned = model_ref.strip()
    if not cleaned:
        raise ValueError("Model reference is empty")
    if "/" in cleaned:
        plugin_slug, model_id = cleaned.split("/", 1)
        plugin_slug = plugin_slug.strip()
        model_id = model_id.strip()
        if plugin_slug and model_id:
            return plugin_slug, model_id
        raise ValueError(f"Invalid plugin/model ID: {model_ref!r}")
    return cleaned, cleaned


class CovasPluginHostTTSModel(TTSModel):
    def __init__(
        self,
        client_runner: CovasClientRunner,
        plugin_slug: str,
        remote_model_id: str,
        *,
        provider_name: str,
        speed: float = 1.0,
        voice_settings_config: list[SettingsGrid] | None = None,
        priority: Priority = "realtime",
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.client_runner = client_runner
        self.base_url = client_runner.base_url
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id
        self.speed = float(speed)
        self.priority: Priority = priority
        self.voice_field_rules = extract_voice_field_rules(voice_settings_config)

    def _clamped_speed(self) -> float:
        try:
            value = float(self.speed)
        except (TypeError, ValueError):
            value = 1.0
        if not math.isfinite(value):
            value = 1.0
        return max(0.25, min(4.0, value))

    @override
    def synthesize(self, text: str, voice: str) -> Iterable[bytes]:
        yield from self.synthesize_with_settings(text, {"voice": voice})

    @override
    def synthesize_with_settings(self, text: str, settings: dict[str, Any]) -> Iterable[bytes]:
        try:
            filtered_voice, multipart_files = serialize_voice_settings(settings, self.voice_field_rules)
        except Exception as exc:
            raise LLMError(f"TTS {self.provider_name} invalid voice settings: {exc}", exc) from exc

        upload_files = (
            {
                key: (
                    handle.name,
                    handle.read_bytes(),
                    handle.mime_type or "application/octet-stream",
                )
                for key, handle in multipart_files.items()
            }
            if multipart_files
            else None
        )
        try:
            yield from self.client_runner.iter_tts_stream(
                text,
                plugin=self.plugin_slug,
                model=self.remote_model_id,
                voice_settings=filtered_voice or None,
                response_format="pcm",
                speed=self._clamped_speed(),
                priority=self.priority,
                files=upload_files,
            )
        except LLMError:
            raise
        except CovasError as exc:
            raise LLMError(f"TTS {self.provider_name} error: {exc}", exc) from exc
        except Exception as exc:
            raise LLMError(f"TTS {self.provider_name} error: {exc}", exc) from exc


class CovasPluginHostSTTModel(STTModel):
    def __init__(
        self,
        client_runner: CovasClientRunner,
        plugin_slug: str,
        remote_model_id: str,
        *,
        provider_name: str,
        language: str | None = None,
        prompt: str | None = None,
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.client_runner = client_runner
        self.base_url = client_runner.base_url
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id
        self.language = (language or "").strip() or None
        self.prompt = (prompt or "").strip() or None

    @override
    def transcribe(self, audio: sr.AudioData) -> str:
        wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
        extra_fields = {"prompt": self.prompt} if self.prompt else None
        try:
            payload = self.client_runner.stt(
                wav_bytes,
                plugin=self.plugin_slug,
                model=self.remote_model_id,
                filename="audio.wav",
                content_type="audio/wav",
                language=self.language,
                extra_fields=extra_fields,
            )
            text = payload.get("text") if isinstance(payload, dict) else None
            return str(text) if isinstance(text, str) else ""
        except LLMError:
            raise
        except CovasError as exc:
            raise LLMError(f"STT {self.provider_name} error: {exc}", exc) from exc
        except Exception as exc:
            raise LLMError(f"STT {self.provider_name} error: {exc}", exc) from exc


class CovasPluginHostEmbeddingModel(EmbeddingModel):
    def __init__(
        self,
        client_runner: CovasClientRunner,
        plugin_slug: str,
        remote_model_id: str,
        *,
        provider_name: str,
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.client_runner = client_runner
        self.base_url = client_runner.base_url
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id

    @override
    def create_embedding(self, input_text: str) -> tuple[str, list[float]]:
        try:
            payload = self.client_runner.embeddings(
                input_text,
                plugin=self.plugin_slug,
                model=self.remote_model_id,
            )
            embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
            if not isinstance(embeddings, list) or not embeddings or not isinstance(embeddings[0], list):
                raise LLMError(f"Embedding {self.provider_name} returned malformed embeddings payload")
            resolved_model = str(payload.get("model") or payload.get("provider") or self.model_name)
            return resolved_model, [float(v) for v in embeddings[0]]
        except LLMError:
            raise
        except CovasError as exc:
            raise LLMError(f"Embedding {self.provider_name} error: {exc}", exc) from exc
        except Exception as exc:
            raise LLMError(f"Embedding {self.provider_name} error: {exc}", exc) from exc


class CovasPluginHostBasePlugin(PluginBase):
    """Shared built-in plugin base for self-hosted COVAS Plugin Host and hosted COVASLabs."""

    provider_label: str = "COVAS Plugin Host"
    provider_name: str = "covas-plugin-host"
    default_endpoint: str = "http://127.0.0.1:8000"
    configurable_endpoint: bool = True
    configurable_api_key: bool = True
    catalog_cache_filename: str = "covas-plugin-host-catalog.json"

    @override
    def __init__(self, plugin_manifest: PluginManifest):
        super().__init__(plugin_manifest)
        self._client_runner = self._create_client_runner()
        self._catalog = CovasPluginHostCatalog(
            Path(get_cn_appdata_path()) / ".cache" / self.catalog_cache_filename,
            self.default_endpoint,
            self._client_runner,
            self._sync_ui_from_catalog,
            name=self.provider_label,
        )
        self._rebuild_metadata()

    def _create_client_runner(self) -> CovasClientRunner:
        return CovasClientRunner(
            self.default_endpoint,
            auth_methods=("none",),
            token_store=MemoryTokenStore(),
        )

    def _client_runner_for_model(self, endpoint: str, settings: dict[str, Any]) -> CovasClientRunner:
        if not self.configurable_endpoint and not self.configurable_api_key:
            return self._client_runner
        api_key = self._resolve_api_key(settings)
        if endpoint == self._client_runner.base_url and api_key == self._client_runner.api_key:
            return self._client_runner
        return CovasClientRunner(
            endpoint,
            api_key=api_key,
            auth_methods=("none",),
            token_store=MemoryTokenStore(),
        )

    def _resolve_api_key(self, settings: dict[str, Any] | None = None) -> str | None:
        if not self.configurable_api_key:
            return None
        source = settings if settings is not None else self.settings
        raw = str(source.get("api_key") or "").strip() if isinstance(source, dict) else ""
        return raw or None

    def _auth_fingerprint(self) -> str:
        raw_key = self._resolve_api_key(self.settings)
        if not raw_key:
            return ""
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]

    def _resolve_endpoint(self, settings: dict[str, Any] | None = None) -> str:
        if not self.configurable_endpoint:
            return normalize_base_url(self.default_endpoint)
        source = settings if settings is not None else self.settings
        raw = str(source.get("endpoint") or "").strip() if isinstance(source, dict) else ""
        return normalize_base_url(raw or self.default_endpoint, self.default_endpoint)

    def _connection_fields(self) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        if self.configurable_endpoint:
            fields.append(text_field("endpoint", "Plugin Host URL", self.default_endpoint))
        if self.configurable_api_key:
            fields.append(text_field("api_key", "API Key / JWT (optional)", "", hidden=True))
        return fields

    def _error_fields(self, kind: str, error: str) -> list[dict[str, Any]]:
        if not error:
            return []
        return [
            notification(error, f"{kind}_catalog_error", level="warning"),
            {
                "key": "refresh_catalog",
                "label": "Retry",
                "type": "button",
                "readonly": False,
                "placeholder": None,
            },
        ]

    def _model_select_field(
        self,
        kind: Literal["stt", "tts", "embedding"],
        defaults: dict[str, str],
        providers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        key = f"{kind}_model"
        kind_providers = [entry for entry in providers if entry.get("kind") == kind]
        default_value = (
            defaults.get(kind)
            or (kind_providers[0]["id"] if kind_providers else "")
        )
        options: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in kind_providers:
            canonical_id = str(entry["id"])
            raw_label = str(entry.get("label") or canonical_id)
            label = raw_label if raw_label == canonical_id else f"{raw_label} ({canonical_id})"
            options.append({
                "key": canonical_id,
                "label": label,
                "value": canonical_id,
                "disabled": False,
            })
            seen.add(canonical_id)
        for fallback_id in (default_value, self.settings.get(key) if isinstance(self.settings, dict) else None):
            if isinstance(fallback_id, str) and fallback_id.strip() and fallback_id.strip() not in seen:
                cleaned = fallback_id.strip()
                options.append({
                    "key": cleaned,
                    "label": cleaned,
                    "value": cleaned,
                    "disabled": False,
                })
                seen.add(cleaned)
        field = select_field(key, "Model", default_value, [])
        field["select_options"] = options
        field["custom_value_label"] = "Custom plugin/model ID"
        return field

    def _active_tts_catalog_entry(self) -> dict[str, Any] | None:
        configured = (
            str(self.settings.get("tts_model") or "").strip()
            if isinstance(self.settings, dict)
            else ""
        )
        return self._catalog.find_provider("tts", configured or None)

    def _tts_voice_settings_config(self) -> tuple[list[SettingsGrid], bool]:
        entry = self._active_tts_catalog_entry()
        if entry is not None:
            grids = sanitize_voice_settings_grids(entry.get("voice_settings_config"))
            handles_presentation = bool(entry.get("handles_speech_presentation", False))
            if grids or handles_presentation:
                return grids, handles_presentation
        return [
            {
                "key": "voice",
                "label": f"{self.provider_label} Voice",
                "fields": [text_field("voice", "Voice", "default")],  # type: ignore[list-item]
            }
        ], False

    def _rebuild_metadata(self) -> None:
        defaults, providers, _, _, error, _, _ = self._catalog.snapshot()
        voice_grids, handles_presentation = self._tts_voice_settings_config()

        stt_fields: list[dict[str, Any]] = [
            *self._connection_fields(),
            self._model_select_field("stt", defaults, providers),
            text_field("stt_language", "Language (optional)", ""),
            text_field("stt_prompt", "Prompt (optional)", ""),
            *self._error_fields("stt", error),
        ]
        tts_fields: list[dict[str, Any]] = [
            *self._connection_fields(),
            self._model_select_field("tts", defaults, providers),
            *self._error_fields("tts", error),
        ]
        embedding_fields: list[dict[str, Any]] = [
            *self._connection_fields(),
            self._model_select_field("embedding", defaults, providers),
            *self._error_fields("embedding", error),
        ]

        tts_provider: dict[str, Any] = {
            "kind": "tts",
            "id": "tts",
            "label": self.provider_label,
            "slots": ["tts"],
            "settings_config": [{"key": "tts", "label": f"{self.provider_label} Text-to-Speech", "fields": tts_fields}],
            "voice_settings_config": voice_grids,
        }
        if handles_presentation:
            tts_provider["handles_speech_presentation"] = True

        self.model_providers = [
            {
                "kind": "stt",
                "id": "stt",
                "label": self.provider_label,
                "slots": ["stt"],
                "settings_config": [{"key": "stt", "label": f"{self.provider_label} Speech-to-Text", "fields": stt_fields}],
            },
            tts_provider,
            {
                "kind": "embedding",
                "id": "embedding",
                "label": self.provider_label,
                "slots": ["embedding"],
                "settings_config": [{"key": "embedding", "label": f"{self.provider_label} Embeddings", "fields": embedding_fields}],
            },
        ]  # type: ignore[assignment]

    def _sync_ui_from_catalog(self) -> None:
        self._rebuild_metadata()
        self.notify_settings_updated()

    @override
    def on_settings_changed(self) -> None:
        try:
            endpoint = self._resolve_endpoint(self.settings)
        except ValueError:
            endpoint = normalize_base_url(self.default_endpoint)
        is_active = bool(self.active_model_providers)
        self._catalog.configure(
            endpoint,
            api_key=self._resolve_api_key(self.settings),
            auth_fingerprint=self._auth_fingerprint(),
        )
        self._catalog.set_active(is_active)
        self._rebuild_metadata()

    @override
    def on_settings_button(self, key: str) -> None:
        if key == "refresh_catalog":
            try:
                endpoint = self._resolve_endpoint(self.settings)
                self._catalog.configure(
                    endpoint,
                    api_key=self._resolve_api_key(self.settings),
                    auth_fingerprint=self._auth_fingerprint(),
                )
            except ValueError as exc:
                log("warning", f"{self.provider_label}: {exc}")
                return
            self._catalog.refresh()

    def _resolve_model_target(
        self,
        kind: Literal["stt", "tts", "embedding"],
        settings: dict[str, Any],
        endpoint: str,
    ) -> tuple[str, str, dict[str, Any] | None]:
        configured = string_setting(settings, f"{kind}_model", "").strip()
        catalog_matches = self._catalog.endpoint == endpoint
        entry = (
            (self._catalog.find_provider(kind, configured) if configured else self._catalog.find_provider(kind, None))
            if catalog_matches
            else None
        )

        if not configured and entry is None and catalog_matches and self._catalog.refresh_sync():
            entry = self._catalog.find_provider(kind, None)

        if entry is not None:
            return str(entry["plugin"]), str(entry["model"]), entry

        if not configured:
            raise ValueError(
                f"No {kind.upper()} model available for {self.provider_label}. "
                "Wait for the catalog to load or enter a plugin/model ID."
            )
        plugin_slug, model_id = _parse_canonical_model_ref(configured, None)
        return plugin_slug, model_id, None

    @override
    def create_model(self, provider_id: str, settings: dict[str, Any]):
        if provider_id not in SUPPORTED_KINDS:
            raise ValueError(f"Unknown {self.provider_label} model provider: {provider_id}")
        endpoint = self._resolve_endpoint(settings)
        runner = self._client_runner_for_model(endpoint, settings)
        plugin_slug, remote_model_id, catalog_entry = self._resolve_model_target(
            provider_id, settings, endpoint
        )

        if provider_id == "tts":
            voice_grids = (
                sanitize_voice_settings_grids(catalog_entry.get("voice_settings_config"))
                if catalog_entry is not None
                else None
            )
            return CovasPluginHostTTSModel(
                runner,
                plugin_slug,
                remote_model_id,
                provider_name=self.provider_name,
                voice_settings_config=voice_grids,
            )
        if provider_id == "stt":
            return CovasPluginHostSTTModel(
                runner,
                plugin_slug,
                remote_model_id,
                provider_name=self.provider_name,
                language=str(settings.get("stt_language") or "") or None,
                prompt=str(settings.get("stt_prompt") or "") or None,
            )
        return CovasPluginHostEmbeddingModel(
            runner,
            plugin_slug,
            remote_model_id,
            provider_name=self.provider_name,
        )
