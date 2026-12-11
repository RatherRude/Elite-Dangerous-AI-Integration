import { Component, EventEmitter, Input, OnChanges, OnDestroy, Output, SimpleChanges } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatAutocompleteModule } from '@angular/material/autocomplete';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatChipsModule } from '@angular/material/chips';
import { MatButtonModule } from '@angular/material/button';
import { ConfigService } from '../../services/config.service';
import { SelectOption, SettingBase } from '../../services/plugin-settings';

@Component({
    selector: 'app-plugin-search-select', standalone: true,
    imports: [CommonModule, FormsModule, MatAutocompleteModule, MatFormFieldModule, MatInputModule, MatChipsModule, MatButtonModule],
    template: `
        @if (field.multi_select) {
            <mat-chip-set [attr.aria-label]="field.label + ' selections'">
                @for (id of selected; track id) {
                    <mat-chip [removable]="!field.readonly" (removed)="remove(id)">
                        {{ labels.get(id) || id }}
                        <button matChipRemove [disabled]="!!field.readonly" [attr.aria-label]="'Remove ' + id">×</button>
                    </mat-chip>
                }
            </mat-chip-set>
        }
        <mat-form-field style="width: 100%">
            <mat-label>{{ field.label }}</mat-label>
            <input matInput [ngModel]="query" (ngModelChange)="input($event)" (focus)="openSearch($event)"
                [matAutocomplete]="auto" [readonly]="!!field.readonly" [maxlength]="256"
                [placeholder]="field.placeholder || 'Search…'" [attr.aria-busy]="loading">
            @if (!field.multi_select && value && !field.readonly) {
                <button mat-button matSuffix type="button" aria-label="Clear selection" (click)="clear()">×</button>
            }
            <mat-autocomplete #auto="matAutocomplete" [displayWith]="displayValue" (optionSelected)="choose($event.option.value)">
                @if (loading) { <mat-option disabled>Searching…</mat-option> }
                @if (error) { <mat-option disabled>{{ error }}</mat-option> }
                @for (option of options; track option.key) {
                    <mat-option [value]="option.value" [disabled]="option.disabled">{{ option.label }}</mat-option>
                }
                @if (customOption) {
                    <mat-option [value]="customOption.value">Use exact ID: {{ query.trim() }}</mat-option>
                }
                @if (!loading && !error && !options.length && !(customOption)) {
                    <mat-option disabled>No matches</mat-option>
                }
            </mat-autocomplete>
        </mat-form-field>
    `,
})
export class PluginSearchSelectComponent implements OnChanges, OnDestroy {
    @Input() field!: SettingBase;
    @Input() pluginGuid = '';
    @Input() value: any;
    @Output() valueChange = new EventEmitter<string | string[]>();
    query = '';
    options: SelectOption[] = [];
    labels = new Map<string, string>();
    loading = false;
    error = '';
    // Material writes the selected value directly to the native input. Always
    // format it explicitly, even when query already equals the chosen ID.
    readonly displayValue = (value: unknown): string => this.field.multi_select ? ''
        : typeof value === 'string' ? value : '';
    private generation = 0;
    private timer?: ReturnType<typeof setTimeout>;

    constructor(private config: ConfigService) {}

    get selected(): string[] { return Array.isArray(this.value) ? this.value : []; }
    get customOption(): SelectOption | null {
        const id = this.query.trim();
        return this.field.allow_custom && !this.loading && !this.error && id && !this.selected.includes(id)
            && !this.options.some(option => option.value === id)
            ? { key: id, value: id, label: id, disabled: false } : null;
    }

    ngOnChanges(changes: SimpleChanges): void {
        const contextChanged = !!changes['pluginGuid'] || (!!changes['field']
            && changes['field'].previousValue?.search_callback !== this.field.search_callback);
        if (changes['value'] || contextChanged) {
            this.invalidate();
            this.query = this.field.multi_select ? '' : (typeof this.value === 'string' ? this.value : '');
            this.options = [];
        }
    }
    private invalidate(): number {
        clearTimeout(this.timer);
        this.loading = false;
        return ++this.generation;
    }
    input(query: unknown): void {
        if (typeof query !== 'string') return;
        this.query = query;
        this.search(query);
    }
    openSearch(event: FocusEvent): void {
        if (this.field.readonly) return;
        // Opening is browsing, not a search for the already-selected ID.
        this.search('');
        (event.target as HTMLInputElement).select();
    }
    search(query: string): void {
        const generation = this.invalidate();
        this.options = [];
        this.error = '';
        if (this.field.readonly || !this.pluginGuid || !this.field.search_callback) return;
        this.loading = true;
        this.timer = setTimeout(async () => {
            try {
                const options = await this.config.searchPluginOptions(this.pluginGuid, this.field.search_callback!, query.slice(0, 256));
                if (generation !== this.generation) return;
                this.options = options.filter(option => !this.field.multi_select || !this.selected.includes(option.value as string))
                    .slice(0, Math.max(1, Math.min(50, this.field.result_limit ?? 10)));
                options.forEach(option => this.labels.set(option.value as string, option.label));
            } catch {
                if (generation === this.generation) this.error = 'Search unavailable. Try again.';
            } finally {
                if (generation === this.generation) this.loading = false;
            }
        }, 200);
    }
    choose(selection: SelectOption | string): void {
        if (this.field.readonly) return;
        const option = typeof selection === 'string'
            ? this.options.find(option => option.value === selection)
                ?? { key: selection, value: selection, label: selection, disabled: false }
            : selection as SelectOption;
        if (this.field.readonly || option.disabled) return;
        this.invalidate();
        this.labels.set(option.value as string, option.label);
        this.value = this.field.multi_select ? [...new Set([...this.selected, option.value as string])] : option.value;
        this.query = this.field.multi_select ? '' : option.value as string;
        this.options = [];
        this.valueChange.emit(this.value);
    }
    remove(id: string): void {
        if (this.field.readonly) return;
        this.value = this.selected.filter(value => value !== id);
        this.valueChange.emit(this.value);
    }
    clear(): void {
        if (this.field.readonly) return;
        this.invalidate();
        this.query = '';
        this.value = '';
        this.options = [];
        this.valueChange.emit('');
    }
    ngOnDestroy(): void { this.invalidate(); }
}
