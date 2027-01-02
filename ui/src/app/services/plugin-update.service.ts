import { Injectable, OnDestroy } from "@angular/core";
import { BehaviorSubject, Subscription } from "rxjs";
import { ConfigService } from "./config.service";
import { PluginManifestMetadata } from "./plugin-settings";

export interface GitHubRepository {
    owner: string;
    repo: string;
}

export interface PluginUpdateInfo {
    pluginGuid: string;
    pluginName: string;
    installedVersion: string;
    latestTag: string;
    releaseName: string;
    releaseUrl: string;
}

interface GitHubLatestReleaseResponse {
    tag_name?: string;
    name?: string | null;
    html_url?: string;
    draft?: boolean;
    prerelease?: boolean;
}

interface CachedReleaseData {
    tagName: string;
    releaseName: string;
    releaseUrl: string;
}

interface CachedReleaseEntry {
    release: CachedReleaseData | null;
    checkedAt: number;
}

const GITHUB_SLUG_PATTERN = /^[A-Za-z0-9_.-]+$/;
const MAX_CONCURRENT_REQUESTS = 4;

export const PLUGIN_RELEASE_CACHE_STORAGE_KEY = "covas.plugin_release_cache.v1";
export const PLUGIN_RELEASE_CACHE_TTL_MS = 30 * 60 * 1000;

export function parseGitHubRepository(repository: string | null | undefined): GitHubRepository | null {
    if (!repository) return null;
    const trimmed = repository.trim();
    if (!trimmed) return null;

    const sshMatch = /^git@github\.com:([^/]+)\/([^/]+?)(?:\.git)?\/?$/i.exec(trimmed);
    if (sshMatch) {
        const [, owner, repo] = sshMatch;
        if (
            owner &&
            repo &&
            owner !== "." &&
            owner !== ".." &&
            repo !== "." &&
            repo !== ".." &&
            GITHUB_SLUG_PATTERN.test(owner) &&
            GITHUB_SLUG_PATTERN.test(repo)
        ) {
            return { owner, repo };
        }
        return null;
    }

    let parsed: URL;
    try {
        parsed = new URL(trimmed);
    } catch {
        return null;
    }

    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
        return null;
    }

    const host = parsed.hostname.toLowerCase();
    if (host !== "github.com" && host !== "www.github.com") {
        return null;
    }

    const segments = parsed.pathname.split("/").filter(Boolean);
    if (segments.length < 2) {
        return null;
    }

    const owner = segments[0];
    const repo = segments[1].replace(/\.git$/i, "");
    if (
        !owner ||
        !repo ||
        owner === "." ||
        owner === ".." ||
        repo === "." ||
        repo === ".." ||
        !GITHUB_SLUG_PATTERN.test(owner) ||
        !GITHUB_SLUG_PATTERN.test(repo)
    ) {
        return null;
    }

    return { owner, repo };
}

export function normalizePluginVersionTag(version: string | null | undefined): string {
    if (!version) return "";
    return version.trim().replace(/^v\.?(?=\d)/i, "").toLowerCase();
}

export function pluginVersionMatchesReleaseTag(
    installedVersion: string | null | undefined,
    latestReleaseTag: string | null | undefined,
): boolean {
    const installed = normalizePluginVersionTag(installedVersion);
    const latest = normalizePluginVersionTag(latestReleaseTag);
    if (!installed || !latest) return false;
    return installed === latest;
}

export function isSafeGitHubReleaseUrl(url: string | null | undefined): boolean {
    if (!url) return false;
    try {
        const parsed = new URL(url.trim());
        const host = parsed.hostname.toLowerCase();
        return parsed.protocol === "https:" && (host === "github.com" || host === "www.github.com");
    } catch {
        return false;
    }
}

@Injectable({
    providedIn: "root",
})
export class PluginUpdateService implements OnDestroy {
    private readonly updatesSubject = new BehaviorSubject<Record<string, PluginUpdateInfo>>({});
    public readonly updates$ = this.updatesSubject.asObservable();

