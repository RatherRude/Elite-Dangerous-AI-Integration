import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { BehaviorSubject, of } from 'rxjs';
import { AvatarService } from '../../services/avatar.service';
import { Character, CharacterService, ConfigWithCharacters, PluginCharacter } from '../../services/character.service';
import { ChatService } from '../../services/chat.service';
import { ConfigService } from '../../services/config.service';
import { ConfirmationDialogService } from '../../services/confirmation-dialog.service';
import { CharacterSettingsComponent } from './character-settings.component';
import { AvatarCatalogDialogComponent } from '../avatar-catalog-dialog/avatar-catalog-dialog.component';
import { CrewRosterComponent } from '../crew-roster/crew-roster.component';
import { ToggleSetting } from '../../services/plugin-settings';
import { By } from '@angular/platform-browser';

describe('Plugin character editor', () => {
    let fixture: ComponentFixture<CharacterSettingsComponent>;
    let component: CharacterSettingsComponent;
    let pluginCharacters$: BehaviorSubject<PluginCharacter[]>;
    let configService: { updatePluginCharacter: jasmine.Spy; changeConfig: jasmine.Spy };
    let characterService: { setActiveCharacter: jasmine.Spy; updateCharacter: jasmine.Spy };
    let dialog: { open: jasmine.Spy };
    const primary = { name: 'Default', personality_preset: 'custom', character: 'Primary prompt', event_reactions: {} } as Character;
    const plugin: PluginCharacter = {
        plugin_guid: 'edcp', active: true, default_avatar: 'assets/EDCoPilot.png',
        character: { name: 'EDCoPilot', avatar: 'assets/EDCoPilot.png', color: '#9c27b0',
            tts_voice: 'nova', tts_voice_settings: {}, tts_speed: '1.0', tts_postprocessing: {}, read_commentary: false, react_to_commentary: false },
        settings_config: [{ key: 'commentary', label: 'Commentary', fields: [
            { key: 'read_commentary', label: 'Read out EDCoPilot commentary', type: 'toggle', default_value: false } as ToggleSetting,
            { key: 'react_to_commentary', label: 'React to EDCoPilot commentary', type: 'toggle', default_value: false } as ToggleSetting,
        ] }],
    };

    beforeEach(async () => {
        pluginCharacters$ = new BehaviorSubject<PluginCharacter[]>([structuredClone(plugin)]);
        configService = {
            updatePluginCharacter: jasmine.createSpy('updatePluginCharacter').and.resolveTo(),
            changeConfig: jasmine.createSpy('changeConfig').and.resolveTo(),
        };
        characterService = {
            setActiveCharacter: jasmine.createSpy('setActiveCharacter').and.resolveTo(),
            updateCharacter: jasmine.createSpy('updateCharacter').and.resolveTo(),
        };
        dialog = { open: jasmine.createSpy('open').and.returnValue({ afterClosed: () => of({ avatarPath: 'https://example.com/avatar.svg' }) }) };
        await TestBed.configureTestingModule({
            imports: [CharacterSettingsComponent, NoopAnimationsModule],
            providers: [
                { provide: ConfigService, useValue: {
                    ...configService, pluginCharacters$, plugin_model_providers$: of([]),
                    config$: of({ characters: [primary], active_character_index: 0, active_characters: [0] } as ConfigWithCharacters),
                } },
                { provide: CharacterService, useValue: {
                    ...characterService, character$: of(primary), avatarUrl$: of(null), avatarMime$: of('image/svg+xml'),
                    getAvatarMime: () => 'image/svg+xml', getAvatarUrl: () => 'assets/cn_avatar_default.svg',
                    getCurrentCharacter: () => primary,
                } },
                { provide: AvatarService, useValue: {
                    getAvatarWithMime: async (url: string) => ({ url, mimeType: 'image/png' }), isObjectUrl: () => false,
                } },
                { provide: MatSnackBar, useValue: { open: jasmine.createSpy('open') } },
                { provide: MatDialog, useValue: dialog },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: ChatService, useValue: {} },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(CharacterSettingsComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
    });

    it('shows the plugin as active crew without primary or standby controls', () => {
        const roster = fixture.debugElement.query(By.directive(CrewRosterComponent)).componentInstance as CrewRosterComponent;
        expect(roster.activeEntries.length).toBe(2);
        expect(roster.activeIndices.length).toBe(1);
        const pluginCard = [...fixture.nativeElement.querySelectorAll('.crew-card')].find((card: any) => card.textContent.includes('EDCoPilot')) as HTMLElement;
        expect(pluginCard.querySelector('.crew-set-primary-button')).toBeNull();
        expect(pluginCard.querySelector('.crew-standby-action')).toBeNull();
        (pluginCard.querySelector('.crew-portrait') as HTMLButtonElement).click();
        expect(characterService.setActiveCharacter).not.toHaveBeenCalled();
        (pluginCard.querySelector('.crew-edit-button') as HTMLButtonElement).click();
        fixture.detectChanges();
        expect(component.editingPluginCharacter?.plugin_guid).toBe('edcp');
    });

    it('uses the minimal editor with shared voice FX and commentary controls', () => {
        component.editPluginCharacter(pluginCharacters$.value[0]);
        fixture.detectChanges();
        const content = fixture.nativeElement.textContent;
        expect(content).toContain('Read out EDCoPilot commentary');
        expect(content).toContain('React to EDCoPilot commentary');
        expect(content).toContain('Voice & processing');
        expect(content).toContain('Comms Filter');
        expect(content).not.toContain('Character Language');
        expect(content).not.toContain('Character Prompt');
        expect(content).not.toContain('Verbosity');
        expect(content).not.toContain('Write Your Own Prompt');
        expect(content).not.toContain('Randomize');
        expect(fixture.nativeElement.querySelector('.character-prompt-section')).toBeNull();
        expect(fixture.nativeElement.querySelector('.avatar-edit-button')).not.toBeNull();
    });

    it('saves avatar, color, voice, effects and commentary only to the plugin', async () => {
        component.editPluginCharacter(pluginCharacters$.value[0]);
        component.openAvatarCatalog();
        expect(dialog.open).toHaveBeenCalledWith(AvatarCatalogDialogComponent, jasmine.objectContaining({
            data: { currentAvatarPath: 'assets/EDCoPilot.png', defaultAvatarPath: 'assets/EDCoPilot.png' },
        }));
        await component.setCharacterProperty('color', '#123456');
        await component.setCharacterProperty('tts_voice_settings', {
            'plugin:tts-plugin:tts': { voice: 'echo' },
        });
        await component.applyVoiceEffectPreset('reverb', 'small-room');
        component.createPluginCharacterSetValueFn()('read_commentary', true);
        component.createPluginCharacterSetValueFn()('react_to_commentary', true);
        const saved = configService.updatePluginCharacter.calls.mostRecent().args;
        expect(saved[0]).toBe('edcp');
        expect(saved[1].avatar).toBe('https://example.com/avatar.svg');
        expect(saved[1].color).toBe('#123456');
        expect(saved[1].tts_voice_settings).toEqual({ 'plugin:tts-plugin:tts': { voice: 'echo' } });
        expect(saved[1].tts_postprocessing.effects.reverb.enabled).toBeTrue();
        expect(saved[1].read_commentary).toBeTrue();
        expect(saved[1].react_to_commentary).toBeTrue();
        expect(characterService.updateCharacter).not.toHaveBeenCalled();
        expect(configService.changeConfig).not.toHaveBeenCalled();
    });

    it('saves provider-specific voices into plugin character state', async () => {
        component.editPluginCharacter(pluginCharacters$.value[0]);
        component.config!.tts_provider = 'plugin:tts-plugin:tts';
        component.pluginTTSProviders = [{ plugin_guid: 'tts-plugin', id: 'tts', kind: 'tts', label: 'Test TTS', is_builtin: false, settings_config: [], voice_settings_config: [] }];
        await component.setVoiceSettingValue('voice', 'own-voice');
        expect(configService.updatePluginCharacter.calls.mostRecent().args[1].tts_voice_settings)
            .toEqual({ 'plugin:tts-plugin:tts': { voice: 'own-voice' } });
    });

    it('cancel restores plugin state without modifying the regular character', async () => {
        component.editPluginCharacter(pluginCharacters$.value[0]);
        await component.setCharacterProperty('color', '#ffffff');
        component.cancelEditMode();
        expect(configService.updatePluginCharacter.calls.mostRecent().args).toEqual(['edcp', plugin.character]);
        expect(component.activeCharacter).toBe(primary);
        expect(component.editMode).toBeFalse();
        expect(characterService.updateCharacter).not.toHaveBeenCalled();
    });

    it('save exits plugin editing and disabled plugins disappear from the roster', () => {
        component.editPluginCharacter(pluginCharacters$.value[0]);
        component.saveCharacters();
        expect(component.editMode).toBeFalse();
        pluginCharacters$.next([{ ...plugin, active: false }]);
        fixture.detectChanges();
        expect(fixture.nativeElement.textContent).not.toContain('EDCoPilot');
    });
});
