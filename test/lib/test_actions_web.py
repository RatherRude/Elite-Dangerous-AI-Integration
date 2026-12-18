import json
from pathlib import Path
import sys
from fnmatch import fnmatchcase

import pytest

from openai.types.chat import ChatCompletionMessageFunctionToolCall

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.lib.actions import actions_web


class FakeLLMModel:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages: list, tools: list, tool_choice: str):
        self.calls += 1
        if self.calls == 1:
            return "", [ChatCompletionMessageFunctionToolCall(
                type="function",
                id="internal_call_1",
                function={
                    "name": "get_galnet_news",
                    "arguments": json.dumps({"query": "thargoids"}),
                },
            )], {}
        return "Final report", None, {}


class FailingLLMModel:
    def generate(self, messages: list, tools: list, tool_choice: str):
        raise RuntimeError("model unavailable")


def consume_generator(generator):
    values = []
    while True:
        try:
            values.append(next(generator))
        except StopIteration as stop:
            return values, stop.value


def test_web_search_agent_yields_internal_tool_processing_events(monkeypatch) -> None:
    monkeypatch.setattr(actions_web, "get_galnet_news", lambda args, projected_states: "news result")

    updates, final_result = consume_generator(actions_web.web_search_agent(
        {"query": "latest thargoid news"},
        {},
        status_message=lambda states: "status",
        llm_model=FakeLLMModel(),
        max_loops=3,
    ))

    assert updates == [
        {
            "status": "searching",
            "query": "latest thargoid news",
        },
        {
            "status": "started",
            "query": "latest thargoid news",
            "iteration": 1,
            "internal_tool_call_id": "internal_call_1",
            "internal_tool_name": "get_galnet_news",
            "arguments": {"query": "thargoids"},
        },
        {
            "status": "completed",
            "query": "latest thargoid news",
            "iteration": 1,
            "internal_tool_call_id": "internal_call_1",
            "internal_tool_name": "get_galnet_news",
            "result": "news result",
        },
    ]
    assert final_result == "Final report"


def test_web_search_agent_returns_actionable_loop_error() -> None:
    updates, final_result = consume_generator(actions_web.web_search_agent(
        {"query": "search for aluminum"},
        {},
        status_message=lambda states: "status",
        llm_model=FailingLLMModel(),
        max_loops=3,
    ))

    assert updates == [{"status": "searching", "query": "search for aluminum"}]
    assert final_result == (
        "Web search failed while requesting the search agent model response "
        "on iteration 1 for query 'search for aluminum'. RuntimeError: model unavailable"
    )


def test_blueprint_finder_handles_default_inventory_states() -> None:
    projected_states = {
        "Materials": {
            "Raw": [{"Name": "carbon", "Count": 0, "Name_Localised": None}],
            "Manufactured": [],
            "Encoded": [],
        },
        "ShipLocker": {
            "Items": None,
            "Components": None,
            "Data": None,
            "Consumables": None,
        },
    }

    result = actions_web.blueprint_finder({
        "modifications": ["Extra Backpack Capacity"],
    }, projected_states)

    assert "Extra Backpack Capacity" in result
    assert actions_web.material_finder({}, projected_states) == "No materials found"


def test_plot_name_match_score_prefers_exact_match() -> None:
    assert actions_web.plot_name_match_score("Sol", "Sol") == 1.0
    assert actions_web.plot_name_match_score("Jameson Memorial", "jameson memorial") == 1.0
    assert actions_web.plot_name_match_score("HIP 58412 8 D", "HIP584128D") == 1.0
    assert actions_web.plot_name_match_score("Sol", "Alpha Centauri") == 0.0
    assert actions_web.is_plot_name_exact_match("Earth", "Earth") is True
    assert actions_web.is_plot_name_exact_match("Earth", "Earth Expeditionary Fleet 4") is False


