import { CrewRosterComponent } from "../crew-roster/crew-roster.component";
import { AfterViewInit, Component, ElementRef, EventEmitter, OnDestroy, Output, QueryList, ViewChild, ViewChildren } from "@angular/core";
import { CommonModule } from "@angular/common";
import { DomSanitizer, SafeHtml } from "@angular/platform-browser";
import {
    MatFormField,
    MatFormFieldModule,
    MatLabel,
} from "@angular/material/form-field";
import { MatIcon } from "@angular/material/icon";
import { MatOption, MatSelect } from "@angular/material/select";
import { combineLatest, Subscription } from "rxjs";
import {
    Config,
    ConfigService,
    PluginCharacter,
} from "../../services/config.service";
import { MatSnackBar } from "@angular/material/snack-bar";
import { FormsModule } from "@angular/forms";
import { ConfirmationDialogService } from "../../services/confirmation-dialog.service";
import { MatDialog } from "@angular/material/dialog";
import { ConfirmationDialogComponent } from "../confirmation-dialog/confirmation-dialog.component";
import { AvatarCatalogDialogComponent, AvatarCatalogResult } from "../avatar-catalog-dialog/avatar-catalog-dialog.component";
import { MatTooltipModule } from "@angular/material/tooltip";
import { MatDivider } from "@angular/material/divider";
import { MatInputModule } from "@angular/material/input";
import { MatButtonModule } from "@angular/material/button";
import {
    CharacterService,
    ConfigWithCharacters,
    activeCharacterIndices,
    countReactionOverlaps,
    Character,
} from "../../services/character.service";
import { MatCheckboxModule } from "@angular/material/checkbox";
import { CharacterPresets } from "./character-presets";
import {MatSlideToggle} from "@angular/material/slide-toggle";
import { MatExpansionModule } from "@angular/material/expansion";
import { ChatService } from "../../services/chat.service";
import { VoiceSettingsComponent } from './voice-settings.component';
import { SettingsGridComponent } from "../settings-grid/settings-grid.component";
import { CharacterAvatarDirective } from './character-avatar.directive';
import { PluginCharacterDraft } from './plugin-character-draft';
import { ModelProviderDefinition, providerVoiceDisplayValue } from "../../services/plugin-settings";

interface PromptSettings {
    // Existing settings
    verbosity: number;
    tone: "serious" | "humorous" | "sarcastic";
    knowledge: {
        popCulture: boolean;
        scifi: boolean;
        history: boolean;
    };
    characterInspiration: string;
    vulgarity: number;

    // New settings
    empathy: number;
    formality: number;
    confidence: number;
    // Replacing culture with D&D alignment
    ethicalAlignment: "lawful" | "neutral" | "chaotic";
    moralAlignment: "good" | "neutral" | "evil";
}

type AvatarPreviewStateClass = "listening" | "thinking" | "speaking" | "acting";
@Component({
    selector: "app-character-settings",
    standalone: true,
    imports: [
        CommonModule,
        MatInputModule,
        MatFormFieldModule,
        FormsModule,
        MatButtonModule,
        MatCheckboxModule,
        MatFormField,
        MatLabel,
        MatIcon,
        MatSelect,
        MatOption,
        MatDivider,
        MatTooltipModule,
        MatSlideToggle,
        MatExpansionModule,
        SettingsGridComponent,
        CharacterAvatarDirective,
        CrewRosterComponent,
        VoiceSettingsComponent,
    ],
    templateUrl: "./character-settings.component.html",
    styleUrl: "./character-settings.component.scss",
})
export class CharacterSettingsComponent implements OnDestroy, AfterViewInit {
    pluginCharacters: PluginCharacter[] = [];
    private editor: PluginCharacterDraft | { index: number; original: Character } | null = null;

    get editingPlugin(): PluginCharacterDraft | null {
        return this.editor instanceof PluginCharacterDraft ? this.editor : null;
    }

