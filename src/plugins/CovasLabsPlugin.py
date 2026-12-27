"""Built-in plugin for COVASLabs hosted inference (zero-login edge router + plugin host)."""

from __future__ import annotations

from pathlib import Path
from typing import override

from lib.Config import get_cn_appdata_path
from plugins.CovasPluginHostBase import (
    CovasEdgeAuthClient,
    CovasPluginHostBasePlugin,
    TokenProvider,
)


COVASLABS_PLUGIN_GUID = "3c8e4b71-2a95-4d6e-b0f4-7a1d9e5c2b83"
COVASLABS_API_URL = "https://covaslabs-edge-router.git-419.workers.dev"


class CovasLabsPlugin(CovasPluginHostBasePlugin):
    provider_label = "COVASLabs"
    provider_name = "covaslabs"
    default_endpoint = COVASLABS_API_URL
    configurable_endpoint = False
    configurable_api_key = False
    catalog_cache_filename = "covaslabs-catalog.json"

    @override
    def _create_token_provider(self) -> TokenProvider:
        return CovasEdgeAuthClient(
            COVASLABS_API_URL,
            Path(get_cn_appdata_path()) / ".cache" / "covaslabs-auth.json",
        )
