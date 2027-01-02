import { Component, EventEmitter, OnDestroy, OnInit, Output, ViewChild } from "@angular/core";
import { MatCardModule } from "@angular/material/card";
import { MatTabsModule } from "@angular/material/tabs";
import {
    Config,
    ConfigService,
    SystemInfo,
} from "../../services/config.service";
import { Subscription } from "rxjs";
import { MatSnackBar } from "@angular/material/snack-bar";
import { CommonModule } from "@angular/common";
import { PluginSettingsComponent } from "../plugin-settings/plugin-settings.component";
import { PolicyService } from "../../services/policy.service";
import {
    AdvancedSettingsComponent,
    AdvancedSettingsFocusTarget,
} from "../advanced-settings/advanced-settings.component";
import { ActionsSettingsComponent } from "../actions-settings/actions-settings.component";
import { CharacterSettingsComponent } from "../character-settings/character-settings.component";
import { EventReactionsSettingsComponent } from "../event-reactions-settings/event-reactions-settings.component";
import {
    GeneralSettingsComponent,
    GeneralSettingsTarget,
} from "../general-settings/general-settings.component";
import { MatOption } from "@angular/material/core";
import { MatIcon } from "@angular/material/icon";
import {
    MatFormField,
    MatFormFieldModule,
    MatLabel,
} from "@angular/material/form-field";
import { MatSelect } from "@angular/material/select";
import {
    MatExpansionPanel,
    MatExpansionPanelHeader,
    MatExpansionPanelTitle,
} from "@angular/material/expansion";
import { MatSlideToggle } from "@angular/material/slide-toggle";
import { FormsModule } from "@angular/forms";
import { MatInputModule } from "@angular/material/input";
import { MatButtonModule } from "@angular/material/button";
import { MatTooltipModule } from "@angular/material/tooltip";
import { ModelUsageAnalyticsComponent } from "../model-usage-analytics/model-usage-analytics.component";
import { QuestsSettingsComponent } from "../quests-settings/quests-settings.component";
import { PluginUpdateService } from "../../services/plugin-update.service";

@Component({
    selector: "app-settings-menu",
    standalone: true,
    imports: [
        CommonModule,
        MatInputModule,
        MatFormFieldModule,
        FormsModule,
        MatCardModule,
        MatTabsModule,
        MatOption,
        MatIcon,
        MatFormField,
        MatLabel,
        MatSelect,
        MatSlideToggle,
        MatExpansionPanel,
        MatExpansionPanelHeader,
        MatExpansionPanelTitle,
        PluginSettingsComponent,
        AdvancedSettingsComponent,
        ActionsSettingsComponent,
        CharacterSettingsComponent,
        EventReactionsSettingsComponent,
        GeneralSettingsComponent,
        ModelUsageAnalyticsComponent,
        QuestsSettingsComponent,
        MatButtonModule,
        MatTooltipModule,
    ],
    templateUrl: "./settings-menu.component.html",
    styleUrls: ["./settings-menu.component.scss"],
})
export class SettingsMenuComponent implements OnInit, OnDestroy {
    @ViewChild(AdvancedSettingsComponent) private advancedSettings?: AdvancedSettingsComponent;
    @ViewChild(EventReactionsSettingsComponent) private reactions?: EventReactionsSettingsComponent;

    config: Config | null = null;
    has_plugin_settings: boolean = false;
    pluginUpdateCount: number = 0;
    system: SystemInfo | null = null;
    private configSubscription?: Subscription;
    private systemSubscription?: Subscription;
    private plugin_settings_message_subscription?: Subscription;
    private pluginUpdatesSubscription?: Subscription;
    public usageDisclaimerAccepted = false;

    // Track current tab and temporary highlight state
    public selectedIndex = 0;
    public highlightDisclaimerCard = false;
    public showQuestEditor = false;
    
    @Output() questEditorVisibilityChange = new EventEmitter<boolean>();

