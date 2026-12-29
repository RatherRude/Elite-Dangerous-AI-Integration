import { Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggle } from '@angular/material/slide-toggle';
import { Config } from '../../services/config.service';
import { ModelProviderDefinition, SettingsGrid, voiceSettingsContext } from '../../services/plugin-settings';
import { SettingsGridComponent } from '../settings-grid/settings-grid.component';
import { VoicePreviewComponent } from './voice-preview.component';
import {
    Character,
    CharacterTTSFilterConfig,
    CharacterTTSDistortionConfig,
    CharacterTTSChorusConfig,
    CharacterTTSReverbConfig,
    CharacterTTSGlitchConfig,
    CharacterTTSTimePitchConfig,
    CharacterTTSEffectsConfig,
    CharacterTTSPostprocessingConfig,
} from '../../services/character.service';

export type VoiceKey = Extract<keyof Character, `tts_${string}`>;

type VoiceEffectPresetKey = "distortion" | "chorus" | "reverb" | "glitch" | "time_pitch";
type VoiceEffectConfig =
    | CharacterTTSDistortionConfig
    | CharacterTTSChorusConfig
    | CharacterTTSReverbConfig
    | CharacterTTSGlitchConfig
    | CharacterTTSTimePitchConfig;

interface VoiceEffectPresetOption<TConfig extends VoiceEffectConfig> {
    id: string;
    label: string;
    config: TConfig | null;
}

interface LowHighPassPresetOption {
    id: string;
    label: string;
    lowpass: CharacterTTSFilterConfig | null;
    highpass: CharacterTTSFilterConfig | null;
}

@Component({
    selector: 'app-voice-settings',
    standalone: true,
    imports: [FormsModule, MatExpansionModule, MatIconModule, MatFormFieldModule, MatInputModule,
        MatSelectModule, MatSlideToggle, SettingsGridComponent, VoicePreviewComponent],
    templateUrl: './voice-settings.component.html',
    styleUrl: './voice-settings.component.scss',
})
export class VoiceSettingsComponent {
    @Input({ required: true }) editedCharacter: Partial<Character> | null = null;
    @Input() config: Config | null = null;
    @Input() pluginTTSProviders: ModelProviderDefinition[] = [];
    @Input() editingPlugin = false;
    @Output() changed = new EventEmitter<{ key: VoiceKey; value: Character[VoiceKey] }>();

    setCharacterProperty<K extends VoiceKey>(key: K, value: Character[K]) {
        this.changed.emit({ key, value });
    }

