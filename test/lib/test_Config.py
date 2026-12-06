import ast
from copy import deepcopy
import json
from pathlib import Path
import sys
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import lib.Config as ConfigModule
from lib.Config import (
    default_allowed_actions,
    migrate,
)


@pytest.fixture(autouse=True)
def mock_audio_device_enumeration(monkeypatch):
    monkeypatch.setattr(ConfigModule, 'get_audio_device_labels', lambda direction: {'default': 'System default'})


@pytest.fixture
def audio_device_labels(monkeypatch):
    labels = {
        'input': {'default': 'System default', 'source-usb': 'USB microphone (Full device name)'},
        'output': {'default': 'System default', 'sink-usb': 'USB speakers (Full device name)'},
    }
    monkeypatch.setattr(ConfigModule, 'get_audio_device_labels', labels.__getitem__)
    return labels


@pytest.mark.parametrize('selection', ['USB microphone', 'USB microphone (Full device name)'])
def test_audio_device_migration_upgrades_unique_full_or_truncated_name(audio_device_labels, selection):
    data = {'input_device_name': selection, 'output_device_name': 'USB speakers'}
    assert ConfigModule.migrate_audio_devices(data) is True
    assert data == {'input_device_name': 'source-usb', 'output_device_name': 'sink-usb'}
    assert ConfigModule.migrate_audio_devices(data) is False


@pytest.mark.parametrize('selection', [None, '', 'pulse', 'default', 'source-usb', 'missing microphone', 'microphone', 'usb microphone'])
def test_audio_device_migration_preserves_defaults_ids_and_unmatched_names(audio_device_labels, selection):
    data = {'input_device_name': selection}
    assert ConfigModule.migrate_audio_devices(data) is False
    assert data == {'input_device_name': selection}


def test_audio_device_migration_rejects_ambiguous_prefixes_and_duplicate_names(audio_device_labels):
    audio_device_labels['input']['source-other'] = 'USB microphone (Another device)'
    data = {'input_device_name': 'USB microphone', 'output_device_name': 'USB speakers'}
    assert ConfigModule.migrate_audio_devices(data) is True
    assert data == {'input_device_name': 'USB microphone', 'output_device_name': 'sink-usb'}
    audio_device_labels['input']['source-other'] = audio_device_labels['input']['source-usb']
    data['input_device_name'] = audio_device_labels['input']['source-usb']
    assert ConfigModule.migrate_audio_devices(data) is False
    assert data['input_device_name'] == audio_device_labels['input']['source-usb']


def test_audio_device_migration_prioritizes_exact_ids_and_ignores_default_label(audio_device_labels):
    audio_device_labels['input']['source-other'] = 'source-usb matches a name too'
    data = {'input_device_name': 'source-usb', 'output_device_name': 'System'}
    assert ConfigModule.migrate_audio_devices(data) is False
    assert data == {'input_device_name': 'source-usb', 'output_device_name': 'System'}


def test_audio_device_migration_does_not_match_the_other_direction(audio_device_labels):
    data = {'input_device_name': 'USB speakers', 'output_device_name': 'USB microphone'}
    assert ConfigModule.migrate_audio_devices(data) is False
    assert data == {'input_device_name': 'USB speakers', 'output_device_name': 'USB microphone'}


@pytest.mark.parametrize(('platform', 'encoding', 'selection', 'migrated'), [
    ('win32', 'cp1250', 'HangszĂłrĂłk (Creative SB X-Fi)', True),
    ('win32', 'cp1252', 'HangszÃ³rÃ³k', True),
    ('win32', 'cp1250', 'Hangszórók', True),
    ('linux', 'cp1250', 'HangszĂłrĂłk', False),
])
def test_audio_migration_recovers_legacy_windows_device_names(
    audio_device_labels, monkeypatch, platform, encoding, selection, migrated,
):
    monkeypatch.setattr(ConfigModule.sys, 'platform', platform)
    monkeypatch.setattr(ConfigModule.locale, 'getencoding', lambda: encoding)
    audio_device_labels['output']['sink-usb'] = 'Hangszórók (Creative SB X-Fi)'
    data = {'output_device_name': selection}

    assert ConfigModule.migrate_audio_devices(data) is migrated
    assert data['output_device_name'] == ('sink-usb' if migrated else selection)


