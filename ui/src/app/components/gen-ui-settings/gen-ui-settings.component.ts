import { Component, Input } from "@angular/core";
import { AsyncPipe } from "@angular/common";
import { FormsModule } from "@angular/forms";
import { MatButtonModule } from "@angular/material/button";
import { MatDialog } from "@angular/material/dialog";
import { MatIconModule } from "@angular/material/icon";
import { MatSnackBar } from "@angular/material/snack-bar";
import { MatSlideToggleModule } from "@angular/material/slide-toggle";
import { firstValueFrom } from "rxjs";
import { GenUiService, readGenUiFile } from "../../services/gen-ui.service";
import { Config, ConfigService } from "../../services/config.service";
import { ConfirmationDialogComponent } from "../confirmation-dialog/confirmation-dialog.component";

@Component({
    selector: "app-gen-ui-settings",
    standalone: true,
    imports: [AsyncPipe, FormsModule, MatButtonModule, MatIconModule, MatSlideToggleModule],
    template: `
        <section aria-label="Generated overlay settings">
            @if (showTransfer) { <h4>Generated overlay layout</h4> }
            @if (configService.config$ | async; as config) {
                <div class="toggles">
                    <mat-slide-toggle [ngModel]="config.overlay_show_hud" [disabled]="busy"
                        (ngModelChange)="changeSettings({ overlay_show_hud: $event })">Enable GenUI</mat-slide-toggle>
                    <mat-slide-toggle [ngModel]="config.genui_locked" [disabled]="busy || !config.overlay_show_hud"
                        (ngModelChange)="changeSettings({ genui_locked: $event })">Lock layout</mat-slide-toggle>
                </div>
                @if (config.genui_locked) {
                    <p>Locked layouts stay visible when GenUI is enabled. AI generation, reset, and undo are disabled.</p>
                } @else if (config.overlay_show_hud) {
                    <p class="generative-ui-warning"><mat-icon>warning</mat-icon> Warning: Performing UI changes creates noticeable cost!</p>
                }
            }
            @if (showTransfer) {
                <div class="buttons">
                    <button mat-stroked-button type="button" [disabled]="busy" (click)="exportLayout()">
                        <mat-icon>file_download</mat-icon> Export GenUI
                    </button>
                    <button mat-stroked-button type="button" [disabled]="busy" (click)="fileInput.click()">
                        <mat-icon>file_upload</mat-icon> Import GenUI
                    </button>
                    <input #fileInput type="file" accept=".genui.json,.json,application/json" hidden (change)="importLayout($event)">
                </div>
                <p>Share layouts without your configuration or live game state. Import replaces the current layout, even when locked. To undo, enable and unlock GenUI, then ask COVAS to undo the latest overlay change.</p>
            }
            @if (busy) { <p role="status">{{ status }}</p> }
        </section>
    `,
    styles: [`
        :host { display: block; margin-top: 16px; }
        h4 { margin: 0 0 8px; color: var(--hud-cyan); }
        p { font-size: 0.85rem; opacity: 0.8; }
        .buttons { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
        .toggles { display: flex; align-items: center; gap: 24px; }
        .generative-ui-warning { display: flex; align-items: center; gap: 6px; color: var(--hud-orange); }
    `],
})
export class GenUiSettingsComponent {
    @Input() showTransfer = true;
    busy = false;
    status = "";

    constructor(
        private genUiService: GenUiService,
        private dialog: MatDialog,
        private snackBar: MatSnackBar,
        public configService: ConfigService,
    ) {}

    async changeSettings(changes: Partial<Config>): Promise<void> {
        try {
            await this.configService.changeConfig(changes);
        } catch (error) {
            this.showError(error);
        }
    }

    async exportLayout(): Promise<void> {
        if (this.busy) return;
        this.busy = true;
        this.status = "Exporting layout…";
        try {
            const data = await this.genUiService.exportLayout();
            const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
            try {
                const link = document.createElement("a");
                link.href = url;
                link.download = `COVAS-NEXT-${new Date().toISOString().slice(0, 10)}.genui.json`;
                document.body.appendChild(link);
                link.click();
                link.remove();
            } finally {
                URL.revokeObjectURL(url);
            }
        } catch (error) {
            this.showError(error);
        } finally {
            this.busy = false;
        }
    }

    async importLayout(event: Event): Promise<void> {
        const input = event.target as HTMLInputElement;
        const file = input.files?.[0];
        input.value = "";
        if (!file || this.busy) return;
        this.busy = true;
        this.status = "Reading layout…";
        try {
            const data = await readGenUiFile(file);
            const confirmed = await firstValueFrom(this.dialog.open(ConfirmationDialogComponent, {
                data: {
                    title: "Import generated overlay?",
                    message: "GenUI layouts contain executable JavaScript and receive live game state. Only import files from sources you trust. Rendering validation does not guarantee safety. This replaces your current layout; the previous version is kept for undo.",
                    confirmButtonText: "Import layout",
                    cancelButtonText: "Cancel",
                },
            }).afterClosed());
            if (!confirmed) return;
            this.status = "Validating and importing layout…";
            await this.genUiService.importLayout(data);
            this.snackBar.open("GenUI imported. The previous layout is available through undo.", "OK", { duration: 6000 });
        } catch (error) {
            this.showError(error);
        } finally {
            this.busy = false;
        }
    }

    private showError(error: unknown): void {
        const message = error instanceof Error ? error.message : "Unable to transfer GenUI layout.";
        this.snackBar.open(message, "OK", { duration: 10000 });
    }
}
