import json
from pathlib import Path
import sys
from typing import Any

import pytest
from openai.types.chat import ChatCompletionMessageFunctionToolCall

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.lib.ActionManager import ActionManager


class MemoryActionCache:
    def __init__(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self.entries.get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        self.entries[key] = value

    def delete(self, key: str) -> None:
        self.entries.pop(key, None)

    def delete_all(self) -> None:
        self.entries.clear()


def make_tool_call(name: str, arguments: dict | None = None) -> ChatCompletionMessageFunctionToolCall:
    return ChatCompletionMessageFunctionToolCall(
        type="function",
        id="call_test",
        function={
            "name": name,
            "arguments": json.dumps(arguments or {}),
        },
    )


def test_run_action_returns_existing_final_result_shape() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())

    def action(args: dict, projected_states: dict) -> str:
        return f"done {args['value']}"

    manager.registerAction("testAction", "Test action", {}, action)

    result = manager.runAction(make_tool_call("testAction", {"value": 42}), {})

    assert result == {
        "tool_call_id": "call_test",
        "role": "tool",
        "name": "testAction",
        "content": "done 42",
    }


def test_run_action_emits_processing_results_from_iterator() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    processing_results: list[tuple[str, str, object]] = []

    def action(args: dict, projected_states: dict):
        yield "starting"
        yield {"status": "working"}
        return "finished"

    manager.registerAction("testAction", "Test action", {}, action)

    result = manager.runAction(
        make_tool_call("testAction"),
        {},
        processing_callback=lambda tool_call_id, name, content: processing_results.append((tool_call_id, name, content)),
    )

    assert processing_results == [
        ("call_test", "testAction", "starting"),
        ("call_test", "testAction", {"status": "working"}),
    ]
    assert result == {
        "tool_call_id": "call_test",
        "role": "tool",
        "name": "testAction",
        "content": "finished",
    }


def test_run_action_iterator_exception_returns_error_result() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    processing_results: list[tuple[str, str, object]] = []

    def action(args: dict, projected_states: dict):
        yield "starting"
        raise ValueError("failed")

    manager.registerAction("testAction", "Test action", {}, action)

    result = manager.runAction(
        make_tool_call("testAction"),
        {},
        processing_callback=lambda tool_call_id, name, content: processing_results.append((tool_call_id, name, content)),
    )

    assert processing_results == [("call_test", "testAction", "starting")]
    assert result["tool_call_id"] == "call_test"
    assert result["role"] == "tool"
    assert result["name"] == "testAction"
    assert str(result["content"]).startswith("ERROR: ValueError")


@pytest.mark.parametrize(
    ("allowed_actions", "is_registered"),
    [
        ({}, False),
        ({"testPermission": False}, False),
        ({"testPermission": True}, True),
    ],
)
def test_registration_requires_explicitly_enabled_permission(
    allowed_actions: dict[str, bool],
    is_registered: bool,
) -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    manager.set_allowed_actions(allowed_actions)

    manager.registerAction(
        "testAction",
        "Test action",
        {},
        lambda args, states: "done",
        permission="testPermission",
    )

    assert ("testAction" in manager.actions) is is_registered


def test_tool_list_requires_explicitly_enabled_permission() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    manager.set_allowed_actions({
        "enabledPermission": True,
        "disabledPermission": True,
        "missingPermission": True,
    })

    for action_name, permission in [
        ("enabledAction", "enabledPermission"),
        ("disabledAction", "disabledPermission"),
        ("missingAction", "missingPermission"),
    ]:
        manager.registerAction(
            action_name,
            "Test action",
            {},
            lambda args, states: "done",
            permission=permission,
        )

    tools = manager.getToolsList(
        "ship",
        True,
        False,
        False,
        {
            "enabledPermission": True,
            "disabledPermission": False,
        },
    )

    assert [tool["function"]["name"] for tool in tools] == ["enabledAction"]


def test_permissionless_actions_remain_available() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    manager.set_allowed_actions({})
    manager.registerAction(
        "permissionlessAction",
        "Test action",
        {},
        lambda args, states: "done",
    )

    tools = manager.getToolsList("ship", True, False, False, {})

    assert [tool["function"]["name"] for tool in tools] == [
        "permissionlessAction"
    ]


