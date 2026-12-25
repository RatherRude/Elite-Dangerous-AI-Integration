import { AsyncPipe } from '@angular/common';
import { Component, Input, OnDestroy } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { Character } from '../../services/character.service';
import { TauriService } from '../../services/tauri.service';

@Component({
    selector: 'app-voice-preview',
    standalone: true,
    imports: [AsyncPipe, MatButtonModule, MatFormFieldModule, MatIconModule],
    template: `
        @if ((backend.runMode$ | async) === 'configuring') {
            <div class="actions">
                <button mat-flat-button color="primary" type="button" (click)="toggle()">
                    <mat-icon>{{ requestId ? 'stop' : 'play_arrow' }}</mat-icon>
                    {{ requestId ? 'Stop preview' : 'Test voice' }}
                </button>
                <small>Uses your TTS provider. Charges may apply.</small>
            </div>
            @if (error) { <mat-error role="alert">{{ error }}</mat-error> }
        }
    `,
    styles: [`
        .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 8px 0; }
        small { opacity: .8; }
    `],
})
export class VoicePreviewComponent implements OnDestroy {
    @Input({ required: true }) character!: Partial<Character>;
    private readonly samples = [
        'Welcome back, Commander. All systems are online and ready for departure.',
        'Frame shift drive charging. Destination confirmed. Prepare for hyperspace jump.',
        'Commander, we are under attack! Shields are failing. Recommend evasive manoeuvres.',
        'You know, Commander, there are considerably safer ways to earn a living.',
    ];
    private index = 0;
    requestId = '';
    error = '';

    constructor(readonly backend: TauriService) {
        backend.output$.pipe(takeUntilDestroyed()).subscribe(message => {
            if (message.type !== 'tts_preview_status' || message['request_id'] !== this.requestId) return;
            this.requestId = '';
            this.error = message['message'] || '';
        });
        backend.runMode$.pipe(takeUntilDestroyed()).subscribe(mode => {
            if (mode !== 'configuring') this.requestId = '';
        });
    }

    async toggle(): Promise<void> {
        const stopping = !!this.requestId;
        const request_id = this.requestId || crypto.randomUUID();
        this.requestId = request_id;
        this.error = '';
        const { tts_voice_settings, tts_speed, tts_postprocessing } = this.character;
        try {
            await this.backend.send_command({
                timestamp: new Date().toISOString(), request_id,
                ...(stopping ? { type: 'tts_preview_stop' } : {
                    type: 'tts_preview', text: this.samples[this.index],
                    character: { tts_voice_settings, tts_speed, tts_postprocessing },
                }),
            });
            if (!stopping) this.index = (this.index + 1) % this.samples.length;
            if (stopping && this.requestId === request_id) this.requestId = '';
        } catch {
            if (this.requestId !== request_id) return;
            if (!stopping) this.requestId = '';
            this.error = 'Could not reach the voice preview service.';
        }
    }

    ngOnDestroy(): void {
        if (this.requestId) void this.toggle();
    }
}
