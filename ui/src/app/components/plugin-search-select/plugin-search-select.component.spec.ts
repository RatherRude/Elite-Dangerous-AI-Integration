import { fakeAsync, tick } from '@angular/core/testing';
import { PluginSearchSelectComponent } from './plugin-search-select.component';
import { ConfigService } from '../../services/config.service';
import { SettingBase, SelectOption } from '../../services/plugin-settings';
import { TranslateModule } from '@ngx-translate/core';

const option = (id: string): SelectOption => ({ key: id, value: id, label: id.toUpperCase(), disabled: false });

describe('PluginSearchSelectComponent', () => {
    let component: PluginSearchSelectComponent;
    let search: jasmine.Spy;
    beforeEach(() => {
        search = jasmine.createSpy().and.resolveTo([option('one'), option('two'), option('three')]);
        component = new PluginSearchSelectComponent({ searchPluginOptions: search } as unknown as ConfigService);
        component.pluginGuid = 'plugin';
        component.field = { key: 'model', label: 'Model', type: 'search_select', search_callback: 'models',
            multi_select: false, result_limit: 2, allow_custom: true } as SettingBase;
    });
    afterEach(() => component.ngOnDestroy());

    it('debounces queries, caps results and saves only an explicit selection', fakeAsync(() => {
        const changed = jasmine.createSpy();
        component.valueChange.subscribe(changed);
        component.input('o');
        tick(100);
        component.input('on');
        tick(199);
        expect(search).not.toHaveBeenCalled();
        tick(1);
        expect(search).toHaveBeenCalledOnceWith('plugin', 'models', 'on');
        expect(component.options.length).toBe(2);
        expect(changed).not.toHaveBeenCalled();
        component.choose(option('one'));
        expect(changed).toHaveBeenCalledOnceWith('one');
        expect(component.query).toBe('one');
    }));

    it('ignores a stale response while the newer query is still debouncing', fakeAsync(() => {
        let resolve!: (options: SelectOption[]) => void;
        search.and.returnValue(new Promise<SelectOption[]>(done => resolve = done));
        component.input('old');
        tick(200);
        component.input('new');
        resolve([option('old')]);
        tick();
        expect(component.options).toEqual([]);
        component.ngOnDestroy();
        tick(200);
        expect(search.calls.count()).toBe(1);
    }));

    it('handles multi-select IDs, duplicates, removals and custom values', fakeAsync(() => {
        component.field.multi_select = true;
        component.value = ['one'];
        component.input('');
        tick(200);
        expect(component.options.map(o => o.value)).toEqual(['two', 'three']);
        component.choose(option('two'));
        component.choose(option('two'));
        expect(component.value).toEqual(['one', 'two']);
        expect(component.query).toBe('');
        component.remove('one');
        expect(component.value).toEqual(['two']);
        component.input('private/model');
        tick(200);
        expect(component.customOption?.value).toBe('private/model');
        component.choose(component.customOption!);
        expect(component.value).toEqual(['two', 'private/model']);
    }));

    it('shows errors and respects readonly fields', fakeAsync(() => {
        search.and.rejectWith(new Error('offline'));
        component.input('model');
        tick(200);
        expect(component.error).toContain('Search unavailable');
        component.field.readonly = true;
        component.value = 'saved';
        component.input('other');
        tick(200);
        component.choose(option('other'));
        component.clear();
        expect(component.value).toBe('saved');
        expect(search.calls.count()).toBe(1);
    }));
});

// Exercise the actual Material input/overlay as well as the component state.
import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { TestbedHarnessEnvironment } from '@angular/cdk/testing/testbed';
import { MatAutocompleteHarness } from '@angular/material/autocomplete/testing';

describe('Plugin search select rendering', () => {
    it('renders callback results and commits the selected ID', async () => {
        await TestBed.configureTestingModule({
            imports: [PluginSearchSelectComponent, NoopAnimationsModule],
            providers: [{ provide: ConfigService, useValue: { searchPluginOptions: () => Promise.resolve([option('one'), option('two')]) } }],
        }).compileComponents();
        const fixture = TestBed.createComponent(PluginSearchSelectComponent);
        fixture.componentRef.setInput('field', { key: 'model', label: 'Model', type: 'search_select',
            search_callback: 'models', result_limit: 10, multi_select: false, allow_custom: true });
        fixture.componentRef.setInput('pluginGuid', 'plugin');
        fixture.componentRef.setInput('value', 'saved/private');
        fixture.detectChanges();
        const selected = jasmine.createSpy();
        fixture.componentInstance.valueChange.subscribe(selected);
        const input = await TestbedHarnessEnvironment.loader(fixture).getHarness(MatAutocompleteHarness);
        expect(await input.getValue()).toBe('saved/private');
        await input.clear();
        await input.enterText('one');
        await input.selectOption({ text: 'ONE' });
        expect(selected).toHaveBeenCalledOnceWith('one');
        expect(await input.getValue()).toBe('one');
        expect(fixture.nativeElement.textContent).not.toContain('Choose a result to save');
        // Re-select the exact text already in the input: Material must not write
        // an option object when Angular sees no change to the query string.
        await input.clear();
        await input.enterText('one');
        await input.selectOption({ text: 'ONE' });
        expect(await input.getValue()).toBe('one');
        await input.clear();
        await input.enterText('private/custom-id');
        expect(await input.getValue()).toBe('private/custom-id');
        expect(fixture.componentInstance.query).toBe('private/custom-id');
        await input.selectOption({ text: 'Use exact ID: private/custom-id' });
        expect(selected.calls.mostRecent().args).toEqual(['private/custom-id']);
        expect(await input.getValue()).toBe('private/custom-id');
        fixture.destroy();
    });
});

