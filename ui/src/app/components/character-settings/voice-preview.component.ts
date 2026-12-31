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
        'The rocket knows where it is at all times. It knows this because it knows where it isn’t. ' +
            'By subtracting where it is from where it isn’t, or where it isn’t from where it is, whichever is greater, it obtains a difference, or deviation. ' +
            'The guidance subsystem uses deviations to generate corrective commands to drive the rocket from a position where it is to a position where it isn’t, and arriving at a position where it wasn’t, it now is. ' +
            'Consequently, the position where it is is now the position that it wasn’t, and it follows that the position that it was is now the position that it isn’t. ' +
            'In the event that the position that it is in is not the position that it wasn’t, the system has acquired a variation, the variation being the difference between where the rocket is and where it wasn’t. ' +
            'If variation is considered to be a significant factor, it too may be corrected by the GEA. ' +
            'However, the rocket must also know where it was. ' +
            'The rocket guidance computer scenario works as follows. Because a variation has modified some of the information the rocket has obtained, it is not sure just where it is. ' +
            'However, it is sure where it isn’t, within reason, and it knows where it was. ' +
            'It now subtracts where it should be from where it wasn’t, or vice versa, and by differentiating this from the algebraic sum of where it shouldn’t be and where it was, it is able to obtain the deviation and its variation, which is called error.',
        'Docking clearance granted. Proceed to pad zero seven and maintain a speed below one hundred metres per second.',
        'Did you hear that, Commander? Hold position. I’m picking up a faint signal off the starboard bow.',
        'Fuel at twenty-five percent. The nearest scoopable star is three point two light-years away.',
        'Three, two, one… touchdown. Nicely done, Commander.',
        'Attention all ships. The mail slot is clear. Departures have priority until further notice.',
        'A distress call on an empty frequency? That’s odd. Play it again, from the beginning.',
        'Flight control, this is Sierra Echo Seven. Requesting clearance to dock at Jameson Memorial.',
        'Heat at ninety-eight percent and climbing! Disengage the fuel scoop. Now, Commander.',
        'The coffee is cold, the cargo is late, and the autopilot would like a word.',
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
