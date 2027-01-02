import { Component, OnDestroy, OnInit } from "@angular/core";
import { MatCardModule } from "@angular/material/card";
import { MatTabsModule } from "@angular/material/tabs";
import { MatIconModule } from "@angular/material/icon";
import { MatFormFieldModule } from "@angular/material/form-field";
import { MatInputModule } from "@angular/material/input";
import { MatSelectModule } from "@angular/material/select";
import { MatSlideToggleModule } from "@angular/material/slide-toggle";
import { FormsModule } from "@angular/forms";
import { Config, ConfigService } from "../../services/config.service";
import { TauriService } from "../../services/tauri.service";
import { Subscription } from "rxjs";
import { MatButtonModule } from "@angular/material/button";
import { KeyValue, KeyValuePipe } from "@angular/common";
import { MatExpansionModule } from "@angular/material/expansion";
import { MatSnackBar, MatSnackBarModule } from "@angular/material/snack-bar";
import { CommonModule } from "@angular/common";
import { MatDividerModule } from "@angular/material/divider";
import { MatCheckboxModule } from "@angular/material/checkbox";
import { MatDialog, MatDialogModule } from "@angular/material/dialog";
import { MatProgressSpinnerModule } from "@angular/material/progress-spinner";
import { MatTooltipModule } from "@angular/material/tooltip";
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from "../../components/confirmation-dialog/confirmation-dialog.component";
import { ConfirmationDialogService } from "../../services/confirmation-dialog.service";
import {
  PluginManifestMetadata,
  PluginSettings,
  SettingsGrid,
} from "../../services/plugin-settings";
import {
  PluginUpdateInfo,
  PluginUpdateService,
} from "../../services/plugin-update.service";
import { SettingsGridComponent } from "../settings-grid/settings-grid.component";

@Component({
  selector: "app-plugin-settings",
  standalone: true,
  imports: [
    CommonModule,
    MatCardModule,
    MatTabsModule,
    MatIconModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatSlideToggleModule,
    MatButtonModule,
    FormsModule,
    KeyValuePipe,
    MatExpansionModule,
    MatSnackBarModule,
    MatDividerModule,
    MatCheckboxModule,
    MatDialogModule,
    MatProgressSpinnerModule,
    MatTooltipModule,
    SettingsGridComponent,
  ],
  templateUrl: "./plugin-settings.component.html",
  styleUrls: [
    "../settings-menu/settings-menu.component.scss",
    "./plugin-settings.component.css",
  ],
})
export class PluginSettingsComponent implements OnInit, OnDestroy {
  config: Config | null = null;
  private configSubscription?: Subscription;
  private plugin_settings_message_subscription?: Subscription;
  private pluginUpdatesSubscription?: Subscription;

  // Plugin settings
  plugin_settings_configs: [string, PluginSettings][] = [];
  plugin_manifests: Record<string, PluginManifestMetadata> = {};
  pluginUpdates: Record<string, PluginUpdateInfo> = {};

  constructor(
    private configService: ConfigService,
    private pluginUpdateService: PluginUpdateService,
    private tauriService: TauriService,
    private snackBar: MatSnackBar,
    private dialog: MatDialog,
    private confirmationDialog: ConfirmationDialogService,
  ) {}

  get canOpenPluginsFolder(): boolean {
    return this.tauriService.canOpenPluginsFolder;
  }

  async openPluginsFolder(): Promise<void> {
    try {
      await this.tauriService.openPluginsFolder();
    } catch (error) {
      console.error("Error opening plugins folder:", error);
      this.snackBar.open("Error opening plugins folder", "OK", {
        duration: 5000,
      });
    }
  }

