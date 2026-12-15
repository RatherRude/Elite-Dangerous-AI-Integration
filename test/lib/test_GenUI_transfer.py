from pathlib import Path
import sys
from types import SimpleNamespace

import pysqlite3 as sqlite3
import pytest
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.lib import Database, GenUI, Config as ConfigModule
from src.lib.actions import actions_genui
from src.lib.ActionManager import ActionManager
from openai.types.chat import ChatCompletionMessageFunctionToolCall


CODE = "// COMPONENT: App\nconst App = ({ state, theme }) => html`<div style=${{color: 'var(--ui-primary)'}}>${state?.Cargo?.Count ?? 0}</div>`;\n// END COMPONENT: App"


def layout(code=CODE):
    return {"format": "covas-next-genui", "version": 1, "code": code}


def consume(generator):
    while True:
        try:
            next(generator)
        except StopIteration as result:
            return result.value


@pytest.fixture
def transfer(monkeypatch):
    connection = sqlite3.connect(":memory:")
    monkeypatch.setattr(Database.default_connection_provider, "get_connection", lambda: connection)
    messages = []
    monkeypatch.setattr(actions_genui, "send_message", messages.append)
    calls = []

    def validate(code, state):
        calls.append((code, state))
        return True, "<div></div>"

    monkeypatch.setattr(actions_genui, "get_validator", lambda: SimpleNamespace(validate=validate))
    monkeypatch.setattr(actions_genui, "_genui_manager", None)
    manager = actions_genui.GenUIManager()
    yield manager, messages, calls
    connection.close()


def test_export_preserves_entire_component_collection(transfer):
    manager, _, _ = transfer
    components = {"App": "const App = () => html`<${Widget} />`;", "Widget": "const Widget = () => html`<div />`;"}
    code = GenUI._compose_component_code(components)
    manager._store.commit(manager.STORE_KEY, code, "private instruction", "1.1")
    exported = manager.export_ui()
    assert exported["code"] == code
    assert GenUI._initialize_component_collection(exported["code"]) == components
    assert set(exported) == {"format", "version", "exported_at", "code"}
    assert exported["format"] == "covas-next-genui"
    assert exported["version"] == 1


def test_import_updates_storage_and_frontend_and_can_be_undone(transfer):
    manager, messages, calls = transfer
    manager.init()
    manager.import_ui(layout(), {})
    assert manager.current_code == CODE
    assert manager._store.get_latest(manager.STORE_KEY).code == CODE
    assert messages[-1]["code"] == CODE
    assert calls == [(CODE, {})]
    result = consume(manager.generate(None, {}, undo=True))
    assert "reverted" in result
    assert manager.current_code == actions_genui.DEFAULT_UI_CODE
    assert messages[-1]["code"] == actions_genui.DEFAULT_UI_CODE


def test_first_import_preserves_default_for_undo(transfer):
    manager, _, _ = transfer
    manager.import_ui(layout(), {})
    assert len(manager._store.get_history(manager.STORE_KEY)) == 2
    assert "reverted" in consume(manager.generate(None, {}, undo=True))


@pytest.mark.parametrize("data", [None, [], {}, {**layout(), "format": "other"}, {**layout(), "version": 2},
                                      {**layout(), "version": True}, layout(""), layout(" "), layout(123)])
def test_invalid_import_never_updates_layout(transfer, data):
    manager, messages, calls = transfer
    with pytest.raises(ValueError):
        manager.import_ui(data, {})
    assert not calls
    assert not messages
    assert manager._store.get_latest(manager.STORE_KEY) is None


def test_import_limits_utf8_code_size(transfer):
    manager, _, calls = transfer
    with pytest.raises(ValueError, match="size limit"):
        manager.import_ui(layout("é" * (512 * 1024 + 1)), {})
    assert not calls


def test_failed_validation_preserves_existing_layout(transfer, monkeypatch):
    manager, messages, _ = transfer
    manager.init()
    messages.clear()
    monkeypatch.setattr(actions_genui, "get_validator", lambda: SimpleNamespace(validate=lambda *_: (False, "No App")))
    with pytest.raises(ValueError, match="No App"):
        manager.import_ui(layout(), {})
    assert not messages
    assert manager.current_code == actions_genui.DEFAULT_UI_CODE
    assert len(manager._store.get_history(manager.STORE_KEY)) == 1


def test_import_passes_current_projected_state_to_validation(transfer):
    class Cargo(BaseModel):
        Count: int

    manager, _, calls = transfer
    manager.import_ui(layout(), {"Cargo": Cargo(Count=4)})
    assert calls[-1][1] == {"Cargo": {"Count": 4}}


def test_import_refuses_to_race_with_generation(transfer):
    manager, _, calls = transfer
    with manager._edit_lock:
        with pytest.raises(ValueError, match="finish"):
            manager.import_ui(layout(), {})
        assert "finish" in consume(manager.generate("show cargo", {}))
    assert not calls


