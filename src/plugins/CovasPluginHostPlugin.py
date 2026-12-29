"""Built-in plugin for connecting to a self-hosted COVAS Plugin Host instance."""

from __future__ import annotations

from covaslabs_client import MemoryTokenStore
from typing import override

from plugins.CovasPluginHostBase import CovasClientRunner, CovasPluginHostBasePlugin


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
    def _create_client_runner(self) -> CovasClientRunner:
        return CovasClientRunner(
            self.default_endpoint,
            api_key=self._resolve_api_key(self.settings),
            auth_methods=("none",),
            token_store=MemoryTokenStore(),
        )
