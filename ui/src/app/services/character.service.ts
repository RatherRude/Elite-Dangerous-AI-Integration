import { Injectable } from "@angular/core";
import { BehaviorSubject, filter, map, Observable } from "rxjs";
import { BaseCommand, BaseMessage, TauriService } from "./tauri.service";
import { Config, ConfigService } from "./config.service";
import { AvatarService } from "./avatar.service";

export interface ConfigWithCharacters extends Config {
    characters: Character[];
    active_character_index: number;
}

export function activeCharacterIndices(config: ConfigWithCharacters | null): number[] {
    if (!config) return [];
    const crew = config.multicrew_enabled ? config.active_characters ?? [] : [];
    return [...new Set([config.active_character_index, ...crew])].filter(index =>
        Number.isInteger(index) && config.characters?.[index] && !config.characters[index].plugin_guid);
}

export type EventReactionState = "on" | "off" | "hidden";

export function countReactionOverlaps(config: ConfigWithCharacters | null): number {
    const indices = activeCharacterIndices(config);
    if (!config || indices.length < 2) return 0;
    const seen = new Set<string>();
    const overlaps = new Set<string>();
    for (const index of indices) {
        const character = config.characters[index];
        if (character.event_reaction_enabled_var === false) continue;
        for (const [event, state] of Object.entries(character.event_reactions ?? {})) {
            if (state !== 'on') continue;
            if (seen.has(event)) overlaps.add(event);
            seen.add(event);
        }
    }
    return overlaps.size;
}

export interface CharacterTTSDistortionConfig {
    enabled?: boolean;
    drive?: number;
    clip?: number;
    mix?: number;
    mode?: "tanh" | "hard";
}

export interface CharacterTTSFilterConfig {
    enabled?: boolean;
    cutoff?: number;
}

export interface CharacterTTSChorusConfig {
    enabled?: boolean;
    delay_ms?: number;
    depth_ms?: number;
    rate_hz?: number;
    mix?: number;
}

export interface CharacterTTSReverbConfig {
    enabled?: boolean;
    mix?: number;
    tail?: number;
}

export interface CharacterTTSGlitchConfig {
    enabled?: boolean;
    probability?: number;
    repeat_min?: number;
    repeat_max?: number;
    min_seconds?: number;
    max_seconds?: number;
    detune_base?: number;
    detune_peak?: number;
}

export interface CharacterTTSTimePitchConfig {
    enabled?: boolean;
    pitch_shift_semitones?: number;
    time_stretch?: number;
}

export interface CharacterTTSEffectsConfig {
    distortion?: CharacterTTSDistortionConfig;
    lowpass?: CharacterTTSFilterConfig;
    highpass?: CharacterTTSFilterConfig;
    chorus?: CharacterTTSChorusConfig;
    reverb?: CharacterTTSReverbConfig;
    glitch?: CharacterTTSGlitchConfig;
    time_pitch?: CharacterTTSTimePitchConfig;
}

export interface CharacterTTSPostprocessingConfig {
    volume?: number;
    effects?: CharacterTTSEffectsConfig;
}

export interface Character {
    plugin_guid?: string;
    plugin_character_id?: string;
    plugin_settings?: Record<string, Record<string, any>>;
    color?: string;
    name: string;
    character: string;
    personality_preset: string;
    personality_verbosity: number;
    personality_vulgarity: number;
    personality_empathy: number;
    personality_formality: number;
    personality_confidence: number;
    personality_ethical_alignment: string;
    personality_moral_alignment: string;
    personality_tone: string;
    personality_character_inspiration: string;
    personality_language: string;
    personality_knowledge_pop_culture: boolean;
    personality_knowledge_scifi: boolean;
    personality_knowledge_history: boolean;
    tts_voice_settings?: Record<string, Record<string, any>>;
    tts_speed: string;
    tts_postprocessing?: CharacterTTSPostprocessingConfig;
    tts_environment_damage_effects_var: boolean;
    tts_environment_helmet_effects_var: boolean;
    tts_environment_srv_effects_var: boolean;
    avatar?: string; // Absolute file path for the avatar image

    

