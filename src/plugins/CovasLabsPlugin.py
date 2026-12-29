"""Built-in plugin for COVASLabs hosted inference backed by `covaslabs-client`."""

from __future__ import annotations

from pathlib import Path
from typing import override

from lib.Config import get_cn_appdata_path
from plugins.CovasPluginHostBase import CovasClientRunner, CovasPluginHostBasePlugin


COVASLABS_PLUGIN_GUID = "3c8e4b71-2a95-4d6e-b0f4-7a1d9e5c2b83"
COVASLABS_API_URL = "https://ai.covaslabs.com"
COVASLABS_AUTH_METHODS: tuple[str, ...] = ("pow", "turnstile", "oauth", "email")


class CovasLabsPlugin(CovasPluginHostBasePlugin):
    provider_label = "COVASLabs"
    provider_name = "covaslabs"
    default_endpoint = COVASLABS_API_URL
    configurable_endpoint = False
    configurable_api_key = False
    catalog_cache_filename = "covaslabs-catalog.json"

    @override
    def _create_client_runner(self) -> CovasClientRunner:
        return CovasClientRunner(
            COVASLABS_API_URL,
            auth_methods=COVASLABS_AUTH_METHODS,
            state_file=Path(get_cn_appdata_path()) / ".cache" / "covaslabs-auth.json",
        )
