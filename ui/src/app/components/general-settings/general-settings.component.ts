import { Component, ElementRef, EventEmitter, OnDestroy, Output, ViewChild } from "@angular/core";
import { CommonModule } from "@angular/common";
import { DomSanitizer, SafeHtml } from "@angular/platform-browser";
import { MatIcon } from "@angular/material/icon";
import {
    Config,
    ConfigService,
    KeybindsMessages,
    SystemInfo,
} from "../../services/config.service";
import { combineLatest, Subscription } from "rxjs";
import { MatTooltipModule } from "@angular/material/tooltip";
import {
    MatError,
    MatFormField,
    MatFormFieldModule,
    MatHint,
    MatLabel,
} from "@angular/material/form-field";
import { MatSlideToggle } from "@angular/material/slide-toggle";
import { MatOptgroup, MatOption, MatSelect } from "@angular/material/select";
import { AvailableUpdate, OverlayRuntimeInfo, TauriService, VRCompatibilityState, VRIntegrationAction } from "../../services/tauri.service";
import { MatSnackBar } from "@angular/material/snack-bar";
import { FormsModule } from "@angular/forms";
import { MatInputModule } from "@angular/material/input";
import { MatButtonModule } from "@angular/material/button";
import { MatSliderModule } from "@angular/material/slider";
import { MatDialog } from "@angular/material/dialog";
import { ScreenInfo } from "../../models/screen-info";
import { activeCharacterIndices, Character, CharacterService, ConfigWithCharacters, countReactionOverlaps } from "../../services/character.service";
import { filterProvidersForSlot, llmProviderSummary, modelProviderLabel, ModelProviderDefinition, providerVoiceDisplayValue, ProviderSlot } from "../../services/plugin-settings";
import { ApiKeyDetectionService } from "../../services/api-key-detection.service";
import { ConfirmationDialogComponent } from "../confirmation-dialog/confirmation-dialog.component";
import { ChatService } from "../../services/chat.service";
import { audioDeviceAvailable, audioDeviceLabel } from "../../services/audio-devices";
import { CrewRosterComponent } from "../crew-roster/crew-roster.component";

export type GeneralSettingsTarget =
    | "commander"
    | "llm-provider"
    | "agent-llm-provider"
    | "stt-provider"
    | "tts-provider"
    | "vision-provider"
    | "embedding-provider"
    | "character"
    | "reactions"
    | "audio-input"
    | "audio-output"
    | "overlay"
    | "actions";
type AvatarPreviewStateClass = "listening" | "thinking" | "speaking" | "acting";
type PreflightChecklistItem = "commander" | "input" | "output" | "overlay" | "actions" | "covas" | "update";