def test_select_best_plot_target_prefers_exact_match_over_fuzzy() -> None:
    candidates = [
        actions_web.ResolvedPlotTarget(
            target_type="body",
            name="Earth Expeditionary Fleet 4",
            system_name="Earth Expeditionary Fleet",
            system_map_category="LANDFALL PLANETS",
            distance=22032.0,
            match_score=0.9,
            details={},
            is_landable=True,
        ),
        actions_web.ResolvedPlotTarget(
            target_type="body",
            name="Earth",
            system_name="Sol",
            system_map_category="LANDFALL PLANETS",
            distance=0.0,
            match_score=1.0,
            details={},
            is_landable=False,
        ),
    ]

    best_match = actions_web._select_best_plot_target(candidates, "Earth")
    assert best_match is not None
    assert best_match.name == "Earth"
    assert best_match.system_name == "Sol"


def test_select_best_plot_target_uses_match_score_then_distance() -> None:
    candidates = [
        actions_web.ResolvedPlotTarget(
            target_type="system",
            name="Sol",
            system_name="Sol",
            system_map_category=None,
            distance=10.0,
            match_score=0.7,
            details={},
        ),
        actions_web.ResolvedPlotTarget(
            target_type="station",
            name="Jameson Memorial",
            system_name="Shinrarta Dezhra",
            system_map_category="ORBITAL PORTS",
            distance=5.0,
            match_score=1.0,
            details={},
        ),
    ]

    best_match = actions_web._select_best_plot_target(candidates, "Jameson Memorial")
    assert best_match is not None
    assert best_match.name == "Jameson Memorial"


def test_select_best_plot_target_ignores_unrelated_fuzzy_results() -> None:
    candidate = actions_web.ResolvedPlotTarget(
        target_type="body", name="Siris 5 b", system_name="Siris",
        system_map_category="LANDFALL PLANETS", distance=147.0,
        match_score=0.0, details={},
    )

    assert actions_web._select_best_plot_target([candidate], "Unknown planet") is None


def test_body_lookup_prefers_exact_result_later_in_spansh_list(monkeypatch) -> None:
    def fake_post(url: str, request_body: dict) -> dict:
        assert request_body["size"] == actions_web.PLOT_TARGET_SEARCH_SIZE
        if url != actions_web.SPANSH_BODIES_URL:
            return {"results": []}
        return {"results": [
            {"name": name, "system_name": "Siris", "type": "Planet", "distance": 147.0, "is_landable": True}
            for name in ("Siris 5 b", "Siris 5 c", "Siris 5 d", "Siris 5 a")
        ]}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    result = actions_web.lookup_plot_target(body="Siris 5 A", projected_states={"Location": {"StarSystem": "Sol"}})

    assert result is not None
    assert result.name == "Siris 5 a"
    assert result.details["name"] == "Siris 5 a"


@pytest.mark.parametrize(("body", "system"), [
    ("Desiat 6D", "Desiat"),
    ("Deciat 6d", "Deciat"),
    ("Deciat 6 d", "Deciat"),
    ("DECIAT 6 D", "deciat"),
    ("6d", "Deciat"),
])
def test_body_lookup_resolves_reported_and_canonical_names(monkeypatch, body, system) -> None:
    requests = []

    def fake_post(url, request):
        requests.append((url, request))
        search_name = request["filters"]["name"]["value"]
        if url == actions_web.SPANSH_SYSTEMS_URL:
            assert search_name == "Desia?"
            return {"results": []}
        assert url == actions_web.SPANSH_BODIES_URL
        assert request["reference_system"] == "Deciat"
        assert "reference_coords" not in request
        assert request["filters"]["distance"] == {"min": "0", "max": "1"}
        bodies = [
            {"name": name, "system_name": "Deciat", "type": "Planet", "is_landable": True, "distance": 0}
            for name in ("Deciat 6 c", "Deciat 6 d", "Deciat 6 e")
            if fnmatchcase(name.casefold(), search_name.casefold())
        ]
        return {"results": bodies}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    result = actions_web.lookup_plot_target(body=body, system=system, projected_states={
        "Location": {"StarSystem": "Deciat", "StarPos": [1, 2, 3]},
    })

    assert result is not None
    assert result.target_type == "body"
    assert result.name == "Deciat 6 d"
    assert result.system_name == "Deciat"
    assert result.match_score == 1.0
    assert result.is_landable is True
    assert requests[-1][1]["filters"]["name"]["value"] == "Deciat 6 ?"


