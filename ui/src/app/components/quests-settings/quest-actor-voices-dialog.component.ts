import { AsyncPipe } from "@angular/common";
import { Component, Inject } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { MatButtonModule } from "@angular/material/button";
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from "@angular/material/dialog";
import { MatFormFieldModule } from "@angular/material/form-field";
import { MatInputModule } from "@angular/material/input";
import { map } from "rxjs";
import { ConfigService } from "../../services/config.service";
import type { QuestActor } from "../../services/quests.service";
import { SettingsFieldComponent } from "../settings-field/settings-field.component";
import { questActorVoiceControl, QuestActorVoiceControl, questActorVoiceValue } from "./quest-actor-voice";

export interface QuestActorVoicesData {
    title: string;
    actors: readonly QuestActor[];
}

export interface QuestActorVoicesResult {
    providerRef: string;
    voices: ReadonlyMap<QuestActor, unknown>;
}

@Component({
    selector: "app-quest-actor-voices-dialog",
    standalone: true,
    imports: [
        AsyncPipe, FormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule,
        SettingsFieldComponent,
    ],
    template: `
        <h2 mat-dialog-title>Set up NPC voices</h2>
        <mat-dialog-content>
            <p>{{ data.title }}</p>
            @if (voiceControl$ | async; as control) {
                @if (control.provider; as provider) {
                    <p class="hint">Voice provider: {{ provider.label }}</p>
                    <p class="hint">Apply your choices here, then save them in the Quest Editor.</p>
                } @else {
                    <p class="hint">Select a text-to-speech provider in Advanced Settings to choose voices.</p>
                }
                <ul class="voices">
                    @for (actor of data.actors; track actor) {
                        <li>
                            <strong>{{ actor.name || actor.id }}</strong>
                            @if (control.provider; as provider) {
                                @if (control.field; as field) {
                                    <app-settings-field [field]="field" [pluginGuid]="provider.plugin_guid"
                                        [value]="voiceFor(actor, control)"
                                        (valueChange)="voices.set(actor, $event)" />
                                } @else if (provider.voice_settings_config === undefined) {
                                    <mat-form-field>
                                        <mat-label>Voice</mat-label>
                                        <input matInput [attr.aria-label]="'Voice for ' + (actor.name || actor.id)"
                                            [ngModel]="voiceFor(actor, control)"
                                            (ngModelChange)="voices.set(actor, $event)">
                                    </mat-form-field>
                                } @else {
                                    <span class="hint">This provider has no voice selector.</span>
                                }
                            }
                        </li>
                    }
                </ul>
            }
        </mat-dialog-content>
        <mat-dialog-actions align="end">
            <button mat-button mat-dialog-close>Cancel</button>
            <button mat-flat-button color="primary" [disabled]="!voices.size" (click)="apply()">Apply</button>
        </mat-dialog-actions>
    `,
    styles: [`
        p { margin: 0 0 .5rem; }
        .hint { color: var(--mat-dialog-supporting-text-color, inherit); font-size: .875rem; }
        .voices { list-style: none; margin: .75rem 0 0; padding: 0; }
        li {
            display: grid;
            grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr);
            align-items: baseline;
            gap: .75rem;
            padding: .5rem 0;
            overflow-wrap: anywhere;
        }
        li + li { border-top: 1px solid color-mix(in srgb, currentColor 20%, transparent); }
        mat-form-field { width: 100%; }
        @media (max-width: 32rem) {
            li { grid-template-columns: minmax(0, 1fr); gap: .25rem; }
        }
    `],
})
export class QuestActorVoicesDialogComponent {
    private readonly config = this.configService.getCurrentConfig();
    private readonly providerRef = this.config?.tts_provider ?? "";
    readonly voices = new Map<QuestActor, unknown>();
    readonly voiceControl$ = this.configService.plugin_model_providers$.pipe(
        map(providers => questActorVoiceControl(this.config, providers)),
    );

    constructor(
        @Inject(MAT_DIALOG_DATA) readonly data: QuestActorVoicesData,
        private readonly dialogRef: MatDialogRef<QuestActorVoicesDialogComponent, QuestActorVoicesResult>,
        private readonly configService: ConfigService,
    ) {}

    voiceFor(actor: QuestActor, control: QuestActorVoiceControl): unknown {
        if (this.voices.has(actor)) return this.voices.get(actor);
        return questActorVoiceValue(actor, control);
    }

    apply(): void {
        this.dialogRef.close({ providerRef: this.providerRef, voices: this.voices });
    }
}