@Component({
    selector: "app-general-settings",
    standalone: true,
    imports: [
        CommonModule,
        MatInputModule,
        MatFormFieldModule,
        MatButtonModule,
        FormsModule,
        MatFormField,
        MatLabel,
        MatIcon,
        MatSlideToggle,
        MatSelect,
        MatOption,
        MatOptgroup,
        MatHint,
        MatError,
        MatTooltipModule,
        MatSliderModule,
        CrewRosterComponent,
    ],
    templateUrl: "./general-settings.component.html",
    styleUrls: ["./general-settings.component.css"],
})
export class GeneralSettingsComponent implements OnDestroy {
    @Output() openSettingsTarget = new EventEmitter<GeneralSettingsTarget>();
    overlapCount = 0;
    @ViewChild("generalAvatarSvg") private generalAvatarSvg?: ElementRef<HTMLDivElement>;
    config: Config | null = null;
    system: SystemInfo | null = null;
    screens: ScreenInfo[] = [];
    overlayRuntimeInfo: OverlayRuntimeInfo | null = null;
    isVrIntegrationBusy = false;
    activeCharacter: Character | null = null;
    previewCharacterIndex: number | null = null;
    characterList: Character[] = [];
    keybindsData: KeybindsMessages | null = null;
    pluginSTTProviders: ModelProviderDefinition[] = [];
    pluginTTSProviders: ModelProviderDefinition[] = [];
    pluginModelProviders: ModelProviderDefinition[] = [];
    avatarUrl = "assets/cn_avatar_default.svg";
    sanitizedAvatarPreviewSvg: SafeHtml | null = null;
    avatarPreviewStateClass: AvatarPreviewStateClass = "listening";
    private configSubscription: Subscription;
    private systemSubscription: Subscription;
    private screensSubscription?: Subscription;
    private characterSubscription: Subscription;
    private characterListSubscription: Subscription;
    private keybindsSubscription: Subscription;
    private pluginProvidersSubscription: Subscription;
    private pluginCharactersSubscription: Subscription;
    private activePluginCharacterCount = 0;
    private avatarMimeSubscription: Subscription;
    private avatarMimePrimary: string | null = null;
    private avatarSvgText: string | null = null;
    private avatarSvgFetchSeq = 0;
    private vrCompatibilityRefreshTimer?: ReturnType<typeof setTimeout>;
    private vrStatusRequest = 0;
    private vrStatusDestroyed = false;
    private readonly svgStateClasses = ["listening", "speaking", "thinking", "acting"];
    private readonly avatarPreviewStateClasses: readonly AvatarPreviewStateClass[] = ["listening", "thinking", "acting", "speaking"];
    private avatarPreviewStateIndex = 0;
    private readonly avatarPreviewInterval = setInterval(() => this.advanceAvatarPreviewState(), 3000);
    hideApiKey = true;
    apiKeyType: string | null = null;
    assigningPTTIndex: number | null = null;
    isRefreshingAudioDevices = false;
    activePreflightItem: PreflightChecklistItem = "commander";
    readonly buildInfo = this.tauriService.buildInfo;
    readonly availableUpdate$ = this.tauriService.availableUpdate$;
    readonly stableReleaseSinceBeta$ = this.tauriService.stableReleaseSinceBeta$;
    readonly canInstallUpdate = this.tauriService.canInstallUpdate;

    get isInstallingUpdate(): boolean {
        return this.tauriService.isInstallingUpdate;
    }

    installUpdate(update: AvailableUpdate): void {
        void this.tauriService.installUpdate(update);
    }

    constructor(
        private configService: ConfigService,
        private tauriService: TauriService,
        private snackBar: MatSnackBar,
        private characterService: CharacterService,
        private sanitizer: DomSanitizer,
        private dialog: MatDialog,
        private chatService: ChatService,
        private apiKeyDetectionService: ApiKeyDetectionService,
    ) {
        this.configSubscription = this.configService.config$.subscribe(
            (config) => {
                this.config = config;
                this.overlapCount = countReactionOverlaps(this.crewOverviewConfig);
                this.previewCharacterIndex = null;
                this.assigningPTTIndex = null;
                if (config?.cn_autostart && this.buildInfo.channel !== "beta" && this.activePreflightItem === "update") {
                    this.activePreflightItem = "commander";
                }
            },
        );
        this.systemSubscription = this.configService.system$.subscribe(
            (system) => {
                this.system = system;
            },
        );
        this.screensSubscription = this.configService.screens$.subscribe(
            (screens) => {
                this.screens = screens ?? [];
            }
        );
        this.characterSubscription = this.characterService.character$.subscribe(
            (character) => {
                this.activeCharacter = character;
            },
        );
        this.characterListSubscription = this.characterService.characterList$.subscribe(
            (characters) => {
                this.characterList = characters ?? [];
            },
        );
        this.keybindsSubscription = this.configService.keybinds$.subscribe(
            (keybindsData) => {
                this.keybindsData = keybindsData;
            },
        );
        this.pluginProvidersSubscription = this.configService.plugin_model_providers$.subscribe(
            (providers) => {
                this.pluginModelProviders = providers;
                this.pluginSTTProviders = providers.filter((provider) => provider.kind === "stt");
                this.pluginTTSProviders = providers.filter((provider) => provider.kind === "tts");
            },
        );
        this.pluginCharactersSubscription = this.configService.activePluginCharacters$.subscribe(characters => {
            this.activePluginCharacterCount = characters.filter(character => character.active).length;
        });
        this.avatarMimeSubscription = combineLatest([this.characterService.avatarUrl$, this.characterService.avatarMime$]).subscribe(
            ([avatarUrl, mime]) => {
                this.avatarUrl = avatarUrl || this.characterService.getAvatarUrl();
                this.avatarMimePrimary = mime ?? this.characterService.getAvatarMime();
                this.avatarSvgText = null;
                this.refreshAvatarPreviewSvg();
            },
        );
        void this.refreshOverlayRuntimeInfo(true);
    }