def test_body_lookup_without_system_retrieves_compact_name(monkeypatch) -> None:
    def fake_post(url, request):
        assert url == actions_web.SPANSH_BODIES_URL
        assert request["filters"]["name"]["value"] == "Deciat 6 ?"
        return {"results": [{"name": "Deciat 6 d", "system_name": "Deciat", "type": "Planet"}]}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    result = actions_web.lookup_plot_target(body="Deciat 6d", projected_states={})

    assert result is not None
    assert result.name == "Deciat 6 d"


def test_body_lookup_preserves_catalog_system_prefix(monkeypatch) -> None:
    searches = []

    def fake_post(url, request):
        searches.append((url, request["filters"]["name"]["value"]))
        return {"results": []}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    assert actions_web.lookup_plot_target(body="2MASS J1234 6d", projected_states={}) is None
    assert searches == [(actions_web.SPANSH_BODIES_URL, "2MASS J1234 6 ?")]


def test_body_lookup_honors_explicit_system_and_rejects_other_systems(monkeypatch) -> None:
    body_requests = []

    def fake_post(url, request):
        if url == actions_web.SPANSH_SYSTEMS_URL:
            return {"results": [{"name": "Deciat", "distance": 100}]}
        assert url == actions_web.SPANSH_BODIES_URL
        body_requests.append(request)
        return {"results": [{"name": "Deciat 6 d", "system_name": "Sol", "type": "Planet"}]}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    assert actions_web.lookup_plot_target(
        body="Deciat 6d", system="Deciat", projected_states={"Location": {"StarSystem": "Sol"}},
    ) is None
    assert len(body_requests) == 1
    assert body_requests[0]["reference_system"] == "Deciat"


def test_body_lookup_does_not_fall_back_to_system_or_station(monkeypatch) -> None:
    searched_urls = []

    def fake_post(url, request):
        searched_urls.append(url)
        return {"results": []}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    assert actions_web.lookup_plot_target(body="Unknown", projected_states={}) is None
    assert searched_urls == [actions_web.SPANSH_BODIES_URL]


@pytest.mark.parametrize(("system", "current_system"), [
    ("Unknown", "Deciat"),
    ("HIP 12345", "HIP 12346"),
    ("Sol", "Solati"),
    ("Deciat", "Desiat"),
    ("Desiat", "Deciat II"),
])
def test_body_lookup_does_not_replace_unrelated_system_with_current_system(monkeypatch, system, current_system) -> None:
    searched_urls = []

    def fake_post(url, request):
        searched_urls.append(url)
        if system == "HIP 12345":
            return {"results": [{"name": "HIP 12346", "distance": 1}]}
        return {"results": []}

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)
    assert actions_web.lookup_plot_target(
        body=f"{system} 1", system=system, projected_states={"Location": {"StarSystem": current_system}},
    ) is None
    assert searched_urls == [actions_web.SPANSH_SYSTEMS_URL]


def test_system_map_category_for_station_uses_spansh_types() -> None:
    assert actions_web.system_map_category_for_station({"type": "Coriolis Starport"}) == "ORBITAL PORTS"
    assert actions_web.system_map_category_for_station({"type": "Planetary Outpost"}) == "PLANETARY PORTS"
    assert actions_web.system_map_category_for_station({"type": "Planetary Outpost", "government": "Engineer"}) == "SURFACE SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "planetary outpost", "government": " engineer "}) == "SURFACE SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "Planetary Outpost", "government": "Democracy"}) == "PLANETARY PORTS"
    assert actions_web.system_map_category_for_station({"type": "Unknown", "is_planetary": True}) == "SURFACE SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "Unknown", "is_planetary": False}) is None
    assert actions_web.system_map_category_for_station({"type": "Settlement"}) == "ODYSSEY SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "Drake-Class Carrier"}) == "FLEET CARRIERS"
    assert actions_web.system_map_category_for_station({"type": "Mega ship"}) == "INSTALLATIONS"
    assert actions_web.system_map_category_for_station({"type": "Surface Settlement"}) == "SURFACE SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "Settlement"}) == "ODYSSEY SETTLEMENTS"
    assert actions_web.system_map_category_for_station({"type": "Unknown Type"}) is None


