import { Component, Input, Output, EventEmitter } from "@angular/core";
import { CommonModule } from "@angular/common";
import { FormsModule } from "@angular/forms";
import { MatFormFieldModule } from "@angular/material/form-field";
import { MatInputModule } from "@angular/material/input";
import { MatSelectModule } from "@angular/material/select";
import { MatSlideToggleModule } from "@angular/material/slide-toggle";
import { MatOptionModule } from "@angular/material/core";
import { MatButtonModule } from "@angular/material/button";
import { FileSettingsFieldComponent } from "../file-settings-field/file-settings-field.component";
import { JsonSettingsFieldComponent } from "../json-settings-field/json-settings-field.component";
import { PluginSearchSelectComponent } from "../plugin-search-select/plugin-search-select.component";
import { SettingBase } from "../../services/plugin-settings";

/**
 * A reusable component for rendering plugin/provider settings fields.
 * Supports toggle, paragraph, text, number, textarea, and select field types.
 */
@Component({
    selector: "app-settings-field",
    standalone: true,
    imports: [
        CommonModule,
        PluginSearchSelectComponent,
        JsonSettingsFieldComponent,
        FileSettingsFieldComponent,
        FormsModule,
        MatFormFieldModule,
        MatInputModule,
        MatSelectModule,
        MatSlideToggleModule,
        MatOptionModule,
        MatButtonModule,
    ],
    templateUrl: "./settings-field.component.html",
    styleUrl: "./settings-field.component.css",
})
export class SettingsFieldComponent {
    /**
     * The field definition containing type, label, and other metadata.
     */
    @Input() field!: SettingBase;
    
    /**
     * The current value of the field.
     */
    @Input() value: any;

    @Input() pluginGuid = "";

    @Input() buttonEnabled: boolean = true;
    
    /**
     * Emitted when the field value changes.
     */
    @Output() valueChange = new EventEmitter<any>();
    @Output() buttonClick = new EventEmitter<void>();

    onValueChange(newValue: any): void {
        this.valueChange.emit(newValue);
    }

    onButtonClick(): void {
        this.buttonClick.emit();
    }

    readonly otherOption = Symbol("Other");
    editingCustomValue = false;

    get customSearchField(): SettingBase {
        return { ...this.field, type: 'search_select', label: this.field.custom_value_label || 'Exact model ID',
            search_callback: this.field.custom_search_callback, multi_select: false, allow_custom: true };
    }

    get showCustomInput(): boolean {
        return !!this.field.custom_value_label && !this.field.multi_select
            && (this.editingCustomValue || this.hasUnknownSelectValue());
    }

    onSelect(value: any): void {
        this.editingCustomValue = value === this.otherOption;
        if (!this.editingCustomValue) this.onValueChange(value);
    }

    hasUnknownSelectValue(): boolean {
        return !this.field.multi_select
            && this.value !== undefined
            && this.value !== null
            && !this.field.select_options?.some(option => option.value === this.value);
    }

}
