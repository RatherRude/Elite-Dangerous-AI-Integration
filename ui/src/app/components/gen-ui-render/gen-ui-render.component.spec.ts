import { ElementRef, NgZone } from "@angular/core";
import { BehaviorSubject } from "rxjs";
import { Config, ConfigService, SystemInfo } from "../../services/config.service";
import { GenUiService } from "../../services/gen-ui.service";
import { GenUiRenderComponent } from "./gen-ui-render.component";
import { buildGenUiSandbox } from "./gen-ui-sandbox";

describe("GenUI rendering and theme", () => {
    let config: BehaviorSubject<Partial<Config>>;
    let system: BehaviorSubject<Partial<SystemInfo> | null>;
    let code: BehaviorSubject<string | null>;
    let state: BehaviorSubject<any>;
    let component: GenUiRenderComponent;
    let iframe: { srcdoc: string; contentWindow: { postMessage: jasmine.Spy } };
    const source = "const App = ({state, theme}) => html`<div />`;";

    beforeEach(() => {
        config = new BehaviorSubject<Partial<Config>>({ overlay_show_hud: true, genui_locked: false });
        system = new BehaviorSubject<Partial<SystemInfo> | null>(null);
        code = new BehaviorSubject<string | null>(source);
        state = new BehaviorSubject<any>({ Cargo: { Count: 3 } });
        component = new GenUiRenderComponent({
            uiCode$: code, uiState$: state, getCurrentCode: () => code.value, refreshCode: async () => {},
        } as unknown as GenUiService, {
            config$: config, system$: system,
        } as unknown as ConfigService, { runOutsideAngular: (fn: () => void) => fn() } as NgZone);
        iframe = { srcdoc: "", contentWindow: { postMessage: jasmine.createSpy("postMessage") } };
        component.iframeRef = new ElementRef(iframe as unknown as HTMLIFrameElement);
        component.ngAfterViewInit();
    });

    afterEach(() => component.ngOnDestroy());

    const latest = (iframe: any) => iframe.contentWindow.postMessage.calls.mostRecent().args[0];

    it("provides fallback colors and current state", () => {
        expect(latest(iframe).theme).toEqual({ primary: "#ff7500", secondary: "#14f5ff" });
        expect(latest(iframe).state).toEqual({ Cargo: { Count: 3 } });
    });

    it("updates colors live without rebuilding the document", () => {
        const document = iframe.srcdoc;
        system.next({ hud_accent_color: "#123456", hud_secondary_color: "#abcdef" });
        expect(latest(iframe).theme).toEqual({ primary: "#123456", secondary: "#abcdef" });
        expect(iframe.srcdoc).toBe(document);
    });

    it("rejects invalid theme values", () => {
        system.next({ hud_accent_color: "red; background:url(https://evil)", hud_secondary_color: "#abcdef" });
        expect(latest(iframe).theme).toEqual({ primary: "#ff7500", secondary: "#abcdef" });
    });

    it("keeps locked layouts visible and receiving game state", () => {
        config.next({ overlay_show_hud: true, genui_locked: true });
        expect(iframe.srcdoc).toContain("app-root");
        state.next({ Cargo: { Count: 5 } });
        expect(latest(iframe).state.Cargo.Count).toBe(5);
    });

    it("stops the document when disabled, then restores the newest saved code", () => {
        config.next({ overlay_show_hud: false, genui_locked: true });
        expect(iframe.srcdoc).toBe("");
        code.next("const App = () => 'new layout';");
        expect(iframe.srcdoc).toBe("");
        config.next({ overlay_show_hud: true, genui_locked: true });
        expect(iframe.srcdoc).toContain("new layout");
    });

    it("syncs font changes and ignores unrelated frame messages", () => {
        iframe.contentWindow.postMessage.calls.reset();
        window.dispatchEvent(new MessageEvent("message", { data: { type: "GENUI_READY" }, source: window }));
        expect(iframe.contentWindow.postMessage).not.toHaveBeenCalled();
        window.dispatchEvent(new Event("covas-font-scale-change"));
        expect(latest(iframe).fontSize).toMatch(/px$/);
    });

    it("unsubscribes on destruction", () => {
        component.ngOnDestroy();
        iframe.contentWindow.postMessage.calls.reset();
        system.next({ hud_accent_color: "#112233" });
        state.next({ Cargo: { Count: 7 } });
        expect(iframe.contentWindow.postMessage).not.toHaveBeenCalled();
    });

    it("passes source as encoded data and restricts sandbox capabilities", () => {
        const document = buildGenUiSandbox("const App = () => '</script><img src=https://evil>'; // <!--");
        expect(document).not.toContain("</script><img");
        expect(document).not.toContain("// <!--");
        expect(document).toContain("\\u003c/script>");
        expect(document).toContain("connect-src 'none'");
        expect(document).toContain("event.source !== window.parent");
        expect(document).toContain("--ui-primary:");
        expect(document).toContain("--ui-secondary:");
    });
});
