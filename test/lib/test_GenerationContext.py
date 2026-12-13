from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import sys
from unittest.mock import MagicMock

ROOT_DIR = Path(__file__).resolve().parents[2]
for path in (ROOT_DIR, ROOT_DIR / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from src.lib.CharacterManager import CharacterManager
from src.lib.Event import ConversationEvent, GameEvent, MemoryEvent, PluginEvent, QuestEvent, ToolEvent
from src.lib.GenerationContext import CharacterPrompt, LLMRequest, ToolDefinition
from src.lib.PromptGenerator import PromptGenerator
from src.lib.projections.current_status import CurrentStatusState
from src.lib.projections.location import LocationState


TIMESTAMP = "2026-01-01T12:00:00+00:00"


def test_replay_generation_request_without_live_services():
    systems = MagicMock()
    system_info = {"name": "Sol", "information": {"population": 100}}
    systems.get_system_info.return_value = system_info
    systems.get_stations.return_value = []
    systems.get_bodies.return_value = []
    quests = MagicMock()
    quest_state = {"quest_id": "mission", "stage_id": "start", "active": True, "version": "1"}
    quests.get_all.return_value = [quest_state]
    generator = PromptGenerator("Alex", "Help {commander_name}.", [], systems, quest_db=quests)
    quest_catalog = {
        "mission": {"title": "Test Quest", "stages": [{"id": "start", "description": "First task"}]},
    }
    generator._load_quest_catalog = MagicMock(return_value=quest_catalog)

    event_callback = MagicMock(
        side_effect=lambda event: event.plugin_event_content["message"] if isinstance(event, PluginEvent) else None,
    )
    status_value = {"Source": "plugin snapshot"}
    status_callback = MagicMock(return_value=[("Plugin status", status_value)])
    generator.register_prompt_event_handler(event_callback)
    generator.register_status_generator(status_callback)

    plugin_event = PluginEvent(
        plugin_event_name="Bridge",
        plugin_event_content={"message": "Bridge report"},
        timestamp=TIMESTAMP,
    )
    earlier_npc = QuestEvent(
        content={"action": "npc_message", "actor_name": "Prior crewmate", "transcription": "Welcome aboard."},
        timestamp=TIMESTAMP,
    )
    tool = ToolEvent(
        request=[{"id": "call-1", "type": "function", "function": {"name": "find", "arguments": '{"system":"Sol"}'}}],
        results=[{"tool_call_id": "call-1", "role": "tool", "content": "Found Sol"}],
        timestamp=TIMESTAMP,
    )
    user = ConversationEvent(kind="user", content="What's next?", timestamp=TIMESTAMP)
    memory = MemoryEvent(
        content="Earlier adventure",
        metadata={"time_until": datetime.fromisoformat(TIMESTAMP).timestamp()},
        embedding=[0.2],
        timestamp=TIMESTAMP,
    )
    states = {"CurrentStatus": CurrentStatusState(), "Location": LocationState(StarSystem="Sol")}
    tools = (ToolDefinition(name="find", description="Find a system", parameters={"type": "object"}),)
    events = [plugin_event, earlier_npc, tool, user]
    old_prompt, _ = generator.generate_prompt(events, states, [user], [memory])
    old_prompt = deepcopy(old_prompt)
    event_callback.reset_mock()
    status_callback.reset_mock()
    quests.reset_mock()
    systems.reset_mock()

    request = generator.context_assembler().prepare_request(
        events,
        states,
        [user],
        [memory],
        generation_id="generation-7",
        event_revision=23,
        characters=(
            CharacterPrompt(name="Current pilot", prompt="Help {commander_name}."),
            CharacterPrompt(name="Current navigator", prompt="Plot routes."),
        ),
        tools=tools,
        tool_choice="auto",
    )
    assert request.generation_id == "generation-7"
    assert request.event_revision == 23
    assert request.pending_event_ids == (request.events[-1].id,)
    assert request.events[1].character_name == "Prior crewmate"
    assert request.events[2].tool_calls[0].call_id == request.events[2].tool_results[0].call_id == "call-1"
    assert request.events[2].tool_calls[0].arguments == {"system": "Sol"}
    assert request.characters[1].name == "Current navigator"
    assert request.tools[0].name == "find"
    assert request.tool_choice == "auto"
    assert request.systems[0].information == system_info
    assert event_callback.call_count == len(events)
    status_callback.assert_called_once()
    quests.get_all.assert_called_once()
    systems.get_system_info.assert_called_once_with("Sol", async_fetch=True)

    payload = request.model_dump_json()
    plugin_event.plugin_event_content["message"] = "Changed event"
    quest_catalog["mission"]["title"] = "Another quest"
    quest_state["stage_id"] = "finish"
    system_info["name"] = "Different system"
    states["Location"].StarSystem = "Sirius"
    status_value["Source"] = "Changed status"
    memory.content = "Different memory"
    tool.results[0]["content"] = "Changed tool result"
    tools[0].parameters["type"] = "string"
    assert request.model_dump_json() == payload

    restored = LLMRequest.model_validate_json(payload)
    messages, stats = PromptGenerator.format_request(restored)
    assert [(event.id, event.kind) for event in restored.events] == [
        ("event-0", "plugin"), ("event-1", "quest"), ("event-2", "tool"), ("event-3", "user"),
    ]
    assert stats.conversation_chars > 0
    assert stats.status_chars > 0
    assert stats.memory_chars > 0
    # Wall-clock formatting may cross a minute between live and captured rendering.
    def without_clock(prompt):
        return [
            {**message, "content": "\n".join(
                line for line in message["content"].split("\n") if not line.startswith(("player_time:", "elite_time:"))
            )} if "content" in message else message
            for message in prompt
        ]

    assert without_clock(old_prompt) == without_clock(messages)
    assert PromptGenerator.format_request(restored) == (messages, stats)
    assert restored.model_dump_json() == payload
    assert event_callback.call_count == len(events)
    status_callback.assert_called_once()
    quests.get_all.assert_called_once()


def test_request_adds_pending_event_outside_history_window():
    generator = PromptGenerator("Alex", "Help.", ["FSDJump"], MagicMock(), quest_db=MagicMock())
    states = {"CurrentStatus": CurrentStatusState()}
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
    pending = GameEvent(
        content={"event": "FSDJump", "timestamp": timestamp, "StarSystem": "Sol", "JumpDist": 10},
        historic=False,
        processed_at=1,
    )
    recent = ConversationEvent(kind="user", content="Recent", timestamp=timestamp, processed_at=2)
    request = generator.context_assembler().prepare_request([recent], states, [pending, recent], [])

    assert [event.kind for event in request.events] == ["game", "user"]
    assert request.pending_event_ids == tuple(event.id for event in request.events)
    assert request.events[0].timestamp == timestamp
    assert request.events[0].content["StarSystem"] == "Sol"


def test_capture_tracks_active_crew_and_replays_plugin_dialogue_once():
    config = {
        "characters": [
            {"name": "Pilot", "character": "Fly."},
            {"name": "Nav", "character": "Plot."},
            {"name": "Tower", "plugin_guid": "traffic"},
        ],
        "active_character_index": 0,
        "active_characters": [1, 2],
    }
    generator = PromptGenerator("Alex", CharacterManager(config), [], MagicMock(), quest_db=MagicMock())
    assembler = generator.context_assembler()
    callback = MagicMock(return_value=None)
    generator.register_prompt_event_handler(callback)
    model = ConversationEvent(kind="assistant", content="Ready", character_name="Pilot")
    line = ConversationEvent(
        kind="assistant", content="Pad clear.", character_name="Tower",
        plugin_guid="traffic", plugin_character_id="tower", plugin_event_name="Radio",
    )
    mirror = PluginEvent(
        plugin_event_name="Radio", plugin_event_content={"text": "Pad clear."},
        plugin_guid="traffic", plugin_character_id="tower", has_conversation_line=True,
    )
    states = {"CurrentStatus": CurrentStatusState()}
    request = assembler.prepare_request([model, line, mirror], states, [line], [])
    assert callback.call_count == 2
    config["characters"][0]["character"] = "Changed."
    config["active_characters"] = []
    following = assembler.prepare_request([], states, [], [])
    assert following.characters == (CharacterPrompt(name="Pilot", prompt="Changed."),)

    restored = LLMRequest.model_validate_json(request.model_dump_json())
    assert restored.characters == (CharacterPrompt(name="Pilot", prompt="Fly."), CharacterPrompt(name="Nav", prompt="Plot."))
    assert restored.events[1].plugin_character_id == "tower"
    assert restored.events[1].plugin_guid == "traffic"
    assert restored.events[1].plugin_event_name == "Radio"
    messages, _ = PromptGenerator.format_request(restored)
    assert messages[2:] == [
        {"role": "assistant", "content": "Ready"},
        {"role": "user", "content": "[Character dialogue] Tower said: Pad clear."},
    ]
