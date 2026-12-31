import {
    AfterViewInit,
    Component,
    ElementRef,
    EventEmitter,
    NgZone,
    OnDestroy,
    OnInit,
    Output,
    ViewChild,
} from "@angular/core";
import { CommonModule } from "@angular/common";
import { FormsModule } from "@angular/forms";
import { MatButtonModule } from "@angular/material/button";
import { MatCardModule } from "@angular/material/card";
import { MatFormFieldModule } from "@angular/material/form-field";
import { MatIconModule } from "@angular/material/icon";
import { MatInputModule } from "@angular/material/input";
import { MatSelectModule } from "@angular/material/select";
import { MatSlideToggle } from "@angular/material/slide-toggle";
import { MatMenuModule } from "@angular/material/menu";
import { MatDialog } from "@angular/material/dialog";
import { MatSnackBarModule } from "@angular/material/snack-bar";
import { MatSnackBar } from "@angular/material/snack-bar";
import { MatTooltipModule } from "@angular/material/tooltip";
import { combineLatest, fromEvent, Subscription } from "rxjs";
import { DataSet } from "vis-data";
import { Network } from "vis-network";
import type { Edge, Node } from "vis-network";
import {
    QuestActor,
    QuestAction,
    QuestCatalog,
    QuestAudioImportResult,
    QuestEqualityCondition,
    QuestDefinition,
    QuestFallbackStage,
    QuestPlanStep,
    QuestStage,
    QuestsService,
} from "../../services/quests.service";
import {
    AvatarCatalogDialogComponent,
    AvatarCatalogResult,
} from "../avatar-catalog-dialog/avatar-catalog-dialog.component";
import { CharacterAvatarDirective } from '../character-settings/character-avatar.directive';
import { VoiceKey, VoiceSettingsComponent } from '../character-settings/voice-settings.component';
import type { Character } from '../../services/character.service';
import { ConfigService } from "../../services/config.service";
import { groupQuestLibrary, QuestLibrarySection } from "./quest-library";
import { questActorVoiceControl, QuestActorVoiceControl, questActorVoiceValue } from "./quest-actor-voice";
import {
    QuestActorVoicesData,
    QuestActorVoicesDialogComponent,
    QuestActorVoicesResult,
} from "./quest-actor-voices-dialog.component";

type ConditionValueKind = "string" | "number" | "boolean" | "null";
const FALLBACK_STAGE_NODE_ID = "__fallback__";

@Component({
    selector: "app-quests-settings",
    standalone: true,
    imports: [
        CommonModule,
        FormsModule,
        MatButtonModule,
        MatCardModule,
        MatFormFieldModule,
        MatIconModule,
        MatInputModule,
        MatSelectModule,
        MatSlideToggle,
        MatMenuModule,
        CharacterAvatarDirective,
        VoiceSettingsComponent,
        MatSnackBarModule,
        MatTooltipModule,
    ],
    templateUrl: "./quests-settings.component.html",
    styleUrl: "./quests-settings.component.scss",
})
export class QuestsSettingsComponent implements OnInit, OnDestroy, AfterViewInit {
    @Output() closeRequested = new EventEmitter<void>();
    
    catalog: QuestCatalog | null = null;
    librarySections: QuestLibrarySection[] = [];
    private voiceControl?: QuestActorVoiceControl;
    exportSelection = new Set<QuestDefinition>();
    removedIds = new Set<string>();
    selectedQuestId: string | null = null;
    selectedActorId: string | null = null;
    loadError: string | null = null;
    catalogPath: string | null = null;
    loadPending = false;
    lastLoadedAt: string | null = null;
    selectedStageId: string | null = null;
    showDetails = false;
    readonly expandedChoices = new WeakSet<QuestPlanStep>();
    private hoveredChoice: QuestPlanStep | null = null;
    private displayedQuest: QuestDefinition | null = null;
    @ViewChild('inspector') inspector?: ElementRef<HTMLElement>;
    private network: Network | null = null;
    private networkContainer: HTMLDivElement | null = null;
    private nodes = new DataSet<Node>();
    private edges = new DataSet<Edge>();
    private subscriptions: Subscription[] = [];
    private layoutPending = false;
    private stageGraphSubscriptions: Subscription[] = [];
    private readonly fontScaleChangeHandler = () => this.updateNetworkScale();
    readonly defaultActorNameColor = "#2196F3";

    @ViewChild("stageNetwork") stageNetworkRef?: ElementRef<HTMLDivElement>;

    constructor(
        readonly questsService: QuestsService,
        readonly configService: ConfigService,
        private ngZone: NgZone,
        private dialog: MatDialog,
        private snackBar: MatSnackBar,
    ) {}