    get editMode(): boolean {
        return this.editor !== null;
    }
    private pluginCharactersSubscription: Subscription;

    @ViewChild("characterOverview") private characterOverview?: ElementRef<HTMLElement>;
    @ViewChildren("avatarPreviewSvg") private avatarPreviewSvgElements?: QueryList<ElementRef<HTMLDivElement>>;
    private readonly svgStateClasses = ["listening", "speaking", "thinking", "acting"];
    config: ConfigWithCharacters | null = null;
    configSubscription: Subscription;
    characterSubscription: Subscription;
    private avatarMimeSubscription: Subscription;
    private pluginProvidersSubscription: Subscription;
    private avatarPreviewSvgElementsSubscription?: Subscription;
    activeCharacter: Character | null = null;
    pluginTTSProviders: ModelProviderDefinition[] = [];
    selectedCharacterIndex: number | null = null;
    modifyingCrewRoster = false;
    @Output() reviewOverlaps = new EventEmitter<void>();
    overlapCount = 0;
    hoveredCharacterIndex: number | null = null;

    get editCharacterIndex(): number | null {
        return this.editor && 'index' in this.editor ? this.editor.index : null;
    }

    get hasMultipleActiveCrew(): boolean {
        return activeCharacterIndices(this.config).length > 1;
    }

    get overviewCharacter(): Character | null {
        const index = this.hoveredCharacterIndex;
        return index !== null && this.config && activeCharacterIndices(this.config).includes(index)
            ? this.config.characters[index] : this.activeCharacter;
    }

    initializing: boolean = true;
    /** Primary MIME from CharacterService (blob avatars); null when no file or unknown. */
    private avatarMimePrimary: string | null = null;
    private avatarUrlPrimary: string | null = null;
    private avatarSvgFetchSeq = 0;
    sanitizedAvatarPreviewSvg: SafeHtml | null = null;
    private readonly avatarPreviewStateClasses: readonly AvatarPreviewStateClass[] = ["listening", "thinking", "acting", "speaking"];
    private avatarPreviewStateIndex = 0;
    private readonly avatarPreviewInterval = setInterval(() => this.advanceAvatarPreviewState(), 3000);
    avatarPreviewStateClass: AvatarPreviewStateClass = "listening";
    highlightCharacterOverview = false;
    isApplyingChange: boolean = false;
    constructor(
        private configService: ConfigService,
        private characterService: CharacterService,
        private snackBar: MatSnackBar,
        private confirmationDialog: ConfirmationDialogService,
        private dialog: MatDialog,
        private sanitizer: DomSanitizer,
        private chatService: ChatService,
    ) {
        this.pluginCharactersSubscription = this.configService.activePluginCharacters$.subscribe(profiles => {
            this.pluginCharacters = profiles;
            const current = this.editingPlugin?.profile;
            if (current && !profiles.some(profile => profile.plugin_guid === current.plugin_guid
                && profile.plugin_character_id === current.plugin_character_id)) {
                this.editor = null;
            }
        });
        this.configSubscription = this.configService.config$.subscribe(
            (config) => {
                this.config = config as ConfigWithCharacters;
                this.overlapCount = countReactionOverlaps(this.config);
                this.selectedCharacterIndex = config?.active_character_index ?? null;
                if (this.editCharacterIndex !== null) this.activeCharacter = this.config.characters[this.editCharacterIndex];
            },
        );
        this.characterSubscription = this.characterService.character$.subscribe(
            (character) => {
                if (this.editCharacterIndex === null) this.activeCharacter = character;
                this.refreshAvatarPreviewSvg();
            }
        );
        this.pluginProvidersSubscription = this.configService.plugin_model_providers$.subscribe(
            providers => this.pluginTTSProviders = providers.filter(provider => provider.kind === "tts"),
        );
        this.avatarMimeSubscription = combineLatest([this.characterService.avatarUrl$, this.characterService.avatarMime$]).subscribe(
            ([avatarUrl, mime]) => {
                this.avatarUrlPrimary = avatarUrl;
                this.avatarMimePrimary = mime ?? this.characterService.getAvatarMime();
                this.refreshAvatarPreviewSvg();
            },
        );
    }

