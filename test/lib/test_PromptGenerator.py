from pathlib import Path
import sys

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src.lib.PromptGenerator import PromptGenerator, StatusContext
from src.lib.projections.current_status import CurrentStatusState
from src.lib.Event import ConversationEvent, PluginEvent


def test_history_keeps_assistant_replies_plain_and_renders_plugin_dialogue_once():
    generator = PromptGenerator("Commander", "Pilot the ship.", [])
    generator.register_prompt_event_handler(lambda event: event.plugin_event_content['text']
                                            if isinstance(event, PluginEvent) else None)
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
    generator = PromptGenerator("Alex", "Fly.", [])
    event = ConversationEvent(kind="user", content="Hello")
    calls = []
    generator.register_prompt_event_handler(lambda event: calls.append(event.content))
    generator.register_status_generator(lambda states: [("Latest", calls[-1])])

    prompt, _ = generator.generate_prompt(
        [event], {"CurrentStatus": CurrentStatusState()}, [event], [], context=StatusContext(),
    )

    assert "# Latest\nHello" in prompt[1]["content"]
