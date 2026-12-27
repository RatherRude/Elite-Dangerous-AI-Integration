import { Component, ElementRef, EventEmitter, Input, Output, ViewChild } from "@angular/core";
import { CommonModule } from "@angular/common";
import { MatButtonModule } from "@angular/material/button";
import { MatIconModule } from "@angular/material/icon";
import { MatFormFieldModule } from "@angular/material/form-field";
import { FileSettingValue, SettingBase } from "../../services/plugin-settings";

const DEFAULT_BROWSER_MAX_INLINE_BYTES = 10 * 1024 * 1024;

function normalizeExtension(ext: string): string {
    const cleaned = ext.trim().toLowerCase();
    if (!cleaned) return "";
    return cleaned.startsWith(".") ? cleaned : `.${cleaned}`;
}

function normalizeMime(mime: string | null | undefined): string {
    if (!mime) return "";
    return mime.split(";", 1)[0].trim().toLowerCase();
}

function matchesMime(actual: string, allowed: string[]): boolean {
    if (!actual) return false;
    for (const pattern of allowed) {
        const norm = normalizeMime(pattern);
        if (!norm) continue;
        if (norm === "*/*") return true;
        if (norm.endsWith("/*") && actual.startsWith(norm.slice(0, -1))) return true;
        if (actual === norm) return true;
    }
    return false;
}

function globToRegExp(glob: string): RegExp {
    const escaped = glob.replace(/[.+^${}()|[\]\\]/g, "\\$&");
    const regexStr = escaped.replace(/\*/g, ".*").replace(/\?/g, ".");
    return new RegExp(`^${regexStr}$`, "i");
}

function matchesPattern(fileName: string, pattern: string): boolean {
    const trimmed = pattern.trim();
    if (!trimmed) return false;
    if (trimmed.startsWith("re:")) {
        try {
            return new RegExp(`^(?:${trimmed.slice(3)})$`).test(fileName);
        } catch {
            return false;
        }
    }
    return globToRegExp(trimmed).test(fileName);
}