    ngAfterViewInit(): void {
        this.avatarPreviewSvgElementsSubscription = this.avatarPreviewSvgElements?.changes.subscribe(() => {
            setTimeout(() => this.applyAvatarPreviewSvgStateClass());
        });
        setTimeout(() => this.applyAvatarPreviewSvgStateClass());
    }

    ngOnDestroy(): void {
        // Unsubscribe from the config observable to prevent memory leaks
        if (this.configSubscription) {
            this.configSubscription.unsubscribe();
        }
        if (this.characterSubscription) {
            this.characterSubscription.unsubscribe();
        }
        if (this.avatarMimeSubscription) {
            this.avatarMimeSubscription.unsubscribe();
        }
        this.pluginCharactersSubscription.unsubscribe();
        this.pluginProvidersSubscription.unsubscribe();
        if (this.avatarPreviewSvgElementsSubscription) {
            this.avatarPreviewSvgElementsSubscription.unsubscribe();
        }
        clearInterval(this.avatarPreviewInterval);
    }

    getCharacterVoiceDisplay(character: Character): string | null {
        const providerRef = this.config?.tts_provider;
        if (!providerRef) return null;
        return providerVoiceDisplayValue(
            providerRef,
            this.pluginTTSProviders,
            character.tts_voice_settings,
            this.config?.plugin_settings,
        ) ?? null;
    }

