import { TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { BehaviorSubject } from "rxjs";
import { MatSnackBar } from "@angular/material/snack-bar";
import { MatDialog } from "@angular/material/dialog";
import { PluginSettingsComponent } from "./plugin-settings.component";
import { ConfigService } from "../../services/config.service";
import { TauriService } from "../../services/tauri.service";
import { ConfirmationDialogService } from "../../services/confirmation-dialog.service";
import { PluginUpdateInfo, PluginUpdateService } from "../../services/plugin-update.service";
import { PluginSettingsMessage } from "../../services/plugin-settings";

describe("PluginSettingsComponent", () => {
  let openPluginsFolder: jasmine.Spy<() => Promise<void>>;
  let snackBarOpen: jasmine.Spy;
  let tauriServiceStub: { canOpenPluginsFolder: boolean; openPluginsFolder: jasmine.Spy<() => Promise<void>> };
  let pluginSettingsMessage$: BehaviorSubject<Partial<PluginSettingsMessage> | null>;
  let pluginUpdates$: BehaviorSubject<Record<string, PluginUpdateInfo>>;

  beforeEach(async () => {
    openPluginsFolder = jasmine.createSpy("openPluginsFolder").and.resolveTo();
    snackBarOpen = jasmine.createSpy("open");
    tauriServiceStub = {
      canOpenPluginsFolder: true,
      openPluginsFolder,
    };
    pluginSettingsMessage$ = new BehaviorSubject<Partial<PluginSettingsMessage> | null>({
      plugin_settings_configs: {},
      plugin_manifests: {},
    });
    pluginUpdates$ = new BehaviorSubject<Record<string, PluginUpdateInfo>>({});

    await TestBed.configureTestingModule({
      imports: [PluginSettingsComponent, NoopAnimationsModule],
      providers: [
        {
          provide: ConfigService,
          useValue: {
            config$: new BehaviorSubject({ plugin_settings: {} }),
            plugin_settings_message$: pluginSettingsMessage$,
            changeConfig: jasmine.createSpy("changeConfig").and.resolveTo(),
            changeEventConfig: jasmine.createSpy("changeEventConfig").and.resolveTo(),
            clickPluginSettingsButton: jasmine.createSpy("clickPluginSettingsButton").and.resolveTo(),
          },
        },
        {
          provide: PluginUpdateService,
          useValue: {
            updates$: pluginUpdates$.asObservable(),
          },
        },
        { provide: TauriService, useValue: tauriServiceStub },
        { provide: MatDialog, useValue: {} },
        { provide: ConfirmationDialogService, useValue: {} },
      ],
    })
      .overrideProvider(MatSnackBar, { useValue: { open: snackBarOpen } })
      .compileComponents();
  });

  it("renders the Open plugins folder button next to the documentation link and invokes TauriService", async () => {
    const fixture = TestBed.createComponent(PluginSettingsComponent);
    fixture.detectChanges();

    const header = fixture.nativeElement.querySelector(".plugins-header") as HTMLElement;
    expect(header).toBeTruthy();
    expect(header.querySelector("a")?.textContent?.trim()).toBe("Documentation");

    const button = header.querySelector("button") as HTMLButtonElement;
    expect(button).toBeTruthy();
    expect(button.textContent).toContain("Open plugins folder");

    button.click();
    await fixture.whenStable();
    expect(openPluginsFolder).toHaveBeenCalledTimes(1);
    expect(snackBarOpen).not.toHaveBeenCalled();
  });

  it("hides the Open plugins folder button when Electron API is unavailable", () => {
    tauriServiceStub.canOpenPluginsFolder = false;
    const fixture = TestBed.createComponent(PluginSettingsComponent);
    fixture.detectChanges();

    const header = fixture.nativeElement.querySelector(".plugins-header") as HTMLElement;
    expect(header.querySelector("button")).toBeNull();
  });

  it("shows an error snackbar when opening the plugins folder fails", async () => {
    openPluginsFolder.and.rejectWith(new Error("failed to open"));
    spyOn(console, "error");

    const fixture = TestBed.createComponent(PluginSettingsComponent);
    fixture.detectChanges();

    await fixture.componentInstance.openPluginsFolder();
    expect(snackBarOpen).toHaveBeenCalledWith("Error opening plugins folder", "OK", {
      duration: 5000,
    });
  });

  it("shows an update available link in the plugin header without toggling the panel on click", () => {
    pluginSettingsMessage$.next({
      plugin_settings_configs: {
        "guid-1": {
          key: "supertonic",
          label: "Supertonic TTS",
          icon: "volume_up",
          grids: [],
        },
        "guid-2": {
          key: "pocket",
          label: "Pocket TTS",
          icon: "volume_up",
          grids: [],
        },
      },
      plugin_manifests: {
        "guid-1": {
          guid: "guid-1",
          name: "COVAS:NEXT Plugin Supertonic TTS",
          author: "lucaelin",
          version: "0.2.0",
          repository: "https://github.com/COVAS-Labs/plugin-supertonic-tts",
          description: "",
          is_builtin: false,
        },
        "guid-2": {
          guid: "guid-2",
          name: "COVAS:NEXT Plugin Pocket TTS",
          author: "lucaelin",
          version: "0.0.21",
          repository: "https://github.com/COVAS-Labs/plugin-pocket-tts",
          description: "",
          is_builtin: false,
        },
      },
    });
    pluginUpdates$.next({
      "guid-1": {
        pluginGuid: "guid-1",
        pluginName: "COVAS:NEXT Plugin Supertonic TTS",
        installedVersion: "0.2.0",
        latestTag: "v0.2.1",
        releaseName: "v0.2.1",
        releaseUrl: "https://github.com/COVAS-Labs/plugin-supertonic-tts/releases/tag/v0.2.1",
      },
    });

    const fixture = TestBed.createComponent(PluginSettingsComponent);
    fixture.detectChanges();

    const panels = fixture.nativeElement.querySelectorAll("mat-expansion-panel") as NodeListOf<HTMLElement>;
    expect(panels.length).toBe(2);

    const updateLink = panels[0].querySelector("a.plugin-update-badge") as HTMLAnchorElement;
    expect(updateLink).toBeTruthy();
    expect(updateLink.getAttribute("href")).toBe(
      "https://github.com/COVAS-Labs/plugin-supertonic-tts/releases/tag/v0.2.1",
    );
    expect(updateLink.getAttribute("target")).toBe("_blank");
    expect(updateLink.getAttribute("rel")).toBe("noopener noreferrer");
    expect(updateLink.textContent).toContain("Update available (v0.2.1)");
    expect(panels[0].querySelector(".plugin-version")?.textContent?.trim()).toBe("v0.2.0");

    // Clicking the link must not expand the panel.
    const clickEvent = new MouseEvent("click", { bubbles: true, cancelable: true });
    clickEvent.preventDefault();
    updateLink.dispatchEvent(clickEvent);
    fixture.detectChanges();
    expect(panels[0].classList.contains("mat-expanded")).toBeFalse();

    // Up-to-date plugin has no update marker.
    expect(panels[1].querySelector("a.plugin-update-badge")).toBeNull();
    expect(panels[1].querySelector(".plugin-version")?.textContent?.trim()).toBe("v0.0.21");
  });

  it("renders a standalone update row for plugins without settings panels", () => {
    pluginUpdates$.next({
      "devtools-guid": {
        pluginGuid: "devtools-guid",
        pluginName: "COVAS:NEXT Plugin DevTools",
        installedVersion: "0.0.1",
        latestTag: "v1.0.0",
        releaseName: "v1.0.0",
        releaseUrl: "https://github.com/COVAS-Labs/cn-plugin-devtools/releases/tag/v1.0.0",
      },
    });

    const fixture = TestBed.createComponent(PluginSettingsComponent);
    fixture.detectChanges();

    const row = fixture.nativeElement.querySelector(".standalone-plugin-update") as HTMLElement;
    expect(row).toBeTruthy();
    expect(row.textContent).toContain("COVAS:NEXT Plugin DevTools");
    expect(row.querySelector("a.plugin-update-badge")?.getAttribute("href")).toBe(
      "https://github.com/COVAS-Labs/cn-plugin-devtools/releases/tag/v1.0.0",
    );
  });
});