def test_audio_migration_rejects_ambiguous_windows_device_names(audio_device_labels, monkeypatch):
    monkeypatch.setattr(ConfigModule.sys, 'platform', 'win32')
    monkeypatch.setattr(ConfigModule.locale, 'getencoding', lambda: 'cp1250')
    audio_device_labels['output']['sink-usb'] = 'Hangszórók (Creative SB X-Fi)'
    audio_device_labels['output']['sink-other'] = 'HangszĂłrĂłk (Another device)'
    data = {'output_device_name': 'HangszĂłrĂłk'}

    assert ConfigModule.migrate_audio_devices(data) is False
    assert data['output_device_name'] == 'HangszĂłrĂłk'


def test_load_config_persists_audio_migration_and_preserves_ambiguous_selection(audio_device_labels, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = ConfigModule.load_config()
    config['commander_name'] = 'Audio migration test'
    config['input_device_name'] = 'USB microphone'
    config['output_device_name'] = 'USB speakers'
    audio_device_labels['output']['sink-other'] = 'USB speakers (Another device)'
    ConfigModule.save_config(config)

    loaded = ConfigModule.load_config()
    assert loaded['commander_name'] == 'Audio migration test'
    assert loaded['input_device_name'] == 'source-usb'
    assert loaded['output_device_name'] == 'USB speakers'
    assert json.loads(Path('config.json').read_text()) == loaded
    assert ConfigModule.load_config() == loaded
    assert not Path('config.bak.json').exists()


def test_config_save_preserves_previous_file_until_replacement(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = ConfigModule.load_config()
    path = Path('config.json')
    original = path.read_bytes()
    config['commander_name'] = 'New commander'

    def interrupted_dump(data, file, **kwargs):
        file.write('{"plugin_settings":')
        file.flush()
        assert path.read_bytes() == original
        raise OSError('Interrupted write')

    with monkeypatch.context() as patch:
        patch.setattr(ConfigModule.json, 'dump', interrupted_dump)
        with pytest.raises(OSError, match='Interrupted write'):
            ConfigModule.save_config(config)

    assert path.read_bytes() == original
    assert not list(tmp_path.glob('.config.*.tmp'))
    ConfigModule.save_config(config)
    assert json.loads(path.read_bytes()) == config


def test_config_save_rejects_plugin_only_snapshot(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = ConfigModule.load_config()
    path = Path('config.json')
    original = path.read_bytes()
    incomplete = {
        'config_version': config['config_version'],
        'plugin_settings': {'example': {'settings_version': 1}},
    }

    with pytest.raises(ValueError, match='incomplete application config'):
        ConfigModule.save_config(incomplete)  # type: ignore[arg-type]

    assert path.read_bytes() == original


@pytest.mark.parametrize(('version_field', 'existing_backup'), [
    ('', False),
    ('"config_version": null, ', True),
    ('"config_version": 23, ', True),
])
def test_load_config_backs_up_original_before_version_migration(version_field, existing_backup, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    original = ('{\r\n' + version_field + '"commander_name": "Léa"\r\n}\r\n').encode('utf-8')
    Path('config.json').write_bytes(original)
    backup = Path('config.bak.json')
    if existing_backup:
        backup.write_bytes(b'{"older_backup": true}')

    def check_backup_then_migrate(data):
        assert backup.read_bytes() == original
        return migrate(data)

    monkeypatch.setattr(ConfigModule, 'migrate', check_backup_then_migrate)
    loaded = ConfigModule.load_config()

    assert loaded['config_version'] == 24
    assert loaded['commander_name'] == 'Léa'


@pytest.mark.parametrize('version', [24, 25])
def test_load_config_leaves_backup_untouched_without_version_upgrade(version, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path('config.json').write_text(json.dumps({'config_version': version}), encoding='utf-8')
    backup = Path('config.bak.json')
    backup.write_bytes(b'{"older_backup": true}')

    assert ConfigModule.load_config()['config_version'] == version
    assert backup.read_bytes() == b'{"older_backup": true}'


def test_load_config_migrates_if_backup_replacement_fails(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path('config.json').write_bytes(b'{"config_version": 23, "commander_name": "Keep settings"}')
    backup = Path('config.bak.json')
    backup.write_bytes(b'{"older_backup": true}')

    def fail_replace(self, target):
        raise PermissionError('Cannot replace backup')

    monkeypatch.setattr(Path, 'replace', fail_replace)
    loaded = ConfigModule.load_config()

    assert loaded['config_version'] == 24
    assert loaded['commander_name'] == 'Keep settings'
    assert backup.read_bytes() == b'{"older_backup": true}'
    assert not list(tmp_path.glob('.config.bak.*'))


def test_backup_import_upgrades_audio_selections_before_save_and_emit(audio_device_labels, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = ConfigModule.load_config()
    messages = []
    monkeypatch.setattr(ConfigModule, 'emit_message', lambda kind, **payload: messages.append(payload))
    updated = ConfigModule.update_config(config, {'input_device_name': 'USB microphone', 'output_device_name': 'USB speakers'})
    assert updated['input_device_name'] == 'source-usb'
    assert updated['output_device_name'] == 'sink-usb'
    assert messages[-1]['config'] == updated
    assert json.loads(Path('config.json').read_text()) == updated


def test_audio_migration_preserves_loaded_config_if_save_fails(audio_device_labels, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    config = ConfigModule.load_config()
    config['commander_name'] = 'Keep loaded settings'
    config['input_device_name'] = 'USB microphone'
    ConfigModule.save_config(config)

    def fail_save(config):
        raise OSError('Read-only config')

    monkeypatch.setattr(ConfigModule, 'save_config', fail_save)
    loaded = ConfigModule.load_config()
    assert loaded['commander_name'] == 'Keep loaded settings'
    assert loaded['input_device_name'] == 'source-usb'


def test_action_defaults_match_registered_permissions() -> None:
    actions_source = (
        ROOT_DIR / "src" / "lib" / "actions" / "Actions.py"
    ).read_text(encoding="utf-8")
    registered_permissions = {
        keyword.value.value
        for node in ast.walk(ast.parse(actions_source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "registerAction"
        for keyword in node.keywords
        if keyword.arg == "permission"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
    }

    assert set(default_allowed_actions) == registered_permissions


def test_migrate_removes_tools_var_and_migrates_providers() -> None:
    migrated = migrate({
        "config_version": 20,
        "tools_var": False,
        "allowed_actions": {},
        "api_key": "secret",
        "llm_provider": "openai",
        "llm_model_name": "custom-model",
        "llm_endpoint": "https://example.test/v1",
        "llm_api_key": "override",
        "llm_temperature": 0.5,
        "llm_reasoning_effort": "low",
        "tts_provider": "edge-tts",
    })

    assert migrated["config_version"] == 24
    assert "tools_var" not in migrated
    assert migrated["llm_provider"] == "plugin:7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61:llm"
    assert migrated["tts_provider"] == "plugin:e2d57ec0-56f5-45de-88ed-621d4a28d7b5:tts"
    settings = migrated["plugin_settings"]["7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61"]
    assert settings["api_key"] == "override"
    assert settings["llm_model"] == "custom-model"
    assert settings["llm_endpoint"] == "https://example.test/v1"
    assert settings["llm_api_key"] == "override"
    assert "llm_model_name" not in migrated
    assert "llm_endpoint" not in migrated


def test_migrate_tools_var_to_selected_provider_tool_toggles() -> None:
    migrated = migrate({
        "config_version": 21,
        "tools_var": False,
        "llm_provider": "openrouter",
        "agent_llm_provider": "custom",
    })

    openrouter = migrated["plugin_settings"]["a9d9fb7a-18df-4602-bf7d-53f3486f7d18"]
    compatible = migrated["plugin_settings"]["64a79751-078d-48c6-9540-193afde6c469"]
    assert openrouter["llm_tools_enabled"] is False
    assert compatible["custom_agent_llm_tools_enabled"] is False
    assert "tools_var" not in migrated


def test_migrate_removes_tools_var_from_current_config() -> None:
    migrated = migrate({
        "config_version": 23,
        "tools_var": True,
    })

    assert migrated["config_version"] == 24
    assert "tools_var" not in migrated


def test_migrate_character_voice_settings_for_selected_provider() -> None:
    provider = "plugin:d17f20f6-2514-4a1f-9e54-2a3c089f5c2b:tts"
    migrated = migrate({
        "config_version": 23,
        "tts_provider": provider,
        "characters": [{
            "name": "Commander",
            "tts_voice": "en_diana_happy",
            "tts_prompt": "Sound calm.",
            "tts_voice_settings": {"plugin:other:tts": {"voice": "other"}},
        }],
        "plugin_settings": {
            "d17f20f6-2514-4a1f-9e54-2a3c089f5c2b": {"tts_voice": "ignored-global"},
        },
    })

    character = migrated["characters"][0]
    assert character["tts_voice_settings"] == {
        "plugin:other:tts": {"voice": "other"},
        provider: {"voice": "en_diana_happy", "instructions": "Sound calm."},
    }
    assert "tts_voice" not in migrated["plugin_settings"]["d17f20f6-2514-4a1f-9e54-2a3c089f5c2b"]
    assert "tts_voice" not in character
    assert "tts_prompt" not in character


def test_current_character_does_not_remigrate_legacy_voice_to_new_provider() -> None:
    stored = {"plugin:old:tts": {"voice": "old-voice", "instructions": "old style"}}
    migrated = migrate({
        "config_version": 24,
        "tts_provider": "plugin:new:tts",
        "characters": [{"tts_voice": "old-voice", "tts_prompt": "old style", "tts_voice_settings": stored}],
    })
    assert migrated["characters"] == [{"tts_voice_settings": stored}]
    assert migrate(deepcopy(migrated)) == migrated


def test_new_character_inherits_provider_defaults_without_voice_overrides() -> None:
    character = ConfigModule.getDefaultCharacter({
        "tts_provider": "plugin:new:tts", "active_character_index": 0,
        "characters": [{"tts_voice": "old-voice", "tts_voice_settings": {"plugin:old:tts": {"voice": "old-voice"}}}],
    })
    assert character["tts_voice_settings"] == {}
    assert "tts_voice" not in character
    assert "tts_prompt" not in character


def test_character_voice_settings_survive_default_merge() -> None:
    provider_settings = {"plugin:example:tts": {"voice": "sample.wav", "style": "warm"}}
    merged = ConfigModule.merge_config_data(
        {"tts_voice": "nova", "tts_voice_settings": {}},
        {"tts_voice": "sample.wav", "tts_voice_settings": provider_settings},
    )

    assert merged["tts_voice_settings"] == provider_settings


def test_provider_migration_preserves_third_party_settings() -> None:
    third_party = {"token": "value", "nested": {"enabled": True}}
    migrated = migrate({
        "config_version": 21,
        "api_key": "global",
        "llm_provider": "local-ai-server",
        "llm_model_name": "local-model",
        "llm_endpoint": "http://localhost:1234/v1",
        "llm_api_key": "",
        "llm_temperature": 0.0,
        "llm_reasoning_effort": "default",
        "plugin_settings": {"third-party": third_party.copy()},
    })

    assert migrated["plugin_settings"]["third-party"] == third_party
    assert migrated["llm_provider"] == "plugin:64a79751-078d-48c6-9540-193afde6c469:local-llm"
    settings = migrated["plugin_settings"]["64a79751-078d-48c6-9540-193afde6c469"]
    assert settings["local_llm_model"] == "local-model"
    assert settings["local_llm_endpoint"] == "http://localhost:1234/v1"
    assert settings["local_llm_api_key"] == "global"
    assert settings["local_llm_temperature"] == 0.0


def test_provider_migration_preserves_recognizable_unselected_builtin_settings() -> None:
    migrated = migrate({
        "config_version": 21,
        "api_key": "global",
        "llm_provider": "plugin:third-party:llm",
        "llm_model_name": "remembered-openai-model",
        "llm_endpoint": "https://api.openai.com/v1",
        "llm_api_key": "remembered-key",
        "llm_temperature": 0.4,
        "llm_reasoning_effort": "low",
    })

    assert migrated["llm_provider"] == "plugin:third-party:llm"
    settings = migrated["plugin_settings"]["7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61"]
    assert settings["llm_model"] == "remembered-openai-model"
    assert settings["llm_api_key"] == "remembered-key"
    assert settings["llm_temperature"] == 0.4


def test_provider_migration_does_not_guess_lookalike_endpoint_ownership() -> None:
    migrated = migrate({
        "config_version": 21,
        "llm_provider": "plugin:third-party:llm",
        "llm_model_name": "third-party-model",
        "llm_endpoint": "https://api.openai.com.example.test/v1",
    })

    assert "7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61" not in migrated.get("plugin_settings", {})


def test_backup_import_does_not_restore_removed_provider_keys(monkeypatch) -> None:
    monkeypatch.setattr(ConfigModule, "emit_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(ConfigModule, "save_config", lambda config: None)
    current = {"config_version": 24, "plugin_settings": {}}

    updated = ConfigModule.update_config(current, {
        "config_version": 21,
        "api_key": "secret",
        "llm_provider": "openai",
        "llm_model_name": "legacy-model",
        "llm_endpoint": "https://legacy.test/v1",
        "llm_api_key": "",
        "llm_temperature": 1.0,
        "llm_reasoning_effort": "none",
    })

    assert "llm_model_name" not in updated
    assert "llm_endpoint" not in updated
    assert updated["llm_provider"].endswith(":llm")
    assert updated["plugin_settings"]["7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61"]["llm_model"] == "legacy-model"


def test_versionless_backup_import_migrates_legacy_providers(monkeypatch) -> None:
    monkeypatch.setattr(ConfigModule, "emit_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(ConfigModule, "save_config", lambda config: None)
    current = {"config_version": 24, "plugin_settings": {}, "characters": []}

    updated = ConfigModule.update_config(current, {
        "commander_name": "Test",
        "characters": [],
        "active_character_index": 0,
        "api_key": "secret",
        "llm_provider": "openai",
        "llm_model_name": "legacy-model",
        "llm_endpoint": "https://api.openai.com/v1",
        "llm_api_key": "",
        "llm_temperature": 1.0,
        "llm_reasoning_effort": "none",
    })

    assert updated["config_version"] == 24
    assert updated["llm_provider"].endswith(":llm")
    assert updated["plugin_settings"]["7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61"]["llm_model"] == "legacy-model"
    assert "llm_model_name" not in updated


def test_default_config_uses_plugins_and_has_no_legacy_provider_settings(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)

    config = ConfigModule.load_config()

    assert config["input_device_name"] == "default"
    assert config["output_device_name"] == "default"
    assert config["llm_provider"].startswith("plugin:")
    assert config["agent_llm_provider"].startswith("plugin:")
    assert config["embedding_provider"].startswith("plugin:")
    assert "tools_var" not in config
    assert not set(ConfigModule.LEGACY_PROVIDER_SETTING_KEYS).intersection(config)


@pytest.mark.parametrize("version", [None, 5, 12, 21])
def test_legacy_json_config_loads_then_migrates_through_current_provider_plugins(version, monkeypatch, tmp_path) -> None:
    from lib.PluginManager import PluginManager
    from plugins.OpenAIPlugin import OPENAI_PLUGIN_GUID, OpenAIPlugin
    from plugins.GoogleAIStudioPlugin import (
        GOOGLE_AI_STUDIO_PLUGIN_GUID, GoogleAIStudioPlugin,
    )

    third_party = {"settings_version": 9, "token": "keep", "nested": {"enabled": False}}
    legacy = {
        "commander_name": "Legacy Commander",
        "characters": [{"name": "Default", "tts_voice": "Kore", "tts_prompt": "Warm and calm."}],
        "llm_provider": "openai", "llm_model_name": "gpt-5.4-nano", "llm_api_key": "openai-secret",
        "llm_endpoint": "https://api.openai.com/v1", "llm_temperature": 0.0, "llm_reasoning_effort": "none",
        "agent_llm_provider": "google-ai-studio", "agent_llm_model_name": "gemini-3.1-flash-lite-preview",
        "agent_llm_api_key": "google-secret", "agent_llm_temperature": 0.35, "agent_llm_reasoning_effort": "low",
        "vision_provider": "google-ai-studio", "vision_model_name": "gemini-2.5-flash",
        "vision_api_key": "google-secret", "vision_temperature": 0.0, "vision_reasoning_effort": "low",
        "stt_provider": "openai", "stt_model_name": "gpt-4o-mini-transcribe", "stt_api_key": "openai-secret",
        "stt_language": "en", "stt_custom_prompt": "Elite Dangerous",
        "tts_provider": "google-ai-studio", "tts_model_name": "gemini-3.8-flash-lite-tts", "tts_api_key": "google-secret",
        "embedding_provider": "openai", "embedding_model_name": "text-embedding-3-large",
        "embedding_api_key": "openai-secret", "plugin_settings": {"third-party": deepcopy(third_party)},
    }
    if version is not None:
        legacy["config_version"] = version
        legacy["active_character_index"] = 0
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.json").write_text(json.dumps(legacy), encoding="utf-8")
    config = ConfigModule.load_config()

    assert config["config_version"] == 24
    assert not set(ConfigModule.LEGACY_PROVIDER_SETTING_KEYS).intersection(config)
    assert config["llm_provider"] == f"plugin:{OPENAI_PLUGIN_GUID}:llm"
    assert config["agent_llm_provider"] == f"plugin:{GOOGLE_AI_STUDIO_PLUGIN_GUID}:agent-llm"
    assert config["vision_provider"] == f"plugin:{GOOGLE_AI_STUDIO_PLUGIN_GUID}:vlm"
    assert config["tts_provider"] == f"plugin:{GOOGLE_AI_STUDIO_PLUGIN_GUID}:tts"
    assert "settings_version" not in config["plugin_settings"][OPENAI_PLUGIN_GUID]
    assert "settings_version" not in config["plugin_settings"][GOOGLE_AI_STUDIO_PLUGIN_GUID]
    assert config["plugin_settings"]["third-party"] == third_party
    voice = config["characters"][0]["tts_voice_settings"][config["tts_provider"]]
    assert voice == {"voice": "Kore", "instructions": "Warm and calm."}

    manager = PluginManager(config)
    manager.load_default_plugins()
    openai = manager.plugin_list[OPENAI_PLUGIN_GUID]
    google = manager.plugin_list[GOOGLE_AI_STUDIO_PLUGIN_GUID]
    assert openai.settings["settings_version"] == OpenAIPlugin.settings_schema_version
    assert google.settings["settings_version"] == GoogleAIStudioPlugin.settings_schema_version
    assert openai.settings["api_key"] == "openai-secret"
    assert google.settings["api_key"] == "google-secret"
    assert openai.settings["llm_model"] == "gpt-5.4-nano"
    assert openai.settings["llm_temperature"] == 0.0
    assert openai.settings["stt_model"] == "gpt-4o-mini-transcribe"
    assert openai.settings["stt_language"] == "en"
    assert openai.settings["stt_prompt"] == "Elite Dangerous"
    assert google.settings["agent_llm_model"] == "gemini-3.1-flash-lite-preview"
    assert google.settings["agent_llm_custom_temperature"] is True
    assert google.settings["vlm_model"] == "gemini-2.5-flash"
    assert google.settings["vlm_temperature"] == 0.0
    assert google.settings["vlm_custom_temperature"] is True
    assert google.settings["tts_model"] == "gemini-3.8-flash-lite-tts"
    assert config["plugin_settings"]["third-party"] == third_party
    assert config["characters"][0]["tts_voice_settings"][config["tts_provider"]] == voice
    assert openai.create_model("llm", openai.settings).client.api_key == "openai-secret"
    assert google.create_model("agent-llm", google.settings).client.api_key == "google-secret"

    # Save and reload the fully migrated result: neither migration stage repeats.
    ConfigModule.save_config(config)
    saved = deepcopy(config)
    reloaded = ConfigModule.load_config()
    second_manager = PluginManager(reloaded)
    second_manager.load_default_plugins()
    assert reloaded == saved
    assert second_manager.settings_migrated is False


def test_legacy_handoff_preserves_existing_plugin_values_and_version() -> None:
    guid = "7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61"
    existing = {"settings_version": 2, "api_key": "plugin-key", "llm_model": "gpt-6-sol", "llm_temperature": 0.8}
    migrated = migrate({
        "config_version": 21, "api_key": "old-key", "llm_provider": "openai",
        "llm_model_name": "gpt-5.4-nano", "llm_temperature": 0.0,
        "plugin_settings": {guid: deepcopy(existing)},
    })
    assert migrated["plugin_settings"][guid] == existing


def test_current_config_keeps_vision_plugin_selection_when_disabled() -> None:
    provider = "plugin:51f1df0c-479d-4f0f-a585-57c08d9e1901:vlm"
    migrated = migrate({"config_version": 24, "vision_var": False, "vision_provider": provider})
    assert migrated["vision_provider"] == provider
    legacy = migrate({"config_version": 21, "vision_var": False, "vision_provider": "google-ai-studio"})
    assert legacy["vision_provider"] == "none"


@pytest.mark.parametrize("provider", ["openai", "google-ai-studio"])
def test_very_old_shared_key_config_does_not_require_role_api_key(provider) -> None:
    migrated = migrate({
        "config_version": 5, "api_key": "shared-secret", "llm_provider": provider, "characters": [],
    })
    guid = "7f6f8e98-576f-4d1d-9d87-0f8f7f2f3c61" if provider == "openai" else "51f1df0c-479d-4f0f-a585-57c08d9e1901"
    assert migrated["plugin_settings"][guid]["api_key"] == "shared-secret"
    assert migrated["plugin_settings"][guid]["embedding_api_key"] == "shared-secret"
