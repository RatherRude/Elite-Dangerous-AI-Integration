"""Shared client, auth, catalog, model, and plugin base for COVAS Plugin Host & COVASLabs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Literal, override
from urllib.parse import quote, urlparse
import uuid
import webbrowser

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
REFRESH_WINDOW_SEC = 3 * 86_400  # silently refresh edge JWT when <3 days remain
MAX_POW_BITS = 24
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


def has_leading_zero_bits(digest: bytes, bits: int) -> bool:
    if bits <= 0:
        return True
    full_bytes, rem_bits = divmod(bits, 8)
    for idx in range(full_bytes):
        if digest[idx] != 0:
            return False
    if rem_bits > 0:
        mask = (0xFF << (8 - rem_bits)) & 0xFF
        if (digest[full_bytes] & mask) != 0:
            return False
    return True


def solve_pow(
    challenge: str,
    install_id: str,
    difficulty_bits: int,
    expires_at: float | None = None,
) -> tuple[int, float]:
    """Find integer nonce such that SHA-256(f'{challenge}:{install_id}:{nonce}') has N leading zero bits."""
    if difficulty_bits < 0 or difficulty_bits > MAX_POW_BITS:
        raise RuntimeError(
            f"Refusing unexpected PoW difficulty_bits={difficulty_bits} (max {MAX_POW_BITS})"
        )
    started_at = time.perf_counter()
    prefix = f"{challenge}:{install_id}:".encode("utf-8")
    nonce = 0
    while True:
        if expires_at is not None and (nonce & 0x3FFF) == 0 and time.time() >= expires_at:
            raise RuntimeError("PoW challenge expired before a valid nonce was found")
        digest = hashlib.sha256(prefix + str(nonce).encode("ascii")).digest()
        if has_leading_zero_bits(digest, difficulty_bits):
            return nonce, (time.perf_counter() - started_at) * 1000.0
        nonce += 1


def _extract_http_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            if isinstance(payload.get("detail"), str):
                return payload["detail"]
            error = payload.get("error")
            if isinstance(error, dict) and isinstance(error.get("message"), str):
                return error["message"]
            if isinstance(error, str):
                return error
        return json.dumps(payload)
    except Exception:
        return response.text or response.reason_phrase or f"HTTP {response.status_code}"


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


class TokenProvider(ABC):
    """Supplies authentication headers for a COVAS Plugin Host or COVASLabs endpoint."""

    supports_refresh: bool = False

    def __init__(self, *, app_name: str = DEFAULT_APP_NAME, app_version: str = DEFAULT_APP_VERSION):
        self.app_name = app_name
        self.app_version = app_version

    @abstractmethod
    def get_token(self, *, force_refresh: bool = False) -> str | None:
        pass

    def get_headers(self, *, priority: str = "realtime", force_refresh: bool = False) -> dict[str, str]:
        headers = {
            "User-Agent": f"{self.app_name}/{self.app_version}",
            "X-Priority": priority,
        }
        token = self.get_token(force_refresh=force_refresh)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def has_valid_token(self) -> bool:
        return True

    def reset_auth(self) -> None:
        pass


class StaticBearerTokenProvider(TokenProvider):
    """Static user-configured Bearer token for self-hosted covas-plugin-host instances."""

    supports_refresh = False

    def __init__(
        self,
        token_getter: Callable[[], str | None],
        *,
        app_name: str = DEFAULT_APP_NAME,
        app_version: str = DEFAULT_APP_VERSION,
    ):
        super().__init__(app_name=app_name, app_version=app_version)
        self._token_getter = token_getter

    @override
    def get_token(self, *, force_refresh: bool = False) -> str | None:
        token = self._token_getter()
        if not isinstance(token, str):
            return None
        cleaned = token.strip()
        return cleaned or None


class CovasEdgeAuthClient(TokenProvider):
    """Zero-login per-install auth client for COVASLabs edge router (PoW, Turnstile, silent refresh)."""

    supports_refresh = True

    def __init__(
        self,
        base_url: str,
        state_path: Path,
        *,
        app_name: str = DEFAULT_APP_NAME,
        app_version: str = DEFAULT_APP_VERSION,
        auth_method: Literal["auto", "pow", "turnstile"] = "auto",
        open_browser: bool = True,
        client: httpx.Client | None = None,
    ):
        super().__init__(app_name=app_name, app_version=app_version)
        self.base_url = normalize_base_url(base_url)
        self.state_path = state_path
        self.auth_method = auth_method
        self.open_browser = open_browser
        self._client = client
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None

    def _http_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        return httpx.Client(timeout=30.0)

    def _cache_key(self) -> str:
        return f"{self.base_url}|{self.app_name}"

    def _load_state_unlocked(self, *, create_if_missing: bool) -> dict[str, Any] | None:
        if self._state is not None:
            return self._state
        if self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("install_id"), str) and data["install_id"]:
                    data.setdefault("tokens", {})
                    self._state = data
                    return self._state
            except (OSError, json.JSONDecodeError):
                pass
        if not create_if_missing:
            return None
        self._state = {"install_id": str(uuid.uuid4()), "tokens": {}}
        self._save_state_unlocked()
        return self._state

    def _save_state_unlocked(self) -> None:
        if self._state is None:
            return
        _atomic_write_json(self.state_path, self._state, chmod_0600=True)

    def _request_json(
        self,
        client: httpx.Client,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        token: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"User-Agent": f"{self.app_name}/{self.app_version}"}
        if extra_headers:
            headers.update(extra_headers)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = client.request(
            method,
            f"{self.base_url}{path}",
            json=payload,
            headers=headers,
        )
        if response.status_code >= 400:
            detail = _extract_http_error_detail(response)
            raise RuntimeError(f"{method} {path} failed with HTTP {response.status_code}: {detail}")
        parsed = response.json()
        if not isinstance(parsed, dict):
            raise RuntimeError(f"{method} {path} returned unexpected JSON payload")
        return response.status_code, parsed

    def _resolve_auth_method(self, client: httpx.Client) -> Literal["pow", "turnstile"]:
        if self.auth_method in ("pow", "turnstile"):
            return self.auth_method
        _, health = self._request_json(client, "GET", "/health")
        if str(health.get("registration_method", "pow")).lower() == "turnstile":
            return "turnstile"
        return "pow"

    def _register_pow(self, client: httpx.Client, install_id: str) -> dict[str, Any]:
        _, challenge_resp = self._request_json(client, "GET", "/v1/register/challenge")
        bits = int(challenge_resp["difficulty_bits"])
        expires_at = float(challenge_resp["expires_at"])
        nonce, solve_ms = solve_pow(
            str(challenge_resp["challenge"]),
            install_id,
            bits,
            expires_at=expires_at,
        )
        log("debug", f"COVASLabs solved {bits}-bit PoW in {solve_ms:.1f} ms")
        _, reg_resp = self._request_json(
            client,
            "POST",
            "/v1/register",
            payload={
                "app": self.app_name,
                "app_version": self.app_version,
                "install_id": install_id,
                "challenge": challenge_resp["challenge"],
                "expires_at": challenge_resp["expires_at"],
                "sig": challenge_resp["sig"],
                "nonce": nonce,
            },
        )
        return reg_resp

    def _register_turnstile(self, client: httpx.Client, install_id: str) -> dict[str, Any]:
        _, start = self._request_json(
            client,
            "POST",
            "/v1/register/start",
            payload={
                "app": self.app_name,
                "app_version": self.app_version,
                "install_id": install_id,
            },
        )
        verify_url = str(start["verify_url"])
        session_id = str(start["session_id"])
        poll_secret = str(start["poll_secret"])
        poll_interval_s = max(0.5, float(start.get("poll_interval_ms", 1500)) / 1000.0)
        expires_at = float(start["expires_at"])

        log("info", f"COVASLabs requires browser verification: {verify_url}")
        if self.open_browser:
            webbrowser.open(verify_url)

        poll_path = f"/v1/register/poll?session={quote(session_id, safe='')}"
        while time.time() < expires_at:
            status, resp = self._request_json(
                client,
                "GET",
                poll_path,
                extra_headers={"X-Poll-Secret": poll_secret},
            )
            if status == 200 and resp.get("status") == "ready" and isinstance(resp.get("token"), str):
                return resp
            time.sleep(poll_interval_s)

        raise RuntimeError("Turnstile verification timed out before session expiry")

    @override
    def get_token(self, *, force_refresh: bool = False) -> str:
        with self._lock:
            state = self._load_state_unlocked(create_if_missing=True)
            assert state is not None
            tokens = state.setdefault("tokens", {})
            cache_key = self._cache_key()
            cached = tokens.get(cache_key)
            now = time.time()

            if isinstance(cached, dict) and not force_refresh:
                token = cached.get("token")
                exp = float(cached.get("expires_at", 0) or 0)
                if isinstance(token, str) and token and exp - now > REFRESH_WINDOW_SEC:
                    return token

            own_client = self._client is None
            client = self._http_client()
            try:
                if isinstance(cached, dict) and not force_refresh:
                    token = cached.get("token")
                    exp = float(cached.get("expires_at", 0) or 0)
                    if isinstance(token, str) and token and exp > now + 60:
                        try:
                            _, refreshed = self._request_json(
                                client, "POST", "/v1/token/refresh", token=token
                            )
                            tokens[cache_key] = refreshed
                            self._save_state_unlocked()
                            return str(refreshed["token"])
                        except Exception as exc:
                            log("warning", f"COVASLabs token refresh failed ({exc}); re-registering")

                install_id = str(state["install_id"])
                method = self._resolve_auth_method(client)
                reg_resp = (
                    self._register_turnstile(client, install_id)
                    if method == "turnstile"
                    else self._register_pow(client, install_id)
                )
                if not isinstance(reg_resp.get("token"), str) or not reg_resp["token"]:
                    raise RuntimeError("COVASLabs registration response missing token")
                tokens[cache_key] = reg_resp
                self._save_state_unlocked()
                return str(reg_resp["token"])
            finally:
                if own_client:
                    client.close()

    @override
    def reset_auth(self) -> None:
        with self._lock:
            state = self._load_state_unlocked(create_if_missing=False)
            if state is None:
                return
            tokens = state.get("tokens")
            if isinstance(tokens, dict) and self._cache_key() in tokens:
                del tokens[self._cache_key()]
                self._save_state_unlocked()

    @override
    def has_valid_token(self) -> bool:
        with self._lock:
            state = self._load_state_unlocked(create_if_missing=False)
            if not isinstance(state, dict):
                return False
            cached = (state.get("tokens") or {}).get(self._cache_key())
            if not isinstance(cached, dict) or not cached.get("token"):
                return False
            exp = float(cached.get("expires_at", 0) or 0)
            return exp > time.time() + 60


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
    """Persistent remote /api/v1/catalog cache with lazy background refreshes."""

    def __init__(
        self,
        path: Path,
        endpoint: str,
        token_provider: TokenProvider,
        changed: Callable[[], None],
        *,
        name: str = "COVAS Plugin Host",
        client: httpx.Client | None = None,
    ):
        self.path = path
        self.changed = changed
        self.name = name
        self.token_provider = token_provider
        self._client = client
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

    def configure(self, endpoint: str, *, auth_fingerprint: str = "") -> bool:
        """Update endpoint/auth fingerprint. Returns True if cached catalog changed."""
        normalized = normalize_base_url(endpoint)
        trigger_refresh = False
        changed = False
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
                if not self.token_provider.has_valid_token() or not self._is_up_to_date_unlocked():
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

    def _fetch_catalog(self, endpoint: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
        own_client = self._client is None
        client = self._client if self._client is not None else httpx.Client(timeout=15.0)
        try:
            url = f"{endpoint}/api/v1/catalog"
            headers = self.token_provider.get_headers(priority="background")
            response = client.get(url, headers=headers)
            if response.status_code == 401 and self.token_provider.supports_refresh:
                headers = self.token_provider.get_headers(priority="background", force_refresh=True)
                response = client.get(url, headers=headers)
            if response.status_code >= 400:
                detail = _extract_http_error_detail(response)
                raise RuntimeError(f"HTTP {response.status_code}: {detail}")
            return validate_catalog_payload(response.json())
        finally:
            if own_client:
                client.close()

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
            defaults, providers = self._fetch_catalog(target_endpoint)
            timestamp = time.time()
            self._persist_and_apply(target_endpoint, defaults, providers, timestamp)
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
            if not self.token_provider.has_valid_token():
                self.token_provider.get_token()
            if not force_fetch and self._is_up_to_date_unlocked() and self.endpoint == target_endpoint:
                with self.lock:
                    if self.error:
                        self.error = ""
                        changed = True
            else:
                defaults, providers = self._fetch_catalog(target_endpoint)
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


class _CovasPluginHostModelMixin:
    base_url: str
    plugin_slug: str
    remote_model_id: str
    token_provider: TokenProvider
    priority: str
    client: httpx.Client

    def _endpoint_path(self, kind: str) -> str:
        plugin_part = quote(self.plugin_slug, safe="")
        model_part = quote(self.remote_model_id, safe="")
        return f"/api/v1/{kind}/{plugin_part}/{model_part}"

    def _request_headers(self, *, force_refresh: bool = False) -> dict[str, str]:
        return self.token_provider.get_headers(priority=self.priority, force_refresh=force_refresh)


class CovasPluginHostTTSModel(_CovasPluginHostModelMixin, TTSModel):
    def __init__(
        self,
        base_url: str,
        plugin_slug: str,
        remote_model_id: str,
        token_provider: TokenProvider,
        *,
        provider_name: str,
        speed: float = 1.0,
        voice_settings_config: list[SettingsGrid] | None = None,
        priority: str = "realtime",
        client: httpx.Client | None = None,
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.base_url = normalize_base_url(base_url)
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id
        self.token_provider = token_provider
        self.speed = float(speed)
        self.priority = priority
        self.voice_field_rules = extract_voice_field_rules(voice_settings_config)
        self.client = client or httpx.Client(base_url=self.base_url, timeout=60.0)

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
        payload: dict[str, Any] = {
            "text": text,
            "response_format": "pcm",
            "speed": self._clamped_speed(),
        }
        try:
            filtered_voice, multipart_files = serialize_voice_settings(settings, self.voice_field_rules)
        except Exception as exc:
            raise LLMError(f"TTS {self.provider_name} invalid voice settings: {exc}", exc) from exc
        if filtered_voice:
            payload["voice_settings"] = filtered_voice

        path = self._endpoint_path("tts")
        for attempt in range(2):
            force_refresh = attempt > 0
            try:
                headers = self._request_headers(force_refresh=force_refresh)
                if multipart_files:
                    stream_ctx = self.client.stream(
                        "POST",
                        path,
                        data={"payload": json.dumps(payload)},
                        files={
                            key: (
                                handle.name,
                                handle.read_bytes(),
                                handle.mime_type or "application/octet-stream",
                            )
                            for key, handle in multipart_files.items()
                        },
                        headers=headers,
                    )
                else:
                    stream_ctx = self.client.stream("POST", path, json=payload, headers=headers)
                with stream_ctx as response:
                    if response.status_code == 401 and not force_refresh and self.token_provider.supports_refresh:
                        response.read()
                        continue
                    if response.status_code >= 400:
                        response.read()
                        detail = _extract_http_error_detail(response)
                        raise LLMError(
                            f"TTS {self.provider_name} HTTP {response.status_code}: {detail}"
                        )
                    for chunk in response.iter_bytes(1024):
                        if chunk:
                            yield chunk
                    return
            except LLMError:
                raise
            except Exception as exc:
                raise LLMError(f"TTS {self.provider_name} error: {exc}", exc) from exc


class CovasPluginHostSTTModel(_CovasPluginHostModelMixin, STTModel):
    def __init__(
        self,
        base_url: str,
        plugin_slug: str,
        remote_model_id: str,
        token_provider: TokenProvider,
        *,
        provider_name: str,
        language: str | None = None,
        prompt: str | None = None,
        priority: str = "realtime",
        client: httpx.Client | None = None,
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.base_url = normalize_base_url(base_url)
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id
        self.token_provider = token_provider
        self.language = (language or "").strip() or None
        self.prompt = (prompt or "").strip() or None
        self.priority = priority
        self.client = client or httpx.Client(base_url=self.base_url, timeout=60.0)

    @override
    def transcribe(self, audio: sr.AudioData) -> str:
        wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
        data: dict[str, str] = {}
        if self.language:
            data["language"] = self.language
        if self.prompt:
            data["prompt"] = self.prompt
        path = self._endpoint_path("stt")

        for attempt in range(2):
            force_refresh = attempt > 0
            try:
                headers = self._request_headers(force_refresh=force_refresh)
                response = self.client.post(
                    path,
                    files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                    data=data or None,
                    headers=headers,
                )
                if response.status_code == 401 and not force_refresh and self.token_provider.supports_refresh:
                    continue
                if response.status_code >= 400:
                    detail = _extract_http_error_detail(response)
                    raise LLMError(
                        f"STT {self.provider_name} HTTP {response.status_code}: {detail}"
                    )
                payload = response.json()
                text = payload.get("text") if isinstance(payload, dict) else None
                return str(text) if isinstance(text, str) else ""
            except LLMError:
                raise
            except Exception as exc:
                raise LLMError(f"STT {self.provider_name} error: {exc}", exc) from exc

        raise LLMError(f"STT {self.provider_name} authentication failed")


class CovasPluginHostEmbeddingModel(_CovasPluginHostModelMixin, EmbeddingModel):
    def __init__(
        self,
        base_url: str,
        plugin_slug: str,
        remote_model_id: str,
        token_provider: TokenProvider,
        *,
        provider_name: str,
        priority: str = "realtime",
        client: httpx.Client | None = None,
    ):
        canonical_id = f"{plugin_slug}/{remote_model_id}"
        super().__init__(canonical_id, provider_name=provider_name)
        self.base_url = normalize_base_url(base_url)
        self.plugin_slug = plugin_slug
        self.remote_model_id = remote_model_id
        self.token_provider = token_provider
        self.priority = priority
        self.client = client or httpx.Client(base_url=self.base_url, timeout=60.0)

    @override
    def create_embedding(self, input_text: str) -> tuple[str, list[float]]:
        path = self._endpoint_path("embeddings")
        for attempt in range(2):
            force_refresh = attempt > 0
            try:
                headers = self._request_headers(force_refresh=force_refresh)
                response = self.client.post(path, json={"input": input_text}, headers=headers)
                if response.status_code == 401 and not force_refresh and self.token_provider.supports_refresh:
                    continue
                if response.status_code >= 400:
                    detail = _extract_http_error_detail(response)
                    raise LLMError(
                        f"Embedding {self.provider_name} HTTP {response.status_code}: {detail}"
                    )
                payload = response.json()
                embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
                if not isinstance(embeddings, list) or not embeddings or not isinstance(embeddings[0], list):
                    raise LLMError(f"Embedding {self.provider_name} returned malformed embeddings payload")
                resolved_model = str(payload.get("model") or payload.get("provider") or self.model_name)
                return resolved_model, [float(v) for v in embeddings[0]]
            except LLMError:
                raise
            except Exception as exc:
                raise LLMError(f"Embedding {self.provider_name} error: {exc}", exc) from exc

        raise LLMError(f"Embedding {self.provider_name} authentication failed")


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
        self._token_provider = self._create_token_provider()
        self._catalog = CovasPluginHostCatalog(
            Path(get_cn_appdata_path()) / ".cache" / self.catalog_cache_filename,
            self.default_endpoint,
            self._token_provider,
            self._sync_ui_from_catalog,
            name=self.provider_label,
        )
        self._rebuild_metadata()

    @abstractmethod
    def _create_token_provider(self) -> TokenProvider:
        pass

    def _token_provider_for_model(self, settings: dict[str, Any]) -> TokenProvider:
        return self._token_provider

    def _auth_fingerprint(self) -> str:
        return ""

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
        self._catalog.configure(endpoint, auth_fingerprint=self._auth_fingerprint())
        self._catalog.set_active(is_active)
        self._rebuild_metadata()

    @override
    def on_settings_button(self, key: str) -> None:
        if key == "refresh_catalog":
            try:
                endpoint = self._resolve_endpoint(self.settings)
                self._catalog.configure(endpoint, auth_fingerprint=self._auth_fingerprint())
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
        token_provider = self._token_provider_for_model(settings)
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
                endpoint,
                plugin_slug,
                remote_model_id,
                token_provider,
                provider_name=self.provider_name,
                voice_settings_config=voice_grids,
            )
        if provider_id == "stt":
            return CovasPluginHostSTTModel(
                endpoint,
                plugin_slug,
                remote_model_id,
                token_provider,
                provider_name=self.provider_name,
                language=str(settings.get("stt_language") or "") or None,
                prompt=str(settings.get("stt_prompt") or "") or None,
            )
        return CovasPluginHostEmbeddingModel(
            endpoint,
            plugin_slug,
            remote_model_id,
            token_provider,
            provider_name=self.provider_name,
        )