def test_ensure_in_system_plot_target_rejects_unlandable_body() -> None:
    target = actions_web.ResolvedPlotTarget(
        target_type="body",
        name="Earth",
        system_name="Sol",
        system_map_category="LANDFALL PLANETS",
        distance=0.0,
        match_score=1.0,
        details={"is_landable": False},
        is_landable=False,
    )

    try:
        actions_web.ensure_in_system_plot_target(target)
    except Exception as error:
        assert "not landable" in str(error)
    else:
        raise AssertionError("Expected unlandable body to be rejected")


def test_plot_candidates_from_bodies_skips_non_planets_and_requests_candidates(monkeypatch) -> None:
    captured_sizes: list[int] = []
    captured_names: list[str] = []
    captured_requests: list[dict] = []

    def fake_prepare_body_request(obj, projected_states):
        captured_sizes.append(obj["size"])
        captured_names.append(obj["name"])
        return {"filters": {}, "size": obj["size"], "page": 0}

    def fake_post(url: str, request_body: dict) -> dict:
        captured_requests.append(request_body)
        return {
            "results": [
                {
                    "name": "Earth Expeditionary Fleet",
                    "system_name": "Earth Expeditionary Fleet",
                    "type": "Star",
                    "distance": 22032.0,
                    "is_landable": False,
                },
                {
                    "name": "Earth",
                    "system_name": "Sol",
                    "type": "Planet",
                    "distance": 0.0,
                    "is_landable": False,
                },
            ]
        }

    monkeypatch.setattr(actions_web, "prepare_body_request", fake_prepare_body_request)
    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)

    candidates = actions_web._plot_candidates_from_bodies("Earth", {
        "Location": {
            "StarSystem": "Sol",
            "StarPos": [0, 0, 0],
        }
    })

    assert captured_sizes == [actions_web.PLOT_TARGET_SEARCH_SIZE]
    assert captured_names == ["Eart?"]
    assert captured_requests[0]["size"] == actions_web.PLOT_TARGET_SEARCH_SIZE
    assert captured_requests[0]["sort"] == [{"distance": {"direction": "asc"}}]
    assert captured_requests[0]["reference_coords"] == {"x": 0, "y": 0, "z": 0}
    assert len(candidates) == 1
    assert candidates[0].name == "Earth"
    assert candidates[0].is_landable is False


def test_plot_candidates_from_stations_requests_nearest_named_station(monkeypatch) -> None:
    captured_requests: list[dict] = []

    def fake_prepare_station_request(obj, projected_states):
        return {
            "filters": {
                "distance": {"min": "0", "max": "50000"},
                "name": {"value": obj["name"]},
                "type": {"value": ["Outpost"]},
                "has_large_pad": {"value": True},
            },
            "sort": [],
            "size": obj["size"],
            "page": 0,
        }

    def fake_post(url: str, request_body: dict) -> dict:
        captured_requests.append(request_body)
        return {
            "results": [{
                "name": "Moskowitz Enterprise",
                "system_name": "Lyncis Sector XK-O b6-1",
                "type": "Outpost",
                "distance": 12.0,
            }]
        }

    monkeypatch.setattr(actions_web, "prepare_station_request", fake_prepare_station_request)
    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)

    candidates = actions_web._plot_candidates_from_stations("Moskowitz Enterprise", {
        "Location": {
            "StarSystem": "Lyncis Sector XK-O b6-1",
            "StarPos": [-82.625, 75.84375, -79.46875],
        }
    })

    assert captured_requests[0] == {
        "filters": {
            "distance": {"min": "0", "max": "50000"},
            "name": {"value": "Moskowitz Enterpris?"},
        },
        "sort": [{"distance": {"direction": "asc"}}],
        "size": actions_web.PLOT_TARGET_SEARCH_SIZE,
        "page": 0,
        "reference_coords": {
            "x": -82.625,
            "y": 75.84375,
            "z": -79.46875,
        },
    }
    assert len(candidates) == 1
    assert candidates[0].name == "Moskowitz Enterprise"


