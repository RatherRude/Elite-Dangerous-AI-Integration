import { Subject } from 'rxjs';
import { ConfigService } from './config.service';
import { TauriService } from './tauri.service';

describe('Plugin option search transport', () => {
    it('subscribes before sending and correlates concurrent responses', async () => {
        const output$ = new Subject<any>();
        const commands: any[] = [];
        const send_command = jasmine.createSpy().and.callFake(async (command: any) => {
            commands.push(command);
        });
        const service = new ConfigService({ output$, send_command } as unknown as TauriService);
        const first = service.searchPluginOptions('plugin', 'models', 'first');
        const second = service.searchPluginOptions('plugin', 'models', 'second');
        output$.next({ type: 'plugin_search_results', request_id: 'unrelated', options: [] });
        output$.next({ type: 'plugin_search_results', request_id: commands[1].request_id, options: ['second'] });
        output$.next({ type: 'plugin_search_results', request_id: commands[0].request_id, options: ['first'] });
        expect(await second).toEqual(['second'] as any);
        expect(await first).toEqual(['first'] as any);
        expect(commands[0].plugin_guid).toBe('plugin');
        output$.complete();
    });

    it('handles immediate replies and backend errors', async () => {
        const output$ = new Subject<any>();
        const send_command = jasmine.createSpy().and.callFake(async (command: any) => {
            output$.next({ type: 'plugin_search_results', request_id: command.request_id, options: [], error: 'Search failed' });
        });
        const service = new ConfigService({ output$, send_command } as unknown as TauriService);
        await expectAsync(service.searchPluginOptions('plugin', 'models', '')).toBeRejectedWithError('Search failed');
        output$.complete();
    });
});