    ngOnInit(): void {
        window.addEventListener("covas-font-scale-change", this.fontScaleChangeHandler);
        this.subscriptions.push(
            combineLatest([this.configService.config$, this.configService.plugin_model_providers$])
                .subscribe(([config, providers]) => this.voiceControl = questActorVoiceControl(config, providers)),
            this.questsService.catalog$.subscribe((catalog) => {
                this.exportSelection.clear();
                for (const quest of catalog?.quests ?? []) {
                    this.ensureFallbackStage(quest);
                    this.ensureInitialStageId(quest);
                }
                this.catalog = catalog;
                this.normalizeActorNameColors(catalog?.actors ?? []);
                this.refreshLibrary();
                if (
                    this.selectedQuestId &&
                    !catalog?.quests.some((quest) => quest.id === this.selectedQuestId)
                ) {
                    this.selectedQuestId = null;
                    this.selectedStageId = null;
                }
                if (
                    this.selectedActorId &&
                    !catalog?.actors?.some((actor) => actor.id === this.selectedActorId)
                ) {
                    this.selectedActorId = null;
                }
                if (!this.selectedActor && !this.selectedQuest && catalog?.quests.length) {
                    this.selectQuest(catalog.quests[0].id);
                }
                this.scheduleLayout();
            }),
            this.questsService.loadError$.subscribe((error) => {
                this.loadError = error;
                if (!error) this.removedIds.clear();
            }),
            this.questsService.catalogPath$.subscribe((path) => {
                this.catalogPath = path;
            }),
            this.questsService.loadPending$.subscribe((pending) => {
                this.loadPending = pending;
            }),
            this.questsService.lastLoadedAt$.subscribe((timestamp) => {
                this.lastLoadedAt = timestamp;
            }),
            this.questsService.saveResult$.subscribe((result) => {
                if (result.success && result.message) {
                    this.snackBar.open(result.message, 'Dismiss', { duration: 4000 });
                }
                this.loadError = result.success
                    ? null
                    : result.message || "Failed to save quest catalog";
            }),
        );

        // Always reload the catalog when component initializes to ensure fresh data
        this.questsService.loadCatalog();
    }

    ngAfterViewInit(): void {
        if (!this.catalog && !this.loadPending) {
            this.questsService.loadCatalog();
        }
        this.initializeNetwork();
        this.bindStageGraphListeners();
        this.scheduleLayout();
    }

    ngOnDestroy(): void {
        window.removeEventListener("covas-font-scale-change", this.fontScaleChangeHandler);
        this.subscriptions.forEach((subscription) => subscription.unsubscribe());
        this.stageGraphSubscriptions.forEach((subscription) =>
            subscription.unsubscribe(),
        );
        if (this.network) {
            this.network.destroy();
            this.network = null;
        }
        this.networkContainer = null;
    }

    get selectedQuest(): QuestDefinition | null {
        if (!this.catalog || !this.selectedQuestId) {
            return null;
        }
        return (
            this.catalog.quests.find(
                (quest) => quest.id === this.selectedQuestId,
            ) || null
        );
    }

    get selectedStage(): QuestStage | null {
        const quest = this.selectedQuest;
        if (!quest || !this.selectedStageId || this.selectedStageId === FALLBACK_STAGE_NODE_ID) {
            return null;
        }
        return quest.stages.find((stage) => stage.id === this.selectedStageId) || null;
    }

    get selectedFallbackStage(): QuestFallbackStage | null {
        const quest = this.selectedQuest;
        if (!quest || this.selectedStageId !== FALLBACK_STAGE_NODE_ID) {
            return null;
        }
        return this.ensureFallbackStage(quest);
    }

    get selectedStageEditor(): QuestStage | QuestFallbackStage | null {
        return this.selectedStage || this.selectedFallbackStage;
    }

    get isFallbackSelected(): boolean {
        return this.selectedStageId === FALLBACK_STAGE_NODE_ID;
    }

    get selectedActor(): QuestActor | null {
        if (!this.catalog || !this.selectedActorId) {
            return null;
        }
        return this.catalog.actors?.find((actor) => actor.id === this.selectedActorId) || null;
    }

    selectQuest(questId: string): void {
        this.selectedQuestId = questId;
        this.selectedActorId = null;
        this.selectedStageId = this.selectedQuest?.initial_stage_id ?? null;
        this.showDetails = !this.selectedStageId;
        this.inspector?.nativeElement.scrollTo(0, 0);
        this.scheduleLayout();
    }

    selectStage(id: string, focus = false): void {
        this.showDetails = false;
        this.selectedStageId = id;
        this.setHoveredChoice(null);
        this.inspector?.nativeElement.scrollTo(0, 0);
        if (focus && this.nodes.get(id)) {
            this.network?.focus(id, { scale: 1, animation: { duration: 200, easingFunction: 'easeInOutQuad' } });
        }
    }