    readonly lowHighPassPresets: LowHighPassPresetOption[] = [
        { id: "off", label: "Off", lowpass: null, highpass: null },
        { id: "subtle-comms", label: "Slightly Filtered", lowpass: { enabled: true, cutoff: 8000 }, highpass: { enabled: true, cutoff: 120 } },
        { id: "station-announcement", label: "Open Speaker", lowpass: { enabled: true, cutoff: 6500 }, highpass: { enabled: true, cutoff: 140 } },
        { id: "cockpit-intercom", label: "Light Radio", lowpass: { enabled: true, cutoff: 6200 }, highpass: { enabled: true, cutoff: 180 } },
        { id: "ship-pa", label: "Speaker-Like", lowpass: { enabled: true, cutoff: 5200 }, highpass: { enabled: true, cutoff: 220 } },
        { id: "helmet-radio", label: "Boxy Helmet", lowpass: { enabled: true, cutoff: 4300 }, highpass: { enabled: true, cutoff: 260 } },
        { id: "walkie-talkie", label: "Muffled Radio", lowpass: { enabled: true, cutoff: 3000 }, highpass: { enabled: true, cutoff: 420 } },
        { id: "encrypted-channel", label: "Thin", lowpass: { enabled: true, cutoff: 3100 }, highpass: { enabled: true, cutoff: 650 } },
        { id: "remote-drone-feed", label: "Very Thin", lowpass: { enabled: true, cutoff: 3700 }, highpass: { enabled: true, cutoff: 760 } },
    ];
    readonly distortionPresets: VoiceEffectPresetOption<CharacterTTSDistortionConfig>[] = [
        { id: "off", label: "Off", config: null },
        { id: "subtle-warmth", label: "Very Light", config: { enabled: true, drive: 1.1, clip: 0.98, mode: "tanh" } },
        { id: "soft-grit", label: "Light Grit", config: { enabled: true, drive: 1.35, clip: 0.92, mode: "tanh" } },
        { id: "light-crunch", label: "Crunchy", config: { enabled: true, drive: 1.8, clip: 0.82, mode: "tanh" } },
        { id: "harsh", label: "Harsh", config: { enabled: true, drive: 2.9, clip: 0.62, mode: "hard" } },
        { id: "clipped", label: "Clipped", config: { enabled: true, drive: 3.3, clip: 0.52, mode: "hard" } },
        { id: "broken-speaker", label: "Broken", config: { enabled: true, drive: 3.8, clip: 0.45, mode: "hard" } },
        { id: "overloaded", label: "Severely Broken", config: { enabled: true, drive: 4.4, clip: 0.38, mode: "hard" } },
    ];
    readonly chorusPresets: VoiceEffectPresetOption<CharacterTTSChorusConfig>[] = [
        { id: "off", label: "Off", config: null },
        { id: "subtle-width", label: "Very Subtle Width", config: { enabled: true, delay_ms: 16, depth_ms: 3, rate_hz: 0.12, mix: 0.1 } },
        { id: "soft-double", label: "Light Double", config: { enabled: true, delay_ms: 20, depth_ms: 5, rate_hz: 0.18, mix: 0.18 } },
        { id: "double", label: "Noticeable Double", config: { enabled: true, delay_ms: 24, depth_ms: 8, rate_hz: 0.24, mix: 0.28 } },
        { id: "hologram", label: "Wide", config: { enabled: true, delay_ms: 22, depth_ms: 11, rate_hz: 0.32, mix: 0.35 } },
        { id: "shimmer", label: "Shimmery", config: { enabled: true, delay_ms: 18, depth_ms: 9, rate_hz: 0.42, mix: 0.22 } },
        { id: "dreamlike", label: "Warbly", config: { enabled: true, delay_ms: 28, depth_ms: 14, rate_hz: 0.2, mix: 0.4 } },
        { id: "alien-resonance", label: "Very Warbly", config: { enabled: true, delay_ms: 32, depth_ms: 18, rate_hz: 0.48, mix: 0.5 } },
    ];
    readonly reverbPresets: VoiceEffectPresetOption<CharacterTTSReverbConfig>[] = [
        { id: "off", label: "Off", config: null },
        { id: "studio-booth", label: "Very Tight", config: { enabled: true, mix: 0.08, tail: 0.08 } },
        { id: "small-room", label: "Small Room", config: { enabled: true, mix: 0.12, tail: 0.12 } },
        { id: "cockpit-cabin", label: "Cabin", config: { enabled: true, mix: 0.16, tail: 0.18 } },
        { id: "hallway", label: "Hallway", config: { enabled: true, mix: 0.18, tail: 0.24 } },
        { id: "metal-corridor", label: "Metallic", config: { enabled: true, mix: 0.22, tail: 0.28 } },
        { id: "cargo-bay", label: "Large Room", config: { enabled: true, mix: 0.26, tail: 0.34 } },
        { id: "station-concourse", label: "Large Hall", config: { enabled: true, mix: 0.3, tail: 0.4 } },
        { id: "ship-hangar", label: "Huge", config: { enabled: true, mix: 0.34, tail: 0.46 } },
        { id: "cave", label: "Huge and Dense", config: { enabled: true, mix: 0.42, tail: 0.5 } },
    ];
    readonly glitchPresets: VoiceEffectPresetOption<CharacterTTSGlitchConfig>[] = [
        { id: "off", label: "Off", config: null },
        { id: "minor-dropouts", label: "Occasional Dropouts", config: { enabled: true, probability: 0.03, repeat_min: 2, repeat_max: 2, detune_base: 0.5, detune_peak: 2.0 } },
        { id: "packet-loss", label: "Packet Loss", config: { enabled: true, probability: 0.06, repeat_min: 2, repeat_max: 3, detune_base: 1.0, detune_peak: 4.0 } },
        { id: "signal-jitter", label: "Signal Jitter", config: { enabled: true, probability: 0.08, min_seconds: 0.03, max_seconds: 0.08, detune_base: 1.5, detune_peak: 4.5 } },
        { id: "stutter", label: "Stutter", config: { enabled: true, probability: 0.1, repeat_min: 2, repeat_max: 4, detune_base: 0.75, detune_peak: 3.0 } },
        { id: "pitch-drift", label: "Pitch Drift", config: { enabled: true, probability: 0.11, min_seconds: 0.06, max_seconds: 0.14, detune_base: 2.5, detune_peak: 6.5 } },
        { id: "corrupted-signal", label: "Corrupted", config: { enabled: true, probability: 0.15, repeat_min: 2, repeat_max: 4, min_seconds: 0.05, max_seconds: 0.14, detune_base: 3.0, detune_peak: 8.0 } },
        { id: "broken-broadcast", label: "Badly Corrupted", config: { enabled: true, probability: 0.18, repeat_min: 3, repeat_max: 5, min_seconds: 0.06, max_seconds: 0.18, detune_base: 3.5, detune_peak: 10.0 } },
        { id: "severe-malfunction", label: "Severely Broken", config: { enabled: true, probability: 0.22, repeat_min: 3, repeat_max: 6, min_seconds: 0.08, max_seconds: 0.2, detune_base: 4.0, detune_peak: 12.0 } },
    ];
    readonly timePitchPresets: VoiceEffectPresetOption<CharacterTTSTimePitchConfig>[] = [
        { id: "natural", label: "Natural", config: null },
        { id: "slightly-deeper", label: "Slightly Deeper", config: { enabled: true, pitch_shift_semitones: -2.0, time_stretch: 1.0 } },
        { id: "deep", label: "Deep", config: { enabled: true, pitch_shift_semitones: -4.0, time_stretch: 1.0 } },
        { id: "very-deep", label: "Very Deep", config: { enabled: true, pitch_shift_semitones: -6.0, time_stretch: 1.0 } },
        { id: "slightly-higher", label: "Slightly Higher", config: { enabled: true, pitch_shift_semitones: 1.5, time_stretch: 1.0 } },
        { id: "high", label: "High", config: { enabled: true, pitch_shift_semitones: 3.5, time_stretch: 1.0 } },
        { id: "slow-and-heavy", label: "Slow and Heavy", config: { enabled: true, pitch_shift_semitones: 0.0, time_stretch: 1.14 } },
        { id: "fast-and-tight", label: "Fast and Tight", config: { enabled: true, pitch_shift_semitones: 0.0, time_stretch: 0.92 } },
        { id: "fast-and-nervous", label: "Fast and Nervous", config: { enabled: true, pitch_shift_semitones: 2.0, time_stretch: 0.9 } },
    ];

