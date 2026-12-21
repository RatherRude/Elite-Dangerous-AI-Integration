import { ComponentFixture, TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { MatDialog } from "@angular/material/dialog";
import { MatSnackBar } from "@angular/material/snack-bar";
import { BehaviorSubject, of } from "rxjs";
import { ApiKeyDetectionService } from "../../services/api-key-detection.service";
import { AvatarService } from "../../services/avatar.service";
import { Character, CharacterService } from "../../services/character.service";
import { ChatService } from "../../services/chat.service";
import { Config, ConfigService } from "../../services/config.service";
import { TauriService } from "../../services/tauri.service";
import { GeneralSettingsComponent } from "./general-settings.component";

describe("GeneralSettingsComponent Overview character card", () => {
    let fixture: ComponentFixture<GeneralSettingsComponent>;
    let component: GeneralSettingsComponent;
    let config$: BehaviorSubject<Config>;
    let selectCharacter: jasmine.Spy;
    let saveConfig: jasmine.Spy;
    const primary = {
        name: "COVAS", avatar: "assets/cn_avatar_default.png", character: "Primary ship voice.",
        event_reactions: { Docked: "on", Scan: "off" },
    } as Partial<Character> as Character;
    const support = {
        name: "Nyx", avatar: "assets/cn_avatar_default.svg", character: "Support crew specialist.",
        event_reactions: { Docked: "on", Scan: "on", ReceiveText: "hidden" },
    } as Partial<Character> as Character;

    beforeEach(async () => {
        config$ = new BehaviorSubject({
            commander_name: "Test", api_key: "", stt_provider: "none", tts_provider: "none",
            overlay_mode: "disabled", characters: [primary, support],
            multicrew_enabled: true, active_character_index: 0, active_characters: [0, 1],
        } as Config);
        selectCharacter = jasmine.createSpy("setActiveCharacter").and.resolveTo();
        saveConfig = jasmine.createSpy("changeConfig").and.resolveTo();
        await TestBed.configureTestingModule({
            imports: [GeneralSettingsComponent, NoopAnimationsModule],
            providers: [
                { provide: ConfigService, useValue: {
                    config$, system$: of(null), screens$: of([]), keybinds$: of(null),
                    plugin_model_providers$: of([]), activePluginCharacters$: of([]), changeConfig: saveConfig,
                } },
                { provide: CharacterService, useValue: {
                    character$: of(primary), characterList$: of([primary, support]),
                    avatarUrl$: of(primary.avatar), avatarMime$: of("image/png"),
                    getAvatarMime: () => "image/png", getAvatarUrl: () => primary.avatar,
                    setActiveCharacter: selectCharacter,
                } },
                { provide: AvatarService, useValue: {
                    getAvatarWithMime: async (path: string) => ({
                        url: path, mimeType: path.endsWith(".svg") ? "image/svg+xml" : "image/png",
                    }),
                    isObjectUrl: () => false,
                } },
                { provide: TauriService, useValue: { getOverlayRuntimeInfo: async () => null } },
                { provide: MatSnackBar, useValue: { open: jasmine.createSpy("open") } },
                { provide: MatDialog, useValue: {} },
                { provide: ChatService, useValue: {} },
                { provide: ApiKeyDetectionService, useValue: {} },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(GeneralSettingsComponent);
        component = fixture.componentInstance;
        component.setActivePreflightItem("covas");
        fixture.detectChanges();
    });

    it("renders all active avatars in Overview without roster-management controls", () => {
        expect(fixture.nativeElement.querySelectorAll("button.crew-portrait").length).toBe(2);
        expect(fixture.nativeElement.querySelector(".covas-character-select")).toBeNull();
        expect(fixture.nativeElement.querySelector(".covas-avatar-wrap")).toBeNull();
        expect(fixture.nativeElement.textContent).not.toContain("Modify Crew Roster");
        expect(fixture.nativeElement.querySelector(".covas-crew-info").textContent).toContain("Primary ship voice.");
    });

    it("shows the hovered character's name, prompt and event counts without modifying config", () => {
        const portrait = fixture.nativeElement.querySelectorAll("button.crew-portrait")[1];
        portrait.parentElement.dispatchEvent(new MouseEvent("mouseenter"));
        fixture.detectChanges();
        const info = fixture.nativeElement.querySelector(".covas-crew-info").textContent;
        expect(info).toContain("Nyx");
        expect(info).toContain("Support crew specialist.");
        expect(component.eventReactionCounts).toEqual({ on: 2, off: 0, hidden: 1 });
        expect(component.activeCharacter).toBe(primary);
        portrait.click();
        expect(selectCharacter).not.toHaveBeenCalled();
        expect(saveConfig).not.toHaveBeenCalled();
        portrait.parentElement.dispatchEvent(new MouseEvent("mouseleave"));
        fixture.detectChanges();
        expect(component.characterPrompt).toBe("Primary ship voice.");
        expect(component.eventReactionCounts).toEqual({ on: 1, off: 1, hidden: 0 });
    });

    it("supports keyboard focus previews", () => {
        const portrait = fixture.nativeElement.querySelectorAll("button.crew-portrait")[1];
        portrait.dispatchEvent(new FocusEvent("focus"));
        fixture.detectChanges();
        expect(component.overviewCharacter).toBe(support);
        portrait.dispatchEvent(new FocusEvent("blur"));
        fixture.detectChanges();
        expect(component.overviewCharacter).toBe(primary);
    });

    for (const active of [[], [0]]) {
        it(`keeps the original Overview layout with ${active.length} active entries`, () => {
            config$.next({ ...config$.value, active_characters: active });
            fixture.detectChanges();
            expect(fixture.nativeElement.querySelector("app-crew-roster")).toBeNull();
            expect(fixture.nativeElement.querySelector(".covas-character-select")).not.toBeNull();
            expect(fixture.nativeElement.querySelector(".minimal-character-avatar")).not.toBeNull();
            expect(component.characterPrompt).toBe("Primary ship voice.");
        });
    }

    it("clears hover info when switching to another preflight item", () => {
        component.previewCharacterIndex = 1;
        component.setActivePreflightItem("input");
        component.setActivePreflightItem("covas");
        fixture.detectChanges();
        expect(component.overviewCharacter).toBe(primary);
    });
});