    zoom(factor?: number): void {
        if (!this.network) return;
        if (!factor) this.network.fit();
        else this.network.moveTo({ scale: Math.max(0.1, Math.min(3, this.network.getScale() * factor)) });
    }

    selectActor(actorId: string): void {
        this.selectedActorId = actorId;
        this.selectedQuestId = null;
        this.selectedStageId = null;
        this.scheduleLayout();
    }

    onActorIdChange(nextActorId: string): void {
        const previousId = this.selectedActorId;
        if (previousId && previousId !== nextActorId) {
            this.replaceActorReferences(previousId, nextActorId);
        }
        this.selectedActorId = nextActorId;
        this.refreshLibrary();
    }

    onQuestIdChange(quest: QuestDefinition): void {
        if (this.selectedQuestId && this.questsService.disabled.delete(this.selectedQuestId)) {
            this.questsService.disabled.add(quest.id);
        }
        this.selectedQuestId = quest.id;
        this.refreshLibrary();
    }

    setEnabled(id: string, enabled: boolean): void {
        if (enabled) this.questsService.disabled.delete(id);
        else {
            this.questsService.disabled.add(id);
            this.questsService.pendingActivation.delete(id);
        }
    }

    onStageIdChange(stage: QuestStage): void {
        const quest = this.selectedQuest;
        if (quest && quest.initial_stage_id && !quest.stages.some((candidate) => candidate.id === quest.initial_stage_id)) {
            quest.initial_stage_id = stage.id;
        }
        this.selectedStageId = stage.id;
        this.scheduleLayout();
    }

    requestNetworkRefresh(): void {
        this.scheduleLayout();
    }

    refreshLibrary(): void {
        this.librarySections = groupQuestLibrary(this.catalog);
    }

    reloadCatalog(): void {
        this.questsService.loadCatalog();
    }

    saveCatalog(cleanOrphans = false): void {
        const catalog = this.catalog;
        if (!catalog) return;

        for (const quest of catalog.quests) {
            for (const stage of [...quest.stages, this.ensureFallbackStage(quest)]) {
                const step = stage.plan?.find(candidate => candidate.actions.some(action =>
                    action.action === "npc_message" && !action.transcription?.trim(),
                ));
                if (!step) continue;

                const stageId = "id" in stage && typeof stage.id === "string" ? stage.id : FALLBACK_STAGE_NODE_ID;
                this.selectQuest(quest.id);
                this.selectStage(stageId);
                this.expandedChoices.add(step);
                this.loadError = `Enter dialogue for the NPC message in “${quest.title || quest.id}” → “${stage.description || stageId}” before saving.`;
                return;
            }
        }

        const removed = [...this.removedIds, ...(cleanOrphans ? this.questsService.orphans : [])]
            .filter(id => !catalog.quests.some(q => q.id === id));
        if (removed.length && !window.confirm(`Save and permanently delete progress for: ${removed.join(', ')}?`)) return;
        this.questsService.saveCatalog(catalog, removed);
    }

    async transferPackage(exporting: boolean): Promise<void> {
        if (!this.catalog) return;
        try {
            const ids = exporting ? [...this.exportSelection].map(q => q.id) : undefined;
            await this.questsService.transferPackage(this.catalog, ids);
        } catch (error) {
            this.loadError = String(error);
        }
    }

    resetQuestProgress(): void {
        if (window.confirm('Reset all quest progress and reload the saved catalog?')) this.questsService.resetQuestProgress();
    }

    addQuest(): void {
        if (!this.catalog) {
            this.catalog = { version: "1.0", actors: [], quests: [] };
        }
        const newQuest = this.createQuest();
        this.ensureFallbackStage(newQuest);
        this.catalog.quests = [...this.catalog.quests, newQuest];
        this.selectedQuestId = newQuest.id;
        this.selectedActorId = null;
        this.selectedStageId = newQuest.initial_stage_id ?? null;
        this.showDetails = true;
        this.refreshLibrary();
        this.scheduleLayout();
    }

    removeQuest(removed: QuestDefinition): void {
        const quests = this.catalog?.quests;
        if (!quests) return;
        const index = quests.indexOf(removed);
        if (index === -1) return;
        this.removedIds.add(removed.id);
        this.exportSelection.delete(removed);
        quests.splice(index, 1);
        if (removed.id === this.selectedQuestId) {
            this.selectQuest(quests[0]?.id ?? '');
        }
        this.refreshLibrary();
        this.scheduleLayout();
    }