    private readonly subscription?: Subscription;
    private readonly memoryCache = new Map<string, CachedReleaseEntry>();
    private readonly inFlightRequests = new Map<string, Promise<CachedReleaseEntry | null>>();
    private checkRunId = 0;

    constructor(configService: ConfigService) {
        this.loadCacheFromStorage();
        this.subscription = configService.plugin_settings_message$?.subscribe((message) => {
            if (!message?.plugin_manifests) {
                this.checkRunId++;
                this.updatesSubject.next({});
                return;
            }
            void this.checkForUpdates(message.plugin_manifests);
        });
    }

    ngOnDestroy(): void {
        this.subscription?.unsubscribe();
    }

    public clearCache(): void {
        this.memoryCache.clear();
        try {
            window.localStorage.removeItem(PLUGIN_RELEASE_CACHE_STORAGE_KEY);
        } catch {
            // Ignore storage errors in restricted environments.
        }
    }

    public async checkForUpdates(
        manifests: Record<string, PluginManifestMetadata>,
        options: { forceRefresh?: boolean } = {},
    ): Promise<Record<string, PluginUpdateInfo>> {
        const runId = ++this.checkRunId;
        const candidates: Array<{
            guid: string;
            manifest: PluginManifestMetadata;
            repository: GitHubRepository;
            repoKey: string;
        }> = [];

        for (const [guid, manifest] of Object.entries(manifests)) {
            if (!manifest || manifest.is_builtin) continue;
            if (!normalizePluginVersionTag(manifest.version)) continue;
            const repository = parseGitHubRepository(manifest.repository);
            if (!repository) continue;
            const repoKey = `${repository.owner.toLowerCase()}/${repository.repo.toLowerCase()}`;
            candidates.push({ guid, manifest, repository, repoKey });
        }

        if (candidates.length === 0) {
            if (runId === this.checkRunId) {
                this.updatesSubject.next({});
            }
            return {};
        }

        const now = Date.now();
        const uniqueRepos = new Map<string, GitHubRepository>();
        for (const candidate of candidates) {
            if (!uniqueRepos.has(candidate.repoKey)) {
                uniqueRepos.set(candidate.repoKey, candidate.repository);
            }
        }

        const uncachedRepos: Array<{ repoKey: string; repository: GitHubRepository }> = [];
        for (const [repoKey, repository] of uniqueRepos.entries()) {
            const cached = this.getFreshCacheEntry(repoKey, now, options.forceRefresh);
            if (!cached) {
                uncachedRepos.push({ repoKey, repository });
            }
        }

        if (uncachedRepos.length > 0) {
            let rateLimited = false;
            let cursor = 0;
            const worker = async (): Promise<void> => {
                while (cursor < uncachedRepos.length && !rateLimited) {
                    const current = uncachedRepos[cursor++];
                    const result = await this.fetchLatestRelease(current.repoKey, current.repository);
                    if (result === "rate_limited") {
                        rateLimited = true;
                        return;
                    }
                }
            };
            const workerCount = Math.min(MAX_CONCURRENT_REQUESTS, uncachedRepos.length);
            await Promise.all(Array.from({ length: workerCount }, () => worker()));
            this.saveCacheToStorage();
        }

        const updates: Record<string, PluginUpdateInfo> = {};
        const checkTime = Date.now();
        for (const { guid, manifest, repoKey } of candidates) {
            const cached = this.getFreshCacheEntry(repoKey, checkTime, false);
            const release = cached?.release;
            if (!release) continue;
            if (!pluginVersionMatchesReleaseTag(manifest.version, release.tagName)) {
                updates[guid] = {
                    pluginGuid: guid,
                    pluginName: manifest.name?.trim() || guid,
                    installedVersion: manifest.version.trim(),
                    latestTag: release.tagName,
                    releaseName: release.releaseName,
                    releaseUrl: release.releaseUrl,
                };
            }
        }

        if (runId === this.checkRunId) {
            this.updatesSubject.next(updates);
        }
        return updates;
    }

