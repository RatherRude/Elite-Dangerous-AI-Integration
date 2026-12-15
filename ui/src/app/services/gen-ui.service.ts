import { Injectable } from "@angular/core";
import { BehaviorSubject, filter, firstValueFrom, Observable, take, timeout } from "rxjs";
import { BaseMessage, TauriService } from "./tauri.service";

/**
 * Message interface for GenUI code updates from backend
 */
interface GenUIMessage extends BaseMessage {
    type: "genui";
    code: string;
}

/**
 * Message interface for state updates from backend
 */
interface StatesMessage extends BaseMessage {
    type: "states";
    states: Record<string, any>;
}

export interface GenUiFile {
    format: "covas-next-genui";
    version: 1;
    code: string;
    exported_at?: string;
}

export async function readGenUiFile(file: File): Promise<GenUiFile> {
    if (file.size > 2 * 1024 * 1024) {
        throw new Error("GenUI files must be smaller than 2 MiB.");
    }
    let data: any;
    try {
        data = JSON.parse(await file.text());
    } catch {
        throw new Error("The selected file is not valid GenUI JSON.");
    }
    if (!data || data.format !== "covas-next-genui" || data.version !== 1) {
        throw new Error("Invalid or unsupported GenUI file format.");
    }
    if (typeof data.code !== "string" || !data.code.trim()) {
        throw new Error("The GenUI file must contain component code.");
    }
    if (new TextEncoder().encode(data.code).length > 1024 * 1024) {
        throw new Error("GenUI code exceeds the 1 MiB size limit.");
    }
    return { format: data.format, version: data.version, code: data.code };
}

/**
 * GenUiService - Manages the LLM-generated UI code and game state
 * 
 * This service provides:
 * - uiCode$: Observable of the current Preact component code (changes rarely)
 * - uiState$: Observable of the current game state (changes frequently)
 * 
 * Connected to Python backend via TauriService.
 */
@Injectable({
    providedIn: "root",
})
export class GenUiService {
    // The LLM-generated Preact component code
    private uiCodeSubject = new BehaviorSubject<string | null>(null);
    public uiCode$ = this.uiCodeSubject.asObservable();

    // The current game state to pass to the component
    private uiStateSubject = new BehaviorSubject<any>(null);
    public uiState$ = this.uiStateSubject.asObservable();

    constructor(private tauriService: TauriService) {
        this.subscribeToBackend();
    }

    public async refreshCode(): Promise<void> {
        await this.tauriService.waitForBackendCommandReady();
        await this.tauriService.send_command({ type: "get_genui", timestamp: new Date().toISOString() });
    }

    public async exportLayout(): Promise<GenUiFile> {
        const response = await this.request("export_genui", "genui_exported");
        return response["data"] as GenUiFile;
    }

    public async importLayout(data: GenUiFile): Promise<void> {
        await this.request("import_genui", "genui_imported", data);
    }

    private async request(type: string, responseType: string, data?: GenUiFile): Promise<BaseMessage> {
        await this.tauriService.waitForBackendCommandReady();
        const requestId = globalThis.crypto?.randomUUID?.() ?? `genui-${Date.now()}-${Math.random().toString(36).slice(2)}`;
        const response = await firstValueFrom(new Observable<BaseMessage>((subscriber) => {
            // Subscribe first: the backend can reply before send_command resolves.
            const subscription = this.tauriService.output$.pipe(
                filter(message => message.type === responseType && message["request_id"] === requestId),
                take(1),
            ).subscribe(subscriber);
            void this.tauriService.send_command({
                type, data, request_id: requestId, timestamp: new Date().toISOString(),
            }).catch(error => subscriber.error(error));
            return () => subscription.unsubscribe();
        }).pipe(timeout(60_000)));
        if (!response["success"]) {
            throw new Error(response["message"] || "The GenUI operation failed.");
        }
        return response;
    }

    /**
     * Subscribe to backend messages for GenUI code and state updates
     */
    private subscribeToBackend() {
        this.tauriService.output$.subscribe((message) => {
            if (message.type === 'genui') {
                const genUIMessage = message as GenUIMessage;
                this.setUiCode(genUIMessage.code);
            } else if (message.type === 'states') {
                const statesMessage = message as StatesMessage;
                // Transform projected states to the format expected by UI components
                const state = this.transformState(statesMessage.states);
                this.setUiState(state);
            }
        });
    }

    /**
     * Transform projected states from backend to UI-friendly format
     */
    private transformState(projectedStates: Record<string, any>): any {
        const state: any = {
            ...this.getCurrentState(),
            ...projectedStates,
        };
        
        return state;
    }

    /**
     * Update the UI code (called when LLM generates new code)
     */
    public setUiCode(code: string) {
        if (code !== this.uiCodeSubject.value) this.uiCodeSubject.next(code);
    }

    /**
     * Update the game state (called frequently from game events)
     */
    public setUiState(state: any) {
        this.uiStateSubject.next(state);
    }

    /**
     * Get the current UI code
     */
    public getCurrentCode(): string | null {
        return this.uiCodeSubject.value;
    }

    /**
     * Get the current state
     */
    public getCurrentState(): any {
        return this.uiStateSubject.value;
    }
}
