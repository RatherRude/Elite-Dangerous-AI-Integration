import { appendFileSync, writeFileSync } from "node:fs";

const { GITHUB_REF_TYPE, GITHUB_REF_NAME, GITHUB_SHA, GITHUB_OUTPUT } = process.env;
if (!GITHUB_SHA || !GITHUB_REF_NAME) {
    throw new Error("Build metadata requires a GitHub Actions ref and commit.");
}

const version = GITHUB_REF_TYPE === "tag" ? GITHUB_REF_NAME : null;
const channel = version && /^v?\d+\.\d+[.,]\d+$/.test(version) ? "stable" : "beta";
const buildInfo = { channel, version, builtAt: new Date().toISOString() };

writeFileSync(new URL("../src/environments/environment.prod.ts", import.meta.url), `
import type { BuildInfo } from "./build-info";

export const environment = {
    production: true,
    COMMIT_HASH: ${JSON.stringify(GITHUB_SHA)},
    BUILD_INFO: ${JSON.stringify(buildInfo)} satisfies BuildInfo,
};
`.trimStart());

if (GITHUB_OUTPUT) {
    appendFileSync(GITHUB_OUTPUT, `channel=${channel}\n`);
}
