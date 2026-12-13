import { Subject } from 'rxjs';
import { chatSpeakerName, ChatMessage } from '../../services/chat.service';
import { ConfigService, PluginCharacter } from '../../services/config.service';
import { BaseMessage, TauriService } from '../../services/tauri.service';
import { PluginCharacterDraft } from './plugin-character-draft';

describe('Plugin character editing', () => {
    function setup() {
        const profile: PluginCharacter = {
            plugin_guid: 'copilot', plugin_character_id: 'tower', active: true, default_avatar: 'copilot.svg', settings_config: [],
            character: { name: 'CoPilot', avatar: '', plugin_settings: { copilot: { read_commentary: false } } },
        };
        const config = jasmine.createSpyObj<ConfigService>('config', ['updatePluginCharacter']);
        return { editor: new PluginCharacterDraft(profile), config, profile };
    }

    it('keeps plugin fields separate from host fields and commits only changed values', async () => {
        const { editor, config, profile } = setup();
        editor.setSetting('read_commentary', true);
        editor.setSetting('name', 'Radio');
        expect(editor.draft.name).toBe('CoPilot');
        expect(profile.character.plugin_settings?.['copilot']['read_commentary']).toBeFalse();
        expect(await editor.save(config)).toBeTrue();
        expect(config.updatePluginCharacter).toHaveBeenCalledOnceWith('copilot', 'tower', {
            plugin_settings: { copilot: { read_commentary: true, name: 'Radio' } },
        });
    });

    it('keeps the draft on save failure and allows a retry', async () => {
        const { editor, config } = setup();
        editor.setField('name', 'Tower');
        config.updatePluginCharacter.and.rejectWith(new Error('offline'));
        expect(await editor.save(config)).toBeFalse();
        expect(editor.draft.name).toBe('Tower');
        expect(editor.error).toBeTruthy();
        config.updatePluginCharacter.and.resolveTo();
        expect(await editor.save(config)).toBeTrue();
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
});