def test_plot_candidates_from_stations_uses_government_for_engineer_outpost(monkeypatch) -> None:
    monkeypatch.setattr(actions_web, "prepare_station_request", lambda obj, state: {"filters": {}, "page": 0})
    monkeypatch.setattr(actions_web, "_spansh_post", lambda url, request: {"results": [{
        "name": "Demolition Unlimited", "system_name": "Eurybia",
        "type": "Planetary Outpost", "government": "Engineer", "is_planetary": True,
    }]})

    candidates = actions_web._plot_candidates_from_stations("Demolition Unlimited", {"Location": {}})

    assert len(candidates) == 1
    assert candidates[0].system_map_category == "SURFACE SETTLEMENTS"


def test_plot_search_query_prefers_station_then_body_then_system() -> None:
    assert actions_web.plot_search_query(station="Jameson Memorial", body="Earth", system="Sol") == "Jameson Memorial"
    assert actions_web.plot_search_query(body="Earth", system="Sol") == "Earth"
    assert actions_web.plot_search_query(system="Sol") == "Sol"
    assert actions_web.plot_search_query() is None


def test_spansh_plot_search_name_disables_fuzzy_matching() -> None:
    assert actions_web.spansh_plot_search_name("Earth") == "Eart?"
    assert actions_web.spansh_plot_search_name("Sol") == "So?"
    assert actions_web.spansh_plot_search_name("A") == "?"
    assert actions_web.spansh_plot_search_name("") == ""
    assert actions_web._plot_search_obj("Jameson Memorial") == {
        "name": "Jameson Memoria?",
        "size": actions_web.PLOT_TARGET_SEARCH_SIZE,
    }


def test_station_request_excludes_carriers_and_includes_planetary_stations_by_default() -> None:
    request = actions_web.prepare_station_request({}, {})

    assert "Drake-Class Carrier" not in request["filters"]["type"]["value"]
    assert "is_planetary" not in request["filters"]


def test_station_request_includes_carriers_and_excludes_planetary_stations() -> None:
    request = actions_web.prepare_station_request({
        "include_player_fleetcarrier": True,
        "include_planetary_stations": False,
    }, {})

    assert request["filters"]["type"]["value"][-1] == "Drake-Class Carrier"
    assert request["filters"]["is_planetary"] == {"value": False}


@pytest.mark.parametrize(("name", "classes"), [
    ("Emissions Sink Stabiliser", ["2"]),
    ("FSD Destabiliser Mine Launcher", ["1", "2", "3"]),
    ("Heat Efficient Power Plant", ["5", "6"]),
    ("Manifest Scan Neutraliser", ["0"]),
    ("Rapid Plasma Accelerator", ["3"]),
    ("Scanner Scrambler", ["0"]),
])
def test_station_request_accepts_law_and_disorder_modules(name: str, classes: list[str]) -> None:
    request = actions_web.prepare_station_request(
        {"reference_system": "Sol", "modules": [{"name": name.lower(), "class": classes}]},
        {"ShipInfo": {"LandingPadSize": "L"}},
    )

    assert request["filters"]["modules"] == [{"name": name, "class": classes}]
    assert request["filters"]["has_large_pad"] == {"value": True}


@pytest.mark.parametrize("name", ["scanner-scrambler", "Scanner_Scrambler", "  scanner   scrambler "])
def test_station_request_normalizes_module_name_separators(name: str) -> None:
    request = actions_web.prepare_station_request({"modules": [{"name": name}]}, {})

    assert request["filters"]["modules"] == [{"name": "Scanner Scrambler"}]


