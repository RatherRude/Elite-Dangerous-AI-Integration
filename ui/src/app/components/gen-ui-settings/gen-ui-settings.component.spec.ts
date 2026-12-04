import { ComponentFixture, TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { MatDialog } from "@angular/material/dialog";
import { MatSnackBar } from "@angular/material/snack-bar";
import { BehaviorSubject, of } from "rxjs";
import { Config, ConfigService } from "../../services/config.service";
import { GenUiFile, GenUiService } from "../../services/gen-ui.service";
import { GenUiSettingsComponent } from "./gen-ui-settings.component";

describe("GenUI settings", () => {
    let fixture: ComponentFixture<GenUiSettingsComponent>;
    let component: GenUiSettingsComponent;
    let config: BehaviorSubject<Partial<Config>>;
    let changeConfig: jasmine.Spy;
    let importLayout: jasmine.Spy;
    let exportLayout: jasmine.Spy;
    let dialog: jasmine.Spy;
    let toast: jasmine.Spy;
    const layout: GenUiFile = { format: "covas-next-genui", version: 1, code: "const App = () => html`<div />`;" };

    beforeEach(async () => {
        config = new BehaviorSubject<Partial<Config>>({ overlay_show_hud: true, genui_locked: false });
        changeConfig = jasmine.createSpy("changeConfig").and.resolveTo();
        importLayout = jasmine.createSpy("importLayout").and.resolveTo();
        exportLayout = jasmine.createSpy("exportLayout").and.resolveTo(layout);
        dialog = jasmine.createSpy("open").and.returnValue({ afterClosed: () => of(true) });
        toast = jasmine.createSpy("open");
        await TestBed.configureTestingModule({
            imports: [GenUiSettingsComponent, NoopAnimationsModule],
            providers: [
                { provide: ConfigService, useValue: { config$: config, changeConfig } },
                { provide: GenUiService, useValue: { importLayout, exportLayout } },
                { provide: MatDialog, useValue: { open: dialog } },
                { provide: MatSnackBar, useValue: { open: toast } },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(GenUiSettingsComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
    });

    afterEach(() => fixture.destroy());

    function upload(data: unknown = layout): Event {
        return { target: { files: [new File([JSON.stringify(data)], "layout.genui.json")], value: "layout.genui.json" } } as unknown as Event;
    }

    it("renders enable and lock controls, and persists the lock flag", async () => {
        expect(fixture.nativeElement.textContent).toContain("Enable GenUI");
        expect(fixture.nativeElement.textContent).toContain("Lock layout");
        const toggle = fixture.nativeElement.querySelectorAll("mat-slide-toggle button")[1] as HTMLButtonElement;
        toggle.click();
        await fixture.whenStable();
        expect(changeConfig).toHaveBeenCalledWith({ genui_locked: true });
    });

    it("keeps manual import/export available while locked or disabled", () => {
        config.next({ overlay_show_hud: false, genui_locked: true });
        fixture.detectChanges();
        const buttons = Array.from(fixture.nativeElement.querySelectorAll("button")) as HTMLButtonElement[];
        expect(buttons.filter(button => /Import GenUI|Export GenUI/.test(button.textContent || "")).every(button => !button.disabled)).toBeTrue();
    });

    it("hides cost warnings while locked and restores them when unlocked", () => {
        expect(fixture.nativeElement.querySelector(".generative-ui-warning")).not.toBeNull();
        config.next({ overlay_show_hud: true, genui_locked: true });
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".generative-ui-warning")).toBeNull();
        expect(fixture.nativeElement.textContent).not.toContain("cost");
        config.next({ overlay_show_hud: true, genui_locked: false });
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".generative-ui-warning")).not.toBeNull();
    });

    it("shows only the enable and lock row in compact mode", () => {
        fixture.componentRef.setInput("showTransfer", false);
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelectorAll(".toggles mat-slide-toggle").length).toBe(2);
        expect(fixture.nativeElement.querySelector(".buttons")).toBeNull();
        expect(fixture.nativeElement.querySelector('input[type="file"]')).toBeNull();
        expect(fixture.nativeElement.textContent).not.toContain("Import GenUI");
        config.next({ overlay_show_hud: true, genui_locked: true });
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".generative-ui-warning")).toBeNull();
    });

    it("requires confirmation before importing, then reports success", async () => {
        const event = upload();
        await component.importLayout(event);
        expect(dialog).toHaveBeenCalled();
        expect(dialog.calls.mostRecent().args[1].data.message).toContain("executable JavaScript");
        expect(importLayout).toHaveBeenCalledWith(layout);
        expect((event.target as HTMLInputElement).value).toBe("");
        expect(toast).toHaveBeenCalled();
        expect(component.busy).toBeFalse();
    });

    it("does not import after cancellation or invalid file selection", async () => {
        dialog.and.returnValue({ afterClosed: () => of(false) });
        await component.importLayout(upload());
        expect(importLayout).not.toHaveBeenCalled();
        dialog.calls.reset();
        await component.importLayout(upload({}));
        expect(dialog).not.toHaveBeenCalled();
        expect(importLayout).not.toHaveBeenCalled();
        expect(component.busy).toBeFalse();
    });

    it("exports a standalone JSON file", async () => {
        let blob: Blob | undefined;
        spyOn(URL, "createObjectURL").and.callFake(value => { blob = value as Blob; return "blob:export"; });
        const revoke = spyOn(URL, "revokeObjectURL");
        const click = spyOn(HTMLAnchorElement.prototype, "click");
        await component.exportLayout();
        expect(exportLayout).toHaveBeenCalled();
        expect(JSON.parse(await blob!.text())).toEqual(layout);
        expect(click).toHaveBeenCalled();
        expect(revoke).toHaveBeenCalledWith("blob:export");
    });

    it("shows import failures and releases the busy state", async () => {
        importLayout.and.rejectWith(new Error("Validation failed"));
        await component.importLayout(upload());
        expect(toast.calls.mostRecent().args[0]).toBe("Validation failed");
        expect(component.busy).toBeFalse();
    });
});
