import { TestBed } from '@angular/core/testing';
import { TestbedHarnessEnvironment } from '@angular/cdk/testing/testbed';
import { MatSelectHarness } from '@angular/material/select/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { of, Subject } from 'rxjs';
import { ApiKeyDetectionService } from '../../services/api-key-detection.service';
import { CharacterService } from '../../services/character.service';
import { ChatService } from '../../services/chat.service';
import { ConfigService } from '../../services/config.service';
import { ConfirmationDialogService } from '../../services/confirmation-dialog.service';
import { TauriService } from '../../services/tauri.service';
import { GeneralSettingsComponent } from '../general-settings/general-settings.component';
import { CharacterSettingsComponent } from './character-settings.component';

describe('Plugin speaker selection', () => {
    for (const page of [CharacterSettingsComponent, GeneralSettingsComponent]) {
        it(`keeps EDCoPilot out of the assistant selector in ${page.name}`, async () => {
            const output$ = new Subject<unknown>();
            const primary = { name: 'COVAS', personality_preset: 'custom', character: 'Pilot', event_reactions: {} };
            const characters = [primary, { ...primary, name: 'Orion' }];
            const setActiveCharacter = jasmine.createSpy().and.resolveTo();
            const open = jasmine.createSpy();
            await TestBed.configureTestingModule({
                imports: [page, NoopAnimationsModule],
                providers: [
                    ConfigService,
                    { provide: TauriService, useValue: { output$, getOverlayRuntimeInfo: async () => null } },
                    { provide: CharacterService, useValue: {
                        character$: of(primary), characterList$: of(characters), setActiveCharacter,
                        avatarUrl$: of('assets/cn_avatar_default.png'), avatarMime$: of('image/png'), getAvatarUrl: () => 'assets/cn_avatar_default.png',
                    } },
                    { provide: MatDialog, useValue: { open } },
                    { provide: ChatService, useValue: {} },
                    { provide: ApiKeyDetectionService, useValue: {} },
                    { provide: ConfirmationDialogService, useValue: {} },
                ],
            }).compileComponents();
            // The recurring avatar preview timer would keep the Material harness waiting.
            spyOn(window, 'setInterval').and.returnValue(0);
            const fixture = TestBed.createComponent<CharacterSettingsComponent | GeneralSettingsComponent>(page);
            if (fixture.componentInstance instanceof GeneralSettingsComponent) {
                fixture.componentInstance.setActivePreflightItem('covas');
            }
            output$.next({ type: 'config', config: { characters, active_character_index: 0, tts_provider: 'none' } });
            fixture.detectChanges();
            const profile = {
                plugin_guid: 'edcp', active: true, character: { name: 'EDCoPilot', avatar: 'assets/EDCoPilot.png', read_commentary: false },
                settings_config: [{ key: 'commentary', label: 'Commentary', fields: [
                    { key: 'read_commentary', type: 'toggle', label: 'Read EDCoPilot messages aloud', default_value: false },
                ] }],
            };
            output$.next({ type: 'plugin_characters', characters: [profile] });
            const loader = TestbedHarnessEnvironment.loader(fixture);
            const select = await loader.getHarness(MatSelectHarness);
            await select.open();
            expect(await select.getOptions({ text: /EDCoPilot/ })).toHaveSize(0);
            await select.close();
            if (fixture.componentInstance instanceof CharacterSettingsComponent) {
                const root: HTMLElement = fixture.nativeElement;
                const edit = () => root.querySelector<HTMLButtonElement>('[aria-label="Edit EDCoPilot"]')!;
                const row = edit().closest('section')!;
                expect(row.previousElementSibling?.textContent).toContain('COVAS');
                expect(row.nextElementSibling?.textContent).toContain('Clear Conversation');
                const update = spyOn(TestBed.inject(ConfigService), 'updatePluginCharacter').and.resolveTo();
                const startEditing = async () => {
                    edit().click();
                    fixture.detectChanges();
                    await Promise.resolve();
                    expect(open).not.toHaveBeenCalled();
                    expect(root.textContent).toContain('Read EDCoPilot messages aloud');
                    expect(root.querySelector('#character-creation')).toBeNull();
                    const input = root.querySelector<HTMLInputElement>('app-plugin-character-editor input:not(:disabled)')!;
                    expect(input.value).toBe('EDCoPilot');
                    input.value = 'Tower';
                    input.dispatchEvent(new Event('input'));
                    fixture.detectChanges();
                    return root.querySelectorAll<HTMLButtonElement>('.character-buttons button');
                };
                (await startEditing())[1].click();
                fixture.detectChanges();
                expect(update).not.toHaveBeenCalled();
                (await startEditing())[0].click();
                await fixture.whenStable();
                fixture.detectChanges();
                expect(update).toHaveBeenCalledOnceWith('edcp', { name: 'Tower' });
                expect(setActiveCharacter).not.toHaveBeenCalled();
                expect(edit()).toBeTruthy();
                output$.next({ type: 'plugin_characters', characters: [{ ...profile, active: false }] });
                fixture.detectChanges();
                expect(edit()).toBeNull();
                output$.next({ type: 'config', config: { characters, active_character_index: 1, tts_provider: 'none' } });
                fixture.detectChanges();
                root.querySelector<HTMLButtonElement>('.character-buttons button')!.click();
                fixture.detectChanges();
                expect(root.querySelector('#character-creation')).toBeTruthy();
                root.querySelector<HTMLButtonElement>('.character-buttons button')!.click();
                fixture.detectChanges();
                expect(root.querySelector('#character-creation')).toBeNull();
                output$.next({ type: 'config', config: { characters, active_character_index: 0, tts_provider: 'none' } });
            }
            const current = await loader.getHarness(MatSelectHarness);
            expect(await current.getValueText()).toContain('COVAS');
            await current.open();
            await current.clickOptions({ text: /Orion/ });
            expect(setActiveCharacter).toHaveBeenCalledOnceWith(1);
        });
    }
});