    // Event reaction properties
    event_reaction_enabled_var: boolean;
    react_to_text_local_var: boolean;
    react_to_text_starsystem_var: boolean;
    react_to_text_npc_var: boolean;
    react_to_text_squadron_var: boolean;
    react_to_material: string;
    idle_timeout_var: number;
    bounty_scanned_min_bounty_var: number;
    react_to_danger_mining_var: boolean;
    react_to_danger_onfoot_var: boolean;
    react_to_danger_supercruise_var: boolean;
    event_reactions: { [key: string]: EventReactionState };
}


export interface CharacterOperationMessage extends BaseCommand {
    type: "change_character";
    operation: "add" | "update" | "delete" | "set_active";
    index?: number;
    character?: Character;
    set_active?: boolean;
}

export interface ResetCharacterEventsMessage extends BaseCommand {
    type: "reset_game_events";
    character_index: number;
}

@Injectable({
    providedIn: "root",
})
export class CharacterService {
    static readonly DEFAULT_AVATAR_URL = "assets/cn_avatar_default.svg";
    static readonly DEFAULT_AVATAR_MIME = "image/svg+xml";
    private characterSubject = new BehaviorSubject<Character | null>(null);
    public character$ = this.characterSubject.asObservable();
    private activeCharacterIndex: number | null = null;

    private characterListSubject = new BehaviorSubject<Character[]>([]);
    public characterList$ = this.characterListSubject.asObservable();

    // Avatar-related properties
    private currentAvatarUrl: string | null = null;
    private avatarUrlSubject = new BehaviorSubject<string | null>(null);
    public avatarUrl$ = this.avatarUrlSubject.asObservable();
    private avatarMimeSubject = new BehaviorSubject<string | null>(null);
    public avatarMime$ = this.avatarMimeSubject.asObservable();

    constructor(
        private tauriService: TauriService,
        private configService: ConfigService,
        private avatarService: AvatarService,
    ) {
        this.configService.config$.pipe().subscribe(
            (config: Config | null) => {
                if (!config) return;
                this.activeCharacterIndex = config.active_character_index;

                const newCharacter = (config as ConfigWithCharacters)
                    .characters[config.active_character_index];
                
                this.characterSubject.next(newCharacter);

                // Update the character list
                this.characterListSubject.next(
                    (config as ConfigWithCharacters).characters,
                );

                // Load avatar when character changes
                this.loadCharacterAvatar();
            },
        );
    }

    public getCharacterProperty<T extends keyof Character>(propName: T, defaultValue: Character[T]): Character[T] {
        const character = this.characterSubject.getValue();
        const value = character?.[propName] ?? defaultValue;
        return value;
    }
    
    public getCurrentCharacter(): Character | null {
        return this.characterSubject.getValue();
    }

    public async setCharacterProperty<T extends keyof Character>(
        propName: T,
        value: Character[T],
    ): Promise<void> {
        const character = this.characterSubject.getValue();
        if (!character) return;
        character[propName] = value;
        this.characterSubject.next(character);
        // Update the active character in the config
        await this.updateCharacter(
            this.activeCharacterIndex ?? 0,
            character,
        );
    }

    public async setTtsProviderVoiceSettings(
        providerRef: string,
        settings: Record<string, any>,
    ): Promise<void> {
        const character = this.characterSubject.getValue();
        if (!character) return;
        character.tts_voice_settings = {
            ...(character.tts_voice_settings ?? {}),
            [providerRef]: { ...settings },
        };
        this.characterSubject.next(character);
        await this.updateCharacter(this.activeCharacterIndex ?? 0, character);
    }

    public getCharacterEventProperty<T extends keyof Character["event_reactions"]>(
        eventName: T,
        defaultValue: Character["event_reactions"][T],
    ): Character["event_reactions"][T] {
        const character = this.characterSubject.getValue();
        if (!character) return defaultValue;
        return character.event_reactions[eventName] ?? defaultValue;
    }