def test_station_request_uses_default_commodity_market_data_age() -> None:
    request = actions_web.prepare_station_request({
        "commodities": [{"name": "Tritium", "amount": 100, "transaction": "Buy"}],
    }, {})

    assert request["filters"]["market_updated_at"] == {
        "comparison": "<=>",
        "value": ["now-2d", "now"],
    }


def test_station_request_uses_requested_commodity_market_data_age() -> None:
    request = actions_web.prepare_station_request({
        "commodities": [{"name": "Tritium", "amount": 100, "transaction": "Buy"}],
        "market_days_old": 7,
    }, {})

    assert request["filters"]["market_updated_at"]["value"] == ["now-7d", "now"]


def test_station_request_rejects_invalid_commodity_market_data_age() -> None:
    try:
        actions_web.prepare_station_request({
            "commodities": [{"name": "Tritium", "amount": 100, "transaction": "Buy"}],
            "market_days_old": 0,
        }, {})
    except Exception as error:
        assert str(error) == "market_days_old must be a positive whole number."
    else:
        raise AssertionError("Expected an invalid market data age to be rejected")


def test_station_response_reports_effective_commodity_market_data_age() -> None:
    response = actions_web.filter_station_response({
        "filters": {
            "market": [{"name": "Tritium"}],
            "market_updated_at": {"comparison": "<=>", "value": ["now-7d", "now"]},
        },
    }, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Test Station",
            "system_name": "Sol",
            "distance": 0,
            "distance_to_arrival": 10,
            "is_planetary": False,
            "services": [],
            "market": [],
        }],
    })

    assert response["market_data_max_age_days"] == 7


def test_station_response_includes_faction_data_and_economy_names() -> None:
    response = actions_web.filter_station_response({"filters": {}}, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Farseer Inc",
            "system_name": "Deciat",
            "distance": 0,
            "distance_to_arrival": 2043.313733,
            "is_planetary": True,
            "services": [],
            "allegiance": "Federation",
            "government": "Engineer",
            "controlling_minor_faction": "Felicity Farseer",
            "economies": [{"name": "Colony", "share": 80}, {"name": "Industrial", "share": 20}],
        }],
    })

    station = response["results"][0]
    assert station["allegiance"] == "Federation"
    assert station["government"] == "Engineer"
    assert station["controlling_minor_faction"] == "Felicity Farseer"
    assert station["economies"] == "Colony/Industrial"


def test_system_response_counts_stations_without_fleet_carriers() -> None:
    response = actions_web.filter_system_response({}, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Deciat",
            "body_count": 25,
            "stations": [
                {"type": "Coriolis Starport"},
                {"type": "Planetary Outpost"},
                {"type": "Drake-Class Carrier"},
                {"type": "Drake-Class Carrier"},
                {"type": None},
            ],
        }],
    })

    assert response["results"][0]["body_count"] == 25
    assert response["results"][0]["station_count"] == 3


@pytest.mark.parametrize("stations", [None, []])
def test_system_response_handles_no_stations(stations) -> None:
    response = actions_web.filter_system_response({}, {
        "count": 1, "size": 1, "results": [{"name": "Deciat", "stations": stations}],
    })

    assert response["results"][0]["station_count"] == 0


def test_body_response_includes_rounded_surface_data_and_compact_landmarks() -> None:
    response = actions_web.filter_body_response({}, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Deciat 6 a",
            "system_name": "Deciat",
            "type": "Planet",
            "subtype": "Rocky body",
            "is_landable": True,
            "surface_pressure": 0.0001234,
            "surface_temperature": 129.153336,
            "gravity": 0.0921601916998063,
            "genuses": [{"name": "Bacterium"}],
            "landmarks": [
                {"subtype": "Crater Outpost", "type": "Surface Station"},
                {"subtype": "Settlement", "type": "Surface Station"},
                {"subtype": "Settlement", "type": "Surface Station"},
                {"subtype": "Settlement", "type": "Surface Station"},
                {"type": "Gas Vent"},
            ],
        }],
    })

    body = response["results"][0]
    assert body["is_landable"] is True
    assert body["surface_pressure"] == 0.0
    assert body["surface_temperature"] == 129.153
    assert body["gravity"] == 0.092
    assert body["genuses"] == [{"name": "Bacterium"}]
    assert body["landmarks"] == "Crater Outpost, 3x Settlement, Gas Vent"
    assert "is_scoopable" not in body