import { Component } from '@angular/core';
import { SettingsGridComponent } from '../settings-grid/settings-grid.component';
import { SettingsGrid } from '../../services/plugin-settings';

@Component({
    standalone: true, imports: [SettingsGridComponent],
    template: `<app-settings-grid pluginGuid="plugin" [grid]="grid" [getValue]="getValue" [setValue]="setValue" />`,
})
class ProviderSettingsHost {
    values: Record<string, any> = { model: 'openrouter/free', model_preset: 'openrouter/free', parameters: '{}' };
    grid = { key: 'llm', label: 'Provider', fields: [
        { key: 'model_preset', label: 'Presets', type: 'select', multi_select: false,
          select_options: [option('openrouter/free'), option('openrouter/auto'), { ...option('custom'), label: 'Custom' }],
          default_value: 'openrouter/free' },
        { key: 'custom_fields', type: 'condition', condition: { key: 'model_preset', operator: 'eq', value: 'custom' }, fields: [
            { key: 'model', label: 'Full model ID', type: 'search_select', search_callback: 'models',
              allow_custom: true, multi_select: false, default_value: 'openrouter/free' },
            { key: 'parameters', label: 'Extra request parameters (JSON)', type: 'json', default_value: '{}' },
        ] },
    ] } as SettingsGrid;
    getValue = (key: string, fallback: any) => this.values[key] ?? fallback;
    setValue = (key: string, value: any) => {
        this.values = { ...this.values, [key]: value };
        // Metadata and saved config are replaced by backend messages in the app.
        this.grid = structuredClone(this.grid);
    };
}

import { MatSelectHarness } from '@angular/material/select/testing';
import { MatInputHarness } from '@angular/material/input/testing';

describe('Provider grid search integration', () => {
    it('keeps router suggestions in the main selector and catalog search exclusively in Custom', async () => {
        const search = jasmine.createSpy().and.callFake((_plugin, _callback, query) =>
            Promise.resolve([option('one'), option('two')].filter(o => o.value.toString().includes(query))));
        await TestBed.configureTestingModule({
            imports: [ProviderSettingsHost, NoopAnimationsModule, TranslateModule.forRoot()],
            providers: [{ provide: ConfigService, useValue: { searchPluginOptions: search } }],
        }).compileComponents();
        const fixture = TestBed.createComponent(ProviderSettingsHost);
        fixture.detectChanges();
        const loader = TestbedHarnessEnvironment.loader(fixture);
        const main = await loader.getHarness(MatSelectHarness);
        await main.open();
        expect(await Promise.all((await main.getOptions()).map(o => o.getText())))
            .toEqual(['OPENROUTER/FREE', 'OPENROUTER/AUTO', 'Custom']);
        expect(search).not.toHaveBeenCalled();
        await main.clickOptions({ text: 'Custom' });
        expect(await main.getValueText()).toBe('Custom');
        let input = await loader.getHarness(MatAutocompleteHarness);
        expect(await input.getValue()).toBe('openrouter/free');
        await input.clear();
        await input.enterText('one');
        await input.selectOption({ text: 'ONE' });
        expect(fixture.componentInstance.values['model']).toBe('one');
        expect(await input.getValue()).toBe('one');
        expect(await main.getValueText()).toBe('Custom');
        const parameters = await loader.getHarness(MatInputHarness.with({ selector: 'textarea' }));
        await parameters.setValue('{"temperature":0.25,"provider":{"sort":"latency"}}');
        expect(fixture.componentInstance.values['parameters']).toBe('{}');
        await parameters.blur();
        expect(fixture.componentInstance.values['parameters']).toBe(JSON.stringify({temperature: 0.25, provider: {sort: 'latency'}}, null, 2));
        // The curated upper list must remain unchanged after a callback selection
        // and a replacement metadata/config response from the parent.
        await main.open();
        expect(await Promise.all((await main.getOptions()).map(o => o.getText())))
            .toEqual(['OPENROUTER/FREE', 'OPENROUTER/AUTO', 'Custom']);
        await main.clickOptions({ text: 'OPENROUTER/AUTO' });
        expect(fixture.componentInstance.values['model_preset']).toBe('openrouter/auto');
        expect(fixture.componentInstance.values['model']).toBe('one');
        expect(await loader.getAllHarnesses(MatAutocompleteHarness)).toEqual([]);
        await main.open();
        await main.clickOptions({ text: 'Custom' });
        input = await loader.getHarness(MatAutocompleteHarness);
        await input.clear();
        await input.enterText('two');
        await input.selectOption({ text: 'TWO' });
        expect(fixture.componentInstance.values['model']).toBe('two');
        expect(await main.getValueText()).toBe('Custom');
        expect(await input.getValue()).toBe('two');
        fixture.destroy();
    });
});
