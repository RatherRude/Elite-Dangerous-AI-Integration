import { BehaviorSubject } from "rxjs";
import { Config, ConfigService } from "./config.service";
import { ApiKeyDetectionService, EDGE_TTS_PROVIDER } from "./api-key-detection.service";
import { ModelProviderDefinition } from "./plugin-settings";

describe("ApiKeyDetectionService", () => {
    const config = { plugin_settings: { existing: { value: true } } } as unknown as Config;
    let providers: BehaviorSubject<ModelProviderDefinition[]>;
    let currentConfig: Config;
    let service: ApiKeyDetectionService;

    beforeEach(() => {
        providers = new BehaviorSubject<ModelProviderDefinition[]>([]);
        currentConfig = config;
        service = new ApiKeyDetectionService({
            plugin_model_providers$: providers.asObservable(),
            getCurrentConfig: () => currentConfig,
        } as ConfigService);
    });

    function provider(
        guid: string,
        label: string,
        pattern: string,
        priority: number,
    ): ModelProviderDefinition {
        return {
            kind: "llm",
            id: "llm",
            label,
            settings_config: [],
            plugin_guid: guid,
            is_builtin: true,
            api_key_detection: {
                patterns: [pattern],
                priority,
                setting_key: "api_key",
                provider_selections: {
                    llm_provider: "llm",
                    stt_provider: "none",
                    tts_provider: "plugin:edge:tts",
                },
            },
        };
    }

    it("uses the highest-priority full match and builds one atomic update", () => {
        const generic = provider("openai", "OpenAI", "^sk-.+$", 10);
        const openRouter = provider("openrouter", "OpenRouter", "^sk-or-v1-.+$", 100);

        const result = service.buildUpdate("sk-or-v1-secret", config, [generic, openRouter]);

        expect(result.label).toBe("OpenRouter");
        expect(result.update.api_key).toBe("sk-or-v1-secret");
        expect(result.update.llm_provider).toBe("plugin:openrouter:llm");
        expect(result.update.stt_provider).toBe("none");
        expect(result.update.tts_provider).toBe("plugin:edge:tts");
        expect(result.update.plugin_settings?.["openrouter"]?.api_key).toBe("sk-or-v1-secret");
        expect(result.update.plugin_settings?.["existing"]).toEqual({ value: true });
    });

    it('resets the free STT preset on key paste while preserving custom settings and unrelated plugins', () => {
        const openRouter = provider('openrouter', 'OpenRouter', '^sk-or-v1-.+$', 100);
        openRouter.api_key_detection!.provider_selections = { stt_provider: 'stt' };
        openRouter.api_key_detection!.settings_defaults = { stt_preset: 'free-low-latency' };
        const manual = { ...config, plugin_settings: {
            ...config.plugin_settings,
            openrouter: { api_key: 'old', stt_preset: 'custom', stt_model: 'paid/model',
                stt_request_parameters: '{"language":"de"}', llm_preset: 'custom' },
        } } as Config;
        const detected = service.buildUpdate('sk-or-v1-first', manual, [openRouter]);
        expect(detected.update.stt_provider).toBe('plugin:openrouter:stt');
        expect(detected.update.plugin_settings?.['openrouter']?.stt_preset).toBe('free-low-latency');
        const typed = service.buildUpdate('sk-or-v1-edited', manual, [openRouter]);
        expect(typed.update.plugin_settings?.['openrouter']?.stt_preset).toBe('custom');
        expect(typed.update.stt_provider).toBeUndefined();
        const pasted = service.buildUpdate('sk-or-v1-pasted', manual, [openRouter], true);
        expect(pasted.update.stt_provider).toBe('plugin:openrouter:stt');
        expect(pasted.update.plugin_settings?.['openrouter']).toEqual({
            ...manual.plugin_settings['openrouter'], api_key: 'sk-or-v1-pasted', stt_preset: 'free-low-latency',
        });
        expect(pasted.update.plugin_settings?.['existing']).toEqual({ value: true });
    });

    it('applies every declared OpenRouter default atomically when a key is pasted', () => {
        const openRouter = provider('openrouter', 'OpenRouter', '^sk-or-v1-.+$', 100);
        const defaults = {
            llm_preset: 'openrouter/free', agent_llm_preset: 'openrouter/free', vlm_preset: 'openrouter/free',
            stt_preset: 'free-low-latency', tts_preset: 'default-tts', embedding_preset: 'default-embedding',
            llm_temperature: 1, llm_reasoning_effort: 'default', llm_tools_enabled: true,
            stt_language: '', llm_model: 'openrouter/free', llm_request_parameters: '{}',
        };
        openRouter.api_key_detection!.settings_defaults = defaults;
        const old = { ...config, plugin_settings: { ...config.plugin_settings, openrouter: {
            ...Object.fromEntries(Object.keys(defaults).map(key => [key, 'changed'])), api_key: 'old',
        } } } as Config;
        const result = service.buildUpdate('sk-or-v1-new', old, [openRouter], true);
        expect(result.update.plugin_settings?.['openrouter']).toEqual({ ...defaults, api_key: 'sk-or-v1-new' });
        expect(result.update.plugin_settings?.['existing']).toEqual({ value: true });
    });

    function edgeTts(): ModelProviderDefinition {
        return { kind: 'tts', id: 'tts', label: 'Edge TTS',
            plugin_guid: EDGE_TTS_PROVIDER.split(':')[1], is_builtin: true, settings_config: [], slots: ['tts'] };
    }

    it('fills omitted roles using application policy instead of keeping stale optional providers', () => {
        const detected = provider('detected', 'Detected', '^key-.+$', 100);
        detected.api_key_detection!.provider_selections = { llm_provider: 'llm' };
        const old = { ...config, llm_provider: 'plugin:previous:llm', agent_llm_provider: 'plugin:previous:agent',
            tts_provider: 'plugin:previous:tts', stt_provider: 'plugin:previous:stt',
            vision_provider: 'plugin:previous:vlm', embedding_provider: 'plugin:previous:embedding', vision_var: true } as Config;
        const result = service.buildUpdate('key-new', old, [detected, edgeTts()]);
        expect(result.update.llm_provider).toBe('plugin:detected:llm');
        expect(result.update.agent_llm_provider).toBe(old.agent_llm_provider);
        expect(result.update.tts_provider).toBe(EDGE_TTS_PROVIDER);
        expect(result.update.stt_provider).toBe('none');
        expect(result.update.embedding_provider).toBe('none');
        expect(result.update.vision_provider).toBe('none');
        expect(result.update.vision_var).toBeFalse();
    });

    it('honors explicit provider choices and none, and disables TTS if Edge is unavailable', () => {
        const detected = provider('detected', 'Detected', '^key-.+$', 100);
        detected.api_key_detection!.provider_selections = { tts_provider: 'none' };
        expect(service.buildUpdate('key-first', config, [detected, edgeTts()], true).update.tts_provider).toBe('none');
        detected.api_key_detection!.provider_selections = { tts_provider: 'tts' };
        expect(service.buildUpdate('key-second', config, [detected, edgeTts()], true).update.tts_provider).toBe('plugin:detected:tts');
        detected.api_key_detection!.provider_selections = {};
        expect(service.buildUpdate('key-third', config, [detected], true).update.tts_provider).toBe('none');
    });

    it('derives defaults from the detected plugin schema, including inactive Custom fields', () => {
        const detected = provider('detected', 'Detected', '^key-.+$', 100);
        detected.api_key_detection!.provider_selections = { llm_provider: 'llm' };
        detected.settings_config = [{ key: 'llm', label: 'Main', fields: [
            { key: 'api_key', default_value: '' },
            { key: 'llm_preset', default_value: 'openrouter/free' },
            { key: 'temperature', default_value: 1 },
            { key: 'custom', type: 'condition', condition: { key: 'llm_preset', operator: 'eq', value: 'custom' }, fields: [
                { key: 'request_parameters', default_value: '{}' },
            ] },
        ] }] as any;
        const agent = { ...detected, id: 'agent', api_key_detection: undefined,
            settings_config: [{ key: 'agent', label: 'Agent', fields: [{ key: 'effort', default_value: 'high' }] }] } as any;
        const unrelated = { ...agent, plugin_guid: 'other', settings_config: [{ key: 'other', label: 'Other',
            fields: [{ key: 'temperature', default_value: 999 }] }] } as any;
        const old = { ...config, plugin_settings: { ...config.plugin_settings,
            detected: { temperature: 0.1, llm_preset: 'custom', request_parameters: '{"x":1}', keep: 'saved' } } } as Config;
        const result = service.buildUpdate('key-new', old, [detected, agent, unrelated], true);
        expect(result.update.plugin_settings?.['detected']).toEqual({ api_key: 'key-new', temperature: 1,
            llm_preset: 'openrouter/free', request_parameters: '{}', effort: 'high', keep: 'saved' });
        expect(result.update.plugin_settings?.['existing']).toEqual({ value: true });
        const typed = service.buildUpdate('key-newer', old, [detected, agent, unrelated]);
        expect(typed.update.plugin_settings?.['detected']?.temperature).toBe(0.1);
        expect(typed.update.tts_provider).toBeUndefined();
    });

    it("does not treat partial or malformed patterns as matches", () => {
        const complete = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8}$", 10);
        const malformed = provider("bad", "Bad", "[", 100);

        const result = service.buildUpdate("sk-short", config, [malformed, complete]);

        expect(result.label).toBeNull();
        expect(result.update).toEqual({ api_key: "sk-short" });
    });

    it("selects providers only once while a matching key is typed", () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);

        const detected = service.buildUpdate("sk-12345678", config, [openAI]);
        const continued = service.buildUpdate("sk-123456789", config, [openAI]);

        expect(detected.update.llm_provider).toBe("plugin:openai:llm");
        expect(continued.update.api_key).toBe("sk-123456789");
        expect(continued.update.llm_provider).toBeUndefined();
        expect(continued.update.tts_provider).toBeUndefined();
    });

    it("trims whitespace from pasted keys before matching and storing them", () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);
        const result = service.buildUpdate("  sk-12345678\r\n", config, [openAI]);

        expect(result.label).toBe("OpenAI");
        expect(result.update.api_key).toBe("sk-12345678");
        expect(result.update.plugin_settings?.["openai"]?.api_key).toBe("sk-12345678");
    });

    it("reapplies provider selections when another key from the same provider is pasted", async () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);
        providers.next([openAI]);
        await service.buildUpdateWhenReady("sk-12345678");
        currentConfig = {
            ...config,
            llm_provider: "plugin:custom:llm",
            stt_provider: "plugin:custom:stt",
        };

        const result = (await service.buildUpdateWhenReady("  sk-87654321\r\n", true))!;

        expect(result.label).toBe("OpenAI");
        expect(result.update.llm_provider).toBe("plugin:openai:llm");
        expect(result.update.stt_provider).toBe("none");
        expect(result.update.plugin_settings?.["openai"]?.api_key).toBe("sk-87654321");
    });

    it("can reconfigure the same pasted key after a manual provider change", () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);
        service.buildUpdate("sk-12345678", config, [openAI]);

        const result = service.buildUpdate("sk-12345678", config, [openAI], true);

        expect(result.update.llm_provider).toBe("plugin:openai:llm");
        expect(result.update.tts_provider).toBe("plugin:edge:tts");
    });

    it("waits for startup metadata and configures STT and its shared key atomically", async () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);
        openAI.api_key_detection!.provider_selections = {
            llm_provider: "llm", agent_llm_provider: "agent-llm", stt_provider: "stt",
            vision_provider: "vlm", embedding_provider: "embedding", tts_provider: "plugin:edge:tts",
        };
        let resolved = false;
        const pending = service.buildUpdateWhenReady("sk-12345678").then(result => {
            resolved = true;
            return result;
        });
        await Promise.resolve();
        expect(resolved).toBeFalse();

        // Preserve settings received while plugin metadata was still loading.
        currentConfig = { ...config, plugin_settings: { latest: { value: true } } };
        providers.next([openAI]);
        const result = (await pending)!;
        expect(result.update.stt_provider).toBe("plugin:openai:stt");
        expect(result.update.plugin_settings?.["openai"]?.api_key).toBe("sk-12345678");
        expect(result.update.plugin_settings?.["latest"]).toEqual({ value: true });
    });

    it("discards superseded edits while waiting for startup metadata", async () => {
        const openAI = provider("openai", "OpenAI", "^sk-[A-Za-z0-9]{8,}$", 10);
        const first = service.buildUpdateWhenReady("sk-12345678");
        const second = service.buildUpdateWhenReady("sk-123456789");
        providers.next([openAI]);

        expect(await first).toBeNull();
        const result = (await second)!;
        expect(result.update.api_key).toBe("sk-123456789");
        expect(result.update.llm_provider).toBe("plugin:openai:llm");
    });
});