    hasInstalledPluginProviders(providers: ModelProviderDefinition[]): boolean {
        return providers.some(provider => !provider.is_builtin);
    }

    providersForSlot(providers: ModelProviderDefinition[], slot: ProviderSlot): ModelProviderDefinition[] {
        return filterProvidersForSlot(providers, slot);
    }

    async onTtsProviderChange(providerRef: string): Promise<void> {
        await this.onConfigChange({ tts_provider: providerRef });
    }

    getCharacterVoiceDisplay(character: Character): string | undefined {
        return providerVoiceDisplayValue(
            this.config?.tts_provider ?? "", this.pluginTTSProviders,
            character.tts_voice_settings, this.config?.plugin_settings,
        );
    }

    ngOnDestroy() {
        this.vrStatusDestroyed = true;
        this.vrStatusRequest++;
        this.configSubscription.unsubscribe();
        this.systemSubscription.unsubscribe();
        this.screensSubscription?.unsubscribe();
        this.characterSubscription.unsubscribe();
        this.characterListSubscription.unsubscribe();
        this.keybindsSubscription.unsubscribe();
        this.pluginProvidersSubscription.unsubscribe();
        this.pluginCharactersSubscription.unsubscribe();
        this.avatarMimeSubscription.unsubscribe();
        clearTimeout(this.vrCompatibilityRefreshTimer);
        clearInterval(this.avatarPreviewInterval);
    }

    openTarget(target: GeneralSettingsTarget): void {
        this.openSettingsTarget.emit(target);
    }

    setActivePreflightItem(item: PreflightChecklistItem): void {
        if (item !== this.activePreflightItem) {
            this.previewCharacterIndex = null;
        }
        this.activePreflightItem = item;
    }

    get betaBuildAge(): string {
        if (this.buildInfo.channel !== "beta") return "";
        const elapsed = Math.max(0, Date.now() - Date.parse(this.buildInfo.builtAt));
        const days = Math.floor(elapsed / 86_400_000);
        if (days === 0) return "Less than a day old";
        return days === 1 ? "1 day old" : `${days} days old`;
    }

    get commanderName(): string {
        return this.config?.commander_name?.trim() || "Not set";
    }

    get inputDeviceName(): string {
        return audioDeviceLabel(this.config?.input_device_name, this.system?.input_device_labels);
    }

    get outputDeviceName(): string {
        return audioDeviceLabel(this.config?.output_device_name, this.system?.output_device_labels);
    }

    get inputDeviceAvailable(): boolean {
        return audioDeviceAvailable(this.config?.input_device_name, this.system?.input_device_names);
    }

    get outputDeviceAvailable(): boolean {
        return audioDeviceAvailable(this.config?.output_device_name, this.system?.output_device_names);
    }

    readonly inputDeviceErrorStateMatcher = { isErrorState: () => !this.inputDeviceAvailable };
    readonly outputDeviceErrorStateMatcher = { isErrorState: () => !this.outputDeviceAvailable };

    get overlayModeLabel(): string {
        switch (this.config?.overlay_mode) {
            case "desktop":
                return "Desktop Overlay";
            case "standalone":
                return "Standalone Window";
            case "vr":
                return "VR Overlay";
            case "both":
                return "Desktop + VR Overlay";
            case "disabled":
            default:
                return "Disabled";
        }
    }

    get activeCharacterIndex(): number {
        return this.config?.active_character_index ?? 0;
    }

    get commanderReady(): boolean {
        return !!this.config?.commander_name?.trim() && !!this.config?.api_key?.trim();
    }

    get soundInputReady(): boolean {
        return !!this.config && this.config.stt_provider !== "none" && this.inputDeviceAvailable;
    }

    get soundOutputReady(): boolean {
        return !!this.config && this.config.tts_provider !== "none" && this.outputDeviceAvailable;
    }

