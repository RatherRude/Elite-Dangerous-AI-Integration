import type { BuildInfo } from "./build-info";

// CI replaces this environment with metadata for the packaged build.
export const environment = {
    production: true,
    COMMIT_HASH: "development",
    BUILD_INFO: { channel: "development" } as BuildInfo,
};
