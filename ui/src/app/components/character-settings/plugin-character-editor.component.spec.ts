import { MatDialog } from '@angular/material/dialog';
import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { of, Subject } from 'rxjs';
import { chatSpeakerName, ChatMessage } from '../../services/chat.service';
import { ConfigService, PluginCharacter } from '../../services/config.service';
import { ModelProviderDefinition } from '../../services/plugin-settings';
import { BaseMessage, TauriService } from '../../services/tauri.service';
import { PluginCharacterEditorComponent } from './plugin-character-editor.component';

describe('Plugin character editing', () => {
    const providerRef = 'plugin:synth:tts';
    function setup() {
        const profile: PluginCharacter = {
            plugin_guid: 'copilot', plugin_character_id: 'tower', active: true, default_avatar: 'copilot.svg', settings_config: [],
            character: { name: 'CoPilot', avatar: '', plugin_settings: { copilot: { read_commentary: false } }, tts_voice_settings: {
                [providerRef]: { voice: 'Pilot' }, other: { voice: 'Other' },
            } },
        };
        const config = jasmine.createSpyObj<ConfigService>('config', ['updatePluginCharacter']);
        const dialog = jasmine.createSpyObj<MatDialog>('dialog', ['open']);
        const editor = new PluginCharacterEditorComponent(config, dialog);
        const saved = jasmine.createSpy();
        editor.saved.subscribe(saved);
        editor.data = {
            profile, provider: { plugin_guid: 'synth', id: 'tts' } as ModelProviderDefinition,
            providerDefaults: { speed: 1.2 }, hostSpeech: true,
        };
        return { editor, config, saved, profile, dialog };
    }

    it('edits the plugin only and preserves other providers and the original until saved', async () => {
        const { editor, profile, config, saved } = setup();
        expect(editor.getVoice('speed', 1)).toBe(1.2);
        editor.setVoice('voice', 'Tower');
        editor.setSetting('read_commentary', true);
        editor.setSetting('name', 'Radio');
        expect(editor.draft.name).toBe('CoPilot');
        expect(profile.character.tts_voice_settings?.[providerRef]['voice']).toBe('Pilot');
        await editor.save();
        expect(config.updatePluginCharacter).toHaveBeenCalledOnceWith('copilot', 'tower', {
            plugin_settings: { copilot: { read_commentary: true, name: 'Radio' } }, tts_voice_settings: { [providerRef]: { voice: 'Tower' }, other: { voice: 'Other' } },
        });
        expect(saved).toHaveBeenCalled();
    });

    it('leaves a cancelled avatar selection alone and keeps the draft on send failure', async () => {
        const { editor, config, dialog, saved } = setup();
        dialog.open.and.returnValue({ afterClosed: () => of(undefined) } as any);
        editor.chooseAvatar();
        expect(editor.changes).toEqual({});
        editor.setField('name', 'Tower');
        config.updatePluginCharacter.and.rejectWith(new Error('offline'));
        await editor.save();
        expect(saved).not.toHaveBeenCalled();
        expect(editor.draft.name).toBe('Tower');
        expect(editor.error).toBeTruthy();
    });

    it('displays the voice used by playback, including the provider default', () => {
        const {editor} = setup();
        editor.data.providerDefaults = {voice: 'Global'};
        expect(editor.getVoice('voice', 'Default')).toBe('Pilot');
        editor.draft.tts_voice_settings = {};
        expect(editor.getVoice('voice', 'Default')).toBe('Global');
        editor.setVoice('voice', '');
        expect(editor.getVoice('voice', 'Default')).toBe('');
        editor.draft.tts_voice_settings = {};
        expect(editor.getVoice('voice', 'Default')).toBe('Global');
    });

    it('edits a schema-less provider voice even without a legacy field', async () => {
        const {editor, config} = setup();
        await TestBed.configureTestingModule({
            imports: [PluginCharacterEditorComponent, NoopAnimationsModule],
            providers: [{provide: ConfigService, useValue: config}],
        }).compileComponents();
        const fixture = TestBed.createComponent(PluginCharacterEditorComponent);
        fixture.componentRef.setInput('data', editor.data);
        fixture.detectChanges();
        await fixture.whenStable();
        const fields = Array.from(fixture.nativeElement.querySelectorAll('mat-form-field')) as HTMLElement[];
        const input = fields.find(field => field.querySelector('mat-label')?.textContent === 'Voice')!.querySelector('input')!;
        expect(input.value).toBe('Pilot');
        input.value = 'New voice';
        input.dispatchEvent(new Event('input'));
        await fixture.componentInstance.save();
        expect(config.updatePluginCharacter).toHaveBeenCalledWith('copilot', 'tower', {
            tts_voice_settings: {[providerRef]: {voice: 'New voice'}, other: {voice: 'Other'}},
        });
    });

    it('replaces profiles on broadcast, clears on backend restart, and sends a plugin-only patch', async () => {
        const output$ = new Subject<BaseMessage>();
        const tauri = jasmine.createSpyObj<TauriService>('tauri', ['send_command'], { output$ });
        const config = new ConfigService(tauri);
        let visible: PluginCharacter[] = [];
        config.activePluginCharacters$.subscribe(profiles => visible = profiles);
        const { character, ...definition } = setup().profile;
        const row = { ...character, plugin_guid: 'copilot', plugin_character_id: 'tower' };
        const broadcast = { type: 'plugin_settings_configs', index: 0, timestamp: new Date().toISOString(),
            character_configs: [definition] };
        output$.next(broadcast);
        expect(visible).toEqual([]);
        output$.next({ ...broadcast, type: 'config', config: { characters: [row] } });
        expect(visible[0].character).toEqual(row);
        output$.next({ type: 'ready' } as BaseMessage);
        expect(visible).toEqual([]);
        const result = config.updatePluginCharacter('copilot', 'tower', { name: 'Tower' });
        const request = tauri.send_command.calls.mostRecent().args[0];
        output$.next({ ...broadcast, type: 'character_saved', request_id: request['request_id'], saved: true });
        await result;
        expect(tauri.send_command).toHaveBeenCalledWith(jasmine.objectContaining({
            type: 'change_character', operation: 'update', plugin_character_id: 'tower', plugin_guid: 'copilot', character: { name: 'Tower' },
        }));
    });

    it('shows the speaker before falling back to the plugin event or assistant role', () => {
        const message = { role: 'plugin', plugin_event_name: 'TowerNotice' } as ChatMessage;
        expect(chatSpeakerName(message)).toBe('TowerNotice');
        expect(chatSpeakerName({ ...message, display_name: 'Tower' })).toBe('Tower');
        expect(chatSpeakerName({ ...message, role: 'covas', display_name: 'Pilot' })).toBe('Pilot');
    });

    it('uses the plugin’s draft condition without deleting hidden voice settings', () => {
        const { editor, profile } = setup();
        expect(editor.showVoice).toBeTrue();
        editor.setVoice('voice', 'Tower');
        profile.voice_condition = { key: 'name', operator: 'eq', value: 'Tower' };
        expect(editor.showVoice).toBeFalse();
        editor.setSetting('name', 'Tower');
        expect(editor.showVoice).toBeTrue();
        expect(editor.getVoice('voice', '')).toBe('Tower');
        editor.data.hostSpeech = false;
        expect(editor.showVoice).toBeFalse();
    });
});