    get actionsReady(): boolean {
        if (!this.keybindsData) {
            return false;
        }
        return this.actionIssueCounts.missing === 0
            && this.actionIssueCounts.conflicts === 0
            && this.actionIssueCounts.unsupported === 0;
    }

    get soundInputSummary(): string {
        const provider = this.providerLabel(this.config?.stt_provider, "stt");
        return `${provider} / ${this.inputDeviceName}`;
    }

    get soundOutputSummary(): string {
        const provider = this.providerLabel(this.config?.tts_provider, "tts");
        return `${provider} / ${this.outputDeviceName}`;
    }

    get actionSummary(): string {
        if (!this.keybindsData) {
            return "Checking keybinds";
        }
        if (this.actionsReady) {
            return "Ready";
        }

        const counts = this.actionIssueCounts;
        const parts: string[] = [];
        if (counts.missing > 0) {
            parts.push(`${counts.missing} missing`);
        }
        if (counts.conflicts > 0) {
            parts.push(`${counts.conflicts} conflicts`);
        }
        if (counts.unsupported > 0) {
            parts.push(`${counts.unsupported} unsupported`);
        }
        return parts.join(" / ");
    }

    get actionIssueCounts(): { missing: number; conflicts: number; unsupported: number } {
        return {
            missing: this.keybindsData?.missing.length ?? 0,
            conflicts: this.keybindsData?.collisions.length ?? 0,
            unsupported: this.keybindsData?.unsupported.length ?? 0,
        };
    }

    get enabledActionTypes(): string[] {
        if (!this.config) {
            return [];
        }

        const enabledTypes: string[] = [];
        if (this.config.game_actions_var) {
            enabledTypes.push("Game actions");
        }
        if (this.config.web_search_actions_var) {
            enabledTypes.push("Web actions");
        }
        if (this.config.ui_actions_var) {
            enabledTypes.push("UI actions");
        }
        if (this.config.overlay_show_hud && !this.config.genui_locked) {
            enabledTypes.push("Allow Gen UI");
        }
        return enabledTypes;
    }

    get hasMultipleActiveCrew(): boolean {
        const regularCrew = activeCharacterIndices(this.crewOverviewConfig).length;
        return regularCrew + this.activePluginCharacterCount > 1;
    }

    get crewOverviewConfig(): ConfigWithCharacters | null {
        return this.config as ConfigWithCharacters | null;
    }

    get overviewCharacter(): Character | null {
        if (
            this.hasMultipleActiveCrew
            && this.previewCharacterIndex !== null
            && activeCharacterIndices(this.crewOverviewConfig).includes(this.previewCharacterIndex)
        ) {
            return this.characterList[this.previewCharacterIndex] ?? this.activeCharacter;
        }
        return this.activeCharacter;
    }

    get characterPrompt(): string {
        return this.overviewCharacter?.character?.trim() || "No character prompt configured yet.";
    }

    get characterName(): string {
        return this.activeCharacter?.name?.trim() || "Not set";
    }

    get eventReactionCounts(): { on: number; off: number; hidden: number } {
        const events = this.overviewCharacter?.event_reactions;
        const counts = { on: 0, off: 0, hidden: 0 };
        if (!events) {
            return counts;
        }

        for (const state of Object.values(events)) {
            if (state === "on") {
                counts.on += 1;
            } else if (state === "hidden") {
                counts.hidden += 1;
            } else {
                counts.off += 1;
            }
        }

        return counts;
    }

    providerLabel(provider: string | undefined | null, slot: ProviderSlot): string {
        return modelProviderLabel(provider, slot, this.pluginModelProviders);
    }

    llmSummary(provider: string, slot: "llm" | "agent_llm"): string {
        return llmProviderSummary(provider, slot, this.pluginModelProviders, this.config?.plugin_settings ?? {});
    }

    get avatarPreviewUsesInlineSvg(): boolean {
        const mime = this.avatarMimePrimary ?? this.characterService.getAvatarMime();
        return mime === "image/svg+xml";
    }

