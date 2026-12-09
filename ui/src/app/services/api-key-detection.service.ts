import { Injectable } from "@angular/core";
import { filter, firstValueFrom } from "rxjs";
import { Config, ConfigService } from "./config.service";
import { ModelProviderDefinition, settingsFields } from "./plugin-settings";

export const EDGE_TTS_PROVIDER = 'plugin:e2d57ec0-56f5-45de-88ed-621d4a28d7b5:tts';

export interface ApiKeyDetectionResult {
    label: string | null;
    update: Partial<Config>;
}

@Injectable({ providedIn: "root" })
export class ApiKeyDetectionService {
    private lastDetectedPluginGuid: string | null = null;
    private latestRequest = 0;

    constructor(private configService: ConfigService) {}

    async buildUpdateWhenReady(apiKey: string, configureProviders = false): Promise<ApiKeyDetectionResult | null> {
        const request = ++this.latestRequest;
        // Config is emitted before providers at startup. Do not save a main key
        // without its provider credentials just because metadata is still loading.
        const providers = await firstValueFrom(
            this.configService.plugin_model_providers$.pipe(filter(providers => providers.length > 0)),
        );
        if (request !== this.latestRequest) return null;
        const config = this.configService.getCurrentConfig();
        if (!config) return null;
        return this.buildUpdate(apiKey, config, providers, configureProviders);
    }

    buildUpdate(
        apiKey: string,
        config: Config,
        providers: ModelProviderDefinition[],
        configureProviders = false,
    ): ApiKeyDetectionResult {
        apiKey = apiKey.trim();
        const matches = providers.flatMap((provider, order) => {
            const detection = provider.api_key_detection;
            if (!detection?.patterns?.length) return [];

            const matched = detection.patterns.some((pattern) => {
                try {
                    const match = new RegExp(pattern).exec(apiKey);
                    return match?.index === 0 && match[0].length === apiKey.length;
                } catch {
                    return false;
                }
            });
            return matched ? [{ provider, order, priority: detection.priority ?? 0 }] : [];
        }).sort((a, b) => b.priority - a.priority || a.order - b.order);

        const match = matches[0]?.provider;
        if (!match?.api_key_detection) {
            this.lastDetectedPluginGuid = null;
            return { label: null, update: { api_key: apiKey } };
        }

        const detection = match.api_key_detection;
        const configure = configureProviders || this.lastDetectedPluginGuid !== match.plugin_guid;
        const settingKey = detection.setting_key ?? "api_key";
        const currentPluginSettings = config.plugin_settings?.[match.plugin_guid] ?? {};
        const schemaDefaults = configure ? Object.fromEntries(providers
            .filter(provider => provider.plugin_guid === match.plugin_guid)
            .flatMap(provider => provider.settings_config.flatMap(grid => settingsFields(grid.fields)))
            .filter(field => field.default_value !== undefined && field.key !== settingKey)
            .map(field => [field.key, field.default_value])) : {};
        const update: Partial<Config> = {
            api_key: apiKey,
            plugin_settings: {
                ...config.plugin_settings,
                [match.plugin_guid]: {
                    ...currentPluginSettings,
                    ...schemaDefaults,
                    ...(configure ? detection.settings_defaults ?? {} : {}),
                    [settingKey]: apiKey,
                },
            },
        };

        if (configure) {
            const edgeAvailable = providers.some(provider => provider.kind === 'tts'
                && `plugin:${provider.plugin_guid}:${provider.id}` === EDGE_TTS_PROVIDER
                && (!provider.slots || provider.slots.includes('tts')));
            // Cross-provider fallback policy belongs to the application. Omission
            // requests a fallback; explicit "none" remains an intentional choice.
            const fallbacks = {
                llm_provider: config.llm_provider || 'none',
                agent_llm_provider: config.agent_llm_provider || 'none',
                vision_provider: 'none',
                stt_provider: 'none',
                tts_provider: edgeAvailable ? EDGE_TTS_PROVIDER : 'none',
                embedding_provider: 'none',
            };
            for (const [selector, fallback] of Object.entries(fallbacks)) {
                const selection = detection.provider_selections?.[selector];
                const resolved = !selection ? fallback
                    : selection === "none" || selection.startsWith("plugin:") ? selection
                    : `plugin:${match.plugin_guid}:${selection}`;
                (update as Record<string, unknown>)[selector] = resolved;
                if (selector === "vision_provider") {
                    update.vision_var = resolved !== "none";
                }
            }
        }
        this.lastDetectedPluginGuid = match.plugin_guid;

        return { label: match.label, update };
    }
}
