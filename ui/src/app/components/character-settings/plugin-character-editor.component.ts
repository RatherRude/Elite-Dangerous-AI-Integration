import { Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatDialog } from '@angular/material/dialog';
import { MatInputModule } from '@angular/material/input';
import { ConfigService, PluginCharacter, PluginCharacterProfile } from '../../services/config.service';
import { matchesSettingCondition, ModelProviderDefinition } from '../../services/plugin-settings';
import { AvatarCatalogDialogComponent, AvatarCatalogResult } from '../avatar-catalog-dialog/avatar-catalog-dialog.component';
import { SettingsGridComponent } from '../settings-grid/settings-grid.component';

export interface EditorData {
    profile: PluginCharacter;
    provider: ModelProviderDefinition | null;
    providerDefaults?: Record<string, unknown>;
    hostSpeech: boolean;
}

@Component({
    selector: 'app-plugin-character-editor',
    standalone: true,
    imports: [FormsModule, MatInputModule, SettingsGridComponent],
    templateUrl: './plugin-character-editor.component.html',
    styles: [':host { display: grid; gap: 1rem; }'],
})
export class PluginCharacterEditorComponent {
    private editorData!: EditorData;
    @Input({ required: true }) set data(value: EditorData) {
        this.editorData = value;
        this.draft = structuredClone(value.profile.character);
        this.changes = {};
    }
    get data() { return this.editorData; }
    @Output() saved = new EventEmitter<void>();
    draft!: PluginCharacterProfile;
    changes: PluginCharacterProfile = {};
    saving = false;
    error = '';

    constructor(private config: ConfigService, private dialog: MatDialog) {}

    get canSave(): boolean {
        return !this.saving && (!this.hasField('name') || !!this.draft.name?.trim())
            && (!this.showVoice || !this.hasField('tts_speed') || !!this.draft['tts_speed']);
    }

    readonly getSetting = (key: string, fallback: any) =>
        this.draft.plugin_settings?.[this.data.profile.plugin_guid]?.[key] ?? fallback;

    readonly setSetting = (key: string, value: any) => {
        const guid = this.data.profile.plugin_guid;
        const settings = this.draft.plugin_settings ?? {};
        this.draft.plugin_settings = { ...settings, [guid]: { ...settings[guid], [key]: value } };
        this.changes.plugin_settings = { [guid]: { ...this.changes.plugin_settings?.[guid], [key]: value } };
    };

    get showVoice(): boolean {
        const condition = this.data.profile.voice_condition;
        return this.data.hostSpeech && (!condition || matchesSettingCondition(condition, this.getSetting(condition.key, undefined)));
    }
    hasField(key: string): boolean {
        return Object.prototype.hasOwnProperty.call(this.data.profile.character, key);
    }

    readonly setField = (key: keyof PluginCharacterProfile, value: any) => {
        if (!this.hasField(key)) return;
        this.draft[key] = value;
        this.changes[key] = value;
    };

    get providerRef(): string {
        const provider = this.data.provider;
        return provider ? `plugin:${provider.plugin_guid}:${provider.id}` : '';
    }

    readonly getVoice = (key: string, fallback: any) => {
        return this.draft.tts_voice_settings?.[this.providerRef]?.[key]
            ?? this.data.providerDefaults?.[key] ?? fallback;
    };

    readonly setVoice = (key: string, value: any) => {
        if (!this.providerRef) return;
        const settings = this.draft.tts_voice_settings ?? {};
        this.setField('tts_voice_settings', { ...settings, [this.providerRef]: { ...settings[this.providerRef], [key]: value } });
    };

    chooseAvatar(): void {
        this.dialog.open(AvatarCatalogDialogComponent, {
            width: '53rem', maxWidth: '95vw',
            data: { currentAvatarPath: this.draft.avatar, defaultAvatarPath: this.data.profile.default_avatar },
        }).afterClosed().subscribe((result?: AvatarCatalogResult) => {
            if (result) this.setField('avatar', result.avatarPath);
        });
    }

    setVolume(percent: number | null): void {
        if (percent !== null && Number.isFinite(percent)) {
            this.setField('tts_postprocessing', { ...this.draft.tts_postprocessing, volume: Math.min(200, Math.max(0, percent)) / 100 });
        }
    }

    async save(): Promise<void> {
        if (!this.canSave) return;
        this.saving = true;
        this.error = '';
        try {
            if (Object.keys(this.changes).length) {
                const { plugin_guid, plugin_character_id } = this.data.profile;
                await this.config.updatePluginCharacter(plugin_guid, plugin_character_id, this.changes);
            }
            this.saved.emit();
        } catch {
            this.error = 'Could not save this plugin character. Your edits are still here.';
        } finally {
            this.saving = false;
        }
    }
}