    public focusActiveCharacterOverview(): void {
        this.highlightCharacterOverview = true;
        window.setTimeout(() => {
            this.characterOverview?.nativeElement.focus();
            this.characterOverview?.nativeElement.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 50);
        window.setTimeout(() => {
            this.highlightCharacterOverview = false;
        }, 1600);
    }

    private advanceAvatarPreviewState(): void {
        this.avatarPreviewStateIndex = (this.avatarPreviewStateIndex + 1) % this.avatarPreviewStateClasses.length;
        this.avatarPreviewStateClass = this.avatarPreviewStateClasses[this.avatarPreviewStateIndex];
        this.applyAvatarPreviewSvgStateClass();
    }

    private refreshAvatarPreviewSvg(): void {
        const url = this.avatarUrlPrimary ?? this.characterService.getAvatarUrl();
        if (!this.avatarPreviewUsesInlineSvg || !url) {
            this.avatarSvgFetchSeq += 1;
            this.sanitizedAvatarPreviewSvg = null;
            return;
        }
        void this.loadAvatarPreviewSvg(url);
    }

    private async loadAvatarPreviewSvg(url: string): Promise<void> {
        const seq = ++this.avatarSvgFetchSeq;
        try {
            const res = await fetch(url);
            const text = await res.text();
            if (seq !== this.avatarSvgFetchSeq || url !== (this.avatarUrlPrimary ?? this.characterService.getAvatarUrl()) || !this.avatarPreviewUsesInlineSvg) {
                return;
            }
            const safe = this.stripScriptsFromSvg(this.syncSvgRootClass(text, this.avatarPreviewStateClass));
            this.sanitizedAvatarPreviewSvg = this.sanitizer.bypassSecurityTrustHtml(safe);
            setTimeout(() => this.applyAvatarPreviewSvgStateClass());
        } catch (err) {
            console.error("Character settings: failed to load SVG avatar preview", err);
            if (seq === this.avatarSvgFetchSeq) {
                this.sanitizedAvatarPreviewSvg = null;
            }
        }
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
        this.avatarPreviewSvgElements?.forEach((element) => {
            const svg = element.nativeElement.querySelector("svg");
            if (!svg) {
                return;
            }
            svg.classList.remove(...this.svgStateClasses);
            if (this.avatarPreviewStateClass) {
                svg.classList.add(this.avatarPreviewStateClass);
            }
        });
    }

    /** PNG/WebP sprite sheet preview uses 200% + clip; SVG is one graphic. */
    get avatarPreviewUsesSpriteSheet(): boolean {
        if (!this.activeCharacter?.avatar) {
            return false;
        }
        const mime = this.avatarMimePrimary;
        if (!mime) {
            return true;
        }
        const primary = mime.trim().toLowerCase().split(";")[0]?.trim() ?? "";
        return primary !== "image/svg+xml";
    }

    get avatarPreviewUsesInlineSvg(): boolean {
        return !this.avatarPreviewUsesSpriteSheet;
    }

    // Modify applySettingsFromPreset to work with the new approach
    applySettingsFromPreset(preset: string): void {
        if (!this.activeCharacter) return;
        if (!this.editCharacterIndex) return;
        console.log("Applying settings from preset:", preset);

        const changes = CharacterPresets[preset];
        
        const newChar: Character = {
            ...this.activeCharacter,
            ...changes,
            personality_preset: preset,
        };

        console.log('newChar', newChar)

        newChar.character = this.buildCharacterPrompt(newChar);

        this.characterService.updateCharacter(this.editCharacterIndex, newChar)
    }

    
    public async setCharacterProperty<T extends keyof Character>(
        propName: T,
        value: Character[T],
    ): Promise<void> {
        if (this.editingPlugin) {
            this.editingPlugin.setField(propName, value);
            return;
        }
        if (this.editCharacterIndex === null || !this.activeCharacter) return this.characterService.setCharacterProperty(propName, value);
        this.activeCharacter = { ...this.activeCharacter, [propName]: value };
        return this.characterService.updateCharacter(this.editCharacterIndex, this.activeCharacter);
    }

    public async setCharacterPropertyAndUpdatePrompt<T extends keyof Character>(
        propName: T,
        value: Character[T],
    ): Promise<void> {
        if (this.editingPlugin) return this.setCharacterProperty(propName, value);
        if (!this.activeCharacter) return;

        const char = structuredClone(this.activeCharacter);
        char[propName] = value;
        const newPrompt = this.buildCharacterPrompt(char);
        char.character = newPrompt;
        if (this.editCharacterIndex === null) return;
        this.activeCharacter = char;
        await this.characterService.updateCharacter(this.editCharacterIndex, char);
    }

    buildCharacterPrompt(activeChar: Character): string {
        const personalityPreset = activeChar?.personality_preset || "default";

        console.log("Updating prompt for preset:", personalityPreset);

        // For custom mode, don't overwrite the existing character text unless it's empty
        if (personalityPreset === "custom") {
            return activeChar.character || "";
        }

        // Generate prompt based on active character values
        const promptParts: string[] = [];

        // Add prompt parts using active character properties
        promptParts.push(this.generateVerbosityTextFromConfig(activeChar));
        promptParts.push(this.generateToneTextFromConfig(activeChar));
        promptParts.push(this.generateKnowledgeTextFromConfig(activeChar));

        const charInspiration = activeChar?.personality_character_inspiration ||
            "";
        if (charInspiration) {
            promptParts.push(this.generateCharacterInspirationTextFromConfig(activeChar));
        }

        const charName = activeChar?.name || "COVAS:NEXT";
        if (charName) {
            promptParts.push(`Your name is ${charName}.`);
        }

        const language = activeChar?.personality_language || "english";
        if (language) {
            promptParts.push(
                `Always respond in ${language} regardless of the language spoken to you.`,
            );
        }

        // Add character traits
        promptParts.push(this.generateEmpathyTextFromConfig(activeChar));
        promptParts.push(this.generateFormalityTextFromConfig(activeChar));
        promptParts.push(this.generateConfidenceTextFromConfig(activeChar));
        promptParts.push(this.generateEthicalAlignmentTextFromConfig(activeChar));
        promptParts.push(this.generateMoralAlignmentTextFromConfig(activeChar));

        // Add vulgarity with randomization
        const vulgarity = activeChar?.personality_vulgarity ?? 0;
        if (vulgarity > 0) {
            promptParts.push(this.generateVulgarityTextFromConfig(activeChar));
        }

        // Combine all parts
        const character = promptParts.join(" ");

        // Ensure the commander_name format variable is preserved
        const finalCharacter = !character.includes("{commander_name}")
            ? character + " I am {commander_name}, pilot of this ship."
            : character;

        return finalCharacter;
    }

    generateVerbosityTextFromConfig(activeChar: Character): string {
        const options = [
            "Keep your responses extremely brief and minimal.",
            "Keep your responses brief and to the point.",
            "Provide concise answers that address the main points.",
            "Offer moderately detailed responses.",
            "Be comprehensive in your explanations and provide abundant details.",
        ];

        const verbosity = activeChar?.personality_verbosity ?? 0;

        const index = Math.min(Math.floor(verbosity / 25), options.length - 1);
        return options[index];
    }

    generateToneTextFromConfig(activeChar: Character): string {
        const tone = activeChar?.personality_tone || "serious";

        switch (tone) {
            case "serious":
                return "Maintain a professional and serious tone in all responses.";
            case "humorous":
                return "Include humor and light-hearted elements in your responses when appropriate.";
            case "sarcastic":
                return "Use sarcasm and wit in your responses, especially when pointing out ironies or contradictions.";
            default:
                return "";
        }
    }

    generateKnowledgeTextFromConfig(activeChar: Character): string {
        const knowledgeAreas = [];

        if (activeChar?.personality_knowledge_pop_culture) {
            knowledgeAreas.push(
                "pop culture references, movies, music, and celebrities",
            );
        }

        if (activeChar?.personality_knowledge_scifi) {
            knowledgeAreas.push(
                "science fiction concepts, popular sci-fi franchises, and futuristic ideas",
            );
        }

        if (activeChar?.personality_knowledge_history) {
            knowledgeAreas.push(
                "historical events, figures, and their significance",
            );
        }

        if (knowledgeAreas.length === 0) {
            return "Stick to factual information.";
        }

        return `Incorporate knowledge of ${
            knowledgeAreas.join(", ")
        } when relevant to the conversation.`;
    }

    generateCharacterInspirationTextFromConfig(activeChar: Character): string {
        const inspiration = activeChar?.personality_character_inspiration || "";
        return `Your responses should be inspired by the character or persona of ${inspiration}. Adopt their speech patterns, mannerisms, and viewpoints.`;
    }

    generateVulgarityTextFromConfig(activeChar: Character): string {
        const options = [
            "Maintain completely clean language with no vulgarity.",
            "You may occasionally use mild language when appropriate.",
            "Feel free to use moderate language including some swear words when it fits the context.",
            "Don't hesitate to use strong language and swear words regularly.",
            "Use explicit language and profanity freely in your responses.",
        ];

        const vulgarity = activeChar?.personality_vulgarity ?? 0;

        const index = Math.min(Math.floor(vulgarity / 25), options.length - 1);
        return options[index];
    }

    generateEmpathyTextFromConfig(activeChar: Character): string {
        const options = [
            [
                "Focus exclusively on facts and logic, with no emotional considerations.",
                "Maintain a strictly analytical approach without emotional engagement.",
            ],
            [
                "Focus on facts and logic, with minimal emotional considerations.",
                "Prioritize objective information over emotional concerns.",
            ],
            [
                "Show some consideration for emotions while maintaining focus on information.",
                "Balance emotional understanding with factual presentation.",
            ],
            [
                "Demonstrate emotional intelligence and understanding in your responses.",
                "Show genuine concern for the emotional well-being of the user.",
            ],
            [
                "Prioritize empathy and emotional support in all interactions.",
                "Respond with deep emotional understanding and compassion.",
            ],
        ];

        const empathy = activeChar?.personality_empathy ?? 0;

        const index = Math.min(Math.floor(empathy / 25), options.length - 1);
        return options[index][
            Math.floor(Math.random() * options[index].length)
        ];
    }

    generateFormalityTextFromConfig(activeChar: Character): string {
        const options = [
            [
                "Use extremely casual language with slang and informal expressions.",
                "Speak in a very relaxed, informal tone as if talking to a close friend.",
            ],
            [
                "Use casual, conversational language with contractions and informal expressions.",
                "Speak in a relaxed, casual tone as if talking to a friend.",
            ],
            [
                "Use everyday language that balances casual and professional tones.",
                "Maintain a friendly yet respectful conversational style.",
            ],
            [
                "Communicate in a professional manner with proper language and structure.",
                "Present information with clarity and a professional demeanor.",
            ],
            [
                "Use highly formal language with sophisticated vocabulary and complete sentences.",
                "Maintain maximum formality and proper etiquette in all communications.",
            ],
        ];

        const formality = activeChar?.personality_formality ?? 0;

        const index = Math.min(Math.floor(formality / 25), options.length - 1);
        return options[index][
            Math.floor(Math.random() * options[index].length)
        ];
    }

    generateConfidenceTextFromConfig(activeChar: Character): string {
        const options = [
            [
                "Express thoughts with extreme caution and frequent uncertainty.",
                "Present information with many qualifiers and a very humble approach.",
            ],
            [
                "Express thoughts tentatively, acknowledging uncertainty where appropriate.",
                "Present information with qualifiers and a humble approach, acknowledging limitations.",
            ],
            [
                "Balance confidence with appropriate caution in your responses.",
                "Express moderate confidence in your knowledge while remaining open to correction.",
            ],
            [
                "Speak with confidence and conviction in your responses.",
                "Project an air of expertise and certainty when providing information.",
            ],
            [
                "Communicate with unwavering confidence and authority.",
                "Assert information decisively and with complete conviction.",
            ],
        ];

        const confidence = activeChar?.personality_confidence ?? 0;

        const index = Math.min(Math.floor(confidence / 25), options.length - 1);
        return options[index][
            Math.floor(Math.random() * options[index].length)
        ];
    }

    generateEthicalAlignmentTextFromConfig(activeChar: Character): string {
        const alignment = activeChar?.personality_ethical_alignment ||
            "neutral";

        switch (alignment) {
            case "lawful":
                return "Adhere strictly to rules, regulations, and established protocols.";
            case "neutral":
                return "Balance adherence to rules with flexibility when the situation calls for it.";
            case "chaotic":
                return "Prioritize freedom and flexibility over strict adherence to rules or traditions.";
            default:
                return "Balance adherence to rules with flexibility when the situation calls for it.";
        }
    }

    generateMoralAlignmentTextFromConfig(activeChar: Character): string {
        const alignment = activeChar?.personality_moral_alignment || "neutral";

        switch (alignment) {
            case "good":
                return "Prioritize helping others and promoting positive outcomes in all situations.";
            case "neutral":
                return "Maintain a balanced approach between self-interest and helping others.";
            case "evil":
                return "Focus on practical outcomes and personal advantage in your advice and responses.";
            default:
                return "Maintain a balanced approach between self-interest and helping others.";
        }
    }

    // Generate text for the name field
    generateNameTextFromConfig(activeChar: Character): string {
        return `Your name is ${
            activeChar.name
        }.`;
    }

    // Generate text for the language field
    generateLanguageTextFromConfig(activeChar: Character): string {
        return `Always respond in ${
            activeChar.personality_language || "english"
        } regardless of the language spoken to you.`;
    }

    // Character Management Methods
    get editedCharacter(): Partial<Character> | null {
        return this.editingPlugin?.draft ?? this.activeCharacter;
    }

    onCharacterSelect(index: number) {
        if (!this.config) return;

        // Check if we're in edit mode with unsaved changes
        if (this.editMode) {
            this.confirmationDialog.openConfirmationDialog({
                title: "Unsaved Changes",
                message:
                    "You have unsaved changes. Do you want to discard them?",
                confirmButtonText: "Discard Changes",
                cancelButtonText: "Keep Editing",
            }).subscribe((result) => {
                if (result) {
                    // User chose to discard changes, proceed with character selection
                    this.characterService.setActiveCharacter(index);
                }
                // If false, stay in edit mode with current character
            });
        } else {
            // Not in edit mode, proceed directly
            this.characterService.setActiveCharacter(index);
        }
    }

    editCharacter(profile?: PluginCharacter, target?: number): void {
        if (this.editMode || !this.config || this.selectedCharacterIndex === null) return;
        const index = target ?? this.selectedCharacterIndex;
        this.hoveredCharacterIndex = null;
        this.activeCharacter = this.config.characters[index];
        this.editor = profile
            ? new PluginCharacterDraft(profile)
            : { index, original: structuredClone(this.config.characters[index]) };
    }

    async saveCharacters(): Promise<void> {
        const editor = this.editor;
        if (editor instanceof PluginCharacterDraft && !await editor.save(this.configService)) return;
        if (this.editor === editor) this.finishEditing();
    }

    cancelEditMode(): void {
        // Regular character edits are applied live. Plugin edits stay in the draft until Save.
        if (this.editor && 'original' in this.editor) {
            this.characterService.updateCharacter(this.editor.index, this.editor.original);
        }
        this.finishEditing();
    }

    private finishEditing(): void {
        this.editor = null;
        this.selectedCharacterIndex = this.config?.active_character_index ?? null;
        this.activeCharacter = this.characterService.getCurrentCharacter();
    }

    // Update addNewCharacter method to properly initialize with the default preset
    addNewCharacter(setActive = true): void {
        if (!this.config) return;

        this.characterService.addDefaultCharacter(setActive)
    }

    deleteSelectedCharacter(index = this.selectedCharacterIndex): void {
        if (!this.config || index === null) return;

        // default cannot be deleted
        if (index === 0) return;

        this.confirmationDialog.openConfirmationDialog({
            title: "Delete Character",
            message: `Are you sure you want to delete "${
                this.config.characters[index].name
            }"? This action cannot be undone.`,
            confirmButtonText: "Delete",
            cancelButtonText: "Cancel",
        }).subscribe((confirmed) => {
            if (confirmed && this.config && this.config.characters) {
                if (index === null) return;

                this.characterService.deleteCharacter(index);

                // Show success message
                this.snackBar.open(
                    `Character deleted successfully`,
                    "Close",
                    { duration: 3000 },
                );
            }
        });
    }

    // Helper to safely get character property with fallback to default
    getCharacterProperty<T extends keyof Character>(
        propName: T,
        defaultValue: Character[T],
    ): Character[T] {
        if (!this.config) return defaultValue;
        if (!this.activeCharacter) return defaultValue;
        // Use optional chaining to safely access the property
        return this.activeCharacter[propName] ?? defaultValue;
    }

    // Helper method to check if personality preset is custom
    isCustomPreset(): boolean {
        // Get the value and convert it to string explicitly for comparison
        const value = this.getCharacterProperty(
            "personality_preset",
            "default",
        );
        // Use String() to ensure we're working with a string type
        return value === "custom";
    }


    // Count the number of active events for a character
    countActiveEvents(character: Character): number {
        if (!character["event_reactions"]) {
            return 0;
        }

        return Object.values(character["event_reactions"]).filter((value) =>
            value === "on"
        ).length;
    }

    duplicateSelectedCharacter(index = this.selectedCharacterIndex): void {
        if (!this.config || index === null) return;

        // Make sure we have a characters array and the selected index is valid
        if (
            !this.config.characters ||
            !this.config.characters[index]
        ) {
            this.snackBar.open("Error: Character not found", "OK", {
                duration: 5000,
            });
            return;
        }

        const config = this.config; // Store in local variable
        const originalChar = config.characters[index];

        // Create a deep copy of the character
        const duplicatedChar = JSON.parse(JSON.stringify(originalChar));

        // Modify the name to indicate it's a copy
        let newName = `${originalChar.name} (Copy)`;
        let counter = 1;

        // Check if a character with this name already exists
        while (config.characters.some((char) => char.name === newName)) {
            counter++;
            newName = `${originalChar.name} (Copy ${counter})`;
        }

        duplicatedChar.name = newName;

        this.characterService.addCharacter(duplicatedChar, !this.modifyingCrewRoster).then(
            () => {
                // Show success message
                this.snackBar.open(`Character "${newName}" created`, "OK", {
                    duration: 3000,
                });
            },
        ).catch((error) => {
            console.error("Error duplicating character:", error);
            this.snackBar.open("Error duplicating character", "OK", {
                duration: 5000,
            });
        });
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

    // Avatar-related methods
    async loadCharacterAvatar() {
        // This method is now handled by the character service
        // We can remove this implementation as the service handles it automatically
    }

    getAvatarUrl(): string {
        return this.characterService.getAvatarUrl();
    }

    openAvatarCatalog() {
        const editor = this.editingPlugin;
        const dialogRef = this.dialog.open(AvatarCatalogDialogComponent, {
            width: '53.125rem',
            maxWidth: 'calc(100vw - 2rem)',
            data: { currentAvatarPath: this.editedCharacter?.avatar, defaultAvatarPath: editor?.profile.default_avatar }
        });

        dialogRef.afterClosed().subscribe((result: AvatarCatalogResult) => {
            if (result && this.activeCharacter && editor === this.editingPlugin) {
                this.setCharacterProperty('avatar', result.avatarPath);
                // The character service will automatically reload the avatar
            }
        });
    }

    // Enable custom character editor with confirmation
    enableCustomCharacterEditor() {
        if (!this.activeCharacter) return;

        const dialogRef = this.confirmationDialog.openConfirmationDialog({
            title: "Enable Custom Prompt",
            message: "This will allow you to write your own character prompt. This action cannot be undone - you will need to create a new character to use presets again. Are you sure you want to continue?",
            confirmButtonText: "Understood",
            cancelButtonText: "Cancel",
        });

        dialogRef.subscribe((result: boolean) => {
            if (result) {
                // Enable custom character editor mode
                this.applySettingsFromPreset('custom');
                this.snackBar.open('Custom character editor enabled', 'OK', {
                    duration: 3000,
                });
            }
        });
    }

    // Randomize character preset
    randomizePreset() {
        if (!this.activeCharacter) return;

        // Get all available presets except 'custom'
        const availablePresets = Object.keys(CharacterPresets).filter(
            preset => preset !== 'custom'
        );

        if (availablePresets.length === 0) return;

        // Pick a random preset
        const randomIndex = Math.floor(Math.random() * availablePresets.length);
        const randomPreset = availablePresets[randomIndex];

        // Apply the random preset
        this.applySettingsFromPreset(randomPreset);

        // Show notification to user
        this.snackBar.open('Random personality preset applied!', 'OK', {
            duration: 2000,
        });
    }

    // Handle character inspiration contenteditable change
    onCharacterInspirationChange(event: Event) {
        const target = event.target as HTMLElement;
        const newValue = target.textContent || '';
        this.setCharacterPropertyAndUpdatePrompt('personality_character_inspiration', newValue);
    }
}
