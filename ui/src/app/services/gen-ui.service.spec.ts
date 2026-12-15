import { fakeAsync, flushMicrotasks, tick } from "@angular/core/testing";
import { Subject } from "rxjs";
import { GenUiFile, GenUiService, readGenUiFile } from "./gen-ui.service";
import { BaseMessage, TauriService } from "./tauri.service";

describe("GenUI file transfer", () => {
    const layout: GenUiFile = { format: "covas-next-genui", version: 1, code: "const App = () => html`<div />`;" };
    const file = (data: unknown) => new File([JSON.stringify(data)], "layout.genui.json");

    it("reads portable layout files without copying unrelated fields", async () => {
        expect(await readGenUiFile(file({ ...layout, config: { api_key: "private" } }))).toEqual(layout);
    });

    it("rejects malformed, unsupported, or empty files", async () => {
        for (const data of [null, {}, { ...layout, version: 2 }, { ...layout, code: "" }, { ...layout, code: 123 }]) {
            await expectAsync(readGenUiFile(file(data))).toBeRejectedWithError();
        }
        await expectAsync(readGenUiFile(new File(["not json"], "bad.json"))).toBeRejectedWithError(/not valid/);
    });

    it("bounds both file size and UTF-8 code size", async () => {
        await expectAsync(readGenUiFile(new File(["x".repeat(2 * 1024 * 1024 + 1)], "large.json")))
            .toBeRejectedWithError(/2 MiB/);
        await expectAsync(readGenUiFile(file({ ...layout, code: "é".repeat(512 * 1024 + 1) })))
            .toBeRejectedWithError(/1 MiB/);
    });

    let output: Subject<BaseMessage>;
    let send: jasmine.Spy;
    let service: GenUiService;

    beforeEach(() => {
        output = new Subject<BaseMessage>();
        send = jasmine.createSpy("send_command").and.resolveTo();
        service = new GenUiService({
            output$: output, send_command: send, waitForBackendCommandReady: async () => {},
        } as unknown as TauriService);
    });

    function reply(command: any, extra: Record<string, unknown> = {}) {
        output.next({
            type: command.type === "export_genui" ? "genui_exported" : "genui_imported",
            request_id: command.request_id, success: true, index: 0, timestamp: "", ...extra,
        });
    }

    it("subscribes before sending, so immediate export replies are not missed", async () => {
        send.and.callFake(async (command: any) => reply(command, { data: layout }));
        expect(await service.exportLayout()).toEqual(layout);
        expect(send.calls.mostRecent().args[0].type).toBe("export_genui");
    });

    it("matches responses to their request ID", async () => {
        const pending = service.importLayout(layout);
        await Promise.resolve();
        const command = send.calls.mostRecent().args[0];
        reply({ ...command, request_id: "another-window" }, { success: false, message: "unrelated" });
        reply(command);
        await pending;
        expect(command.data).toEqual(layout);
    });

    it("reports backend validation errors", async () => {
        send.and.callFake(async (command: any) => reply(command, { success: false, message: "No App found" }));
        await expectAsync(service.importLayout(layout)).toBeRejectedWithError("No App found");
    });

    it("times out and removes its response subscription", fakeAsync(() => {
        let error: unknown;
        void service.exportLayout().catch(result => error = result);
        flushMicrotasks();
        tick(60_001);
        flushMicrotasks();
        expect((error as Error).name).toBe("TimeoutError");
    }));

    it("propagates transport errors without a dangling timeout", fakeAsync(() => {
        send.and.rejectWith(new Error("Disconnected"));
        let error: unknown;
        void service.exportLayout().catch(result => error = result);
        flushMicrotasks();
        expect((error as Error).message).toBe("Disconnected");
        tick(60_001);
    }));

    it("keeps code in sync without rebuilding on duplicate messages", () => {
        const codes: Array<string | null> = [];
        service.uiCode$.subscribe(code => codes.push(code));
        service.setUiCode(layout.code);
        service.setUiCode(layout.code);
        expect(codes).toEqual([null, layout.code]);
    });
});