    private getFreshCacheEntry(
        repoKey: string,
        now: number,
        forceRefresh?: boolean,
    ): CachedReleaseEntry | null {
        if (forceRefresh) return null;
        const entry = this.memoryCache.get(repoKey);
        if (!entry) return null;
        if (now - entry.checkedAt > PLUGIN_RELEASE_CACHE_TTL_MS) {
            this.memoryCache.delete(repoKey);
            return null;
        }
        return entry;
    }

    private async fetchLatestRelease(
        repoKey: string,
        repository: GitHubRepository,
    ): Promise<"ok" | "rate_limited" | "error"> {
        let rateLimited = false;
        const existing = this.inFlightRequests.get(repoKey);
        if (existing) {
            await existing;
            return "ok";
        }

        const requestPromise = (async (): Promise<CachedReleaseEntry | null> => {
            const apiUrl = `https://api.github.com/repos/${encodeURIComponent(repository.owner)}/${encodeURIComponent(repository.repo)}/releases/latest`;
            try {
                const response = await fetch(apiUrl);
                if (response.status === 403 || response.status === 429) {
                    rateLimited = true;
                    return null;
                }
                if (response.status === 404) {
                    const entry: CachedReleaseEntry = { release: null, checkedAt: Date.now() };
                    this.memoryCache.set(repoKey, entry);
                    return entry;
                }
                if (!response.ok) {
                    return null;
                }

                const payload: GitHubLatestReleaseResponse = await response.json();
                const tagName = typeof payload.tag_name === "string" ? payload.tag_name.trim() : "";
                const htmlUrl = typeof payload.html_url === "string" ? payload.html_url.trim() : "";
                const isPublishedRelease =
                    !payload.draft &&
                    !payload.prerelease &&
                    Boolean(tagName) &&
                    isSafeGitHubReleaseUrl(htmlUrl);

                const entry: CachedReleaseEntry = {
                    release: isPublishedRelease
                        ? {
                              tagName,
                              releaseName:
                                  typeof payload.name === "string" && payload.name.trim()
                                      ? payload.name.trim()
                                      : tagName,
                              releaseUrl: htmlUrl,
                          }
                        : null,
                    checkedAt: Date.now(),
                };
                this.memoryCache.set(repoKey, entry);
                return entry;
            } catch (error) {
                console.warn(`Failed to check latest release for ${repoKey}:`, error);
                return null;
            } finally {
                this.inFlightRequests.delete(repoKey);
            }
        })();

        this.inFlightRequests.set(repoKey, requestPromise);
        const result = await requestPromise;
        if (rateLimited) return "rate_limited";
        return result ? "ok" : "error";
    }

    private loadCacheFromStorage(): void {
        try {
            const raw = window.localStorage.getItem(PLUGIN_RELEASE_CACHE_STORAGE_KEY);
            if (!raw) return;
            const parsed = JSON.parse(raw) as Record<string, CachedReleaseEntry>;
            if (!parsed || typeof parsed !== "object") return;
            const now = Date.now();
            for (const [key, entry] of Object.entries(parsed)) {
                if (
                    entry &&
                    typeof entry.checkedAt === "number" &&
                    now - entry.checkedAt <= PLUGIN_RELEASE_CACHE_TTL_MS &&
                    (entry.release === null ||
                        (typeof entry.release === "object" &&
                            typeof entry.release.tagName === "string" &&
                            typeof entry.release.releaseName === "string" &&
                            isSafeGitHubReleaseUrl(entry.release.releaseUrl)))
                ) {
                    this.memoryCache.set(key, entry);
                }
            }
        } catch {
            // Ignore malformed or inaccessible storage.
        }
    }

    private saveCacheToStorage(): void {
        try {
            const now = Date.now();
            const serialized: Record<string, CachedReleaseEntry> = {};
            for (const [key, entry] of this.memoryCache.entries()) {
                if (now - entry.checkedAt <= PLUGIN_RELEASE_CACHE_TTL_MS) {
                    serialized[key] = entry;
                }
            }
            window.localStorage.setItem(PLUGIN_RELEASE_CACHE_STORAGE_KEY, JSON.stringify(serialized));
        } catch {
            // Ignore storage quota or access errors.
        }
    }
}
