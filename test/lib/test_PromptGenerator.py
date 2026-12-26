from pathlib import Path
import sys

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.lib.PluginHooks import PluginHooks
from src.lib.PluginHelper import PluginHelper
from src.lib.PromptGenerator import PromptGenerator, StatusContext
from src.lib.projections.current_status import CurrentStatusState
from src.lib.Event import ConversationEvent, PluginEvent


def test_history_keeps_assistant_replies_plain_and_renders_plugin_dialogue_once():
    generator = PromptGenerator("Commander", "Pilot the ship.", [])
    generator.plugin_hooks.register_event("TowerNotice", lambda event: False, lambda event: event.plugin_event_content["text"])
    events = [
        ConversationEvent(kind='user', content='Report.'),
        ConversationEvent(kind='assistant', content='Legacy reply.'),
        ConversationEvent(kind='assistant', character_name='Pilot', content='Standing by.'),
        ConversationEvent(kind='assistant', character_name='Navigator', content='Course set.'),
        ConversationEvent(kind='assistant', character_name='Tower Seven', plugin_guid='tower',
                          plugin_event_name='TowerNotice', content='Pad clear.'),
        PluginEvent(plugin_event_name='TowerNotice', plugin_event_content={'text': 'Pad clear.'}, has_conversation_line=True),
        PluginEvent(plugin_event_name='TowerNotice', plugin_event_content={'text': 'Beacon offline.'}),
        ConversationEvent(kind='assistant', plugin_guid='tower', character_name='Tower Seven', content='Good flight.'),
        ConversationEvent(kind='assistant', plugin_guid='tower', content='Channel closed.'),
    ]
    prompt, _ = generator.generate_prompt(events, {"CurrentStatus": CurrentStatusState()}, events, [])
    assert prompt[2:] == [
        {'role': 'user', 'content': 'Report.'},
        {'role': 'assistant', 'content': 'Legacy reply.'},
        {'role': 'assistant', 'content': 'Standing by.'},
        {'role': 'assistant', 'content': 'Course set.'},
        {'role': 'user', 'content': '[Character dialogue] Tower Seven said: Pad clear.'},
        {'role': 'user', 'content': '[External Event, less than a minute ago] Beacon offline.'},
        {'role': 'user', 'content': '[Character dialogue] Tower Seven said: Good flight.'},
        {'role': 'user', 'content': '[Character dialogue] Unknown said: Channel closed.'},
    ]


@pytest.mark.parametrize(("primary_name", "label"), [("Pilot", "Pilot"), (None, "Primary")])
def test_multicrew_history_uses_primary_for_legacy_replies(primary_name, label):
    generator = PromptGenerator("Commander", "Pilot the ship.", [])
    events = [
        ConversationEvent(kind='user', content='Report.'),
        ConversationEvent(kind='assistant', content='Standing by.'),
        ConversationEvent(kind='assistant', character_name='Navigator', content='Course set.'),
        ConversationEvent(kind='assistant', plugin_guid='tower', content='Pad clear.'),
    ]
    prompt, _ = generator.generate_prompt(
        events, {"CurrentStatus": CurrentStatusState()}, events, [],
        profiles=((primary_name, "Pilot the ship."), ("Navigator", "Plot courses.")),
    )
    assert prompt[2:] == [
        {'role': 'user', 'content': 'Report.'},
        {'role': 'assistant', 'content': f'[Speaker: {label}] Standing by.'},
        {'role': 'assistant', 'content': '[Speaker: Navigator] Course set.'},
        {'role': 'user', 'content': '[Character dialogue] Unknown said: Pad clear.'},
    ]


