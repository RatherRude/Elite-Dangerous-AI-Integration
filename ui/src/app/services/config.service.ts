import { Injectable } from "@angular/core";
import { BehaviorSubject, combineLatest, filter, firstValueFrom, map, Observable, take, timeout } from "rxjs";
import { BaseCommand, type BaseMessage, TauriService } from "./tauri.service";
import { ModelProviderDefinition, PluginModelProvidersMessage, PluginSettings, PluginSettingsMessage, SelectOption } from "./plugin-settings";
import { ScreenInfo } from "../models/screen-info";
import type { SettingsGrid } from "./plugin-settings";
import type { Character } from "./character.service";
import { PluginUIService } from "./plugin-ui.service";

export type PluginCharacterProfile = Partial<Character>;

export interface PluginCharacterConfig {
    plugin_guid: string;
    plugin_character_id: string;
    default_avatar?: string | null;
    description?: string;
    active: boolean;
    settings_config: SettingsGrid[];
}

export interface PluginCharacter extends PluginCharacterConfig {
    character: PluginCharacterProfile;
}

export interface ConfigMessage extends BaseMessage {
    type: "config";
    config: Config;
}
export interface RunningConfigMessage extends BaseMessage {
    type: 'running_config';
    config: Config;
}
export interface ChangeConfigMessage extends BaseCommand {
    type: "change_config";
    config: Partial<Config>;
}

export interface ChangeEventConfigMessage extends BaseCommand {
    type: "change_event_config";
    section: string;
    event: string;
    value: any;
}

export interface PluginSettingsButtonMessage extends BaseCommand {
    type: "plugin_settings_button";
    plugin_guid: string;
    key: string;
    value?: string;
}

export interface RefreshSystemInfoMessage extends BaseCommand {
    type: "refresh_system_info";
}

export interface BindingKeyIssue {
    action: string;
    binding: string;
    key: string;
    role: 'key' | 'modifier';
    character: string | null;
    layout: string | null;
    platform: string;
    modifiers: string[];
    reason: string;
}

export interface KeybindsMessages extends BaseMessage {
    type: "keybinds";
    missing: string[];
    collisions: [string,string][];
    unsupported: string[];
    unresolved_keys?: BindingKeyIssue[];
    start_mismatch?: boolean | { file: string | null; values: string[] } | null;
    start_values?: string[];
    start_profile?: string | null;
    start_profile_bindings_missing?: boolean;
}

export interface WeaponType {
    name: string;
    fire_group: number;
    is_primary: boolean; // primary or secondary fire
    is_combat: boolean; // combat or analysis mode
    action: string; // 'fire', 'start', or 'stop'
    duration: number; // Duration to hold fire button in seconds (for fire action only)
    repetitions: number; // Number of additional repetitions (0 = single action)
    target_submodule: string; // Target submodule (empty string for None)
}

export interface SystemInfo {
    os: string;
    input_device_names: string[];
    output_device_names: string[];
    input_device_labels?: Record<string, string>;
    output_device_labels?: Record<string, string>;
    hud_color_matrix?: number[][];
    hud_accent_color?: string;
    hud_secondary_color?: string;
}

export interface SystemInfoMessage extends BaseMessage {
    type: "system";
    system: SystemInfo;
}

export interface Config {
    api_key: string;
    commander_name: string;
    config_version: number;
    // Stored characters
    characters: unknown[];
    active_character_index: number;
    multicrew_enabled?: boolean;
    active_characters?: number[];
    // Other config settings
    llm_provider: string;
    agent_llm_provider: string;
    agent_llm_max_tries: number;
    mute_search: boolean;
    vision_provider: string;
    stt_provider: string;
    stt_required_word: string;
    tts_provider: string;
    // Embedding settings
    embedding_provider: string;
    vision_var: boolean;
    ptt_var: "voice_activation" | "push_to_talk" | "push_to_mute" | "toggle";
    ptt_inverted_var: boolean;
    mute_during_response_var: boolean;
    game_actions_var: boolean;
    web_search_actions_var: boolean;
    ui_actions_var: boolean;
    use_action_cache_var: boolean;
    allowed_actions: Record<string, boolean>;
    discovery_primary_var: boolean;
    discovery_firegroup_var: number;
    weapon_types: WeaponType[];
    prefer_primary_bindings: boolean;
    in_system_navigation: boolean;
    // Chat channel tab settings
    chat_local_tabbed_var: boolean;
    chat_wing_tabbed_var: boolean;
    chat_system_tabbed_var: boolean;
    chat_squadron_tabbed_var: boolean;
    chat_direct_tabbed_var: boolean;
    ptt_key: string;
    ptt_key_secondary: string;
    input_device_name: string;
    output_device_name: string;
    output_volume_multiplier: number; // Linear gain applied to TTS PCM before the output device (0–1.5)
    cn_autostart: boolean;
    ed_journal_path: string;
    ed_appdata_path: string;
    reset_game_events?: boolean; // Flag to request resetting game events to defaults
    qol_autobrake: boolean; // Quality of life: Auto brake when approaching stations
    qol_autoscan: boolean; // Quality of life: Auto scan when entering new systems
    qol_autoboost: boolean; // Quality of life: Boost when dropping near a station
    