    private advanceAvatarPreviewState(): void {
        this.avatarPreviewStateIndex = (this.avatarPreviewStateIndex + 1) % this.avatarPreviewStateClasses.length;
        this.avatarPreviewStateClass = this.avatarPreviewStateClasses[this.avatarPreviewStateIndex];
        this.updateSanitizedAvatarSvg();
        setTimeout(() => this.applyAvatarPreviewSvgStateClass());
    }

    private refreshAvatarPreviewSvg(): void {
        if (!this.avatarPreviewUsesInlineSvg || !this.avatarUrl) {
            this.avatarSvgFetchSeq += 1;
            this.sanitizedAvatarPreviewSvg = null;
            return;
        }
        void this.loadAvatarPreviewSvg(this.avatarUrl);
    }

    private async loadAvatarPreviewSvg(url: string): Promise<void> {
        const seq = ++this.avatarSvgFetchSeq;
        try {
            const res = await fetch(url);
            const text = await res.text();
            if (seq !== this.avatarSvgFetchSeq || url !== this.avatarUrl || !this.avatarPreviewUsesInlineSvg) {
                return;
            }
            this.avatarSvgText = text;
            this.updateSanitizedAvatarSvg();
            setTimeout(() => this.applyAvatarPreviewSvgStateClass());
        } catch (err) {
            console.error("General settings: failed to load SVG avatar preview", err);
            if (seq === this.avatarSvgFetchSeq) {
                this.sanitizedAvatarPreviewSvg = null;
            }
        }
    }

    private updateSanitizedAvatarSvg(): void {
        if (!this.avatarSvgText || !this.avatarPreviewUsesInlineSvg) {
            return;
        }
        const safe = this.stripScriptsFromSvg(this.syncSvgRootClass(this.avatarSvgText, this.avatarPreviewStateClass));
        this.sanitizedAvatarPreviewSvg = this.sanitizer.bypassSecurityTrustHtml(safe);
    }