  ngOnInit() {
    this.configSubscription = this.configService.config$.subscribe(
      (config) => {
        if (config) {
          // Store the new config
          this.config = config;

          console.log("Config loaded in plugin settings component");
        } else {
          console.error("Received null config in plugin settings component");
        }
      },
    );
    this.plugin_settings_message_subscription = this.configService
      .plugin_settings_message$
      .subscribe(
        (plugin_settings_message) => {
          this.plugin_settings_configs = Object.entries(
            plugin_settings_message?.plugin_settings_configs || {}
          );
          this.plugin_manifests =
            plugin_settings_message?.plugin_manifests || {};

          if (plugin_settings_message?.plugin_settings_configs) {
            console.log("Plugin settings loaded", {
              plugin_settings_configs:
                plugin_settings_message.plugin_settings_configs,
            });
          } else {
            console.error("Received null plugin settings");
          }
        },
      );
    this.pluginUpdatesSubscription = this.pluginUpdateService.updates$.subscribe(
      (updates) => {
        this.pluginUpdates = updates;
      },
    );
  }

  ngOnDestroy() {
    if (this.configSubscription) {
      this.configSubscription.unsubscribe();
    }
    if (this.plugin_settings_message_subscription) {
      this.plugin_settings_message_subscription.unsubscribe();
    }
    if (this.pluginUpdatesSubscription) {
      this.pluginUpdatesSubscription.unsubscribe();
    }
  }

  getPluginUpdate(pluginGuid: string): PluginUpdateInfo | null {
    return this.pluginUpdates[pluginGuid] ?? null;
  }

  getPluginVersion(pluginGuid: string): string | null {
    const manifest = this.plugin_manifests[pluginGuid];
    if (!manifest || manifest.is_builtin) {
      return null;
    }
    return this.formatPluginVersion(manifest.version);
  }

  formatPluginVersion(version: string | null | undefined): string | null {
    const trimmed = version?.trim();
    if (!trimmed) {
      return null;
    }
    return /^\d/.test(trimmed) ? `v${trimmed}` : trimmed;
  }

  get standalonePluginUpdates(): PluginUpdateInfo[] {
    const panelGuids = new Set(this.plugin_settings_configs.map(([guid]) => guid));
    return Object.values(this.pluginUpdates).filter(
      (update) => !panelGuids.has(update.pluginGuid),
    );
  }

  async onConfigChange(partialConfig: Partial<Config>) {
    if (this.config) {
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

  async onEventConfigChange(section: string, event: string, enabled: boolean) {
    if (this.config) {
      console.log("onEventConfigChange", section, event, enabled);
      await this.configService.changeEventConfig(section, event, enabled);
    }
  }

  // Create a getValue function for a specific plugin
  createGetValueFn(pluginGuid: string): (fieldKey: string, defaultValue: any) => any {
    return (fieldKey: string, defaultValue: any) => {
      return this.config?.plugin_settings?.[pluginGuid]?.[fieldKey] ?? defaultValue;
    };
  }

  // Create a setValue function for a specific plugin
  createSetValueFn(pluginGuid: string): (fieldKey: string, value: any) => void {
    return (fieldKey: string, value: any) => {
      if (this.config == null) {
        return;
      }
      this.config.plugin_settings ??= {};
      this.config.plugin_settings[pluginGuid] ??= {};
      this.config.plugin_settings[pluginGuid][fieldKey] = value;
      this.onConfigChange({ plugin_settings: this.config.plugin_settings });
    };
  }

  createButtonClickFn(pluginGuid: string): (fieldKey: string) => void {
    return (fieldKey: string) => {
      this.configService.clickPluginSettingsButton(pluginGuid, fieldKey).catch((error) => {
        console.error("Error handling plugin settings button click:", error);
        this.snackBar.open("Error handling plugin button click", "OK", { duration: 5000 });
      });
    };
  }

  // Legacy methods kept for backward compatibility
  getPluginSetting(
    pluginGuid: string,
    fieldKey: string,
    defaultValue: any,
  ): boolean {
    return this.config?.plugin_settings?.[pluginGuid]?.[fieldKey] ??
      defaultValue;
  }

  setPluginSetting(
    pluginGuid: string,
    fieldKey: string,
    value: any,
  ): void {
    if (this.config == null) {
      return;
    }
    this.config.plugin_settings ??= {};
    this.config.plugin_settings[pluginGuid] ??= {};
    this.config.plugin_settings[pluginGuid][fieldKey] = value;
    this.onConfigChange({ plugin_settings: this.config.plugin_settings });
  }
}