    addActor(): void {
        if (!this.catalog) {
            this.catalog = { version: "1.0", actors: [], quests: [] };
        }
        if (!this.catalog.actors) {
            this.catalog.actors = [];
        }
        const actor = this.createActor();
        this.catalog.actors = [...this.catalog.actors, actor];
        this.selectedActorId = actor.id;
        this.selectedQuestId = null;
        this.selectedStageId = null;
        this.refreshLibrary();
    }

    removeActor(actor: QuestActor): void {
        const actors = this.catalog?.actors;
        const index = actors?.indexOf(actor) ?? -1;
        if (!actors || index === -1) return;

        const questsUsingActor = this.catalog?.quests.filter(quest =>
            [...quest.stages, quest.fallback_stage].some(stage =>
                stage?.plan?.some(step => step.actions.some(action => action.actor_id === actor.id)),
            ),
        ) ?? [];
        if (questsUsingActor.length) {
            const titles = questsUsingActor.map(quest => quest.title || quest.id).join(", ");
            this.snackBar.open(`Remove or reassign this NPC’s actions in ${titles} before deleting them.`, "Dismiss");
            return;
        }

        actors.splice(index, 1);
        if (actor.id === this.selectedActorId) {
            this.selectedActorId = actors[0]?.id ?? null;
        }
        this.refreshLibrary();
    }

    addStage(quest: QuestDefinition): void {
        const newStage = this.createStage(quest);
        quest.stages = [...quest.stages, newStage];
        this.ensureInitialStageId(quest);
        this.selectedStageId = newStage.id;
        this.showDetails = false;
        this.scheduleLayout();
    }

    removeStage(quest: QuestDefinition, index: number): void {
        const removedStageId = quest.stages[index]?.id;
        quest.stages.splice(index, 1);
        this.ensureInitialStageId(quest);
        if (removedStageId && removedStageId === this.selectedStageId) {
            this.selectedStageId = quest.initial_stage_id ?? null;
        }
        this.refreshLibrary();
        this.scheduleLayout();
    }

    addPlanStep(stage: QuestStage | QuestFallbackStage): void {
        if (!stage.plan) {
            stage.plan = [];
        }
        stage.plan.push(this.createPlanStep());
        this.scheduleLayout();
    }

    removePlanStep(stage: QuestStage | QuestFallbackStage, index: number): void {
        if (stage.plan?.[index] === this.hoveredChoice) {
            this.setHoveredChoice(null);
        }
        stage.plan?.splice(index, 1);
        this.refreshLibrary();
        this.scheduleLayout();
    }

    toggleChoice(step: QuestPlanStep): void {
        if (!this.expandedChoices.delete(step)) {
            this.expandedChoices.add(step);
        }
    }

    getChoiceTriggerLabel(step: QuestPlanStep): string {
        const conditions = step.conditions ?? [];
        if (conditions.some(condition => condition.operator === "within_surface_range")) {
            return "Near coordinates";
        }
        for (const condition of conditions) {
            if (condition.operator !== "within_surface_range" &&
                condition.path === "event" && typeof condition.value === "string" && condition.value.trim()) {
                return condition.value.trim();
            }
        }
        return "";
    }

    setHoveredChoice(step: QuestPlanStep | null): void {
        this.hoveredChoice = step;
        this.updateNetworkSelection();
    }

    addCondition(step: QuestPlanStep): void {
        step.conditions.push(this.createCondition());
    }

    setConditionType(step: QuestPlanStep, index: number, type: "equals" | "within_surface_range"): void {
        step.conditions[index] = type === "within_surface_range"
            ? { source: "event", operator: type, value: { latitude: 0, longitude: 0, radius_m: 10 } }
            : this.createCondition();
        this.requestNetworkRefresh();
    }

    removeCondition(step: QuestPlanStep, index: number): void {
        step.conditions.splice(index, 1);
        this.requestNetworkRefresh();
    }

    addAction(step: QuestPlanStep): void {
        step.actions.push(this.createAction());
        this.scheduleLayout();
    }

    removeAction(step: QuestPlanStep, index: number): void {
        step.actions.splice(index, 1);
        this.refreshLibrary();
        this.scheduleLayout();
    }

    onActionTypeChange(action: QuestAction): void {
        const nextType = action.action;
        const preservedMessage = action.message;
        const preservedTargetStageId = action.target_stage_id;
        const preservedQuestId = action.quest_id;
        const preservedActive = action.active;
        const preservedFileName = action.file_name;
        const preservedTranscription = action.transcription;
        const preservedActorId = action.actor_id;

        delete action.message;
        delete action.target_stage_id;
        delete action.quest_id;
        delete action.active;
        delete action.file_name;
        delete action.transcription;
        delete action.actor_id;
        delete action.context;

        switch (nextType) {
            case "log":
                action.message = preservedMessage || "Describe the outcome.";
                break;
            case "advance_stage":
                action.target_stage_id = preservedTargetStageId;
                break;
            case "set_active":
                action.quest_id = preservedQuestId;
                if (typeof preservedActive === "boolean") {
                    action.active = preservedActive;
                }
                break;
            case "play_sound":
                action.file_name = preservedFileName;
                action.transcription = preservedTranscription;
                action.actor_id = preservedActorId ?? undefined;
                break;
            case "set_actor_conversation":
                action.actor_id = preservedActorId ?? null;
                action.active = true;
                break;
            case "npc_message":
                action.actor_id = preservedActorId ?? undefined;
                action.transcription = preservedTranscription;
                break;
            default:
                break;
        }
        this.refreshLibrary();
        this.requestNetworkRefresh();
    }

