import { TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { By } from "@angular/platform-browser";
import { FileSettingsFieldComponent, validateSelectedFile } from "./file-settings-field.component";
import { SettingsFieldComponent } from "../settings-field/settings-field.component";
import { FileSettingValue, SettingBase } from "../../services/plugin-settings";
import { TranslateModule } from "@ngx-translate/core";

function makeFileField(overrides: Partial<SettingBase> = {}): SettingBase {
    return {
        key: "voice_file",
        label: "Custom Voice File",
        type: "file",
        readonly: false,
        placeholder: "No custom voice selected",
        default_value: null,
        content: "",
        max_length: null,
        min_length: null,
        hidden: false,
        rows: null,
        cols: null,
        min_value: null,
        max_value: null,
        step: null,
        select_options: [],
        multi_select: false,
        allowed_extensions: [".safetensors"],
        filename_patterns: ["voice_*.safetensors"],
        max_size_bytes: 1024,
        ...overrides,
    };
}

describe("FileSettingsFieldComponent", () => {
    beforeEach(async () => {
        await TestBed.configureTestingModule({
            imports: [NoopAnimationsModule, FileSettingsFieldComponent, SettingsFieldComponent, TranslateModule.forRoot()],
        }).compileComponents();
    });

    it("validates size, extension, mime, exact filename, and glob/regex patterns", () => {
        const field = makeFileField({
            min_size_bytes: 4,
            max_size_bytes: 100,
            allowed_extensions: [".wav"],
            allowed_mime_types: ["audio/*"],
            filename_patterns: ["voice_*.wav"],
        });

        expect(validateSelectedFile({ name: "voice_alpha.wav", size: 20, type: "audio/wav" }, field)).toBeNull();
        expect(validateSelectedFile({ name: "voice_alpha.wav", size: 2, type: "audio/wav" }, field)).toContain("too small");
        expect(validateSelectedFile({ name: "voice_alpha.wav", size: 200, type: "audio/wav" }, field)).toContain("maximum size");
        expect(validateSelectedFile({ name: "voice_alpha.mp3", size: 20, type: "audio/mpeg" }, field)).toContain("extension");
        expect(validateSelectedFile({ name: "other.wav", size: 20, type: "audio/wav" }, field)).toContain("pattern");
        expect(validateSelectedFile({ name: "voice_alpha.wav", size: 20, type: "text/plain" }, field)).toContain("file type");

        const exactField = makeFileField({
            allowed_extensions: null,
            filename_patterns: ["re:model_[0-9]+\\.bin"],
            allowed_filenames: ["model_1.bin"],
        });
        expect(validateSelectedFile({ name: "model_1.bin", size: 10, type: "" }, exactField)).toBeNull();
        expect(validateSelectedFile({ name: "model_2.bin", size: 10, type: "" }, exactField)).toContain("Filename must be one of");
    });

    it("renders inside SettingsFieldComponent, uploads valid files, rejects invalid ones, and clears", async () => {
        const fixture = TestBed.createComponent(SettingsFieldComponent);
        const emitted: Array<FileSettingValue | null> = [];
        fixture.componentInstance.field = makeFileField();
        fixture.componentInstance.value = null;
        fixture.componentInstance.valueChange.subscribe(v => emitted.push(v));
        fixture.detectChanges();

        const hostEl: HTMLElement = fixture.nativeElement;
        expect(hostEl.textContent).toContain("Custom Voice File");
        expect(hostEl.textContent).toContain(".safetensors");
        expect(hostEl.textContent).toContain("voice_*.safetensors");

        const fileFieldComp = fixture.debugElement.query(By.directive(FileSettingsFieldComponent)).componentInstance as FileSettingsFieldComponent;

        // Invalid extension -> shows error, emits nothing.
        const badFile = new File(["hello"], "wrong.txt", { type: "text/plain" });
        await fileFieldComp.onFileSelected({ target: { files: [badFile], value: "" } } as unknown as Event);
        fixture.detectChanges();
        expect(fileFieldComp.error).toContain("extension");
        expect(emitted.length).toBe(0);

        // Valid file in browser fallback -> emits inline data_base64 value.
        const goodFile = new File(["DATA"], "voice_test.safetensors", { type: "application/octet-stream" });
        await fileFieldComp.onFileSelected({ target: { files: [goodFile], value: "" } } as unknown as Event);
        fixture.detectChanges();
        expect(fileFieldComp.error).toBe("");
        expect(emitted.length).toBe(1);
        expect(emitted[0]).toEqual(jasmine.objectContaining({
            name: "voice_test.safetensors",
            size: 4,
            data_base64: btoa("DATA"),
        }));

        // Clearing emits null.
        fixture.componentInstance.value = emitted[0];
        fixture.detectChanges();
        fileFieldComp.clear();
        expect(emitted[emitted.length - 1]).toBeNull();
    });

    it("persists files via Electron pluginFiles IPC when available", async () => {
        const originalApi = window.electronAPI;
        const writeFile = jasmine.createSpy("writeFile").and.resolveTo({
            path: "/app/pluginFiles/voice_test-123.safetensors",
            fileName: "voice_test.safetensors",
            mimeType: "application/octet-stream",
            size: 4,
        });
        window.electronAPI = {
            invoke: jasmine.createSpy("invoke"),
            onStdout: () => {},
            onStderr: () => {},
            onBackendLifecycle: () => {},
            onWindowClose: () => {},
            confirmWindowClose: async () => {},
            pluginFiles: { writeFile },
        };
        try {
            const fixture = TestBed.createComponent(FileSettingsFieldComponent);
            const emitted: Array<FileSettingValue | null> = [];
            fixture.componentInstance.field = makeFileField();
            fixture.componentInstance.valueChange.subscribe(v => emitted.push(v));
            fixture.detectChanges();

            const file = new File(["DATA"], "voice_test.safetensors", { type: "application/octet-stream" });
            await fixture.componentInstance.onFileSelected({ target: { files: [file], value: "" } } as unknown as Event);

            expect(writeFile).toHaveBeenCalledWith(jasmine.objectContaining({
                fileName: "voice_test.safetensors",
                dataBase64: btoa("DATA"),
            }));
            expect(emitted).toEqual([{
                name: "voice_test.safetensors",
                path: "/app/pluginFiles/voice_test-123.safetensors",
                mime_type: "application/octet-stream",
                size: 4,
            }]);
        } finally {
            window.electronAPI = originalApi;
        }
    });
});
