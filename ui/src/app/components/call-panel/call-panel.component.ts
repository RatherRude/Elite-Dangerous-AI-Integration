import { CommonModule } from "@angular/common";
import { Component, OnDestroy } from "@angular/core";
import { MatButtonModule } from "@angular/material/button";
import { MatIconModule } from "@angular/material/icon";
import { Subscription } from "rxjs";
import { ActiveCall, CallParticipant, ProjectionsService } from "../../services/projections.service";
import { CallControlMessage, TauriService } from "../../services/tauri.service";
import { CharacterAvatarDirective } from "../character-settings/character-avatar.directive";

@Component({
    selector: "app-call-panel",
    standalone: true,
    imports: [CommonModule, MatButtonModule, MatIconModule, CharacterAvatarDirective],
    templateUrl: "./call-panel.component.html",
    styleUrl: "./call-panel.component.css",
})
export class CallPanelComponent implements OnDestroy {
    activeCall: ActiveCall | null = null;
    private readonly subscription: Subscription;

    constructor(
        private readonly projectionsService: ProjectionsService,
        private readonly tauriService: TauriService,
    ) {
        this.activeCall = this.projectionsService.getQuestsValue()?.active_call ?? null;
        this.subscription = this.projectionsService.quests$.subscribe((quests) => {
            this.activeCall = quests?.active_call ?? null;
        });
    }

    ngOnDestroy(): void {
        this.subscription.unsubscribe();
    }

    get participants(): CallParticipant[] {
        return this.activeCall?.participants ?? [];
    }

    toggleMute(): void {
        if (!this.activeCall) {
            return;
        }
        this.sendControl(this.activeCall.paused ? "resume_call" : "pause_call");
    }

    hangUp(): void {
        if (!this.activeCall) {
            return;
        }
        this.sendControl("hang_up_call");
    }

    private sendControl(action: CallControlMessage["action"]): void {
        const command: CallControlMessage = {
            type: "call_control",
            action,
            timestamp: new Date().toISOString(),
        };
        void this.tauriService.send_command(command);
    }
}