    async selectPlaySoundFile(action: QuestAction): Promise<void> {
        try {
            const result: QuestAudioImportResult =
                await this.questsService.importQuestAudioFile(this.catalogPath);
            if (result.canceled) {
                return;
            }
            if (!result.fileName) {
                throw new Error("No file name returned by picker.");
            }
            action.file_name = result.fileName;
            const status = result.reused
                ? "Reused existing audio file"
                : "Imported audio file";
            this.snackBar.open(`${status}: ${result.fileName}`, "Dismiss", {
                duration: 2500,
            });
        } catch (error) {
            const message =
                error instanceof Error
                    ? error.message
                    : "Failed to import quest audio file";
            this.snackBar.open(message, "Dismiss", {
                duration: 3000,
            });
            console.error("Error importing quest audio file:", error);
        }
    }

    createQuest(): QuestDefinition {
        const questIndex = this.catalog?.quests.length ?? 0;
        const initialStage = this.createStage();
        return {
            id: `new_quest_${questIndex + 1}`,
            title: "New Quest",
            description: "Describe the quest objective.",
            active: false,
            initial_stage_id: initialStage.id,
            stages: [initialStage],
            fallback_stage: this.createFallbackStage(),
        };
    }

    createActor(): QuestActor {
        const actors = this.catalog?.actors ?? [];
        const ids = new Set(actors.map(actor => actor.id));
        let nextNumber = actors.length + 1;
        while (ids.has(`actor_${nextNumber}`)) nextNumber++;
        return {
            id: `actor_${nextNumber}`,
            name: "New Actor",
            name_color: this.defaultActorNameColor,
            voice: "",
            avatar_url: "",
            prompt: "",
        };
    }

    createStage(quest?: QuestDefinition): QuestStage {
        const stageIndex = quest?.stages.length ?? 0;
        return {
            id: `stage_${stageIndex + 1}`,
            description: "Describe this stage.",
            instructions: "Provide player-facing instructions.",
            plan: [this.createPlanStep()],
        };
    }

    createFallbackStage(): QuestFallbackStage {
        return {
            description: "Fallback",
            instructions: "Always evaluated and cannot become active.",
            plan: [],
        };
    }

    createPlanStep(): QuestPlanStep {
        return {
            conditions: [this.createCondition()],
            actions: [this.createAction()],
        };
    }

    createCondition(): QuestEqualityCondition {
        return {
            source: "event",
            path: "event",
            operator: "equals",
            value: "",
        };
    }

    createAction(): QuestAction {
        return {
            action: "log",
            message: "Describe the outcome.",
        };
    }

    getConditionValueKind(condition: QuestEqualityCondition): ConditionValueKind {
        if (condition.value === null) {
            return "null";
        }
        if (typeof condition.value === "boolean") {
            return "boolean";
        }
        if (typeof condition.value === "number") {
            return "number";
        }
        return "string";
    }

    setConditionValueKind(
        condition: QuestEqualityCondition,
        kind: ConditionValueKind,
    ): void {
        switch (kind) {
            case "null":
                condition.value = null;
                break;
            case "boolean":
                condition.value = false;
                break;
            case "number":
                condition.value = 0;
                break;
            default:
                condition.value = "";
        }
    }

    updateConditionValue(
        condition: QuestEqualityCondition,
        rawValue: string,
    ): void {
        const kind = this.getConditionValueKind(condition);
        if (kind === "number") {
            const parsed = Number(rawValue);
            condition.value = Number.isNaN(parsed) ? 0 : parsed;
            return;
        }
        if (kind === "boolean") {
            condition.value = rawValue === "true";
            return;
        }
        condition.value = rawValue;
    }

    getStageById(
        quest: QuestDefinition,
        stageId?: string,
    ): QuestStage | null {
        if (!stageId) {
            return null;
        }
        return quest.stages.find((stage) => stage.id === stageId) || null;
    }

    getAdvanceTargetStageOptions(quest: QuestDefinition): QuestStage[] {
        return quest.stages;
    }