    get selectedTtsProvider(): ModelProviderDefinition | null {
        const selected = this.config?.tts_provider;
        return this.pluginTTSProviders.find(
            candidate => selected === `plugin:${candidate.plugin_guid}:${candidate.id}`,
        ) ?? null;
    }

    get selectedTtsProviderRef(): string | null {
        const provider = this.selectedTtsProvider;
        return provider ? `plugin:${provider.plugin_guid}:${provider.id}` : null;
    }

    get selectedVoiceSettingsConfig(): SettingsGrid[] {
        return this.selectedTtsProvider?.voice_settings_config ?? [];
    }

    get hasVoiceSettingsConfig(): boolean {
        return this.selectedTtsProvider?.voice_settings_config !== undefined;
    }

    getVoiceSettingValue(fieldKey: string, defaultValue: any): any {
        const providerRef = this.selectedTtsProviderRef;
        if (!providerRef || !this.editedCharacter) return defaultValue;
        const values = voiceSettingsContext(
            this.config?.plugin_settings?.[this.selectedTtsProvider!.plugin_guid],
            this.editedCharacter.tts_voice_settings?.[providerRef],
        );
        if (Object.prototype.hasOwnProperty.call(values, fieldKey)) {
            return values[fieldKey];
        }
        return defaultValue;
    }

