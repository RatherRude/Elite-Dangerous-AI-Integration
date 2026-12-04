export type BuildInfo =
    | { channel: "development" }
    | { channel: "beta"; version: string | null; builtAt: string }
    | { channel: "stable"; version: string; builtAt: string };
