import type { Config } from "../../services/config.service";
import { type ModelProviderDefinition, selectedSpeechProvider, settingsFields } from "../../services/plugin-settings";
import type { QuestActor } from "../../services/quests.service";

export function questActorVoiceControl(config: Config | null, providers: ModelProviderDefinition[]) {
    const providerRef = config?.tts_provider ?? "";
    const provider = selectedSpeechProvider(providerRef, providers);
    const field = provider?.voice_settings_config?.flatMap(grid => settingsFields(grid.fields))
        .find(candidate => candidate.key === "voice");
    const pluginSettings = provider ? config?.plugin_settings?.[provider.plugin_guid] : undefined;
    return { providerRef, provider, field, pluginSettings };
}

export type QuestActorVoiceControl = ReturnType<typeof questActorVoiceControl>;

export function questActorVoiceValue(actor: QuestActor, control: QuestActorVoiceControl): unknown {
    const overrides = actor.tts_voice_settings?.[control.providerRef];
    const legacyVoice = !actor.tts_provider || actor.tts_provider === control.providerRef
        ? actor.voice?.trim() || undefined
        : undefined;
    return overrides?.["voice"] ?? legacyVoice ?? control.pluginSettings?.["voice"]
        ?? (control.field ? control.field.default_value : "");
}