    constructor(
        private configService: ConfigService,
        private pluginUpdateService: PluginUpdateService,
        private snackBar: MatSnackBar,
        private policyService: PolicyService,
    ) {
        this.policyService.usageDisclaimerAccepted$.subscribe(
            (accepted) => {
                this.usageDisclaimerAccepted = accepted;
            },
        );
    }

    acceptUsageDisclaimer() {
        this.policyService.acceptUsageDisclaimer();
    }

    // Exposed so parent can focus the disclaimer area
    public focusDisclaimer(): void {
        this.selectedIndex = 0;
        this.highlightDisclaimerCard = true;
        window.setTimeout(() => {
            this.highlightDisclaimerCard = false;
        }, 1500);
    }

    public openSettingsTarget(target: GeneralSettingsTarget): void {
        switch (target) {
            case "commander":
                this.focusAdvancedSetting("commander-name");
                break;
            case "llm-provider":
            case "agent-llm-provider":
            case "stt-provider":
            case "tts-provider":
            case "vision-provider":
            case "embedding-provider":
                this.focusAdvancedSetting(target);
                break;
            case "character":
                this.selectedIndex = 1;
                break;
            case "reactions":
                this.selectedIndex = 2;
                this.reactions?.openPreview(true);
                break;
            case "audio-input":
                this.focusAdvancedSetting("stt-input-device");
                break;
            case "audio-output":
                this.focusAdvancedSetting("tts-output-device");
                break;
            case "overlay":
                this.focusAdvancedSetting("overlay-mode");
                break;
            case "actions":
                this.selectedIndex = 3;
                break;
        }
    }

    private focusAdvancedSetting(target: AdvancedSettingsFocusTarget): void {
        this.selectedIndex = 4;
        window.setTimeout(() => {
            this.advancedSettings?.focusSetting(target);
        }, 100);
    }

    ngOnInit() {
        this.configSubscription = this.configService.config$.subscribe(
            (config) => {
                this.config = config;
            },
        );
        this.systemSubscription = this.configService.system$
            .subscribe(
                (system) => {
                this.system = system;
                if (system) {
                    console.log("System info loaded");
                } else {
                    console.error("Received null system info");
                }
                },
            );
        this.plugin_settings_message_subscription = this.configService
            .plugin_settings_message$
            .subscribe(
                (plugin_settings_message) => {
                    this.has_plugin_settings =
                        plugin_settings_message?.has_plugin_settings || false;
                    if (plugin_settings_message?.plugin_settings_configs) {
                        console.log("Receieved has_plugin_settings", {
                            has_plugin_settings:
                                plugin_settings_message.has_plugin_settings,
                        });
                    } else {
                        console.error("Received null plugin settings");
                    }
                },
            );
        this.pluginUpdatesSubscription = this.pluginUpdateService.updates$.subscribe(
            (updates) => {
                this.pluginUpdateCount = Object.keys(updates).length;
            },
        );

    }

    ngOnDestroy() {
        if (this.configSubscription) {
            this.configSubscription.unsubscribe();
        }
        if (this.systemSubscription) {
            this.systemSubscription.unsubscribe();
        }
        if (this.plugin_settings_message_subscription) {
            this.plugin_settings_message_subscription.unsubscribe();
        }
        if (this.pluginUpdatesSubscription) {
            this.pluginUpdatesSubscription.unsubscribe();
        }
    }

    async onConfigChange(partialConfig: Partial<Config>) {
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

    openQuestEditor(): void {
        this.showQuestEditor = true;
        this.questEditorVisibilityChange.emit(true);
        // Prevent body scrolling when overlay is open
        document.body.style.overflow = 'hidden';
    }

    closeQuestEditor(): void {
        this.showQuestEditor = false;
        this.questEditorVisibilityChange.emit(false);
        // Restore body scrolling when overlay is closed
        document.body.style.overflow = '';
    }
}
