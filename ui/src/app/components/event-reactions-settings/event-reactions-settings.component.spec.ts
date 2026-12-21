import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of } from 'rxjs';
import { CharacterService } from '../../services/character.service';
import { ConfigService } from '../../services/config.service';
import { ConfirmationDialogService } from '../../services/confirmation-dialog.service';
import { EventReactionsSettingsComponent } from './event-reactions-settings.component';

describe('Multicrew reaction preview', () => {
    it('resolves an overlap in one save without changing hidden, standby or unrelated settings', async () => {
        const characters = [
            { name: 'Pilot', event_reactions: { Docked: 'on', Idle: 'on' } },
            { name: 'Nav', event_reactions: { Docked: 'on', Idle: 'off' } },
            { name: 'Engineer', event_reactions: { Docked: 'hidden', Idle: 'off' } },
            { name: 'Standby', event_reactions: { Docked: 'on', Idle: 'on' } },
        ];
        const changeConfig = jasmine.createSpy().and.resolveTo();
        const config$ = of({ characters, multicrew_enabled: true, active_character_index: 0, active_characters: [0, 1, 2] });
        await TestBed.configureTestingModule({
            imports: [EventReactionsSettingsComponent, NoopAnimationsModule],
            providers: [
                { provide: ConfigService, useValue: { config$, changeConfig } },
                { provide: CharacterService, useValue: {} },
                { provide: MatSnackBar, useValue: {} },
                { provide: ConfirmationDialogService, useValue: {} },
            ],
        }).compileComponents();
        const fixture = TestBed.createComponent(EventReactionsSettingsComponent);
        fixture.detectChanges();
        const root = fixture.nativeElement;
        expect(root.querySelector('[role=status]').textContent).toContain('1 event has');
        root.querySelector('.crew-summary button').click();
        fixture.detectChanges();
        expect(root.querySelectorAll('.crew-event').length).toBe(1);
        expect(root.querySelector('.crew-event').textContent).toContain('2 reacting');
        const click = (selector: string, index = 0) => {
            document.querySelectorAll<HTMLElement>(selector)[index].click();
            fixture.detectChanges();
        };
        const groups = '.crew-counts button';
        const members = '.crew-assignment input';
        const cancel = () => {
            document.querySelector(members)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
            fixture.detectChanges();
            expect(document.querySelector('.crew-assignment')).toBeNull();
        };
        click(groups, 2);
        click(members, 0);
        click(members, 1);
        expect(root.querySelector('.crew-event').textContent).toContain('3 hidden');
        cancel();
        click(groups, 0);
        click(members, 2);
        expect(root.querySelector('.crew-event').textContent).toContain('3 reacting');
        cancel();
        click(groups, 1);
        click(members, 0);
        click(members, 2);
        expect(root.querySelector('.crew-event').textContent).toContain('2 not reacting');
        click(members, 2);
        expect(changeConfig).not.toHaveBeenCalled();
        const backdrops = document.querySelectorAll<HTMLElement>('.cdk-overlay-backdrop');
        backdrops[backdrops.length - 1].click();
        await fixture.whenStable();
        fixture.detectChanges();
        expect(document.querySelector('.crew-assignment')).toBeNull();
        expect(changeConfig).toHaveBeenCalledOnceWith({ characters: [
            { name: 'Pilot', event_reactions: { Docked: 'off', Idle: 'on' } },
            ...characters.slice(1),
        ] });
        expect(root.textContent).toContain('All overlaps resolved');
    });
});
