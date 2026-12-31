import { TestbedHarnessEnvironment } from "@angular/cdk/testing/testbed";
import { ComponentFixture, TestBed } from "@angular/core/testing";
import { MatButtonHarness } from "@angular/material/button/testing";
import { MatDialogModule } from "@angular/material/dialog";
import { MatSelectHarness } from "@angular/material/select/testing";
import { MatSnackBar } from "@angular/material/snack-bar";
import { NoopAnimationsModule } from "@angular/platform-browser/animations";
import { TranslateModule } from "@ngx-translate/core";
import { BehaviorSubject, EMPTY, of } from "rxjs";
import { ConfigService } from "../../services/config.service";
import type { SelectSetting } from "../../services/plugin-settings";
import { QuestAction, QuestActor, QuestCatalog, QuestDefinition, QuestsService } from "../../services/quests.service";
import { QuestsSettingsComponent } from "./quests-settings.component";

describe("Quest Editor library", () => {
    let catalog: BehaviorSubject<QuestCatalog | null>;
    let fixture: ComponentFixture<QuestsSettingsComponent>;
    let save: jasmine.Spy;
    let notify: jasmine.Spy;
    const providerRef = "plugin:test:tts";
    const config = { tts_provider: providerRef, plugin_settings: { test: { voice: "global" } } };

    beforeEach(async () => {
        catalog = new BehaviorSubject<QuestCatalog | null>(null);
        save = jasmine.createSpy("saveCatalog");
        await TestBed.configureTestingModule({
            imports: [QuestsSettingsComponent, MatDialogModule, NoopAnimationsModule, TranslateModule.forRoot()],
            providers: [
                {
                    provide: ConfigService,
                    useValue: {
                        config$: of(config),
                        getCurrentConfig: () => config,
                        plugin_model_providers$: of([{
                            kind: "tts", id: "tts", plugin_guid: "test", label: "Test TTS",
                            voice_settings_config: [{
                                key: "voice", label: "Voice", fields: [{
                                    key: "voice", label: "Voice", type: "select", default_value: "default",
                                    multi_select: false,
                                    select_options: ["default", "global", "legacy", "quiet", "bright"].map(value => ({
                                        key: value, label: value[0].toUpperCase() + value.slice(1), value, disabled: false,
                                    })),
                                } as SelectSetting],
                            }],
                        }]),
                    },
                },
                {
                    provide: QuestsService,
                    useValue: {
                        catalog$: catalog,
                        loadError$: EMPTY,
                        catalogPath$: EMPTY,
                        loadPending$: EMPTY,
                        lastLoadedAt$: EMPTY,
                        saveResult$: EMPTY,
                        orphans: [],
                        disabled: new Set(),
                        pendingActivation: new Map(),
                        activation: new Map(),
                        loadCatalog: jasmine.createSpy("loadCatalog"),
                        saveCatalog: save,
                    },
                },
            ],
        }).compileComponents();
        fixture = TestBed.createComponent(QuestsSettingsComponent);
        notify = spyOn(fixture.debugElement.injector.get(MatSnackBar), "open");
        fixture.detectChanges();
    });

    it("renders the library sections and lets the user collapse and reopen the chain", () => {
        const first: QuestDefinition = {
            id: "first", title: "First quest", description: "",
            stages: [{
                id: "start", description: "", instructions: "",
                plan: [{ conditions: [], actions: [{ action: "set_active", quest_id: "second" }] }],
            }],
        };
        const independent: QuestDefinition = {
            id: "independent", title: "Independent quest", description: "",
            stages: [{
                id: "start", description: "", instructions: "",
                plan: [{ conditions: [], actions: [{ action: "npc_message", actor_id: "pilot", transcription: "Hello." }] }],
            }],
        };
        catalog.next({
            version: "1",
            quests: [
                first,
                { id: "second", title: "Second quest", description: "", stages: [] },
                independent,
                { id: "solo", title: "Solo quest", description: "", stages: [] },
            ],
            actors: [
                { id: "pilot", name: "Independent pilot", name_color: "", voice: "", avatar_url: "", prompt: "" },
                { id: "unused", name: "Unused NPC", name_color: "", voice: "", avatar_url: "", prompt: "" },
            ],
        });
        fixture.detectChanges();

        const library = fixture.nativeElement.querySelector(".library") as HTMLElement;
        const sections = Array.from(library.querySelectorAll<HTMLDetailsElement>(".library-section"));
        expect(sections.map(section => section.querySelector("h3 > span")?.firstChild?.textContent?.trim()))
            .toEqual(["First quest", "Independent quest", "Solo quest", "Unassigned actors"]);
        expect(sections[0].textContent).toContain("Second quest");
        expect(sections[1].querySelector(".actor")?.textContent).toContain("Independent pilot");
        expect(sections[2].querySelector(".actor")).toBeNull();
        expect(sections[3].textContent).toContain("Unused NPC");
        const chain = sections[0];
        const summary = chain.querySelector("summary")!;
        expect(chain.open).toBeTrue();
        summary.click();
        expect(chain.open).toBeFalse();
        fixture.componentInstance.refreshLibrary();
        fixture.detectChanges();
        expect(chain.isConnected).toBeTrue();
        expect(chain.open).toBeFalse();
        summary.click();
        expect(chain.open).toBeTrue();
    });

    it("opens the choice with missing NPC dialogue and saves after dialogue is entered", () => {
        const action: QuestAction = { action: "npc_message", actor_id: "pilot" };
        const step = { conditions: [], actions: [action] };
        const quest: QuestDefinition = {
            id: "rescue", title: "Rescue", description: "",
            stages: [{ id: "distress_call", description: "Distress call", instructions: "", plan: [step] }],
        };
        catalog.next({ version: "1", quests: [quest] });
        const editor = fixture.componentInstance;

        editor.saveCatalog();
        expect(save).not.toHaveBeenCalled();
        expect(editor.loadError).toContain("Enter dialogue for the NPC message in “Rescue” → “Distress call”");
        expect(editor.selectedStageId).toBe("distress_call");
        expect(editor.expandedChoices.has(step)).toBeTrue();

        action.transcription = "I need help.";
        editor.saveCatalog();
        expect(save).toHaveBeenCalledWith(catalog.value, []);
    });

    it("opens the chain voice dialog with existing voices and applies only confirmed changes", async () => {
        const pilot: QuestActor = {
            id: "pilot", name: "Pilot", name_color: "", voice: "legacy", avatar_url: "", prompt: "",
            tts_voice_settings: { [providerRef]: { instructions: "Speak softly" }, "plugin:other:tts": { voice: "other" } },
        };
        const dispatcher = { ...pilot, id: "dispatcher", name: "Dispatcher", voice: "", tts_voice_settings: undefined };
        const outside = { ...dispatcher, id: "outside", name: "Outside the quest" };
        catalog.next({
            version: "1",
            actors: [pilot, dispatcher, outside],
            quests: [{
                id: "rescue", title: "Rescue", description: "",
                stages: [{
                    id: "call", description: "", instructions: "",
                    plan: [{
                        conditions: [],
                        actions: [pilot, dispatcher].map(actor => ({
                            action: "npc_message", actor_id: actor.id, transcription: "Hello.",
                        })),
                    }],
                }],
            }],
        });
        fixture.detectChanges();

        const libraryVoices = () => Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll(".actor-voice"),
            label => label.textContent?.replace("·", "").trim(),
        );
        expect(libraryVoices()).toEqual(["Legacy", "Global"]);

        const overlay = TestbedHarnessEnvironment.documentRootLoader(fixture);
        const launch = fixture.nativeElement.querySelector('[aria-label="Set up quest character voices"]') as HTMLButtonElement;
        launch.click();
        let dialog = await overlay.getChildLoader("mat-dialog-container");
        let selects = await dialog.getAllHarnesses(MatSelectHarness);
        expect(await Promise.all(selects.map(select => select.getValueText()))).toEqual(["Legacy", "Global"]);
        await selects[0].clickOptions({ text: "Quiet" });
        await (await dialog.getHarness(MatButtonHarness.with({ text: "Cancel" }))).click();
        expect(pilot.tts_voice_settings?.[providerRef]["voice"]).toBeUndefined();
        expect(libraryVoices()).toEqual(["Legacy", "Global"]);

        launch.click();
        dialog = await overlay.getChildLoader("mat-dialog-container");
        selects = await dialog.getAllHarnesses(MatSelectHarness);
        await selects[0].clickOptions({ text: "Quiet" });
        await selects[1].clickOptions({ text: "Bright" });
        await (await dialog.getHarness(MatButtonHarness.with({ text: "Apply" }))).click();
        expect(libraryVoices()).toEqual(["Quiet", "Bright"]);
        expect(pilot.tts_voice_settings).toEqual({
            [providerRef]: { instructions: "Speak softly", voice: "quiet" },
            "plugin:other:tts": { voice: "other" },
        });
        expect((catalog.value?.actors?.[1])?.tts_voice_settings).toEqual({ [providerRef]: { voice: "bright" } });
        expect(outside.tts_voice_settings).toBeUndefined();
        expect(save).not.toHaveBeenCalled();
    });

    it("lets users delete an unused NPC but protects an NPC referenced by a fallback action", () => {
        const actor = { id: "pilot", name: "Pilot", name_color: "", voice: "", avatar_url: "", prompt: "" };
        const unused = { ...actor, id: "unused" };
        catalog.next({
            version: "1",
            actors: [actor, unused],
            quests: [{
                id: "rescue", title: "Rescue", description: "", stages: [],
                fallback_stage: {
                    description: "", instructions: "",
                    plan: [{
                        conditions: [],
                        actions: [{ action: "set_actor_conversation", actor_id: actor.id, active: true }],
                    }],
                },
            }],
        });
        const editor = fixture.componentInstance;
        editor.removeActor(actor);
        expect(notify).toHaveBeenCalledWith(jasmine.stringMatching("Rescue"), "Dismiss");
        expect(catalog.value?.actors).toEqual([actor, unused]);

        editor.removeActor(unused);
        expect(catalog.value?.actors).toEqual([actor]);
    });
});
