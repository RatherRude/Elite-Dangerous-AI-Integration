import { ConfigService, PluginCharacter, PluginCharacterProfile } from '../../services/config.service';

export class PluginCharacterDraft {
    readonly draft: PluginCharacterProfile;
    readonly changes: PluginCharacterProfile = {};
    saving = false;
    error = '';

    constructor(readonly profile: PluginCharacter) {
        this.draft = structuredClone(profile.character);
    }

    get canSave(): boolean {
        return !this.saving && !!this.draft.name?.trim() && Number(this.draft.tts_speed ?? 1) > 0;
    }

    readonly getSetting = (key: string, fallback: any) =>
        this.draft.plugin_settings?.[this.profile.plugin_guid]?.[key] ?? fallback;

    readonly setSetting = (key: string, value: any) => {
        const guid = this.profile.plugin_guid;
        const settings = this.draft.plugin_settings ?? {};
        this.draft.plugin_settings = { ...settings, [guid]: { ...settings[guid], [key]: value } };
        this.changes.plugin_settings = { [guid]: { ...this.changes.plugin_settings?.[guid], [key]: value } };
    };

    setField<K extends keyof PluginCharacterProfile>(key: K, value: PluginCharacterProfile[K]) {
        this.draft[key] = value;
        this.changes[key] = value;
    }

    async save(config: ConfigService): Promise<boolean> {
        if (!this.canSave) return false;
        this.saving = true;
        this.error = '';
        try {
            if (Object.keys(this.changes).length) {
                await config.updatePluginCharacter(this.profile.plugin_guid, this.profile.plugin_character_id, this.changes);
            }
            return true;
        } catch {
            this.error = 'Could not save this character. Your edits are still here.';
            return false;
        } finally {
            this.saving = false;
        }
    }
}