    // Overlay settings
    overlay_show_avatar: boolean;
    overlay_show_hud: boolean;
    genui_locked: boolean;
    overlay_show_chat: boolean;
    overlay_mode: "disabled" | "desktop" | "standalone" | "vr" | "both";
    overlay_position: "left" | "right" | "left-medium" | "left-small" | "right-medium" | "right-small";
    overlay_screen_id: number;
    overlay_standalone_transparent: boolean;
    overlay_standalone_background_color: string;
    overlay_vr_size_meters: number;
    overlay_vr_anchor: "head" | "world";
    overlay_vr_horizontal_offset: number;
    overlay_vr_vertical_offset: number;
    overlay_vr_distance_offset: number;
    overlay_vr_tilt_degrees: number;
    overlay_vr_yaw_degrees: number;
    overlay_vr_curvature: number;

    enable_remote_tracing?: boolean;

    plugin_settings: { [key: string]: any };
}

@Injectable({
    providedIn: "root",
})
export class ConfigService {
    private configSubject = new BehaviorSubject<Config | null>(null);
    public config$ = this.configSubject.asObservable();

    private systemSubject = new BehaviorSubject<SystemInfo | null>(null);
    public system$ = this.systemSubject.asObservable();
    public systemInfo: SystemInfo | null = null;

    // Screens are managed separately from SystemInfo
    private screensSubject = new BehaviorSubject<ScreenInfo[] | null>(null);
    public screens$ = this.screensSubject.asObservable();

    private plugin_settings_message_subject = new BehaviorSubject<
        PluginSettingsMessage | null
    >(null);
    public plugin_settings_message$ = this.plugin_settings_message_subject
        .asObservable();

    private keybinds_subject = new BehaviorSubject<
        KeybindsMessages | null
    >(null);
    public keybinds$ = this.keybinds_subject
        .asObservable();

    private plugin_model_providers_subject = new BehaviorSubject<
        ModelProviderDefinition[]
    >([]);
    public plugin_model_providers$ = this.plugin_model_providers_subject
        .asObservable();
    public activePluginCharacters$ = combineLatest([this.config$, this.plugin_settings_message$]).pipe(
        map(([config, message]) => {
            const rows = (config?.characters ?? []) as PluginCharacterProfile[];
            return (message?.character_configs ?? []).flatMap(definition => {
                if (!definition.active) return [];
                const character = rows.find(row => row.plugin_guid === definition.plugin_guid
                    && row.plugin_character_id === definition.plugin_character_id);
                return character ? [{ ...definition, character }] : [];
            });
        }),
    );

    constructor(private tauriService: TauriService, private pluginUI?: PluginUIService) {
        this.tauriService.output$.pipe(filter(message => message.type === 'ready')).subscribe(() => {
            this.plugin_settings_message_subject.next(null);
        });
        // Subscribe to config messages from the TauriService
        this.tauriService.output$.pipe(
            filter((
                message,
            ): message is
                | ConfigMessage
                | RunningConfigMessage
                | SystemInfoMessage
                | PluginSettingsMessage
                | PluginModelProvidersMessage
                | KeybindsMessages =>
                message.type === "config" ||
                message.type === "running_config" ||
                message.type === "system" ||
                message.type === "plugin_settings_configs" ||
                message.type === "plugin_model_providers" ||
                message.type === "keybinds"
            ),
        ).subscribe((message: ConfigMessage | RunningConfigMessage | SystemInfoMessage | PluginSettingsMessage | PluginModelProvidersMessage | KeybindsMessages) => {
            if (message.type === "config") {
                this.configSubject.next(message.config);
            } else if (message.type === "running_config") {
                this.configSubject.next(message.config);
            } else if (message.type === "system") {
                // Do not mutate SystemInfo with screen data
                this.systemSubject.next(message.system);
                this.systemInfo = message.system;
                // Load screens separately
                this.loadScreens();

                if (this.getCurrentConfig()?.enable_remote_tracing) {
                    console.log('Enabling remote tracing from config service');
                    tauriService.enable_remote_tracing({
                        "service.name": "com.covaslabs.chat",
                        "service.version": this.tauriService.commitHash,
                        "service.namespace": "com.covaslabs",
                        "service.instance.id": this.tauriService.sessionId,
                        "service.install.id": this.tauriService.installId,
                    })
                };
            } else if (message.type === "plugin_settings_configs") {
                this.plugin_settings_message_subject.next(message);
            } else if (message.type === "plugin_model_providers") {
                this.plugin_model_providers_subject.next(message.providers);
            } else if (message.type === "keybinds") {
                this.keybinds_subject.next(message);
            }
        });
    }

    private async loadScreens(): Promise<void> {
        try {
            const screens = await this.tauriService.getAvailableScreens();
            this.screensSubject.next(screens ?? []);
        } catch (error) {
            console.error('Failed to get screen information:', error);
            this.screensSubject.next([]);
        }
    }

