import { Injectable } from "@angular/core";
import { BehaviorSubject, filter, Subject } from "rxjs";
import { BaseCommand, BaseMessage, TauriService } from "./tauri.service";
import type { Character } from './character.service';

export interface QuestCatalog {
    version: string;
    actors?: QuestActor[];
    quests: QuestDefinition[];
}

export interface QuestActor extends Partial<Pick<Character, 'tts_voice_settings' | 'tts_postprocessing' |
    'tts_environment_helmet_effects_var' | 'tts_environment_srv_effects_var' | 'tts_environment_damage_effects_var'>> {
    id: string;
    name: string;
    name_color: string;
    voice: string;
    tts_provider?: string;
    tts_speed?: number | null;
    avatar_url: string;
    prompt: string;
}

export interface QuestDefinition {
    id: string;
    title: string;
    description: string;
    active?: boolean;
    initial_stage_id?: string;
    stages: QuestStage[];
    fallback_stage?: QuestFallbackStage;
}

export interface QuestStage {
    id: string;
    description: string;
    instructions: string;
    plan?: QuestPlanStep[];
}

export interface QuestFallbackStage {
    description: string;
    instructions: string;
    plan?: QuestPlanStep[];
}

export interface QuestPlanStep {
    conditions: QuestCondition[];
    actions: QuestAction[];
}

export type QuestCondition = QuestEqualityCondition | QuestSurfaceRangeCondition;

export interface QuestEqualityCondition {
    source: "event";
    path: string;
    operator: "equals" | "==";
    value: string | number | boolean | null;
}

export interface QuestSurfaceRangeCondition {
    source: "event";
    operator: "within_surface_range";
    value: {
        latitude: number;
        longitude: number;
        radius_m: number;
        altitude_m?: number;
    };
}

export interface QuestAction {
    action: "log" | "advance_stage" | "set_active" | "play_sound" | "npc_message" | "set_actor_conversation" | "start_call";
    context?: string;
    message?: string;
    target_stage_id?: string;
    quest_id?: string;
    active?: boolean;
    file_name?: string;
    transcription?: string;
    actor_id?: string | null;
    actor_ids?: string[];
}

export interface QuestAudioImportResult {
    canceled: boolean;
    fileName?: string;
    copied?: boolean;
    reused?: boolean;
    destinationPath?: string;
}

export interface GetQuestCatalogMessage extends BaseCommand {
    type: "get_quest_catalog";
}

export interface SaveQuestCatalogMessage extends BaseCommand {
    type: "save_quest_catalog";
    data: QuestCatalog;
    removed_ids: string[];
    disabled_quests: string[];
    activation: Record<string, boolean>;
}

export interface ResetQuestProgressMessage extends BaseCommand {
    type: "reset_quest_progress";
}

export interface QuestCatalogMessage extends BaseMessage {
    type: "quest_catalog";
    data: QuestCatalog;
    default_avatars?: Record<string, string>;
    orphans?: string[];
    disabled_quests?: string[];
    activation?: Record<string, boolean>;
    error?: string;
    path?: string;
}

export interface QuestCatalogSavedMessage extends BaseMessage {
    type: "quest_catalog_saved";
    success: boolean;
    message?: string;
    data?: QuestCatalog;
}

@Injectable({
    providedIn: "root",
})
export class QuestsService {
    private catalogSubject = new BehaviorSubject<QuestCatalog | null>(null);
    public catalog$ = this.catalogSubject.asObservable();
    orphans: string[] = [];
    defaultAvatars = new Map<string, string>();
    disabled = new Set<string>();
    activation = new Map<string, boolean>();
    pendingActivation = new Map<string, boolean>();
    private catalogPathSubject = new BehaviorSubject<string | null>(null);
    public catalogPath$ = this.catalogPathSubject.asObservable();
    private loadErrorSubject = new BehaviorSubject<string | null>(null);
    public loadError$ = this.loadErrorSubject.asObservable();
    private loadPendingSubject = new BehaviorSubject<boolean>(false);
    public loadPending$ = this.loadPendingSubject.asObservable();
    private lastLoadedAtSubject = new BehaviorSubject<string | null>(null);
    public lastLoadedAt$ = this.lastLoadedAtSubject.asObservable();
    private saveResultSubject = new Subject<QuestCatalogSavedMessage>();
    public saveResult$ = this.saveResultSubject.asObservable();

