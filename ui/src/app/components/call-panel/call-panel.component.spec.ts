import { ComponentFixture, TestBed } from "@angular/core/testing";
import { BehaviorSubject } from "rxjs";
import { CallPanelComponent } from "./call-panel.component";
import { ProjectionsService, QuestsProjectionState } from "../../services/projections.service";
import { TauriService } from "../../services/tauri.service";
import { AvatarService } from "../../services/avatar.service";

describe("CallPanelComponent", () => {
    let component: CallPanelComponent;
    let fixture: ComponentFixture<CallPanelComponent>;
    let questsSubject: BehaviorSubject<QuestsProjectionState | null>;
    let tauriSpy: jasmine.SpyObj<TauriService>;

    beforeEach(async () => {
        questsSubject = new BehaviorSubject<QuestsProjectionState | null>(null);
        tauriSpy = jasmine.createSpyObj<TauriService>("TauriService", ["send_command"]);
        tauriSpy.send_command.and.resolveTo();

        await TestBed.configureTestingModule({
            imports: [CallPanelComponent],
            providers: [
                {
                    provide: ProjectionsService,
                    useValue: {
                        quests$: questsSubject.asObservable(),
                        getQuestsValue: () => questsSubject.getValue(),
                    },
                },
                { provide: TauriService, useValue: tauriSpy },
                {
                    provide: AvatarService,
                    useValue: {
                        getAvatarWithMime: async (ref: string) => ({ url: ref, mimeType: "image/png" }),
                        isObjectUrl: () => false,
                    },
                },
            ],
        }).compileComponents();

        fixture = TestBed.createComponent(CallPanelComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
    });

    it("renders nothing when no call is active", () => {
        expect(fixture.nativeElement.querySelector(".call-panel")).toBeNull();
    });

    it("displays callers and sends mute, unmute, and hang up commands", () => {
        questsSubject.next({
            active_call: {
                quest_id: "q1",
                actor_ids: ["vale", "rook"],
                participants: [
                    { id: "vale", name: "Inez Vale", name_color: "#e8b76a", avatar_url: "assets/quests/vale.png" },
                    { id: "rook", name: "Kit Rook", name_color: "#b5db82", avatar_url: "assets/quests/rook.png" },
                ],
                paused: false,
            },
        });
        fixture.detectChanges();

        const names = Array.from(fixture.nativeElement.querySelectorAll(".caller-name")).map(
            (el: any) => el.textContent.trim(),
        );
        expect(names).toEqual(["Inez Vale", "Kit Rook"]);

        const muteBtn: HTMLButtonElement = fixture.nativeElement.querySelector(".mute-btn");
        expect(muteBtn.textContent).toContain("Mute");
        muteBtn.click();
        expect(tauriSpy.send_command).toHaveBeenCalledWith(
            jasmine.objectContaining({ type: "call_control", action: "pause_call" }),
        );

        questsSubject.next({
            active_call: {
                quest_id: "q1",
                actor_ids: ["vale", "rook"],
                participants: [
                    { id: "vale", name: "Inez Vale", name_color: "#e8b76a", avatar_url: "assets/quests/vale.png" },
                    { id: "rook", name: "Kit Rook", name_color: "#b5db82", avatar_url: "assets/quests/rook.png" },
                ],
                paused: true,
            },
        });
        fixture.detectChanges();
        expect(muteBtn.textContent).toContain("Unmute");
        muteBtn.click();
        expect(tauriSpy.send_command).toHaveBeenCalledWith(
            jasmine.objectContaining({ type: "call_control", action: "resume_call" }),
        );

        const hangupBtn: HTMLButtonElement = fixture.nativeElement.querySelector(".hangup-btn");
        hangupBtn.click();
        expect(tauriSpy.send_command).toHaveBeenCalledWith(
            jasmine.objectContaining({ type: "call_control", action: "hang_up_call" }),
        );
    });
});