def test_station_actions_require_docked_status() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    manager.registerAction(
        "stationAction",
        "Test station action",
        {},
        lambda args, states: "done",
        action_type="in_station",
    )

    undocked_tools = manager.getToolsList("mainship", True, False, False)
    docked_tools = manager.getToolsList("mainship", True, False, False, in_station=True)
    fighter_tools = manager.getToolsList("fighter", True, False, False, in_station=True)

    assert undocked_tools == []
    assert [tool["function"]["name"] for tool in docked_tools] == ["stationAction"]
    assert fighter_tools == []


def test_action_registrations_do_not_leak_between_sessions() -> None:
    first_session = ActionManager(action_cache=MemoryActionCache())
    first_session.registerAction("pluginAction", "Plugin action", {}, lambda args, states: "done")

    second_session = ActionManager(action_cache=MemoryActionCache())

    assert second_session.getToolsList("ship", True, True, True) == []
    assert "ERROR" in second_session.runAction(make_tool_call("pluginAction"), {})["content"]


def test_default_cache_clear_preserves_legacy_store(monkeypatch) -> None:
    cache = MemoryActionCache()
    cache.set("example", {"status": "suggested"})

    def open_store(name):
        assert name == "action_cache"
        return cache

    monkeypatch.setattr("src.lib.ActionManager.KeyValueStore", open_store)
    assert ActionManager().action_cache is cache
    ActionManager.clear_action_cache()
    assert cache.get("example") is None


def test_cache_predictions_and_clearing_are_scoped_to_the_supplied_store() -> None:
    first_cache = MemoryActionCache()
    second_cache = MemoryActionCache()
    first_session = ActionManager(action_cache=first_cache)
    second_session = ActionManager(action_cache=second_cache)
    for session in (first_session, second_session):
        session.registerAction("testAction", "Test action", {}, lambda args, states: "done")

    first_tools = first_session.getToolsList("mainship", True, False, False)
    second_tools = second_session.getToolsList("mainship", True, False, False)
    user_input = "Run the test action"
    first_action = make_tool_call("testAction", {"value": 1})
    second_action = make_tool_call("testAction", {"value": 2})

    first_session.suggest_action_for_cache(user_input, first_action, first_tools)
    assert first_session.has_action_in_cache(user_input, first_action, first_tools) == "suggested"
    first_session.confirm_action_in_cache(user_input, first_action, first_tools)
    assert second_session.predict_action(user_input, second_tools) is None

    second_session.prefill_action_in_cache(user_input, second_action, second_tools[0])

    first_prediction = first_session.predict_action(user_input, first_tools)
    assert first_prediction is not None
    assert first_prediction[0].function == first_action.function

    ActionManager.clear_action_cache(first_cache)

    assert first_session.predict_action(user_input, first_tools) is None
    second_prediction = second_session.predict_action(user_input, second_tools)
    assert second_prediction is not None
    assert second_prediction[0].function == second_action.function


@pytest.mark.parametrize("action_type", ["ship", "global", "web", "ui"])
def test_category_toggles_remove_tools_from_model_list(action_type: str) -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    manager.registerAction("testAction", "Test", {}, lambda args, states: "done", action_type)
    enabled_category = {"ship": 0, "global": 0, "web": 1, "ui": 2}[action_type]
    toggles = [False, False, False]

    assert manager.getToolsList("mainship", *toggles) == []
    toggles[enabled_category] = True
    assert [tool["function"]["name"] for tool in manager.getToolsList("mainship", *toggles)] == ["testAction"]
    toggles[enabled_category] = False
    assert manager.getToolsList("mainship", *toggles) == []


def test_dynamic_plugin_toggle_hides_and_prevents_execution() -> None:
    manager = ActionManager(action_cache=MemoryActionCache())
    settings = {"actions": True}
    calls = []
    manager.registerAction(
        "pluginAction", "Plugin action", {}, lambda args, states: calls.append(args),
        action_type="global", is_enabled=lambda: settings["actions"],
    )

    assert len(manager.getToolsList("mainship", True, False, False)) == 1
    settings["actions"] = False

    assert manager.getToolsList("mainship", True, False, False) == []
    assert "disabled" in manager.runAction(make_tool_call("pluginAction"), {})["content"]
    assert calls == []