def test_transfer_commands_work_before_start_and_correlate_responses(transfer):
    manager, messages, _ = transfer
    assert actions_genui.handle_genui_command({"type": "import_genui", "request_id": "import-1", "data": layout()})
    assert messages[-1]["request_id"] == "import-1"
    assert messages[-1]["success"] is True
    assert actions_genui.handle_genui_command({"type": "export_genui", "request_id": "export-1"})
    assert messages[-1]["type"] == "genui_exported"
    assert messages[-1]["request_id"] == "export-1"
    assert messages[-1]["data"]["code"] == CODE
    assert actions_genui.handle_genui_command({"type": "get_genui"})
    assert messages[-1]["code"] == CODE
    assert not actions_genui.handle_genui_command({"type": "unrelated"})


def test_import_command_updates_running_manager(transfer, monkeypatch):
    manager, messages, _ = transfer
    manager.init()
    monkeypatch.setattr(actions_genui, "_genui_manager", manager)
    actions_genui.handle_genui_command({"type": "import_genui", "data": layout()})
    assert manager.current_code == CODE
    assert messages[-1]["type"] == "genui_imported"
    assert messages[-1]["success"] is True


def test_command_reports_failure_without_crashing(transfer):
    _, messages, _ = transfer
    actions_genui.handle_genui_command({"type": "import_genui", "request_id": "bad", "data": {}})
    assert messages[-1]["request_id"] == "bad"
    assert messages[-1]["success"] is False


def test_genui_settings_have_defaults_and_survive_reload(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ConfigModule, "get_default_input_device_name", lambda: "default")
    monkeypatch.setattr(ConfigModule, "get_default_output_device_name", lambda: "default")
    monkeypatch.setattr(ConfigModule, "get_audio_device_labels", lambda _: {"default": "System default"})
    config = ConfigModule.load_config()
    assert config["overlay_show_hud"] is False
    assert config["genui_locked"] is False
    ConfigModule.update_config(config, {"overlay_show_hud": True, "genui_locked": True})
    loaded = ConfigModule.load_config()
    assert loaded["overlay_show_hud"] is True
    assert loaded["genui_locked"] is True


def test_locked_layout_is_still_loadable_and_manually_importable(transfer):
    manager, messages, _ = transfer
    manager.can_edit = lambda: False
    manager.init()
    manager.import_ui(layout(), {})
    assert manager.export_ui()["code"] == CODE
    assert messages[-1]["code"] == CODE
    assert "disabled or locked" in consume(manager.generate("change it", {}))
    assert "disabled or locked" in consume(manager.generate(None, {}, undo=True))
    assert manager.current_code == CODE


def test_live_policy_hides_tool_and_rejects_stale_calls(transfer):
    flags = {"enabled": True, "locked": False}
    action_manager = ActionManager()
    actions_genui.register_genui_actions(
        action_manager, None, None, None,
        is_enabled=lambda: flags["enabled"] and not flags["locked"],
    )

    def available():
        return action_manager.getToolsList("mainship", False, False, True)

    assert available()[0]["function"]["name"] == "generate_overlay_ui"
    call = ChatCompletionMessageFunctionToolCall(
        id="stale", type="function", function={"name": "generate_overlay_ui", "arguments": '{"undo":true}'},
    )
    flags["locked"] = True
    assert available() == []
    assert "disabled" in action_manager.runAction(call, {})["content"]
    flags["locked"] = False
    flags["enabled"] = False
    assert available() == []
    assert "disabled" in action_manager.runAction(call, {})["content"]
    flags["enabled"] = True
    assert len(available()) == 1


def test_lock_during_generation_prevents_commit(transfer, monkeypatch):
    manager, _, _ = transfer
    manager.init()
    policy = {"allowed": True}

    def iterate(*args):
        yield {"status": "generating"}
        return CODE, "<div />"

    monkeypatch.setattr(GenUI, "GenUIAgent", lambda **kwargs: SimpleNamespace(iterate_genui=iterate))
    monkeypatch.setattr(GenUI, "get_validator", lambda: None)
    generator = GenUI.generate_ui_code(
        "show cargo", {}, llm_model=object(), can_commit=lambda: policy["allowed"],
    )
    assert next(generator) == {"status": "generating"}
    policy["allowed"] = False
    with pytest.raises(RuntimeError, match="disabled or locked"):
        next(generator)
    assert manager._store.get_latest(manager.STORE_KEY).code == actions_genui.DEFAULT_UI_CODE


@pytest.fixture
def validator():
    # Exercise the actual QuickJS harness without downloading CDN libraries.
    result = GenUI.GenUIValidator.__new__(GenUI.GenUIValidator)
    result.bundle_code = """
        var preact = {}, htm = {};
        function html(strings, component, state, theme) { return { component, state, theme }; }
        function render(node) { return node.component({ state: node.state, theme: node.theme }); }
    """
    return result


def test_ssr_passes_theme_without_a_dom(validator):
    valid, output = validator.validate("const App = ({theme}) => theme.primary + ':' + theme.secondary;", {})
    assert valid
    assert output == "#ff7500:#14f5ff"


def test_ssr_rejects_missing_root(validator):
    valid, _ = validator.validate("const Helper = () => '';", {})
    assert not valid


def test_ssr_interrupts_unbounded_code(validator):
    valid, error = validator.validate("while (true) {}", {})
    assert not valid
    assert "interrupted" in error
