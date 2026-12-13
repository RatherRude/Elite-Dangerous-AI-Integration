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
            const edcp = { plugin_guid: 'edcp', plugin_character_id: 'default', name: 'EDCoPilot',
                color: '#123456', tts_speed: '1.0', tts_postprocessing: { volume: 0.8 },
                tts_voice_settings: { 'plugin:synth:tts': { voice: 'Pilot' }, other: { voice: 'Other' } },
                avatar: 'assets/EDCoPilot.png', plugin_settings: { edcp: { read_commentary: false } } };
            const characters = [primary, edcp, { ...primary, name: 'Orion' },
                { ...edcp, plugin_character_id: 'tower', name: 'Tower' }];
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
            spyOn(window, 'setInterval').and.stub();
            const fixture = TestBed.createComponent<CharacterSettingsComponent | GeneralSettingsComponent>(page);
            if (fixture.componentInstance instanceof GeneralSettingsComponent) {
                fixture.componentInstance.setActivePreflightItem('covas');
            }
            output$.next({ type: 'config', config: { characters, active_character_index: 0, tts_provider: 'none' } });
            fixture.detectChanges();
            const profile = {
                plugin_guid: 'edcp', plugin_character_id: 'default', active: true,
                settings_config: [{ key: 'commentary', label: 'Commentary', fields: [
                    { key: 'read_commentary', type: 'toggle', label: 'Read EDCoPilot messages aloud', default_value: false },
                ] }],
            };
            output$.next({ type: 'plugin_settings_configs', character_configs: [profile, { ...profile, plugin_character_id: 'tower' }] });
            const loader = TestbedHarnessEnvironment.loader(fixture);
            const select = await loader.getHarness(MatSelectHarness);
            await select.open();
            expect(await select.getOptions({ text: /EDCoPilot/ })).toHaveSize(0);
            await select.close();
            if (fixture.componentInstance instanceof CharacterSettingsComponent) {
                const root: HTMLElement = fixture.nativeElement;
                const edit = () => root.querySelector<HTMLButtonElement>('[aria-label="Edit EDCoPilot"]')!;
                const row = edit().closest('section')!;
                expect(row.previousElementSibling?.previousElementSibling?.textContent).toContain('COVAS');
                expect(row.previousElementSibling?.textContent).toBe('Plugin Characters');
                expect(root.querySelector('.clear_history h2')?.textContent).toBe('Conversation History');
                expect(row.nextElementSibling?.textContent).toContain('Tower');
                expect(row.nextElementSibling?.nextElementSibling?.textContent).toContain('Clear Conversation');
                const checkVoiceEffects = async () => {
                    await fixture.whenStable();
                    const effects = root.querySelector<HTMLElement>('#character-creation .voice-effects-section')!;
                    expect(effects.getBoundingClientRect().height).toBeGreaterThan(0);
                    expect(getComputedStyle(effects).visibility).toBe('visible');
                    expect(effects.closest('.mat-expansion-panel')?.classList.contains('mat-expanded')).toBeTrue();
                    expect(effects.querySelectorAll('mat-select')).toHaveSize(6);
                    expect(effects.querySelectorAll('mat-slide-toggle')).toHaveSize(3);
                };
                const provider = { plugin_guid: 'synth', id: 'tts', kind: 'tts', handles_speech_presentation: true };
                output$.next({ type: 'plugin_model_providers', providers: [provider] });
                output$.next({ type: 'config', config: { characters, active_character_index: 0, tts_provider: 'plugin:synth:tts' } });
                const update = spyOn(TestBed.inject(ConfigService), 'updatePluginCharacter').and.resolveTo();
                const startEditing = async () => {
                    edit().click();
                    fixture.detectChanges();
                    await Promise.resolve();
                    expect(open).not.toHaveBeenCalled();
                    expect(root.textContent).toContain('Read EDCoPilot messages aloud');
                    await checkVoiceEffects();
                    const input = root.querySelector<HTMLInputElement>('#character-creation .character-edit-header input')!;
                    expect(root.querySelector('input[type=color]')).toBeNull();
                    expect(root.textContent).toContain('Voice & processing');
                    expect(root.textContent).toContain('Voice FX');
                    expect(root.textContent).toContain('Helmet effects on foot');
                    const voice = root.querySelector<HTMLInputElement>('.provider-voice-settings input')!;
                    expect(voice.value).toBe('Pilot');
                    voice.value = 'New voice';
                    voice.dispatchEvent(new Event('input'));
                    const presets = await loader.getAllHarnesses(MatSelectHarness.with({ ancestor: '.voice-effects-section' }));
                    const reverb = presets[4];
                    await reverb.open();
                    await reverb.clickOptions({ text: 'Small Room' });
                    expect(await reverb.getValueText()).toBe('Small Room');
                    root.querySelectorAll<HTMLButtonElement>('.voice-effects-section mat-slide-toggle button')[1].click();
                    expect(input.value).toBe('EDCoPilot');
                    input.value = 'Tower';
                    input.dispatchEvent(new Event('input'));
                    fixture.detectChanges();
                    return root.querySelectorAll<HTMLButtonElement>('.character-buttons button');
                };
                (await startEditing())[1].click();
                fixture.detectChanges();
                expect(update).not.toHaveBeenCalled();
                output$.next({ type: 'plugin_model_providers', providers: [{
                    ...provider, voice_settings_config: [{ key: 'voice', label: 'Provider voice', fields: [
                        { key: 'voice', label: 'Voice', type: 'text', default_value: '' },
                    ] }],
                }] });
                (await startEditing())[0].click();
                await fixture.whenStable();
                fixture.detectChanges();
                expect(update).toHaveBeenCalledOnceWith('edcp', 'default', {
                    name: 'Tower', tts_environment_srv_effects_var: true,
                    tts_voice_settings: { 'plugin:synth:tts': { voice: 'New voice' }, other: { voice: 'Other' } },
                    tts_postprocessing: { volume: 0.8, effects: { reverb: jasmine.objectContaining({ enabled: true }) } },
                });
                expect(edcp.tts_voice_settings['plugin:synth:tts'].voice).toBe('Pilot');
                expect(setActiveCharacter).not.toHaveBeenCalled();
                expect(edit()).toBeTruthy();
                output$.next({ type: 'plugin_settings_configs', character_configs: [{ ...profile, active: false }] });
                fixture.detectChanges();
                expect(edit()).toBeNull();
                expect(root.textContent).not.toContain('Plugin Characters');
                output$.next({ type: 'config', config: { characters, active_character_index: 2, tts_provider: 'none' } });
                fixture.detectChanges();
                root.querySelector<HTMLButtonElement>('.character-buttons button')!.click();
                fixture.detectChanges();
                await checkVoiceEffects();
                root.querySelector<HTMLButtonElement>('.character-buttons button')!.click();
                fixture.detectChanges();
                expect(root.querySelector('#character-creation')).toBeNull();
                output$.next({ type: 'config', config: { characters, active_character_index: 0, tts_provider: 'none' } });
            }
            const current = await loader.getHarness(MatSelectHarness);
            expect(await current.getValueText()).toContain('COVAS');
            await current.open();
            await current.clickOptions({ text: /Orion/ });
            expect(setActiveCharacter).toHaveBeenCalledOnceWith(2);
        });
    }
});
