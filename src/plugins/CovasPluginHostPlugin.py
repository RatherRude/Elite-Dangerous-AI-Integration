"""Built-in plugin for connecting to a self-hosted COVAS Plugin Host instance."""

from __future__ import annotations

import hashlib
from typing import Any, override

from plugins.CovasPluginHostBase import (
    CovasPluginHostBasePlugin,
    StaticBearerTokenProvider,
    TokenProvider,
)


COVAS_PLUGIN_HOST_PLUGIN_GUID = "8b4c9a12-6d3e-4f8a-9c51-2e7b104d6f8a"
COVAS_PLUGIN_HOST_DEFAULT_URL = "http://127.0.0.1:8000"


class CovasPluginHostPlugin(CovasPluginHostBasePlugin):
    provider_label = "COVAS Plugin Host"
    provider_name = "covas-plugin-host"
    default_endpoint = COVAS_PLUGIN_HOST_DEFAULT_URL
    configurable_endpoint = True
    configurable_api_key = True
    catalog_cache_filename = "covas-plugin-host-catalog.json"

    @override
    def _create_token_provider(self) -> TokenProvider:
        return StaticBearerTokenProvider(
            lambda: str(self.settings.get("api_key") or "").strip() if isinstance(self.settings, dict) else None
        )

    @override
    def _token_provider_for_model(self, settings: dict[str, Any]) -> TokenProvider:
        raw_key = str(settings.get("api_key") or "").strip()
        return StaticBearerTokenProvider(lambda key=raw_key: key or None)

    @override
    def _auth_fingerprint(self) -> str:
        raw_key = str(self.settings.get("api_key") or "").strip() if isinstance(self.settings, dict) else ""
        if not raw_key:
            return ""
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