    public async setCharacterEventProperty<T extends keyof Character["event_reactions"]>(
        eventName: T,
        value: Character["event_reactions"][T],
    ): Promise<void> {
        const character = this.characterSubject.getValue();
        if (!character) return;
        if (!character.event_reactions) {
            character.event_reactions = {} as any;
        }
        character.event_reactions[eventName] = value;
        this.characterSubject.next(character);
        // Update the active character in the config
        await this.updateCharacter(
            this.activeCharacterIndex ?? 0,
            character,
        );
    }

    public async addCharacter(
        character: Character,
        setActive: boolean = false,
    ): Promise<void> {
        const message: CharacterOperationMessage = {
            type: "change_character",
            timestamp: new Date().toISOString(),
            operation: "add",
            character: character,
            set_active: setActive,
        };

        await this.tauriService.send_command(message);
    }
    public async addDefaultCharacter(setActive = true): Promise<void> {
        const message: CharacterOperationMessage = {
            type: "change_character",
            timestamp: new Date().toISOString(),
            operation: "add",
            set_active: setActive,
        };

        await this.tauriService.send_command(message);
    }

    public async updateCharacter(
        index: number,
        character: Character,
    ): Promise<void> {
        const message: CharacterOperationMessage = {
            type: "change_character",
            timestamp: new Date().toISOString(),
            operation: "update",
            index: index,
            character: character,
        };

        await this.tauriService.send_command(message);
    }

    public async deleteCharacter(index: number): Promise<void> {
        const message: CharacterOperationMessage = {
            type: "change_character",
            timestamp: new Date().toISOString(),
            operation: "delete",
            index: index,
        };

        await this.tauriService.send_command(message);
        await this.setActiveCharacter(0);
    }

    public async setActiveCharacter(index: number): Promise<void> {
        const message: CharacterOperationMessage = {
            type: "change_character",
            timestamp: new Date().toISOString(),
            operation: "set_active",
            index: index,
        };

        await this.tauriService.send_command(message);
    }

    public async resetGameEvents(character_index: number): Promise<void> {
        const message: ResetCharacterEventsMessage = {
            type: "reset_game_events",
            timestamp: new Date().toISOString(),
            character_index: character_index,
        };

        await this.tauriService.send_command(message);
    }

    private async loadCharacterAvatar(): Promise<void> {
        const character = this.characterSubject.getValue();
        const previousAvatarUrl = this.currentAvatarUrl;
        if (!character) {
            this.currentAvatarUrl = null;
            this.avatarUrlSubject.next(null);
            this.revokeAvatarUrl(previousAvatarUrl);
            this.avatarMimeSubject.next(null);
            return;
        }

        if (character.avatar) {
            try {
                const meta = await this.avatarService.getAvatarWithMime(character.avatar);
                const url = meta?.url ?? null;
                this.currentAvatarUrl = url;
                this.avatarUrlSubject.next(url);
                this.avatarMimeSubject.next(meta?.mimeType ?? null);
                if (previousAvatarUrl !== url) {
                    this.revokeAvatarUrl(previousAvatarUrl);
                }
            } catch (error) {
                console.error('Error loading character avatar:', error);
                this.currentAvatarUrl = null;
                this.avatarUrlSubject.next(null);
                this.revokeAvatarUrl(previousAvatarUrl);
                this.avatarMimeSubject.next(null);
            }
        } else {
            this.currentAvatarUrl = null;
            this.avatarUrlSubject.next(null);
            this.revokeAvatarUrl(previousAvatarUrl);
            this.avatarMimeSubject.next(CharacterService.DEFAULT_AVATAR_MIME);
        }
    }

    public getAvatarUrl(): string {
        return this.currentAvatarUrl || CharacterService.DEFAULT_AVATAR_URL;
    }

    public getAvatarMime(): string | null {
        const mime = this.avatarMimeSubject.getValue();
        if (mime) {
            return mime;
        }
        if (!this.currentAvatarUrl) {
            return CharacterService.DEFAULT_AVATAR_MIME;
        }
        return null;
    }

    private revokeAvatarUrl(url: string | null): void {
        if (url && this.avatarService.isObjectUrl(url)) {
            URL.revokeObjectURL(url);
        }
    }
}