    isQuestStartStage(quest: QuestDefinition, stage: QuestStage): boolean {
        return quest.initial_stage_id === stage.id;
    }

    setQuestStartStage(quest: QuestDefinition, stage: QuestStage): void {
        quest.initial_stage_id = stage.id;
        this.scheduleLayout();
    }

    getAdvanceStageTargets(stage: QuestStage | QuestFallbackStage): string[] {
        return [...new Set((stage.plan ?? []).flatMap(step => this.getChoiceTargets(step)))];
    }

    private getChoiceTargets(step: QuestPlanStep): string[] {
        return (step.actions ?? []).flatMap(action =>
            action.action === "advance_stage" && action.target_stage_id ? [action.target_stage_id] : [],
        );
    }

    getAdvanceStageLinks(stage: QuestStage | QuestFallbackStage): { targetId: string; label: string }[] {
        const links: { targetId: string; label: string }[] = [];
        for (const step of stage.plan ?? []) {
            const label = this.getAdvanceStageLabel(step);
            for (const targetId of this.getChoiceTargets(step)) {
                links.push({ targetId, label });
            }
        }
        return links;
    }

    private stageLevels(quest: QuestDefinition): Map<string, number> {
        const stageMap = new Map<string, QuestStage>();
        quest.stages.forEach((stage) => stageMap.set(stage.id, stage));
        const distances = new Map<string, number>();
        const startStage = this.getQuestStartStage(quest);
        if (!startStage) {
            return distances;
        }
        const queue: string[] = [startStage.id];
        distances.set(startStage.id, 0);

        while (queue.length) {
            const stageId = queue.shift();
            if (!stageId) {
                continue;
            }
            const stage = stageMap.get(stageId);
            if (!stage) {
                continue;
            }
            const currentDistance = distances.get(stageId) ?? 0;
            for (const targetId of this.getAdvanceStageTargets(stage)) {
                if (!stageMap.has(targetId)) {
                    continue;
                }
                if (!distances.has(targetId)) {
                    distances.set(targetId, currentDistance + 1);
                    queue.push(targetId);
                }
            }
        }

        // Keep unconnected stages deterministic and vertical by order.
        let nextDistance = Math.max(...Array.from(distances.values()), -1) + 1;
        for (const stage of quest.stages) {
            if (!distances.has(stage.id)) {
                distances.set(stage.id, nextDistance);
                nextDistance += 1;
            }
        }

        return distances;
    }

    private replaceActorReferences(previousId: string, nextId: string): void {
        if (!this.catalog) {
            return;
        }
        for (const quest of this.catalog.quests) {
            for (const stage of [...quest.stages, this.ensureFallbackStage(quest)]) {
                for (const step of stage.plan ?? []) {
                    for (const action of step.actions ?? []) {
                        if (action.actor_id === previousId) {
                            action.actor_id = nextId;
                        }
                    }
                }
            }
        }
    }

    private bindStageGraphListeners(): void {
        this.stageGraphSubscriptions.push(
            fromEvent(window, "resize").subscribe(() => this.scheduleLayout()),
        );
    }

    private scheduleLayout(): void {
        if (this.layoutPending) {
            return;
        }
        this.layoutPending = true;
        requestAnimationFrame(() => {
            this.layoutPending = false;
            this.initializeNetwork();
            this.refreshNetwork();
        });
    }

    private initializeNetwork(): void {
        const container = this.stageNetworkRef?.nativeElement;
        if (!container) {
            if (this.network) {
                this.network.destroy();
                this.network = null;
            }
            this.networkContainer = null;
            return;
        }
        if (this.network && this.networkContainer !== container) {
            this.network.destroy();
            this.network = null;
        }
        if (this.network) {
            return;
        }
        const fontScale = this.getFontScale();
        this.networkContainer = container;
        this.network = new Network(
            container,
            { nodes: this.nodes, edges: this.edges },
            {
                layout: {
                    hierarchical: {
                        direction: "UD",
                        sortMethod: "directed",
                        levelSeparation: 144 * fontScale,
                        nodeSpacing: 288 * fontScale,
                        treeSpacing: 300 * fontScale,
                        blockShifting: true,
                        edgeMinimization: true,
                        parentCentralization: true,
                    },
                },
                physics: { enabled: false },
                nodes: {
                    shape: "box",
                    margin: {
                        top: 8 * fontScale,
                        right: 8 * fontScale,
                        bottom: 8 * fontScale,
                        left: 8 * fontScale,
                    },
                    widthConstraint: { minimum: 208 * fontScale, maximum: 224 * fontScale },
                    color: {
                        background: '#161f26', border: '#465765',
                        highlight: { background: '#382312', border: '#ff8b31' },
                        hover: { background: '#202f39', border: '#80d1d9' },
                    },
                    font: { face: 'Segoe UI', color: '#edf4f8', size: 14 * fontScale },
                    shapeProperties: { borderRadius: 6 },
                },
                edges: {
                    arrows: { to: { enabled: true, scaleFactor: 0.6 } },
                    color: { color: '#5599a5', highlight: '#ff963f' },
                    font: { face: 'Segoe UI', size: 12 * fontScale, color: '#90dce6', background: '#0a1116', strokeWidth: 0 },
                },
                interaction: {
                    hover: true,
                    multiselect: false,
                },
            },
        );
        this.network.on(
            "click",
            (params: { nodes: Array<string | number> }) => {
            const [nodeId] = params.nodes;
            this.ngZone.run(() => {
                if (nodeId) this.selectStage(String(nodeId));
                else this.updateNetworkSelection();
            });
            },
        );
    }