    private syncSvgRootClass(svg: string, stateClass: AvatarPreviewStateClass): string {
        return svg.replace(/<svg\b([^>]*)>/i, (_m, attrs: string) => {
            const classMatch = attrs.match(/\sclass\s*=\s*(["'])(.*?)\1/i);
            const preservedClasses = classMatch?.[2]
                .split(/\s+/)
                .filter(Boolean)
                .filter((className) => !this.svgStateClasses.includes(className)) ?? [];
            const nextAttrs = attrs.replace(/\sclass\s*=\s*(["']).*?\1/i, "").trim();
            const nextClasses = stateClass ? [...preservedClasses, stateClass] : preservedClasses;
            const classAttr = nextClasses.length > 0 ? ` class="${nextClasses.join(" ")}"` : "";
            return nextAttrs ? `<svg ${nextAttrs}${classAttr}>` : `<svg${classAttr}>`;
        });
    }

    private stripScriptsFromSvg(svg: string): string {
        return svg.replace(/<script[\s\S]*?>[\s\S]*?<\/script>/gi, "");
    }

    private applyAvatarPreviewSvgStateClass(): void {
        if (!this.avatarPreviewUsesInlineSvg) {
            return;
        }
        const svg = this.generalAvatarSvg?.nativeElement.querySelector("svg");
        if (!svg) {
            return;
        }
        svg.classList.remove(...this.svgStateClasses);
        if (this.avatarPreviewStateClass) {
            svg.classList.add(this.avatarPreviewStateClass);
        }
    }

    onApiKeyInput(event: Event): Promise<void> {
        return this.onApiKeyChange(
            (event.target as HTMLInputElement).value,
            (event as InputEvent).inputType === "insertFromPaste",
        );
    }

    async onApiKeyChange(apiKey: string, configureProviders = false) {
        if (!this.config) return;
        const result = await this.apiKeyDetectionService.buildUpdateWhenReady(apiKey, configureProviders);
        if (!result) return;
        this.apiKeyType = result.label;
        await this.onConfigChange(result.update);
    }

    async onAssignPTT(e: Event, index: number) {
        e.preventDefault();
        this.assigningPTTIndex = index;
        await this.configService.assignPTT(index);
    }

    async onCharacterSelect(index: number) {
        try {
            await this.characterService.setActiveCharacter(index);
        } catch (error) {
            console.error("Error selecting character:", error);
            this.snackBar.open("Error selecting character", "OK", {
                duration: 5000,
            });
        }
    }

    async onClearHistory(): Promise<void> {
        const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
            data: {
                title: "Clear Conversation",
                message:
                    "Are you sure you want to clear the conversation history? Game state and projections will be kept.",
            },
        });

        dialogRef.afterClosed().subscribe(async (result) => {
            if (result) {
                await this.configService.clearHistory();
                this.chatService.clearChat();
                this.snackBar.open("Conversation history cleared", "OK", {
                    duration: 3000,
                });
            }
        });
    }

    formatOutputVolumeLabel = (value: number): string => value.toFixed(2);

    async onConfigChange(partialConfig: Partial<Config>) {
        if (partialConfig.overlay_mode !== undefined) {
            clearTimeout(this.vrCompatibilityRefreshTimer);
            if (partialConfig.overlay_mode === "vr" || partialConfig.overlay_mode === "both") {
                void this.refreshOverlayRuntimeInfo();
            }
        }
        if (this.config) {
            console.log("Sending config update to backend:", partialConfig);

            try {
                await this.configService.changeConfig(partialConfig);
            } catch (error) {
                console.error("Error updating config:", error);
                this.snackBar.open("Error updating configuration", "OK", {
                    duration: 5000,
                });
            }
        }
    }

    async refreshAudioDevices() {
        this.isRefreshingAudioDevices = true;

        try {
            await this.configService.refreshSystemInfo();
        } catch (error) {
            console.error("Error refreshing audio devices:", error);
            this.snackBar.open("Error refreshing audio devices", "OK", {
                duration: 5000,
            });
        } finally {
            this.isRefreshingAudioDevices = false;
        }
    }

    get overlayRuntimeSummary(): string {
        const info = this.overlayRuntimeInfo;
        if (!info) {
            return "Checking VR runtime support...";
        }
        if (!info.packageInstalled) {
            return "The optional electron-vr package is not installed yet.";
        }
        if (info.compatibility) {
            return info.compatibility.summary;
        }
        return info.error ?? "VR support could not be checked.";
    }

    get overlayRuntimeInstalled(): boolean {
        const info = this.overlayRuntimeInfo;
        return this.config?.overlay_mode === "vr" || this.config?.overlay_mode === "both" || Boolean(info?.packageInstalled && (
            info.openxrAvailable ||
            Boolean(info.openxrRuntimeManifestPath) ||
            info.openvrRuntimeInstalled ||
            Boolean(info.openvrRuntimePath) ||
            info.compatibility?.integrationInstalled
        ));
    }

    get overlayCompatibility(): VRCompatibilityState | null {
        return this.overlayRuntimeInfo?.compatibility ?? null;
    }

    get vrOverlaySelected(): boolean {
        return this.config?.overlay_mode === "vr" || this.config?.overlay_mode === "both";
    }

    get desktopOverlayBackendLabel(): string {
        switch (this.overlayRuntimeInfo?.desktopOverlay?.backend) {
            case "x11":
                return "X11 / XWayland";
            case "wayland-electron":
                return "Native Wayland (Electron)";
            default:
                return this.overlayRuntimeInfo?.desktopOverlay?.backend ?? "Unavailable";
        }
    }

    get desktopOverlayFeatureSummary(): string {
        const desktop = this.overlayRuntimeInfo?.desktopOverlay;
        if (!desktop?.capabilities) {
            return desktop?.error ?? "Desktop overlay capabilities are unavailable.";
        }
        const features = [
            [desktop.capabilities.clickThrough, "click-through"],
            [desktop.capabilities.aboveFullscreen, "above fullscreen"],
            [desktop.capabilities.parentDiscovery, "game-window tracking"],
            [desktop.capabilities.globalPositioning, "monitor positioning"],
        ] as const;
        const supported = features.filter(([enabled]) => enabled).map(([, label]) => label);
        const unsupported = features.filter(([enabled]) => !enabled).map(([, label]) => label);
        return `Supported: ${supported.join(", ") || "none"}. ${unsupported.length ? `Unavailable: ${unsupported.join(", ")}.` : ""}`.trim();
    }

    async refreshOverlayRuntimeInfo(schedulePolling = this.vrOverlaySelected): Promise<void> {
        clearTimeout(this.vrCompatibilityRefreshTimer);
        const request = ++this.vrStatusRequest;
        try {
            const info = await this.tauriService.getOverlayRuntimeInfo();
            if (this.vrStatusDestroyed || request !== this.vrStatusRequest) return;
            this.overlayRuntimeInfo = info;
        } catch (error) {
            if (this.vrStatusDestroyed || request !== this.vrStatusRequest) return;
            console.error("Error loading overlay runtime info:", error);
            this.overlayRuntimeInfo = null;
        } finally {
            if (!this.vrStatusDestroyed && request === this.vrStatusRequest && schedulePolling && this.vrOverlaySelected) {
                const delay = this.overlayCompatibility?.readiness === "waiting-for-host" ? 2000 : 5000;
                this.vrCompatibilityRefreshTimer = setTimeout(() => void this.refreshOverlayRuntimeInfo(), delay);
            }
        }
    }

    async copyVrDiagnostics(): Promise<void> {
        try {
            await this.tauriService.copyVrDiagnostics();
            this.snackBar.open("VR diagnostics copied.", "OK", { duration: 3000 });
        } catch (error) {
            this.snackBar.open("Could not copy VR diagnostics. Try again.", "OK", { duration: 5000 });
        }
    }

    installVrIntegration(): void {
        const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
            data: {
                title: "Enable overlays in OpenXR applications?",
                message: "COVAS:NEXT will install a per-user OpenXR integration component. If Elite Dangerous is already running in VR, restart Elite after enabling it. Otherwise, start Elite normally.",
                confirmButtonText: "Enable integration",
                cancelButtonText: "Not now",
            },
        });
        dialogRef.afterClosed().subscribe((confirmed) => {
            if (confirmed) void this.runVrIntegrationAction("install");
        });
    }

    updateVrIntegration(): void {
        const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
            data: {
                title: "Update OpenXR integration?",
                message: "COVAS:NEXT will replace its per-user OpenXR integration component. If Elite Dangerous is already running in VR, restart Elite afterward.",
                confirmButtonText: "Update integration",
                cancelButtonText: "Not now",
            },
        });
        dialogRef.afterClosed().subscribe((confirmed) => {
            if (confirmed) void this.runVrIntegrationAction("install");
        });
    }

