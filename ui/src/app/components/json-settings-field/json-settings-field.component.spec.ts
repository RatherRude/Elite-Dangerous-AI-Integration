import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { TestbedHarnessEnvironment } from '@angular/cdk/testing/testbed';
import { MatInputHarness } from '@angular/material/input/testing';
import { JsonSettingsFieldComponent } from './json-settings-field.component';

describe('JSON settings field', () => {
    it('saves and formats only on blur, retaining invalid drafts without changing the saved value', async () => {
        await TestBed.configureTestingModule({ imports: [JsonSettingsFieldComponent, NoopAnimationsModule] }).compileComponents();
        const fixture = TestBed.createComponent(JsonSettingsFieldComponent);
        fixture.componentRef.setInput('field', { key: 'params', type: 'json', label: 'Parameters' });
        fixture.componentRef.setInput('value', '{}');
        fixture.detectChanges();
        const saved = jasmine.createSpy();
        fixture.componentInstance.valueChange.subscribe(saved);
        const input = await TestbedHarnessEnvironment.loader(fixture).getHarness(MatInputHarness);
        await input.focus();
        await input.setValue('{"temperature":0.5,"provider":{"sort":"latency"}}');
        expect(saved).not.toHaveBeenCalled();
        await input.blur();
        const formatted = JSON.stringify({ temperature: 0.5, provider: { sort: 'latency' } }, null, 2);
        expect(saved).toHaveBeenCalledOnceWith(formatted);
        expect(await input.getValue()).toBe(formatted);
        for (const invalid of ['{broken', '[]', 'null', 'true', '1', '{"x":1e400}']) {
            await input.focus();
            await input.setValue(invalid);
            await input.blur();
            expect(saved.calls.count()).toBe(1);
            expect(await input.getValue()).toBe(invalid);
            expect(fixture.nativeElement.textContent).toContain('Enter a valid JSON object');
        }
        await input.focus();
        await input.setValue('');
        await input.blur();
        expect(await input.getValue()).toBe('{}');
        expect(fixture.nativeElement.textContent).not.toContain('Enter a valid JSON object');
        fixture.destroy();
    });
});
