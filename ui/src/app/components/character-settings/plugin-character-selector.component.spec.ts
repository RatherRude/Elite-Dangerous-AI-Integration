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
import { PluginCharacterEditorComponent } from './plugin-character-editor.component';

describe('Plugin speaker selection', () => {
    for (const page of [CharacterSettingsComponent, GeneralSettingsComponent]) {
        it(`lists EDCoPilot in ${page.name} without making it the assistant`, async () => {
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
            const profile = { plugin_guid: 'edcp', active: true, character: { name: 'EDCoPilot' }, settings_config: [] };
            output$.next({ type: 'plugin_characters', characters: [profile] });
            const select = await TestbedHarnessEnvironment.loader(fixture).getHarness(MatSelectHarness);
            await select.open();
            await select.clickOptions({ text: /EDCoPilot/ });
            expect(open).toHaveBeenCalledWith(PluginCharacterEditorComponent, jasmine.objectContaining({
                data: jasmine.objectContaining({ profile }),
            }));
            expect(setActiveCharacter).not.toHaveBeenCalled();
            expect(await select.getValueText()).toContain('COVAS');
            output$.next({ type: 'plugin_characters', characters: [{ ...profile, active: false }] });
            await select.open();
            expect(await select.getOptions({ text: /EDCoPilot/ })).toHaveSize(0);
            await select.clickOptions({ text: /Orion/ });
            expect(setActiveCharacter).toHaveBeenCalledOnceWith(1);
        });
    }
});