    uninstallVrIntegration(): void {
        const dialogRef = this.dialog.open(ConfirmationDialogComponent, {
            data: {
                title: "Remove OpenXR integration?",
                message: "This removes COVAS:NEXT's per-user OpenXR integration. If Elite Dangerous is running in VR, restart Elite afterward.",
                confirmButtonText: "Remove integration",
                cancelButtonText: "Keep integration",
            },
        });
        dialogRef.afterClosed().subscribe((confirmed) => {
            if (confirmed) void this.runVrIntegrationAction("uninstall");
        });
    }

    async runVrIntegrationAction(action: VRIntegrationAction): Promise<void> {
        this.isVrIntegrationBusy = true;
        try {
            const compatibility = await this.tauriService.runVrIntegrationAction(action);
            this.overlayRuntimeInfo = {
                ...this.overlayRuntimeInfo,
                compatibility,
            } as OverlayRuntimeInfo;
            this.snackBar.open(
                action === "install" || action === "enable"
                    ? compatibility.requiresOpenXRAppRestart
                        ? "Restart Elite to load the updated VR integration."
                        : compatibility.readiness === "ready" && compatibility.connectedApplication
                            ? "VR integration updated. A VR game scene is connected."
                            : "VR integration updated. Start Elite Dangerous in VR when ready."
                    : "OpenXR integration updated.",
                "OK",
                { duration: 5000 },
            );
        } catch (error) {
            console.error("VR integration action failed:", error);
            this.snackBar.open(error instanceof Error ? error.message : "OpenXR integration could not be updated.", "OK", {
                duration: 7000,
            });
        } finally {
            this.isVrIntegrationBusy = false;
            await this.refreshOverlayRuntimeInfo();
        }
    }
}
