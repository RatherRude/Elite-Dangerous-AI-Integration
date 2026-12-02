import type { BuildInfo } from "./build-info";

export const environment = {
    production: false,
    COMMIT_HASH: "development",
    BUILD_INFO: { channel: "development" } as BuildInfo,
};