    setVoiceSettingValue(fieldKey: string, value: any): void {
        const providerRef = this.selectedTtsProviderRef;
        if (!providerRef || !this.editedCharacter) return;

        const voiceSettings = { ...(this.editedCharacter.tts_voice_settings ?? {}) };
        voiceSettings[providerRef] = {
            ...(voiceSettings[providerRef] ?? {}),
            [fieldKey]: value,
        };
        this.setCharacterProperty("tts_voice_settings", voiceSettings);
    }

    readonly getValue = this.getVoiceSettingValue.bind(this);
    readonly setValue = this.setVoiceSettingValue.bind(this);

    private hasEnabledEffect(
        config: { enabled?: boolean } | null | undefined,
    ): boolean {
        return Boolean(config?.enabled);
    }

    private effectConfigsMatch(
        actualConfig: { enabled?: boolean } | null | undefined,
        presetConfig: { enabled?: boolean } | null | undefined,
    ): boolean {
        return JSON.stringify(this.normalizeEffectConfig(actualConfig))
            === JSON.stringify(this.normalizeEffectConfig(presetConfig));
    }

    private normalizeEffectConfig(
        config: { [key: string]: unknown } | null | undefined,
    ): Record<string, unknown> | null {
        if (!config?.["enabled"]) {
            return null;
        }

        const entries = Object.entries(config)
            .filter(([, value]) => value !== undefined)
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([key, value]) => [
                key,
                typeof value === "number" ? Number(value.toFixed(6)) : value,
            ]);

