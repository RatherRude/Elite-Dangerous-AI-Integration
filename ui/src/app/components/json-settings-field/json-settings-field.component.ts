import { Component, EventEmitter, Input, OnChanges, Output, SimpleChanges, ViewChild } from '@angular/core';
import { FormsModule, NgModel } from '@angular/forms';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { SettingBase } from '../../services/plugin-settings';

@Component({
    selector: 'app-json-settings-field', standalone: true,
    imports: [FormsModule, MatFormFieldModule, MatInputModule],
    template: `
        <mat-form-field style="width: 100%">
            <mat-label>{{ field.label }}</mat-label>
            <textarea matInput [ngModel]="draft" (ngModelChange)="edit($event)" (blur)="commit()"
                [rows]="field.rows || 6" [readonly]="!!field.readonly" spellcheck="false"
                [placeholder]="field.placeholder || '{}'" style="font-family: monospace"></textarea>
            @if (error) { <mat-error>{{ error }}</mat-error> }
        </mat-form-field>
    `,
})
export class JsonSettingsFieldComponent implements OnChanges {
    @Input() field!: SettingBase;
    @Input() value: any;
    @Output() valueChange = new EventEmitter<string>();
    @ViewChild(NgModel) control?: NgModel;
    draft = '';
    error = '';

    ngOnChanges(changes: SimpleChanges): void {
        if (changes['value']) {
            this.draft = typeof this.value === 'string' ? this.value : JSON.stringify(this.value ?? {}, null, 2);
            this.error = '';
        }
    }
    edit(value: string): void {
        this.draft = value;
        this.error = '';
        this.control?.control.setErrors(null);
    }
    commit(): void {
        if (this.field.readonly) return;
        try {
            const parsed = JSON.parse(this.draft.trim() || '{}', (_key, value) => {
                if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('number');
                return value;
            });
            if (parsed === null || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error('object');
            this.draft = JSON.stringify(parsed, null, 2);
            this.error = '';
            this.control?.control.setErrors(null);
            if (this.draft !== this.value) this.valueChange.emit(this.draft);
        } catch {
            this.error = 'Enter a valid JSON object, for example {"temperature": 0.5}.';
            this.control?.control.setErrors({ json: true });
            this.control?.control.markAsTouched();
        }
    }
}