@pytest.mark.parametrize("raw_format", [False, True], ids=["projection", "raw-api"])
@pytest.mark.parametrize(
    ("government_fields", "expected_government", "engineer"),
    [
        pytest.param({}, "Federation None", False, id="missing"),
        pytest.param({"government": None}, "Federation None", False, id="null"),
        pytest.param({"government": ""}, "Federation ", False, id="empty"),
        pytest.param({"government": "Corporate"}, "Federation Corporate", False, id="corporate"),
        pytest.param({"government": " Engineer "}, "Federation  Engineer ", True, id="padded-engineer"),
        pytest.param({"government": "eNgInEeR"}, "Federation eNgInEeR", True, id="mixed-case-engineer"),
    ],
)
def test_format_stations_data_handles_optional_government(
    raw_format, government_fields, expected_government, engineer
):
    generator = PromptGenerator.__new__(PromptGenerator)
    station = {
        "name": "Test station",
        "type": "Coriolis Starport",
        "economy": "Industrial",
        "allegiance": "Federation",
        "controllingFaction": "Test faction",
        "materialTrader": "Raw",
        "technologyBroker": "Guardian",
        **government_fields,
    }
    if raw_format:
        station["haveMarket"] = True
        stations_data = {"stations": [station]}
        expected_services = ["market"]
    else:
        station["services"] = ["Market"]
        stations_data = [station]
        expected_services = ["Market"]
    if engineer:
        expected_services.append("Engineer")
    expected_services.extend(["Raw Material Trader", "Guardian Technology Broker"])

    assert generator.format_stations_data(stations_data) == {
        "In Orbit around Primary Star": {
            "Coriolis Starport": [
                {
                    "name": "Test station",
                    "economy": "Industrial",
                    "services": expected_services,
                    "government": expected_government,
                    "controllingFaction": "Test faction",
                }
            ]
        }
    }


def test_prompt_runs_event_handlers_before_status_handlers():
    hooks = PluginHooks()
    generator = PromptGenerator("Alex", "Fly.", [], plugin_hooks=hooks)
    event = PluginEvent(plugin_event_name="Radio", plugin_event_content={"text": "Hello"})
    calls = []

    def prompt_text(event):
        calls.append(event.plugin_event_content["text"])
        return calls[-1]

    hooks.register_event("Radio", lambda event: False, prompt_text)
    hooks.status_generators.append(lambda states: [("Latest", calls[-1])])

    prompt, _ = generator.generate_prompt(
        [event], {"CurrentStatus": CurrentStatusState()}, [event], [], context=StatusContext(),
    )

    assert "# Latest\nHello" in prompt[1]["content"]


def test_plugin_registration_is_scoped_and_failures_do_not_hide_later_callbacks():
    hooks = PluginHooks()
    helper = PluginHelper(None, hooks, {}, None, None, None, None, None, None, None)
    event = PluginEvent(plugin_event_name="alpha.changed", plugin_event_content={})

    def fail(_):
        raise ValueError("callback failed")

    def unexpected(_):
        pytest.fail("unrelated callback invoked")

    helper.register_event("beta.changed", unexpected, unexpected)
    helper.register_event("alpha.changed", fail, fail)
    helper.register_event("alpha.changed", lambda event: True, lambda event: "First")
    helper.register_event("alpha.changed", unexpected, lambda event: "Second")
    helper.register_status_generator(fail)
    helper.register_status_generator(lambda states: [("Source", "alpha")])

    assert hooks.should_reply(event)
    assert list(hooks.event_prompts(event)) == ["First", "Second"]
    assert list(hooks.status_entries({})) == [("Source", "alpha")]
    other = PluginHooks()
    assert not other.should_reply(event)
    assert list(other.event_prompts(event)) == []
    assert list(other.status_entries({})) == []


def test_plugin_callbacks_respect_history_limit_and_dialogue_mirrors():
    generator = PromptGenerator("Alex", "Fly.", [])

    def unexpected(event):
        pytest.fail("callback invoked for an excluded event")

    generator.plugin_hooks.register_event("Radio", unexpected, unexpected)
    events = [
        PluginEvent(plugin_event_name="Radio", plugin_event_content={}),
        *(ConversationEvent(kind="user", content=str(i)) for i in range(50)),
        PluginEvent(plugin_event_name="Radio", plugin_event_content={}, has_conversation_line=True),
    ]
    prompt, _ = generator.generate_prompt(events, {"CurrentStatus": CurrentStatusState()}, [], [])
    assert [message["content"] for message in prompt[2:]] == [str(i) for i in range(50)]
