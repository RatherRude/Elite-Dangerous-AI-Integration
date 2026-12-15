import { llmProviderSummary, modelProviderLabel, ModelProviderDefinition, ProviderSlot, TextSetting } from "./plugin-settings";

describe("modelProviderLabel", () => {
    const provider = (kind: ModelProviderDefinition["kind"], id: string, label: string, slots?: ProviderSlot): ModelProviderDefinition => ({
        kind,
        id,
        label,
        plugin_guid: "example",
        is_builtin: false,
        settings_config: [],
        slots: slots ? [slots] : undefined,
    });
    const providers = [
        provider("llm", "main", "Main Model", "llm"),
        provider("llm", "agent", "Agent Model", "agent_llm"),
        provider("vlm", "vision", "Vision Model"),
        provider("stt", "speech", "Speech Model"),
        provider("tts", "voice", "Voice Model"),
        provider("embedding", "memory", "Memory Model"),
    ];

    it("resolves the displayed label for each provider slot", () => {
        expect(modelProviderLabel("plugin:example:main", "llm", providers)).toBe("Main Model");
        expect(modelProviderLabel("plugin:example:agent", "agent_llm", providers)).toBe("Agent Model");
        expect(modelProviderLabel("plugin:example:vision", "vision", providers)).toBe("Vision Model");
        expect(modelProviderLabel("plugin:example:speech", "stt", providers)).toBe("Speech Model");
        expect(modelProviderLabel("plugin:example:voice", "tts", providers)).toBe("Voice Model");
        expect(modelProviderLabel("plugin:example:memory", "embedding", providers)).toBe("Memory Model");
    });

    it("handles disabled, unset, legacy, and unavailable selections", () => {
        expect(modelProviderLabel("none", "stt", providers)).toBe("None");
        expect(modelProviderLabel(null, "llm", providers)).toBe("Not set");
        expect(modelProviderLabel("openai", "llm", providers)).toBe("openai");
        expect(modelProviderLabel("plugin:example:missing", "tts", providers)).toBe("Plugin");
        expect(modelProviderLabel("plugin:example:agent", "llm", providers)).toBe("Plugin");
    });
});

describe("llmProviderSummary", () => {
    const main: ModelProviderDefinition = {
        kind: "llm", id: "main", label: "OpenAI", plugin_guid: "openai", is_builtin: true, slots: ["llm"],
        settings_config: [{ key: "llm", label: "LLM", fields: [{ key: "llm_model", label: "Model", type: "text", default_value: "gpt-default" } as TextSetting] }],
    };
    const agent: ModelProviderDefinition = {
        kind: "llm", id: "agent", label: "OpenAI", plugin_guid: "openai", is_builtin: true, slots: ["agent_llm"],
        settings_config: [{ key: "agent_llm", label: "Agent LLM", fields: [{ key: "agent_llm_model", label: "Model", type: "text", default_value: "gpt-agent" } as TextSetting] }],
    };

    it("uses the selected model for each slot and falls back to its default", () => {
        const settings = { openai: { llm_model: "gpt-custom" } };
        expect(llmProviderSummary("plugin:openai:main", "llm", [main, agent], settings)).toBe("OpenAI - gpt-custom");
        expect(llmProviderSummary("plugin:openai:agent", "agent_llm", [main, agent], settings)).toBe("OpenAI - gpt-agent");
    });

    it('uses the selected preset and retains the separate Custom model ID', () => {
        const routed = { ...main, settings_config: [{ ...main.settings_config[0], fields: [
            { key: 'llm_preset', type: 'select', default_value: 'openrouter/free' } as any,
            ...main.settings_config[0].fields,
        ] }] };
        expect(llmProviderSummary('plugin:openai:main', 'llm', [routed], {openai: {llm_model: 'custom/model'}}))
            .toBe('OpenAI - openrouter/free');
        expect(llmProviderSummary('plugin:openai:main', 'llm', [routed], {openai: {llm_preset: 'custom', llm_model: 'custom/model'}}))
            .toBe('OpenAI - custom/model');
    });

    it("omits the separator when no model is available", () => {
        expect(llmProviderSummary("none", "llm", [main], {})).toBe("None");
        expect(llmProviderSummary("plugin:openai:main", "agent_llm", [main], {})).toBe("Plugin");
        expect(llmProviderSummary("plugin:other:main", "llm", [main], {})).toBe("Plugin");
    });
});