    public async changeConfig(partialConfig: Partial<Config>): Promise<void> {
        const currentConfig = this.getCurrentConfig();
        if (!currentConfig) {
            throw new Error("Cannot update config before it is initialized");
        }

        const message: ChangeConfigMessage = {
            type: "change_config",
            timestamp: new Date().toISOString(),
            config: partialConfig,
        };

        // Send update to backend
        await this.tauriService.send_command(message);
    }

    public async changeEventConfig(
        section: string,
        event: string,
        enabled: boolean,
    ): Promise<void> {
        const currentConfig = this.getCurrentConfig();
        if (!currentConfig) {
            throw new Error("Cannot update config before it is initialized");
        }

        const message: ChangeEventConfigMessage = {
            type: "change_event_config",
            timestamp: new Date().toISOString(),
            section,
            event,
            value: enabled,
        };

        await this.tauriService.send_command(message);
    }

    public async setPluginSetting(key: string, value: any): Promise<void> {
        const currentConfig = this.getCurrentConfig();
        if (!currentConfig) {
            throw new Error("Cannot update config before it is initialized");
        }

        const updatedPluginSettings = {
            ...currentConfig.plugin_settings,
            [key]: value,
        };

        const message: ChangeConfigMessage = {
            type: "change_config",
            timestamp: new Date().toISOString(),
            config: { plugin_settings: updatedPluginSettings },
        };

        await this.tauriService.send_command(message);
    }

    public async clickPluginSettingsButton(pluginGuid: string, key: string, value?: string): Promise<void> {
        const message: PluginSettingsButtonMessage = {
            type: "plugin_settings_button",
            timestamp: new Date().toISOString(),
            plugin_guid: pluginGuid,
            key,
            ...(value !== undefined ? { value } : {}),
        };
        await this.tauriService.send_command(message);
    }

    public async updatePluginCharacter(pluginGuid: string, characterId: string, character: PluginCharacter['character']): Promise<void> {
        const requestId = crypto.randomUUID();
        const acknowledgement = firstValueFrom(this.tauriService.output$.pipe(
            filter(message => message.type === 'character_saved' && message['request_id'] === requestId),
            timeout(10000),
        ));
        const [result] = await Promise.all([acknowledgement, this.tauriService.send_command({
            type: 'change_character', operation: 'update', plugin_character_id: characterId,
            timestamp: new Date().toISOString(),
            request_id: requestId,
            plugin_guid: pluginGuid,
            character,
        })]);
        if (!result['saved']) throw new Error('Plugin character was not saved');
    }

    public async searchPluginOptions(pluginGuid: string, callback: string, query: string): Promise<SelectOption[]> {
        const requestId = crypto.randomUUID();
        const result = firstValueFrom(this.tauriService.output$.pipe(
            filter((message: any) => message.type === 'plugin_search_results' && message.request_id === requestId),
            take(1), timeout(10000),
        )) as Promise<any>;
        // Subscribe before sending: the cached backend search can reply immediately.
        try {
            await this.tauriService.send_command({ type: 'plugin_search_options', timestamp: new Date().toISOString(),
                request_id: requestId, plugin_guid: pluginGuid, callback, query } as any);
        } catch (error) {
            // Observe a later timeout even if the command could not be sent.
            void result.catch(() => undefined);
            throw error;
        }
        const response = await result;
        if (response.error) throw new Error(response.error);
        return response.options;
    }

    public getPluginSetting(key: string): any | null {
        const currentConfig = this.getCurrentConfig();
        return currentConfig?.plugin_settings?.[key] ?? null;
    }

    public getPluginSettingsConfig(pluginGuid: string): PluginSettings | undefined {
        return this.plugin_settings_message_subject.value?.plugin_settings_configs[pluginGuid];
    }

    public getCurrentConfig(): Config | null {
        return this.configSubject.getValue();
    }

    public async assignPTT(index: number): Promise<void> {
        const message = {
            type: "assign_ptt",
            timestamp: new Date().toISOString(),
            index,
        };
        await this.tauriService.send_command(message);
    }

    public async clearHistory(): Promise<void> {
        const message: BaseCommand = {
            type: "clear_history",
            timestamp: new Date().toISOString(),
        };

        try {
            await this.tauriService.send_command(message);
        } catch (error) {
            console.error("Error sending clear history request:", error);
        }
    }

    public async resetStateMachine(): Promise<void> {
        const message: BaseCommand = {
            type: "reset_state_machine",
            timestamp: new Date().toISOString(),
        };

        try {
            await this.tauriService.send_command(message);
        } catch (error) {
            console.error("Error sending state machine reset request:", error);
        }
    }

    public async deleteCurrentLogbook(): Promise<void> {
        const message: BaseCommand = {
            type: "delete_current_logbook",
            timestamp: new Date().toISOString(),
        };

        await this.tauriService.send_command(message);
    }

    public async refreshSystemInfo(): Promise<void> {
        const message: RefreshSystemInfoMessage = {
            type: "refresh_system_info",
            timestamp: new Date().toISOString(),
        };

        await this.tauriService.send_command(message);
    }
}
