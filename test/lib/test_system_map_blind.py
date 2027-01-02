from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parents[2] / "src"))

from lib import SystemMap as system_map_module
from lib.SystemMap import SystemMap, SystemMapTargetNotConfirmed
from lib.ScreenReader import Detection, ScreenReadResult
from lib.actions.Plotter import Plotter

DUMP = {"system": {
    "stations": [
        {"name": "Zeta Port", "type": "Coriolis Starport", "distanceToArrival": 10},
        {"name": "alpha hub", "type": "Orbis Starport", "distanceToArrival": 900},
    ],
    "bodies": [
        {"name": "Sys 2", "bodyId": 3, "type": "Planet", "isLandable": True, "distanceToArrival": 50,
         "parents": [{"Star": 0}], "stations": [
            {"name": "Baker Silo", "type": "Settlement", "distanceToArrival": 50},
            {"name": "Abbot Camp", "type": "Settlement", "distanceToArrival": 50},
        ]},
        {"name": "Sys 1", "bodyId": 1, "type": "Planet", "isLandable": True, "distanceToArrival": 60,
         "parents": [{"Star": 0}]},
        {"name": "Sys 1 a", "bodyId": 2, "type": "Planet", "isLandable": True, "distanceToArrival": 70,
         "parents": [{"Planet": 1}, {"Star": 0}]},
        {"name": "Sys 2 a", "bodyId": 4, "type": "Planet", "isLandable": True, "distanceToArrival": 5,
         "parents": [{"Planet": 3}, {"Star": 0}]},
        {"name": "Sys 3", "bodyId": 5, "type": "Planet", "isLandable": False, "distanceToArrival": 1,
         "parents": [{"Star": 0}]},
    ],
}}


def test_system_map_list_matches_calibrated_order():
    # Moons come before their parent, siblings follow body ids regardless of distance.
    assert Plotter.system_map_list(DUMP, "LANDFALL PLANETS") == ["Sys 1 a", "Sys 1", "Sys 2 a", "Sys 2"]
    assert Plotter.system_map_list(DUMP, "ORBITAL PORTS") == ["alpha hub", "Zeta Port"]
    assert Plotter.system_map_list(DUMP, "ODYSSEY SETTLEMENTS") == ["Abbot Camp", "Baker Silo"]


def test_system_map_index_refuses_fleet_carriers():
    plotter = Plotter(keys=Mock(), event_manager=Mock(), spansh_get=Mock())
    with pytest.raises(Exception, match="Do not retry"):
        plotter._system_map_index(SimpleNamespace(name="X1X-11X"), "FLEET CARRIERS", {})
    plotter.spansh_get.assert_not_called()


def test_system_map_index_spansh_failure_asks_for_manual_selection():
    spansh_get = Mock(side_effect=requests.HTTPError("404 Client Error"))
    plotter = Plotter(keys=Mock(), event_manager=Mock(), spansh_get=spansh_get)
    with pytest.raises(Exception, match="Spansh data .* unavailable.*Do not retry"):
        plotter._system_map_index(
            SimpleNamespace(name="Ota Construction"),
            "ODYSSEY SETTLEMENTS",
            {"Location": {"SystemAddress": 40558986545992}},
        )


def _blind_map(monkeypatch):
    monkeypatch.setattr(system_map_module.time, "sleep", lambda _s: None)
    screen_reader = Mock()
    screen_reader.read_selected_area.side_effect = Exception("No selected area detected")
    keys = Mock()
    return SystemMap(screen_reader, keys), keys


def test_run_auto_selects_neighbour_row_without_screen(monkeypatch):
    system_map, keys = _blind_map(monkeypatch)
    answers = iter([False, True])

    assert system_map.run_auto("ODYSSEY SETTLEMENTS", "Baker Silo", lambda: 3, lambda: next(answers)) == "blind"

    sent = [call.args[0] for call in keys.send.call_args_list]
    holds = [i for i, call in enumerate(keys.send.call_args_list) if call.kwargs.get("hold") == 2]
    assert len(holds) == 2
    assert sent[holds[0] + 1:holds[1]] == ["UI_Down"]
    assert sent[holds[0] - 3:holds[0]] == ["UI_Down"] * 3


def test_run_auto_gives_up_after_three_rows(monkeypatch):
    system_map, keys = _blind_map(monkeypatch)

    with pytest.raises(SystemMapTargetNotConfirmed):
        system_map.run_auto("ODYSSEY SETTLEMENTS", "Baker Silo", lambda: 3, lambda: False)

    assert sum(call.kwargs.get("hold") == 2 for call in keys.send.call_args_list) == 3


def test_run_auto_treats_unrecognised_vr_highlight_as_unreadable(monkeypatch):
    system_map, keys = _blind_map(monkeypatch)
    # Logged in VR: a 3D map marker detected as a highlight, with no icon and no text.
    marker = Detection(
        profile="sample-69d9da", x=1087, y=281, w=29, h=20, area=580, hue_deg=337.3,
        border_match=1.0, content_match=0.99,
    )
    system_map.screen_reader.read_selected_area.side_effect = None
    system_map.screen_reader.read_selected_area.return_value = ScreenReadResult(detection=marker, ocr_lines=[])

    assert system_map.run_auto("ODYSSEY SETTLEMENTS", "Ota Construction", lambda: 1, lambda: True) == "blind"
    assert system_map.screen_reader.read_selected_area.call_count == 1