        return Object.fromEntries(entries);
    }

    getSelectedLowHighPassPreset(): string {
        const effects = this.editedCharacter?.tts_postprocessing?.effects;
        for (const preset of this.lowHighPassPresets) {
            if (
                this.effectConfigsMatch(effects?.lowpass, preset.lowpass)
                && this.effectConfigsMatch(effects?.highpass, preset.highpass)
            ) {
                return preset.id;
            }
        }
        return this.hasEnabledEffect(effects?.lowpass) || this.hasEnabledEffect(effects?.highpass)
            ? "custom"
            : "off";
    }

    getSelectedVoiceEffectPreset(effectKey: VoiceEffectPresetKey): string {
        const actualConfig = this.editedCharacter?.tts_postprocessing?.effects?.[effectKey];
        const presets = this.getVoiceEffectPresets(effectKey);
        for (const preset of presets) {
            if (this.effectConfigsMatch(actualConfig, preset.config) ||
                this.effectConfigsMatch(actualConfig, this.getNormalizedPresetConfig(effectKey, preset.config))) {
                return preset.id;
            }
        }
        return this.hasEnabledEffect(actualConfig)
            ? "custom"
            : this.getDefaultVoiceEffectPresetId(effectKey);
    }

    async applyLowHighPassPreset(presetId: string): Promise<void> {
        const preset = this.lowHighPassPresets.find((option) => option.id === presetId);
        if (!preset) return;

        await this.updateVoiceEffects((effects) => {
            if (preset.lowpass) {
                effects.lowpass = structuredClone(preset.lowpass);
            } else {
                delete effects.lowpass;
            }

            if (preset.highpass) {
                effects.highpass = structuredClone(preset.highpass);
            } else {
                delete effects.highpass;
            }
        });
    }

    async applyVoiceEffectPreset(
        effectKey: VoiceEffectPresetKey,
        presetId: string,
    ): Promise<void> {
        const preset = this.getVoiceEffectPresets(effectKey).find((option) => option.id === presetId);
        if (!preset) return;

        await this.updateVoiceEffects((effects) => {
            if (preset.config) Object.assign(effects, { [effectKey]: structuredClone(preset.config) });
            else delete effects[effectKey];
        });
    }

    private getVoiceEffectPresets(
        effectKey: VoiceEffectPresetKey,
    ): ReadonlyArray<VoiceEffectPresetOption<VoiceEffectConfig>> {
        switch (effectKey) {
            case "distortion":
                return this.distortionPresets;
            case "chorus":
                return this.chorusPresets;
            case "reverb":
                return this.reverbPresets;
            case "glitch":
                return this.glitchPresets;
            case "time_pitch":
                return this.timePitchPresets;
        }
    }

    private getDefaultVoiceEffectPresetId(effectKey: VoiceEffectPresetKey): string {
        return effectKey === "time_pitch" ? "natural" : "off";
    }

    private getNormalizedPresetConfig(
        effectKey: VoiceEffectPresetKey,
        presetConfig: VoiceEffectConfig | null,
    ): VoiceEffectConfig | null {
        if (!presetConfig?.enabled) {
            return null;
        }

        switch (effectKey) {
            case "distortion":
                return {
                    enabled: true,
                    drive: 2.0,
                    clip: 0.2,
                    mix: 1.0,
                    mode: "tanh",
                    ...presetConfig as CharacterTTSDistortionConfig,
                };
            case "chorus":
                return {
                    enabled: true,
                    delay_ms: 25.0,
                    depth_ms: 12.0,
                    rate_hz: 0.25,
                    mix: 0.5,
                    ...presetConfig as CharacterTTSChorusConfig,
                };
            case "reverb":
                return {
                    enabled: true,
                    mix: 0.2,
                    tail: 0.18,
                    ...presetConfig as CharacterTTSReverbConfig,
                };
            case "glitch":
                return {
                    enabled: true,
                    probability: 0.04,
                    repeat_min: 2,
                    repeat_max: 4,
                    min_seconds: 0.05,
                    max_seconds: 0.2,
                    detune_base: 4.0,
                    detune_peak: 12.0,
                    ...presetConfig as CharacterTTSGlitchConfig,
                };
            case "time_pitch":
                return {
                    enabled: true,
                    pitch_shift_semitones: 0.0,
                    time_stretch: 1.0,
                    ...presetConfig as CharacterTTSTimePitchConfig,
                };
        }
    }

    private async updateVoiceEffects(
        mutateEffects: (effects: CharacterTTSEffectsConfig) => void,
    ): Promise<void> {
        if (!this.editedCharacter) return;

        const nextPostprocessing: CharacterTTSPostprocessingConfig = structuredClone(
            this.editedCharacter.tts_postprocessing ?? {},
        );
        const nextEffects: CharacterTTSEffectsConfig = structuredClone(
            nextPostprocessing.effects ?? {},
        );

        mutateEffects(nextEffects);

        if (Object.keys(nextEffects).length > 0) {
            nextPostprocessing.effects = nextEffects;
        } else {
            delete nextPostprocessing.effects;
        }

        if (!this.editingPlugin && nextPostprocessing.volume === undefined && !nextPostprocessing.effects) {
            await this.setCharacterProperty("tts_postprocessing", undefined);
            return;
        }

        await this.setCharacterProperty("tts_postprocessing", nextPostprocessing);
    }

    setVolume(percent: number | null) {
        if (percent === null || !Number.isFinite(percent)) return;
        return this.setCharacterProperty("tts_postprocessing", {
            ...this.editedCharacter?.tts_postprocessing,
            volume: Math.min(200, Math.max(0, percent)) / 100,
        });
    }
}