    private stageEdgeId(sourceId: string, targetId: string): string {
        return JSON.stringify([sourceId, targetId]);
    }

    private updateNetworkSelection(): void {
        const stageId = this.selectedStageId;
        const choice = this.hoveredChoice;
        if (choice && (this.showDetails || !this.selectedStageEditor?.plan?.includes(choice))) {
            this.hoveredChoice = null;
        }
        if (!this.network || !stageId || !this.nodes.get(stageId)) {
            this.network?.unselectAll();
            return;
        }

        const targets = this.hoveredChoice ? this.getChoiceTargets(this.hoveredChoice) : [];
        const edges = [...new Set(targets)]
            .map(targetId => this.stageEdgeId(stageId, targetId))
            .filter(edgeId => this.edges.get(edgeId) !== null);
        this.network.setSelection({ nodes: [stageId], edges }, { highlightEdges: false });
    }

    private refreshNetwork(): void {
        const quest = this.selectedQuest;
        if (!quest) {
            this.displayedQuest = null;
            this.nodes.clear();
            this.edges.clear();
            if (this.network) {
                this.network.setData({ nodes: this.nodes, edges: this.edges });
            }
            return;
        }
        if (!this.network) {
            return;
        }

        const levels = this.stageLevels(quest);
        const fallbackStage = this.ensureFallbackStage(quest);
        const nodes: Node[] = quest.stages.map((stage, index) => ({
            id: stage.id,
            label: `${String(index + 1).padStart(2, '0')}  ${stage.id === quest.initial_stage_id ? 'START' : 'STAGE'}\n${stage.description || stage.id}`,
            level: levels.get(stage.id),
        }));
        const links = this.getAdvanceStageLinks(fallbackStage);
        if (links.length) nodes.push({ id: FALLBACK_STAGE_NODE_ID, label: 'Fallback', level: 0 });
        const edges: Edge[] = [];
        for (const node of nodes) {
            const sourceId = String(node.id);
            const stage = quest.stages.find(s => s.id === sourceId) ?? fallbackStage;
            for (const link of this.getAdvanceStageLinks(stage)) {
                if (!levels.has(link.targetId)) continue;
                const loop = levels.get(link.targetId)! <= (node.level ?? 0);
                const id = this.stageEdgeId(sourceId, link.targetId);
                if (edges.some(edge => edge.id === id)) continue;
                edges.push({ id, from: sourceId, to: link.targetId,
                    label: loop ? undefined : link.label.slice(0, 32),
                    dashes: loop, smooth: loop ? { enabled: true, type: 'curvedCW', roundness: 0.8 } : false,
                    color: loop ? { color: '#596c7a', highlight: '#ff963f' } : undefined,
                });
            }
        }
        if (new Set(nodes.map(n => n.id)).size !== nodes.length) return;
        const sameMap = this.displayedQuest === quest;
        const view = { position: this.network.getViewPosition(), scale: this.network.getScale() };
        const id = this.selectedStageId;
        const focus = id && !this.nodes.get(id);
        this.edges.clear();
        this.nodes.clear();
        this.nodes.add(nodes);
        this.edges.add(edges);
        this.network.setData({ nodes: this.nodes, edges: this.edges });
        this.displayedQuest = quest;
        if (sameMap) this.network.moveTo(view);
        this.updateNetworkSelection();
        if (id && this.nodes.get(id)) {
            if (focus || !sameMap) {
                const offset = !sameMap ? Math.min(0, 76 - this.networkContainer!.clientHeight / 2) : 0;
                this.network.focus(id, { scale: 1, offset: { x: 0, y: offset } });
            }
        }
    }

    private getFontScale(): number {
        return Number.parseFloat(getComputedStyle(document.documentElement).fontSize) / 16;
    }

    private updateNetworkScale(): void {
        if (!this.network) {
            return;
        }
        this.network.destroy();
        this.network = null;
        this.scheduleLayout();
    }

