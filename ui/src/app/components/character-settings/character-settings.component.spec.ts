import { ComponentFixture, TestBed } from "@angular/core/testing";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { MatDialog } from "@angular/material/dialog";
import { MatSnackBar } from "@angular/material/snack-bar";
import { BehaviorSubject, of } from "rxjs";
import { AvatarService } from "../../services/avatar.service";
import { Character, CharacterService, ConfigWithCharacters } from "../../services/character.service";
import { ChatService } from "../../services/chat.service";
import { ConfigService } from "../../services/config.service";
import { ConfirmationDialogService } from "../../services/confirmation-dialog.service";
import { CharacterSettingsComponent } from "./character-settings.component";

describe("CharacterSettingsComponent crew overview", () => {
    let fixture: ComponentFixture<CharacterSettingsComponent>;
    let component: CharacterSettingsComponent;
    let config$: BehaviorSubject<ConfigWithCharacters>;
    let characterService: { setActiveCharacter: jasmine.Spy; updateCharacter: jasmine.Spy };
    const primary = {
        name: "COVAS", avatar: "assets/cn_avatar_default.png", personality_preset: "default",
        personality_character_inspiration: "Primary ship voice.", personality_verbosity: 25,
        event_reactions: {},
    } as Character;
    const support = {
        name: "Nyx", avatar: "assets/nyx.svg", personality_preset: "default",
        personality_character_inspiration: "Support crew specialist.", personality_verbosity: 75,
        event_reactions: {},
    } as Character;
    const custom = {
        name: "Orion", avatar: "assets/orion.svg", personality_preset: "custom",
        character: "Custom navigator personality.", event_reactions: {},
    } as Character;

    beforeEach(async () => {
        config$ = new BehaviorSubject({
            characters: [primary, support, custom], multicrew_enabled: true, active_character_index: 0, active_characters: [0, 1, 2],
        } as ConfigWithCharacters);
        characterService = {
            setActiveCharacter: jasmine.createSpy("setActiveCharacter").and.resolveTo(),
            updateCharacter: jasmine.createSpy("updateCharacter").and.resolveTo(),
        };
        await TestBed.configureTestingModule({
            imports: [CharacterSettingsComponent, NoopAnimationsModule],
            providers: [
                { provide: ConfigService, useValue: {
                    config$, plugin_model_providers$: of([]), activePluginCharacters$: of([]), changeConfig: jasmine.createSpy("changeConfig").and.resolveTo(),
                } },
                { provide: CharacterService, useValue: {
                    ...characterService, character$: of(primary),
                    avatarUrl$: of("assets/cn_avatar_default.png"), avatarMime$: of("image/png"),
                    getAvatarMime: () => "image/png", getAvatarUrl: () => "assets/cn_avatar_default.png",
                    getCurrentCharacter: () => primary,
                } },
                { provide: AvatarService, useValue: {
                    getAvatarWithMime: async () => null, isObjectUrl: () => false,
                } },
                { provide: MatSnackBar, useValue: { open: jasmine.createSpy("open") } },
                { provide: MatDialog, useValue: { open: jasmine.createSpy("open") } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: ChatService, useValue: {} },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(CharacterSettingsComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
    });

    it("shows every active portrait instead of duplicating the primary avatar", () => {
        expect(fixture.nativeElement.querySelectorAll("button.crew-portrait").length).toBe(3);
        expect(fixture.nativeElement.querySelector(".character-selector mat-select")).toBeNull();
        expect(fixture.nativeElement.querySelector(".character-avatar-preview")).toBeNull();
        expect(fixture.nativeElement.querySelector(".character-content").textContent).toContain("Primary ship voice.");
    });

    it("shows the hovered personality and traits, then restores primary info on leave", () => {
        const portrait = fixture.nativeElement.querySelectorAll("button.crew-portrait")[1];
        portrait.parentElement.dispatchEvent(new MouseEvent("mouseenter"));
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".character-content").textContent).toContain("Support crew specialist.");
        expect(fixture.nativeElement.querySelector(".character-traits .trait-value").textContent).toContain("75%");
        expect(component.activeCharacter).toBe(primary);
        expect(characterService.setActiveCharacter).not.toHaveBeenCalled();
        portrait.parentElement.dispatchEvent(new MouseEvent("mouseleave"));
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".character-content").textContent).toContain("Primary ship voice.");
    });

    it("shows custom prompt info without personality traits on keyboard focus", () => {
        const portrait = fixture.nativeElement.querySelectorAll("button.crew-portrait")[2];
        portrait.dispatchEvent(new FocusEvent("focus"));
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector(".character-content").textContent).toContain("Custom navigator personality.");
        expect(fixture.nativeElement.querySelector(".character-traits")).toBeNull();
        portrait.dispatchEvent(new FocusEvent("blur"));
        fixture.detectChanges();
        expect(component.overviewCharacter).toBe(primary);
    });

    for (const active of [[], [0]]) {
        it(`keeps the original overview with ${active.length} active entries`, () => {
            config$.next({ ...config$.value, active_characters: active });
            fixture.detectChanges();
            expect(fixture.nativeElement.querySelectorAll("button.crew-portrait").length).toBe(0);
            expect(fixture.nativeElement.querySelector(".character-avatar-preview")).not.toBeNull();
            expect(fixture.nativeElement.querySelector(".character-selector mat-select")).not.toBeNull();
            expect(fixture.nativeElement.querySelector(".character-content").textContent).toContain("Primary ship voice.");
        });
    }

    for (const active of [[0], [0, 1, 2]]) {
        it(`shows only roster management and Clear Conversation while modifying ${active.length} active characters`, () => {
            config$.next({ ...config$.value, active_characters: active });
            fixture.detectChanges();
            fixture.nativeElement.querySelector(".manage-characters").click();
            fixture.detectChanges();
            expect(component.modifyingCrewRoster).toBeTrue();
            expect(fixture.nativeElement.querySelector("#standby-roster")).not.toBeNull();
            expect(fixture.nativeElement.querySelectorAll(".crew-portrait-shell button.crew-portrait").length).toBe(active.length);
            expect(fixture.nativeElement.querySelector(".character-selector mat-select")).toBeNull();
            expect(fixture.nativeElement.querySelector(".character-display")).toBeNull();
            expect(fixture.nativeElement.querySelector(".character-buttons")).toBeNull();
            expect(fixture.nativeElement.querySelector("#character-creation")).toBeNull();
            expect(fixture.nativeElement.querySelector(".clear_history button").textContent).toContain("Clear Conversation");

            fixture.nativeElement.querySelector(".crew-header > button").click();
            fixture.detectChanges();
            expect(component.modifyingCrewRoster).toBeFalse();
            expect(fixture.nativeElement.querySelector("#standby-roster")).toBeNull();
            expect(fixture.nativeElement.querySelector(".character-display")).not.toBeNull();
            expect(fixture.nativeElement.querySelector(".character-buttons")).not.toBeNull();
            expect(Boolean(fixture.nativeElement.querySelector(".character-selector mat-select"))).toBe(active.length < 2);
        });
    }

    it("falls back to primary info if the previewed member leaves the roster", () => {
        component.hoveredCharacterIndex = 1;
        config$.next({ ...config$.value, active_characters: [0, 2] });
        fixture.detectChanges();
        expect(component.overviewCharacter).toBe(primary);
    });

    it("keeps other content hidden when the roster shrinks to one during management", () => {
        fixture.nativeElement.querySelector(".manage-characters").click();
        fixture.detectChanges();
        config$.next({ ...config$.value, active_characters: [0] });
        fixture.detectChanges();
        expect(component.modifyingCrewRoster).toBeTrue();
        expect(fixture.nativeElement.querySelector("#standby-roster")).not.toBeNull();
        expect(fixture.nativeElement.querySelector(".character-selector mat-select")).toBeNull();
        expect(fixture.nativeElement.querySelector(".character-display")).toBeNull();
        expect(fixture.nativeElement.querySelector(".character-buttons")).toBeNull();
        expect(fixture.nativeElement.querySelector(".clear_history button")).not.toBeNull();
    });

    for (const index of [1, 2]) {
        it(`opens and saves the pencil editor for character ${index} without changing the primary`, async () => {
            config$.next({ ...config$.value, active_characters: [0, 1] });
            fixture.detectChanges();
            fixture.nativeElement.querySelector(".manage-characters").click();
            fixture.detectChanges();
            fixture.nativeElement.querySelectorAll(".crew-edit-button")[index].click();
            fixture.detectChanges();
            expect(component.editMode).toBeTrue();
            expect(component.editCharacterIndex).toBe(index);
            expect(component.activeCharacter?.name).toBe(index === 1 ? "Nyx" : "Orion");
            expect(fixture.nativeElement.querySelector("#character-creation")).not.toBeNull();
            expect(characterService.setActiveCharacter).not.toHaveBeenCalled();

            await component.setCharacterProperty("color", "#e91e63");
            expect(characterService.updateCharacter).toHaveBeenCalledWith(index, jasmine.objectContaining({ color: "#e91e63" }));
            expect(primary.color).toBeUndefined();
            component.saveCharacters();
            fixture.detectChanges();
            expect(component.activeCharacter).toBe(primary);
            expect(component.editCharacterIndex).toBeNull();
            expect(component.modifyingCrewRoster).toBeTrue();
            expect(fixture.nativeElement.querySelector("#standby-roster")).not.toBeNull();
            expect(fixture.nativeElement.querySelector(".character-display")).toBeNull();
            expect(config$.value.active_character_index).toBe(0);
        });
    }

    it("restores the edited support character on Cancel and returns to roster management", async () => {
        fixture.nativeElement.querySelector(".manage-characters").click();
        fixture.detectChanges();
        fixture.nativeElement.querySelectorAll(".crew-edit-button")[1].click();
        await component.setCharacterProperty("tts_voice_settings", {
            "plugin:voice-plugin:tts": { voice: "new-voice" },
        });
        component.cancelEditMode();
        fixture.detectChanges();
        expect(characterService.updateCharacter.calls.mostRecent().args).toEqual([1, support]);
        expect(component.activeCharacter).toBe(primary);
        expect(component.modifyingCrewRoster).toBeTrue();
        expect(characterService.setActiveCharacter).not.toHaveBeenCalled();
    });

    it('shows the regular character voice effects even without a TTS provider', () => {
        config$.next({ ...config$.value, active_character_index: 1, active_characters: [1], tts_provider: 'none' });
        fixture.detectChanges();
        fixture.nativeElement.querySelector('.character-buttons button').click();
        fixture.detectChanges();
        const effects = fixture.nativeElement.querySelector('#character-creation .voice-effects-section');
        expect(effects.getBoundingClientRect().height).toBeGreaterThan(0);
        expect(getComputedStyle(effects).visibility).toBe('visible');
        expect(effects.closest('.mat-expansion-panel').classList.contains('mat-expanded')).toBeTrue();
        expect(effects.querySelectorAll('mat-select')).toHaveSize(6);
        expect(effects.querySelectorAll('mat-slide-toggle')).toHaveSize(3);
        fixture.nativeElement.querySelector('.character-buttons button').click();
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector('#character-creation')).toBeNull();
    });

    it("updates the edited character's provider voice settings rather than the primary", async () => {
        component.pluginTTSProviders = [{ plugin_guid: "voice-plugin", id: "tts", kind: "tts" } as any];
        config$.next({ ...config$.value, tts_provider: "plugin:voice-plugin:tts" });
        component.editCharacter(undefined, 1);
        fixture.detectChanges();
        const voice = fixture.nativeElement.querySelector('.provider-voice-settings input');
        voice.value = 'sample';
        voice.dispatchEvent(new Event('input'));
        expect(characterService.updateCharacter).toHaveBeenCalledWith(1, jasmine.objectContaining({
            tts_voice_settings: { "plugin:voice-plugin:tts": { voice: "sample" } },
        }));
        expect(primary.tts_voice_settings).toBeUndefined();
    });

    it("loads the edited character's avatar without using the primary avatar", async () => {
        const avatars = TestBed.inject(AvatarService);
        const load = spyOn(avatars, "getAvatarWithMime").and.resolveTo({
            url: "assets/cn_avatar_default.svg", mimeType: "image/svg+xml",
        });
        component.editCharacter(undefined, 1);
        fixture.detectChanges();
        await new Promise(resolve => setTimeout(resolve, 0));
        fixture.detectChanges();
        expect(load).toHaveBeenCalledWith(support.avatar!);
        expect(fixture.nativeElement.querySelector(".avatar-full-image").getAttribute("src")).toBe("assets/cn_avatar_default.svg");
        component.saveCharacters();
        expect(component.getAvatarUrl()).toBe("assets/cn_avatar_default.png");
    });

    it("updates the edited character's generated prompt and follows config updates for that character", async () => {
        component.editCharacter(undefined, 1);
        await component.setCharacterPropertyAndUpdatePrompt("name", "Updated Nyx");
        expect(characterService.updateCharacter).toHaveBeenCalledWith(1, jasmine.objectContaining({
            name: "Updated Nyx", character: jasmine.stringContaining("Your name is Updated Nyx."),
        }));
        const updatedSupport = { ...support, name: "Updated Nyx", color: "#e91e63" };
        config$.next({ ...config$.value, characters: [primary, updatedSupport, custom] });
        expect(component.activeCharacter).toBe(updatedSupport);
        expect(component.selectedCharacterIndex).toBe(0);
        expect(characterService.setActiveCharacter).not.toHaveBeenCalled();
    });
});
