import { ComponentFixture, TestBed } from "@angular/core/testing";
import { MatSnackBar } from "@angular/material/snack-bar";
import { provideNoopAnimations } from "@angular/platform-browser/animations";
import { BehaviorSubject, NEVER, Subject, of } from "rxjs";
import { GeneralSettingsComponent } from "../components/general-settings/general-settings.component";
import { CharacterService } from "../services/character.service";
import { ChatService } from "../services/chat.service";
import { Config, ConfigService } from "../services/config.service";
import { LoggingService } from "../services/logging.service";
import { MetricsService } from "../services/metrics.service";
import { PolicyService } from "../services/policy.service";
import { ProjectionsService } from "../services/projections.service";
import { AvailableUpdate, TauriService } from "../services/tauri.service";
import { UIService } from "../services/ui.service";
import { MainViewComponent } from "./main-view.component";

describe("Startup update notification", () => {
    const release = {
        releaseName: "COVAS:NEXT v5.0",
        releaseUrl: "https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/tag/v5.0",
    };
    let config$: BehaviorSubject<Config | null>;
    let availableUpdate$: BehaviorSubject<AvailableUpdate | null>;
    let download$: Subject<void>;
    let openToast: jasmine.Spy;
    let fixture: ComponentFixture<MainViewComponent>;

    beforeEach(() => {
        config$ = new BehaviorSubject<Config | null>(null);
        availableUpdate$ = new BehaviorSubject<AvailableUpdate | null>(null);
        download$ = new Subject<void>();
        openToast = jasmine.createSpy("open").and.returnValue({ onAction: () => download$ });
        TestBed.configureTestingModule({
            providers: [
                provideNoopAnimations(),
                { provide: MatSnackBar, useValue: { open: openToast } },
                { provide: TauriService, useValue: {
                    availableUpdate$, runMode$: of("configuring"),
                    runExe: jasmine.createSpy("runExe"),
                    checkForUpdates: jasmine.createSpy("checkForUpdates"),
                    getOverlayRuntimeInfo: async () => null,
                } },
                { provide: ConfigService, useValue: {
                    config$, system$: NEVER, screens$: NEVER, keybinds$: NEVER, plugin_model_providers$: NEVER,
                } },
                { provide: CharacterService, useValue: {
                    character$: NEVER, characterList$: NEVER, avatarUrl$: NEVER, avatarMime$: NEVER,
                } },
                { provide: ProjectionsService, useValue: { inCombat$: NEVER, currentStatus$: NEVER, shipInfo$: NEVER } },
                { provide: PolicyService, useValue: { usageDisclaimerAccepted$: of(true) } },
                { provide: UIService, useValue: { changeUI$: NEVER } },
                { provide: ChatService, useValue: {} },
                { provide: LoggingService, useValue: {} },
                { provide: MetricsService, useValue: {} },
            ],
        }).overrideComponent(MainViewComponent, {
            set: { template: "<app-general-settings />", imports: [GeneralSettingsComponent] },
        });

        fixture = TestBed.createComponent(MainViewComponent);
        spyOn(fixture.componentInstance, "start").and.resolveTo();
        fixture.detectChanges();
    });

    function setAutoLaunch(enabled: boolean): void {
        config$.next({ cn_autostart: enabled } as Config);
        fixture.detectChanges();
    }

    it("adds a checklist entry with a download link when auto-launch is off", () => {
        setAutoLaunch(false);
        const view: HTMLElement = fixture.nativeElement;
        expect(view.textContent).not.toContain("Update available");

        availableUpdate$.next(release);
        fixture.detectChanges();
        const updateRow = Array.from(view.querySelectorAll<HTMLButtonElement>(".preflight-item"))
            .find(button => button.textContent?.includes("Update available"));
        expect(updateRow).toBeDefined();
        updateRow?.click();
        fixture.detectChanges();

        expect(view.textContent).toContain(release.releaseName);
        expect(view.querySelector<HTMLAnchorElement>(".preflight-detail-footer a")?.href).toBe(release.releaseUrl);
        expect(openToast).not.toHaveBeenCalled();
    });

    for (const releaseArrivesFirst of [true, false]) {
        it(`shows one download toast when ${releaseArrivesFirst ? "the update" : "the config"} arrives first`, () => {
            const publishRelease = () => availableUpdate$.next(release);
            const enableAutoLaunch = () => setAutoLaunch(true);
            const [first, second] = releaseArrivesFirst ? [publishRelease, enableAutoLaunch] : [enableAutoLaunch, publishRelease];
            first();
            expect(openToast).not.toHaveBeenCalled();
            second();
            setAutoLaunch(true);

            expect(fixture.nativeElement.textContent).not.toContain("Update available");
            expect(openToast).toHaveBeenCalledOnceWith(`Update available: ${release.releaseName}`, "Download", jasmine.any(Object));
            const openLink = spyOn(window, "open");
            download$.next();
            download$.complete();
            expect(openLink).toHaveBeenCalledOnceWith(release.releaseUrl, "_blank", "noopener,noreferrer");
        });
    }
});