    private getAdvanceStageLabel(step: QuestPlanStep): string {
        const conditions = step.conditions ?? [];
        const trigger = conditions.find(condition => condition.operator === "within_surface_range")
            ?? conditions.find(condition => condition.operator !== "within_surface_range" && condition.path === "event")
            ?? conditions[0];
        return trigger?.operator === "within_surface_range" ? "Near coordinates" : String(trigger?.value ?? "");
    }

    private ensureFallbackStage(quest: QuestDefinition): QuestFallbackStage {
        if (!quest.fallback_stage || typeof quest.fallback_stage !== "object") {
            quest.fallback_stage = this.createFallbackStage();
            return quest.fallback_stage;
        }
        if (!Array.isArray(quest.fallback_stage.plan)) {
            quest.fallback_stage.plan = [];
        }
        return quest.fallback_stage;
    }

    private getQuestStartStage(quest: QuestDefinition): QuestStage | null {
        const initialStageId = quest.initial_stage_id;
        if (initialStageId) {
            const selected = quest.stages.find((stage) => stage.id === initialStageId) || null;
            if (selected) {
                return selected;
            }
        }
        return quest.stages[0] || null;
    }

    private ensureInitialStageId(quest: QuestDefinition): void {
        if (quest.initial_stage_id && quest.stages.some((stage) => stage.id === quest.initial_stage_id)) {
            return;
        }
        quest.initial_stage_id = quest.stages[0]?.id;
    }

    closeEditor(): void {
        this.closeRequested.emit();
    }

    actorVoice(actor: QuestActor): Partial<Character> {
        const provider = actor.tts_provider || this.configService.getCurrentConfig()?.tts_provider;
        const settings = { ...actor.tts_voice_settings };
        if (actor.voice && provider) settings[provider] = { voice: actor.voice, ...settings[provider] };
        return { tts_voice_settings: settings, tts_speed: String(actor.tts_speed ?? 1),
            tts_postprocessing: actor.tts_postprocessing,
            tts_environment_helmet_effects_var: actor.tts_environment_helmet_effects_var ?? false,
            tts_environment_srv_effects_var: actor.tts_environment_srv_effects_var ?? false,
            tts_environment_damage_effects_var: actor.tts_environment_damage_effects_var ?? false };
    }

    actorVoiceName(actor: QuestActor): string {
        const control = this.voiceControl;
        if (!control?.provider) return "";
        const value = questActorVoiceValue(actor, control);
        const option = control.field?.select_options?.find(option => option.value === value);
        return option?.label || (typeof value === "string" ? value : "");
    }

    updateActorVoice(actor: QuestActor, change: { key: VoiceKey; value: Character[VoiceKey] }): void {
        if (change.key === 'tts_speed') {
            actor.tts_speed = change.value ? Number(change.value) : null;
            return;
        }
        Object.assign(actor, { [change.key]: change.value });
    }

    openActorVoices(section: QuestLibrarySection): void {
        const leadQuest = section.leadQuest;
        const dialogRef = this.dialog.open<QuestActorVoicesDialogComponent, QuestActorVoicesData, QuestActorVoicesResult>(
            QuestActorVoicesDialogComponent,
            {
                width: "38rem",
                maxWidth: "calc(100vw - 2rem)",
                autoFocus: "dialog",
                data: { title: leadQuest?.title || leadQuest?.id || section.label, actors: section.actors },
            },
        );
        dialogRef.afterClosed().subscribe(result => {
            if (!result) return;
            const actors = new Set(this.catalog?.actors);
            for (const [actor, voice] of result.voices) {
                if (!actors.has(actor)) continue;
                actor.tts_voice_settings = {
                    ...actor.tts_voice_settings,
                    [result.providerRef]: { ...actor.tts_voice_settings?.[result.providerRef], voice },
                };
            }
        });
    }

    openActorAvatarCatalog(actor: QuestActor): void {
        const dialogRef = this.dialog.open(AvatarCatalogDialogComponent, {
            width: "53.125rem",
            maxWidth: "calc(100vw - 2rem)",
            data: {
                currentAvatarPath: actor.avatar_url,
                defaultAvatarPath: this.questsService.defaultAvatars.get(actor.id),
                quest: true,
            },
        });
        dialogRef.afterClosed().subscribe((result: AvatarCatalogResult | undefined) => {
            if (!result) {
                return;
            }
            actor.avatar_url = result.avatarPath || "";
        });
    }

    private normalizeActorNameColors(actors: QuestActor[]): void {
        for (const actor of actors) {
            if (
                !actor.name_color ||
                !/^#[0-9a-fA-F]{6}$/.test(actor.name_color)
            ) {
                actor.name_color = this.defaultActorNameColor;
            }
        }
    }
}
