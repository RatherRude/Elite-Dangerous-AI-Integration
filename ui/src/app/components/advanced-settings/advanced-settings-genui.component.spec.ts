import { ComponentFixture, TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { TranslateModule } from "@ngx-translate/core";
import { MatDialog } from "@angular/material/dialog";
import { MatSnackBar } from "@angular/material/snack-bar";
import { BehaviorSubject, EMPTY, of } from "rxjs";
import { ApiKeyDetectionService } from "../../services/api-key-detection.service";
import { CharacterService } from "../../services/character.service";
import { ChatService } from "../../services/chat.service";
import { ConfigBackupService } from "../../services/config-backup.service";
import { Config, ConfigService } from "../../services/config.service";
import { FontScaleService } from "../../services/font-scale.service";
import { GenUiService } from "../../services/gen-ui.service";
import { TauriService } from "../../services/tauri.service";
import { AdvancedSettingsComponent } from "./advanced-settings.component";

describe("Advanced GenUI settings placement", () => {
    let fixture: ComponentFixture<AdvancedSettingsComponent>;
    let config: BehaviorSubject<Partial<Config>>;

    beforeEach(async () => {
        config = new BehaviorSubject<Partial<Config>>({
            api_key: "", overlay_mode: "disabled", overlay_show_hud: true, genui_locked: false,
            llm_provider: "none", agent_llm_provider: "none", stt_provider: "none",
            tts_provider: "none", vision_provider: "none", embedding_provider: "none",
        });
        await TestBed.configureTestingModule({
            imports: [AdvancedSettingsComponent, NoopAnimationsModule, TranslateModule.forRoot()],
            providers: [
                { provide: ConfigService, useValue: {
                    config$: config, system$: of(null), screens$: of([]),
                    plugin_model_providers$: of([]), changeConfig: async () => {},
                } },
                { provide: CharacterService, useValue: { character$: of(null) } },
                { provide: TauriService, useValue: { getOverlayRuntimeInfo: async () => null, output$: EMPTY } },
                { provide: GenUiService, useValue: {} },
                { provide: MatDialog, useValue: {} },
                { provide: MatSnackBar, useValue: {} },
                { provide: ConfigBackupService, useValue: {} },
                { provide: ChatService, useValue: {} },
                { provide: FontScaleService, useValue: { scale: 1 } },
                { provide: ApiKeyDetectionService, useValue: {} },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(AdvancedSettingsComponent);
        fixture.detectChanges();
        await fixture.whenStable();
    });

    afterEach(() => fixture.destroy());

    function panel(title: string): HTMLElement {
        return (Array.from(fixture.nativeElement.querySelectorAll("mat-expansion-panel")) as HTMLElement[])
            .find(element => element.querySelector("mat-panel-title")?.textContent?.includes(title))!;
    }

    it("places import/export only under Overlay, below its enable/lock row", () => {
        const overlay = panel("Overlay");
        const agent = panel("Agent LLM Settings");
        expect(overlay.querySelectorAll("app-gen-ui-settings .buttons button").length).toBe(2);
        expect(agent.querySelector("app-gen-ui-settings")).not.toBeNull();
        expect(agent.querySelector("app-gen-ui-settings .buttons")).toBeNull();
        expect(fixture.nativeElement.querySelectorAll("app-gen-ui-settings .buttons").length).toBe(1);
        for (const section of [overlay, agent]) {
            expect(section.querySelectorAll("app-gen-ui-settings .toggles mat-slide-toggle").length).toBe(2);
        }
        const toggles = overlay.querySelector("app-gen-ui-settings .toggles")!;
        expect(toggles.compareDocumentPosition(overlay.querySelector(".buttons")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("hides cost warnings in both advanced sections when the layout is locked", () => {
        expect(fixture.nativeElement.querySelectorAll(".generative-ui-warning").length).toBe(2);
        config.next({ ...config.value, genui_locked: true });
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelectorAll(".generative-ui-warning").length).toBe(0);
    });
});
