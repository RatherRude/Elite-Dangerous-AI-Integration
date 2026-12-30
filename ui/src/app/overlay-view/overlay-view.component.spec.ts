import { ComponentFixture, TestBed } from '@angular/core/testing';
import { BehaviorSubject } from 'rxjs';
import { OverlayViewComponent } from './overlay-view.component';
import { TauriService } from '../services/tauri.service';
import { PngTuberService } from '../services/pngtuber.service';
import { ChatMessage, ChatService } from '../services/chat.service';
import { AvatarService } from '../services/avatar.service';
import { CharacterService } from '../services/character.service';
import { ConfigService } from '../services/config.service';
import { EventMessage, EventService } from '../services/event.service';
import { ProjectionsService, QuestsProjectionState } from '../services/projections.service';

describe('OverlayViewComponent', () => {
  let component: OverlayViewComponent;
  let fixture: ComponentFixture<OverlayViewComponent>;
  let actionSubject: BehaviorSubject<'idle' | 'listening' | 'thinking' | 'speaking' | 'acting'>;
  let chatMessageSubject: BehaviorSubject<ChatMessage | null>;
  let eventsSubject: BehaviorSubject<EventMessage[]>;
  let questsSubject: BehaviorSubject<QuestsProjectionState | null>;

  beforeEach(async () => {
    actionSubject = new BehaviorSubject<'idle' | 'listening' | 'thinking' | 'speaking' | 'acting'>('idle');
    chatMessageSubject = new BehaviorSubject<ChatMessage | null>(null);
    eventsSubject = new BehaviorSubject<EventMessage[]>([]);
    questsSubject = new BehaviorSubject<QuestsProjectionState | null>(null);

    await TestBed.configureTestingModule({
      imports: [OverlayViewComponent],
      providers: [
        { provide: TauriService, useValue: { send_command: jasmine.createSpy('send_command'), output$: new BehaviorSubject(null) } },
        {
          provide: PngTuberService,
          useValue: {
            runMode$: new BehaviorSubject('running').asObservable(),
            action$: actionSubject.asObservable(),
            chatPreview$: new BehaviorSubject<ChatMessage[]>([]).asObservable(),
          },
        },
        { provide: ChatService, useValue: { chatMessage$: chatMessageSubject.asObservable() } },
        {
          provide: AvatarService,
          useValue: {
            getAvatarWithMime: async (ref: string) => ({ url: ref, mimeType: 'image/png' }),
            isObjectUrl: () => false,
          },
        },
        {
          provide: CharacterService,
          useValue: {
            avatarUrl$: new BehaviorSubject<string | null>('assets/primary.png').asObservable(),
            avatarMime$: new BehaviorSubject<string | null>('image/png').asObservable(),
            getAvatarUrl: () => 'assets/primary.png',
            getAvatarMime: () => 'image/png',
          },
        },
        {
          provide: ConfigService,
          useValue: {
            config$: new BehaviorSubject<any>({ overlay_position: 'right', overlay_show_avatar: true, overlay_show_chat: true }).asObservable(),
            plugin_model_providers$: new BehaviorSubject([]).asObservable(),
            system$: new BehaviorSubject(null).asObservable(),
          },
        },
        { provide: EventService, useValue: { events$: eventsSubject.asObservable() } },
        {
          provide: ProjectionsService,
          useValue: {
            quests$: questsSubject.asObservable(),
            projections$: new BehaviorSubject<Record<string, any>>({}).asObservable(),
          },
        },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(OverlayViewComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('uses first caller avatar and stays visible in listening state during active call mode', async () => {
    expect(component.displayAction).toBe('idle');

    questsSubject.next({
      active_call: {
        quest_id: 'q1',
        actor_ids: ['vale', 'rook'],
        participants: [
          { id: 'vale', name: 'Inez Vale', avatar_url: 'assets/quests/vale.png' },
          { id: 'rook', name: 'Kit Rook', avatar_url: 'assets/quests/rook.png' },
        ],
        paused: false,
      },
    });
    await Promise.resolve();
    fixture.detectChanges();

    expect(component.isCallActive).toBeTrue();
    expect(component.displayAction).toBe('listening');
    expect((component as any).effectiveAvatarUrl()).toBe('assets/quests/vale.png');

    // Thinking and acting keep the first NPC avatar
    actionSubject.next('thinking');
    expect(component.displayAction).toBe('thinking');
    expect((component as any).effectiveAvatarUrl()).toBe('assets/quests/vale.png');

    // Second caller speaks temporarily, then completion returns to first caller without fading
    actionSubject.next('speaking');
    chatMessageSubject.next({
      type: 'chat',
      timestamp: '',
      index: 1,
      role: 'covas',
      message: 'Rook here.',
      avatar_url: 'assets/quests/rook.png',
    });
    await Promise.resolve();
    expect((component as any).effectiveAvatarUrl()).toBe('assets/quests/rook.png');

    eventsSubject.next([{ type: 'event', timestamp: '', index: 2, event: { kind: 'assistant_completed', content: '', timestamp: '', processed_at: 0 } }]);
    actionSubject.next('idle');
    fixture.detectChanges();

    expect(component.displayAction).toBe('listening');
    expect((component as any).effectiveAvatarUrl()).toBe('assets/quests/vale.png');

    // Pausing (muting) call returns to primary avatar and normal idle hiding
    questsSubject.next({
      active_call: {
        quest_id: 'q1',
        actor_ids: ['vale', 'rook'],
        participants: [
          { id: 'vale', name: 'Inez Vale', avatar_url: 'assets/quests/vale.png' },
        ],
        paused: true,
      },
    });
    await Promise.resolve();
    fixture.detectChanges();

    expect(component.isCallActive).toBeFalse();
    expect(component.displayAction).toBe('idle');
    expect((component as any).effectiveAvatarUrl()).toBe('assets/primary.png');
  });
});
