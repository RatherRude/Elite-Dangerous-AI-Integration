import { NgZone } from "@angular/core";
import { MatSnackBar } from "@angular/material/snack-bar";
import { firstValueFrom } from "rxjs";
import type { BuildInfo } from "../../environments/build-info";
import { TauriService } from "./tauri.service";

describe("Packaged build release checks", () => {
    const builtAt = "2026-10-25T10:00:00Z";
    let originalElectronAPI: Window["electronAPI"];
    let fetchRelease: jasmine.Spy;

    beforeEach(() => {
        originalElectronAPI = window.electronAPI;
        window.electronAPI = {
            invoke: async () => {},
            onStdout: () => {},
            onStderr: () => {},
            onBackendLifecycle: () => {},
            onWindowClose: () => {},
            confirmWindowClose: async () => {},
        };
        fetchRelease = spyOn(window, "fetch");
    });

    afterEach(() => {
        window.electronAPI = originalElectronAPI;
    });

    function serviceFor(buildInfo: BuildInfo): TauriService {
        const service = new TauriService(new NgZone({ enableLongStackTrace: false }), {} as MatSnackBar);
        return Object.assign(service, { buildInfo });
    }

    function mockRelease(tag: string, publishedAt = "2026-11-01T10:00:00Z"): void {
        fetchRelease.and.resolveTo(new Response(JSON.stringify({
            tag_name: tag,
            name: null,
            html_url: `https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/tag/${tag}`,
            published_at: publishedAt,
        })));
    }

    it("checks GitHub once and compares numeric version components", async () => {
        const service = serviceFor({ channel: "stable", version: "v4.9.9", builtAt });
        mockRelease("v4.10.0");
        await service.checkForUpdates();

        expect(fetchRelease).toHaveBeenCalledOnceWith(
            "https://api.github.com/repos/RatherRude/Elite-Dangerous-AI-Integration/releases/latest",
        );
        expect(await firstValueFrom(service.availableUpdate$)).toEqual({
            releaseTag: "v4.10.0",
            releaseName: "v4.10.0",
            releaseUrl: "https://github.com/RatherRude/Elite-Dangerous-AI-Integration/releases/tag/v4.10.0",
        });
    });

    it("treats the historical comma tag as the same version and ignores older releases", async () => {
        const service = serviceFor({ channel: "stable", version: "v4.2,0", builtAt });
        for (const tag of ["v4.2.0", "v4.1.9"]) {
            mockRelease(tag);
            await service.checkForUpdates();
            expect(await firstValueFrom(service.availableUpdate$)).toBeNull();
        }
    });

    it("only reports stable releases published after a beta was built and emits no update notice", async () => {
        const service = serviceFor({ channel: "beta", version: null, builtAt });
        mockRelease("v4.4.0", "2026-10-23T10:00:00Z");
        await service.checkForUpdates();
        expect(await firstValueFrom(service.stableReleaseSinceBeta$)).toBeNull();

        mockRelease("v4.4.2");
        await service.checkForUpdates();
        expect(await firstValueFrom(service.stableReleaseSinceBeta$)).toEqual(jasmine.objectContaining({
            releaseName: "v4.4.2",
        }));
        expect(await firstValueFrom(service.availableUpdate$)).toBeNull();
    });

    it("skips network requests for local development builds", async () => {
        await serviceFor({ channel: "development" }).checkForUpdates();
        expect(fetchRelease).not.toHaveBeenCalled();
    });
});