export function formatBytes(bytes: number): string {
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function validateSelectedFile(file: Pick<File, "name" | "size" | "type">, field: SettingBase): string | null {
    const name = file.name || "";
    if (!name || name.includes("/") || name.includes("\\") || name === "." || name === "..") {
        return "Invalid filename.";
    }
    if (typeof field.min_size_bytes === "number" && field.min_size_bytes >= 0 && file.size < field.min_size_bytes) {
        return `File is too small (minimum ${formatBytes(field.min_size_bytes)}).`;
    }
    if (typeof field.max_size_bytes === "number" && field.max_size_bytes >= 0 && file.size > field.max_size_bytes) {
        return `File exceeds maximum size of ${formatBytes(field.max_size_bytes)}.`;
    }
    const exts = (field.allowed_extensions ?? []).map(normalizeExtension).filter(Boolean);
    if (exts.length > 0 && !exts.some(ext => name.toLowerCase().endsWith(ext))) {
        return `Unsupported file extension. Allowed: ${exts.join(", ")}.`;
    }
    const exactNames = (field.allowed_filenames ?? []).map(n => n.trim().toLowerCase()).filter(Boolean);
    if (exactNames.length > 0 && !exactNames.includes(name.toLowerCase())) {
        return `Filename must be one of: ${exactNames.join(", ")}.`;
    }
    const patterns = (field.filename_patterns ?? []).map(p => p.trim()).filter(Boolean);
    if (patterns.length > 0 && !patterns.some(p => matchesPattern(name, p))) {
        return `Filename does not match allowed pattern(s): ${patterns.join(", ")}.`;
    }
    const mimes = (field.allowed_mime_types ?? []).map(normalizeMime).filter(Boolean);
    if (mimes.length > 0) {
        const actual = normalizeMime(file.type);
        if (!matchesMime(actual, mimes)) {
            return `Unsupported file type (${actual || "unknown"}). Allowed: ${mimes.join(", ")}.`;
        }
    }
    return null;
}

@Component({
    selector: "app-file-settings-field",
    standalone: true,
    imports: [CommonModule, MatButtonModule, MatIconModule, MatFormFieldModule],
    template: `
        <div class="file-setting-field">
            @if (field.label) {
                <div class="file-setting-label">{{ field.label }}</div>
            }
            <div class="file-setting-row">
                <input
                    #fileInput
                    type="file"
                    hidden
                    [accept]="acceptAttr"
                    [disabled]="!!field.readonly || loading"
                    (change)="onFileSelected($event)"
                />
                <button
                    mat-stroked-button
                    type="button"
                    [disabled]="!!field.readonly || loading"
                    (click)="fileInput.click()"
                >
                    <mat-icon>attach_file</mat-icon>
                    {{ hasValue ? 'Replace file' : 'Choose file' }}
                </button>
                <span class="file-setting-name" [class.empty]="!hasValue">
                    {{ displayName }}
                    @if (displaySize) {
                        <span class="file-setting-size">({{ displaySize }})</span>
                    }
                </span>
                @if (hasValue && !field.readonly) {
                    <button
                        mat-icon-button
                        type="button"
                        aria-label="Clear selected file"
                        [disabled]="loading"
                        (click)="clear()"
                    >
                        <mat-icon>close</mat-icon>
                    </button>
                }
            </div>
            @if (restrictionsHint) {
                <div class="file-setting-hint">{{ restrictionsHint }}</div>
            }
            @if (error) {
                <div class="file-setting-error" role="alert">{{ error }}</div>
            }
        </div>
    `,
    styles: [`
        .file-setting-field {
            display: flex;
            flex-direction: column;
            gap: 4px;
            width: 100%;
            margin: 4px 0 8px;
        }
        .file-setting-label {
            font-size: 12px;
            opacity: 0.78;
        }
        .file-setting-row {
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
        }
        .file-setting-name {
            font-size: 13px;
            word-break: break-all;
        }
        .file-setting-name.empty {
            opacity: 0.6;
        }
        .file-setting-size {
            opacity: 0.7;
            margin-left: 4px;
        }
        .file-setting-hint {
            font-size: 11px;
            opacity: 0.65;
        }
        .file-setting-error {
            font-size: 12px;
            color: var(--mdc-theme-error, #f44336);
        }
    `],
})
export class FileSettingsFieldComponent {
    @Input() field!: SettingBase;
    @Input() value: string | FileSettingValue | null | undefined;
    @Output() valueChange = new EventEmitter<FileSettingValue | null>();
    @ViewChild("fileInput") fileInput?: ElementRef<HTMLInputElement>;

    error = "";
    loading = false;

    get hasValue(): boolean {
        if (!this.value) return false;
        if (typeof this.value === "string") return this.value.trim().length > 0;
        return !!(this.value.name || this.value.path || this.value.data_base64);
    }

    get displayName(): string {
        if (!this.hasValue) {
            return this.field.placeholder || "No file selected";
        }
        if (typeof this.value === "string") {
            const parts = this.value.split(/[\\/]/);
            return parts[parts.length - 1] || this.value;
        }
        return this.value?.name || "Selected file";
    }

    get displaySize(): string {
        if (this.value && typeof this.value === "object" && typeof this.value.size === "number") {
            return formatBytes(this.value.size);
        }
        return "";
    }

    get acceptAttr(): string {
        const parts: string[] = [];
        for (const ext of this.field.allowed_extensions ?? []) {
            const norm = normalizeExtension(ext);
            if (norm) parts.push(norm);
        }
        for (const mime of this.field.allowed_mime_types ?? []) {
            const norm = normalizeMime(mime);
            if (norm) parts.push(norm);
        }
        return parts.join(",");
    }

    get restrictionsHint(): string {
        const hints: string[] = [];
        const exts = (this.field.allowed_extensions ?? []).map(normalizeExtension).filter(Boolean);
        if (exts.length) hints.push(`Extensions: ${exts.join(", ")}`);
        const mimes = (this.field.allowed_mime_types ?? []).map(normalizeMime).filter(Boolean);
        if (mimes.length) hints.push(`Types: ${mimes.join(", ")}`);
        const names = (this.field.allowed_filenames ?? []).filter(Boolean);
        if (names.length) hints.push(`Allowed names: ${names.join(", ")}`);
        const patterns = (this.field.filename_patterns ?? []).filter(Boolean);
        if (patterns.length) hints.push(`Patterns: ${patterns.join(", ")}`);
        if (typeof this.field.max_size_bytes === "number" && this.field.max_size_bytes >= 0) {
            hints.push(`Max size: ${formatBytes(this.field.max_size_bytes)}`);
        }
        if (typeof this.field.min_size_bytes === "number" && this.field.min_size_bytes > 0) {
            hints.push(`Min size: ${formatBytes(this.field.min_size_bytes)}`);
        }
        return hints.join(" · ");
    }

    async onFileSelected(event: Event): Promise<void> {
        const input = event.target as HTMLInputElement | null;
        const file = input?.files?.[0];
        if (!file || this.field.readonly) {
            return;
        }
        this.error = "";
        const validationError = validateSelectedFile(file, this.field);
        if (validationError) {
            this.error = validationError;
            if (input) input.value = "";
            return;
        }

        this.loading = true;
        try {
            const dataBase64 = await this.readFileAsBase64(file);
            const electronPluginFiles = window.electronAPI?.pluginFiles;
            if (electronPluginFiles?.writeFile) {
                const stored = await electronPluginFiles.writeFile({
                    fileName: file.name,
                    mimeType: file.type || undefined,
                    dataBase64,
                });
                if (!stored?.path || typeof stored.path !== "string") {
                    throw new Error("Failed to store selected file.");
                }
                this.valueChange.emit({
                    name: file.name,
                    path: stored.path,
                    mime_type: stored.mimeType || file.type || null,
                    size: typeof stored.size === "number" ? stored.size : file.size,
                });
            } else {
                const inlineLimit =
                    typeof this.field.max_size_bytes === "number" && this.field.max_size_bytes >= 0
                        ? this.field.max_size_bytes
                        : DEFAULT_BROWSER_MAX_INLINE_BYTES;
                if (file.size > inlineLimit) {
                    this.error = `File exceeds maximum size of ${formatBytes(inlineLimit)} in browser mode.`;
                    return;
                }
                this.valueChange.emit({
                    name: file.name,
                    mime_type: file.type || null,
                    size: file.size,
                    data_base64: dataBase64,
                });
            }
        } catch (err: any) {
            this.error = err?.message || "Failed to load selected file.";
        } finally {
            this.loading = false;
            if (input) input.value = "";
        }
    }

    clear(): void {
        if (this.field.readonly) return;
        this.error = "";
        this.valueChange.emit(null);
    }

    private readFileAsBase64(file: File): Promise<string> {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onerror = () => reject(new Error("Could not read file."));
            reader.onload = () => {
                const result = typeof reader.result === "string" ? reader.result : "";
                const commaIdx = result.indexOf(",");
                resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result);
            };
            reader.readAsDataURL(file);
        });
    }
}