    constructor(private tauriService: TauriService) {
        this.tauriService.output$
            .pipe(
                filter(
                    (
                        message,
                    ): message is
                        | QuestCatalogMessage
                        | QuestCatalogSavedMessage =>
                        message.type === "quest_catalog" ||
                        message.type === "quest_catalog_saved",
                ),
            )
            .subscribe((message) => {
                if (message.type === "quest_catalog") {
                    this.loadPendingSubject.next(false);
                    this.lastLoadedAtSubject.next(new Date().toISOString());
                    this.loadErrorSubject.next(message.error || null);
                    this.catalogPathSubject.next(message.path || null);
                    if (message.data) {
                        this.orphans = message.orphans ?? [];
                        this.defaultAvatars = new Map(Object.entries(message.default_avatars ?? {}));
                        this.disabled = new Set(message.disabled_quests ?? []);
                        this.activation = new Map(Object.entries(message.activation ?? {}));
                        this.pendingActivation.clear();
                        this.catalogSubject.next(message.data);
                    }
                } else if (message.type === "quest_catalog_saved") {
                    if (message.data) {
                        this.catalogSubject.next(message.data);
                    }
                    this.saveResultSubject.next(message);
                }
            });
    }

    public loadCatalog(): void {
        this.loadPendingSubject.next(true);
        const command: GetQuestCatalogMessage = {
            type: "get_quest_catalog",
            timestamp: new Date().toISOString(),
        };
        this.tauriService.send_command(command);
    }

    public saveCatalog(catalog: QuestCatalog, removed_ids: string[] = []): void {
        const command: SaveQuestCatalogMessage = {
            type: "save_quest_catalog",
            timestamp: new Date().toISOString(),
            data: catalog,
            removed_ids,
            disabled_quests: [...this.disabled],
            activation: Object.fromEntries(this.pendingActivation),
        };
        this.tauriService.send_command(command);
    }

    public resetQuestProgress(): void {
        const command: ResetQuestProgressMessage = {
            type: "reset_quest_progress",
            timestamp: new Date().toISOString(),
        };
        this.tauriService.send_command(command);
    }

    async transferPackage(data: QuestCatalog, selected?: string[]): Promise<void> {
        if (!window.electronAPI?.invoke) throw new Error('Quest packages require the desktop app.');
        const path = await window.electronAPI.invoke('select_quest_package', { exporting: !!selected });
        if (!path) return;
        const command = {
            type: selected ? 'export_quest_package' : 'import_quest_package',
            timestamp: new Date().toISOString(), data, selected, path,
        };
        await this.tauriService.send_command(command);
    }

    public getCurrentCatalog(): QuestCatalog | null {
        return this.catalogSubject.getValue();
    }

    public getCurrentCatalogPath(): string | null {
        return this.catalogPathSubject.getValue();
    }

    public async importQuestAudioFile(
        catalogPath: string | null,
    ): Promise<QuestAudioImportResult> {
        if (!catalogPath) {
            throw new Error("Quest catalog path is not available.");
        }
        if (!window.electronAPI?.invoke) {
            throw new Error("Electron API is not available.");
        }
        let result: unknown;
        try {
            result = await window.electronAPI.invoke("select_quest_audio_file", {
                catalogPath,
            });
        } catch (error: unknown) {
            const message = error instanceof Error ? error.message : String(error);
            if (message.includes("No handler registered for 'select_quest_audio_file'")) {
                throw new Error(
                    "Audio picker backend is not loaded. Restart the desktop app to pick files.",
                );
            }
            throw error;
        }
        if (!result || typeof result !== "object") {
            throw new Error("Audio import failed: invalid response.");
        }
        return result as QuestAudioImportResult;
    }
}
