import { BehaviorSubject, filter, firstValueFrom } from "rxjs";
import { ConfigService } from "./config.service";
import { PluginManifestMetadata, PluginSettingsMessage } from "./plugin-settings";
import {
    PLUGIN_RELEASE_CACHE_STORAGE_KEY,
    PluginUpdateService,
    isSafeGitHubReleaseUrl,
    normalizePluginVersionTag,
    parseGitHubRepository,
    pluginVersionMatchesReleaseTag,
} from "./plugin-update.service";

describe("PluginUpdateService", () => {
    let fetchSpy: jasmine.Spy;
    let messageSubject: BehaviorSubject<PluginSettingsMessage | null>;
    let service: PluginUpdateService;

    beforeEach(() => {
        window.localStorage.removeItem(PLUGIN_RELEASE_CACHE_STORAGE_KEY);
        fetchSpy = spyOn(window, "fetch");
        messageSubject = new BehaviorSubject<PluginSettingsMessage | null>(null);
        service = new PluginUpdateService({
            plugin_settings_message$: messageSubject.asObservable(),
        } as unknown as ConfigService);
    });

    afterEach(() => {
        service.ngOnDestroy();
        window.localStorage.removeItem(PLUGIN_RELEASE_CACHE_STORAGE_KEY);
    });

    function manifest(overrides: Partial<PluginManifestMetadata> = {}): PluginManifestMetadata {
        return {
            guid: "plugin-1",
            name: "Example Plugin",
            author: "Author",
            version: "0.2.0",
            repository: "https://github.com/COVAS-Labs/plugin-example",
            description: "Example",
            is_builtin: false,
            ...overrides,
        };
    }

    function jsonResponse(body: unknown, status = 200): Response {
        return new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
        });
    }

    describe("URL and version helpers", () => {
        it("parses supported GitHub repository URL formats and rejects non-GitHub URLs", () => {
            expect(parseGitHubRepository("https://github.com/COVAS-Labs/plugin-supertonic-tts")).toEqual({
                owner: "COVAS-Labs",
                repo: "plugin-supertonic-tts",
            });
            expect(parseGitHubRepository("https://github.com/COVAS-Labs/plugin-supertonic-tts.git/")).toEqual({
                owner: "COVAS-Labs",
                repo: "plugin-supertonic-tts",
            });
            expect(parseGitHubRepository("http://www.github.com/COVAS-Labs/plugin-supertonic-tts/releases")).toEqual({
                owner: "COVAS-Labs",
                repo: "plugin-supertonic-tts",
            });
            expect(parseGitHubRepository("git@github.com:COVAS-Labs/plugin-supertonic-tts.git")).toEqual({
                owner: "COVAS-Labs",
                repo: "plugin-supertonic-tts",
            });
            expect(parseGitHubRepository("https://gitlab.com/COVAS-Labs/plugin-supertonic-tts")).toBeNull();
            expect(parseGitHubRepository("https://github.com/COVAS-Labs")).toBeNull();
            expect(parseGitHubRepository("")).toBeNull();
        });

        it("normalizes optional leading v or v. before digits when comparing versions", () => {
            expect(normalizePluginVersionTag("v0.2.0")).toBe("0.2.0");
            expect(normalizePluginVersionTag("V0.2.0")).toBe("0.2.0");
            expect(normalizePluginVersionTag("v.2.0.0")).toBe("2.0.0");
            expect(normalizePluginVersionTag("version-1")).toBe("version-1");

            expect(pluginVersionMatchesReleaseTag("0.2.0", "v0.2.0")).toBeTrue();
            expect(pluginVersionMatchesReleaseTag("v0.2.0", "0.2.0")).toBeTrue();
            expect(pluginVersionMatchesReleaseTag("2.0.0", "v.2.0.0")).toBeTrue();
            expect(pluginVersionMatchesReleaseTag("0.2.0", "v0.2.1")).toBeFalse();
            expect(pluginVersionMatchesReleaseTag("release-1", "release-2")).toBeFalse();
            expect(pluginVersionMatchesReleaseTag("", "v0.2.0")).toBeFalse();
        });

        it("only accepts https GitHub release URLs", () => {
            expect(isSafeGitHubReleaseUrl("https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.2.1")).toBeTrue();
            expect(isSafeGitHubReleaseUrl("javascript:alert(1)")).toBeFalse();
            expect(isSafeGitHubReleaseUrl("http://github.com/COVAS-Labs/plugin-example/releases/tag/v0.2.1")).toBeFalse();
            expect(isSafeGitHubReleaseUrl("https://evil.example/releases/tag/v0.2.1")).toBeFalse();
        });
    });

    it("reports an available update when the latest GitHub release tag does not match", async () => {
        fetchSpy.and.resolveTo(jsonResponse({
            tag_name: "v0.2.1",
            name: "v0.2.1",
            html_url: "https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.2.1",
            draft: false,
            prerelease: false,
        }));

        const updates = await service.checkForUpdates({
            "plugin-1": manifest({ version: "0.2.0" }),
        });

        expect(fetchSpy).toHaveBeenCalledOnceWith(
            "https://api.github.com/repos/COVAS-Labs/plugin-example/releases/latest",
        );
        expect(updates["plugin-1"]).toEqual({
            pluginGuid: "plugin-1",
            pluginName: "Example Plugin",
            installedVersion: "0.2.0",
            latestTag: "v0.2.1",
            releaseName: "v0.2.1",
            releaseUrl: "https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.2.1",
        });
        expect(await firstValueFrom(service.updates$)).toEqual(updates);
    });

    it("does not report an update when the reported version matches the release tag with v prefix", async () => {
        fetchSpy.and.resolveTo(jsonResponse({
            tag_name: "v0.2.0",
            name: "Release 0.2.0",
            html_url: "https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.2.0",
        }));

        const updates = await service.checkForUpdates({
            "plugin-1": manifest({ version: "0.2.0" }),
        });

        expect(updates).toEqual({});
        expect(await firstValueFrom(service.updates$)).toEqual({});
    });

    it("skips built-in plugins, missing versions, and non-GitHub repositories", async () => {
        const updates = await service.checkForUpdates({
            builtin: manifest({ guid: "builtin", is_builtin: true }),
            noVersion: manifest({ guid: "noVersion", version: "" }),
            noRepo: manifest({ guid: "noRepo", repository: "" }),
            gitlab: manifest({ guid: "gitlab", repository: "https://gitlab.com/org/repo" }),
        });

        expect(fetchSpy).not.toHaveBeenCalled();
        expect(updates).toEqual({});
    });

    it("caches release lookups across repeated checks and clears the notice when installed version updates", async () => {
        fetchSpy.and.resolveTo(jsonResponse({
            tag_name: "v0.3.0",
            name: "v0.3.0",
            html_url: "https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.3.0",
        }));

        const first = await service.checkForUpdates({
            "plugin-1": manifest({ version: "0.2.0" }),
        });
        expect(first["plugin-1"]?.latestTag).toBe("v0.3.0");
        expect(fetchSpy).toHaveBeenCalledTimes(1);

        const second = await service.checkForUpdates({
            "plugin-1": manifest({ version: "0.3.0" }),
        });
        expect(second).toEqual({});
        expect(fetchSpy).toHaveBeenCalledTimes(1);
    });

    it("handles 404 responses, drafts, prereleases, and unsafe URLs cleanly", async () => {
        fetchSpy.and.callFake(async (url: string) => {
            if (url.includes("/repo-404/")) return jsonResponse({ message: "Not Found" }, 404);
            if (url.includes("/repo-draft/")) {
                return jsonResponse({
                    tag_name: "v1.0.0",
                    html_url: "https://github.com/COVAS-Labs/repo-draft/releases/tag/v1.0.0",
                    draft: true,
                });
            }
            return jsonResponse({
                tag_name: "v1.0.0",
                html_url: "javascript:alert(1)",
            });
        });

        const updates = await service.checkForUpdates({
            p1: manifest({ guid: "p1", repository: "https://github.com/COVAS-Labs/repo-404" }),
            p2: manifest({ guid: "p2", repository: "https://github.com/COVAS-Labs/repo-draft" }),
            p3: manifest({ guid: "p3", repository: "https://github.com/COVAS-Labs/repo-unsafe" }),
        });

        expect(updates).toEqual({});
        expect(fetchSpy).toHaveBeenCalledTimes(3);

        // Cached 404/empty results should not re-fetch immediately.
        await service.checkForUpdates({
            p1: manifest({ guid: "p1", repository: "https://github.com/COVAS-Labs/repo-404" }),
        });
        expect(fetchSpy).toHaveBeenCalledTimes(3);
    });

    it("stops querying remaining repositories when GitHub rate-limits requests", async () => {
        fetchSpy.and.resolveTo(jsonResponse({ message: "API rate limit exceeded" }, 403));

        const manifests: Record<string, PluginManifestMetadata> = {};
        for (let i = 0; i < 8; i++) {
            manifests[`p${i}`] = manifest({
                guid: `p${i}`,
                repository: `https://github.com/COVAS-Labs/repo-${i}`,
            });
        }

        const updates = await service.checkForUpdates(manifests);
        expect(updates).toEqual({});
        // At most the initial concurrency wave (4) runs before the remaining items stop.
        expect(fetchSpy.calls.count()).toBeLessThanOrEqual(4);
    });

    it("automatically checks updates when plugin_settings_configs emits and resets on null", async () => {
        fetchSpy.and.resolveTo(jsonResponse({
            tag_name: "v0.5.0",
            name: "v0.5.0",
            html_url: "https://github.com/COVAS-Labs/plugin-example/releases/tag/v0.5.0",
        }));

        messageSubject.next({
            type: "plugin_settings_configs",
            index: 1,
            timestamp: new Date().toISOString(),
            plugin_settings_configs: {},
            plugin_manifests: {
                "plugin-1": manifest({ version: "0.4.0" }),
            },
            has_plugin_settings: false,
        });

        const emitted = await firstValueFrom(
            service.updates$.pipe(filter((updates) => Boolean(updates["plugin-1"]))),
        );
        expect(emitted["plugin-1"]?.latestTag).toBe("v0.5.0");

        messageSubject.next(null);
        expect(await firstValueFrom(service.updates$)).toEqual({});
    });
});