@pytest.mark.parametrize("is_landable", [True, False])
def test_body_response_handles_missing_or_null_surface_data(is_landable) -> None:
    response = actions_web.filter_body_response({}, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Test Body",
            "is_landable": is_landable,
            "surface_temperature": None,
            "gravity": None,
            "landmarks": None,
        }],
    })

    body = response["results"][0]
    assert body["is_landable"] is is_landable
    assert "surface_pressure" not in body
    assert "surface_temperature" not in body
    assert "gravity" not in body
    assert "genuses" not in body
    assert body["landmarks"] == ""


def test_body_response_omits_surface_data_for_non_landable_bodies() -> None:
    response = actions_web.filter_body_response({}, {
        "count": 1,
        "size": 1,
        "results": [{
            "name": "Test Body",
            "is_landable": False,
            "surface_pressure": 100,
            "surface_temperature": 500,
            "gravity": 2,
        }],
    })

    body = response["results"][0]
    assert not {"surface_pressure", "surface_temperature", "gravity"} & body.keys()


@pytest.mark.parametrize("spectral_class,is_scoopable", [
    ("A", True), ("B0", True), ("F3", True), ("G2", True), ("K1", True),
    ("M2.5", True), ("O9", True), ("L3", False), ("T2", False),
    ("Y1", False), ("DA2", False), ("MS", False), (None, False),
])
def test_body_response_derives_star_scoopability(spectral_class, is_scoopable) -> None:
    response = actions_web.filter_body_response({}, {
        "count": 1,
        "size": 1,
        "results": [{"name": "Test Star", "type": "Star", "spectral_class": spectral_class}],
    })

    body = response["results"][0]
    assert body["is_scoopable"] is is_scoopable
    assert body["is_landable"] is False


def test_resolve_plot_target_queries_all_spansh_endpoints(monkeypatch) -> None:
    posted_urls: list[str] = []

    def fake_post(url: str, request_body: dict) -> dict:
        posted_urls.append(url)
        assert request_body["size"] == actions_web.PLOT_TARGET_SEARCH_SIZE
        assert request_body["sort"] == [{"distance": {"direction": "asc"}}]
        assert request_body["reference_system"] == "Alpha Centauri"
        if url == actions_web.SPANSH_SYSTEMS_URL:
            return {"results": [{"name": "Sol", "distance": 100.0}]}
        if url == actions_web.SPANSH_STATIONS_URL:
            return {"results": []}
        if url == actions_web.SPANSH_BODIES_URL:
            return {"results": []}
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(actions_web, "_spansh_post", fake_post)

    resolved = actions_web.lookup_plot_target(system="Sol", projected_states={"Location": {"StarSystem": "Alpha Centauri"}})

    assert sorted(posted_urls) == sorted([
        actions_web.SPANSH_BODIES_URL,
        actions_web.SPANSH_STATIONS_URL,
        actions_web.SPANSH_SYSTEMS_URL,
    ])
    assert resolved is not None
    assert resolved.target_type == "system"
    assert resolved.system_name == "Sol"


def test_web_search_keeps_the_registering_sessions_status_and_model(monkeypatch):
    from unittest.mock import MagicMock

    for name in ("event_manager", "llm_model", "embedding_model"):
        monkeypatch.setattr(actions_web, name, None)
    actions, model = MagicMock(), MagicMock()
    model.generate.return_value = ("Report", [], {})
    actions_web.register_web_actions(actions, MagicMock(), lambda states: "Alpha", model, None)
    search = actions.registerAction.call_args_list[0].args[3]
    actions_web.register_web_actions(MagicMock(), MagicMock(), lambda states: "Bravo", MagicMock(), None)

    _, result = consume_generator(search({"query": "news"}, {}))

    assert result == "Report"
    assert "Alpha" in model.generate.call_args.kwargs["messages"][1]["content"]
