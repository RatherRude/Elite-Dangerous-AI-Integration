import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import plugins.OpenRouterModelCatalog as module
from plugins.OpenRouterModelCatalog import OpenRouterModelCatalog, REFRESH_SECONDS, RETRY_SECONDS


def model(id='example/free', output='text', inputs=None, price='0'):
    return {'id': id, 'architecture': {'input_modalities': inputs or ['text'], 'output_modalities': [output]},
            'pricing': {'prompt': price, 'completion': price}, 'endpoints': ['/api/v1/chat/completions']}


@pytest.fixture
def runtime(monkeypatch):
    timers, workers = [], []
    now = [1_800_000_000.0]

    class Timer:
        def __init__(self, delay, callback):
            self.delay, self.callback, self.cancelled = delay, callback, False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    class Thread:
        def __init__(self, *, target, **kwargs):
            workers.append(target)

        def start(self):
            pass

    monkeypatch.setattr(module.threading, 'Timer', Timer)
    monkeypatch.setattr(module.threading, 'Thread', Thread)
    monkeypatch.setattr(module.time, 'time', lambda: now[0])
    fetch = Mock(return_value=io.StringIO(json.dumps({'data': [model()]})))
    monkeypatch.setattr(module, 'urlopen', fetch)
    return now, timers, workers, fetch


def test_lazy_refresh_persistence_and_six_hour_schedule(tmp_path, runtime):
    now, timers, workers, fetch = runtime
    path = tmp_path / 'cache' / 'models.json'
    catalog = OpenRouterModelCatalog(path, Mock())
    catalog.set_active(False)
    assert not timers and not workers
    catalog.set_active(True)
    assert timers[-1].delay == 0
    timers[-1].callback()
    catalog.refresh()  # Coalesces rapid button clicks with the running request.
    assert len(workers) == 1
    workers.pop()()
    fetch.assert_called_once_with(module.CATALOG_URL, timeout=15)
    assert catalog.models == [model()]
    assert timers[-1].delay == REFRESH_SECONDS
    assert path.exists() and not path.with_suffix('.tmp').exists()

    restored = OpenRouterModelCatalog(path, Mock())
    restored.set_active(True)
    assert restored.models == [model()]
    assert timers[-1].delay == REFRESH_SECONDS
    now[0] += REFRESH_SECONDS
    timers[-1].callback()
    assert len(workers) == 1
    catalog.set_active(False)
    assert not catalog.active and catalog.timer is None


def test_deselection_cancels_timer_and_manual_refresh_works_when_unused(tmp_path, runtime):
    _, timers, workers, fetch = runtime
    catalog = OpenRouterModelCatalog(tmp_path / 'models.json', Mock())
    catalog.set_active(True)
    timer = timers[-1]
    catalog.set_active(False)
    assert timer.cancelled
    timer.callback()  # Even a timer already firing must respect deselection.
    assert not workers
    catalog.refresh()
    workers.pop()()
    assert catalog.models and catalog.timer is None
    fetch.assert_called_once()


@pytest.mark.parametrize('bad_response', [None, [], [{'id': 'broken'}]])
def test_failed_update_keeps_previous_cache_and_retries_with_backoff(tmp_path, runtime, bad_response):
    now, timers, workers, fetch = runtime
    path = tmp_path / 'models.json'
    cached = {'version': 1, 'updated_at': now[0] - REFRESH_SECONDS, 'models': [model()]}
    path.write_text(json.dumps(cached))
    catalog = OpenRouterModelCatalog(path, Mock())
    fetch.return_value = io.StringIO(json.dumps({'data': bad_response}))
    catalog.set_active(True)
    timers[-1].callback()
    workers.pop()()
    assert catalog.models == [model()]
    assert json.loads(path.read_text()) == cached
    assert 'Refresh failed' in catalog.error
    assert timers[-1].delay == RETRY_SECONDS
    catalog.set_active(True)
    assert not workers  # Ordinary settings changes do not retry.


def test_invalid_cache_and_disk_error_leave_safe_fallback(tmp_path, runtime, monkeypatch):
    _, _, workers, _ = runtime
    path = tmp_path / 'models.json'
    path.write_text('{broken')
    catalog = OpenRouterModelCatalog(path, Mock())
    assert not catalog.models and catalog.error
    monkeypatch.setattr(Path, 'replace', Mock(side_effect=OSError('disk full')))
    catalog.refresh()
    workers.pop()()
    assert not catalog.models and catalog.updated_at == 0 and catalog.error
    assert path.read_text() == '{broken'


def test_plugin_updates_choices_status_and_manager_messages(tmp_path, runtime, monkeypatch):
    import plugins.OpenRouterPlugin as plugin_module
    import lib.PluginManager as manager_module
    from lib.PluginBase import PluginManifest
    from lib.PluginManager import PluginManager
    from plugins.OpenRouterPlugin import OPENROUTER_PLUGIN_GUID as guid, OpenRouterPlugin

    _, timers, workers, fetch = runtime
    monkeypatch.setattr(plugin_module, 'get_cn_appdata_path', lambda: str(tmp_path))
    plugin = OpenRouterPlugin(PluginManifest(json.dumps({'guid': guid, 'name': 'OpenRouter'})))
    config = {'plugin_settings': {guid: {'settings_version': OpenRouterPlugin.settings_schema_version, 'tts_model': 'private/voice'}}, 'tts_provider': f'plugin:{guid}:tts'}
    manager = PluginManager(config)
    manager.plugin_list[guid] = manager._initialize_plugin_settings(plugin)
    emitted = []
    monkeypatch.setattr(manager_module, 'emit_message', lambda kind, **kwargs: emitted.append((kind, kwargs)))
    manager.register_settings()
    assert timers[-1].delay == 0
    fetch.return_value = io.StringIO(json.dumps({'data': [
        model('text/free'), model('text/paid', price='0.1'), model('vision/free', inputs=['image', 'text']),
        model('speech/free', 'speech'), model('speech/unknown', 'speech', price='-1'),
        model('transcription/free', 'transcription'), model('embedding/free', 'embeddings'),
    ]}))
    timers[-1].callback()
    assert 'Updating' in plugin.settings_config['grids'][0]['fields'][0]['content']
    workers.pop()()
    tts = manager.get_plugin_provider(guid, 'tts')
    from lib.PluginSettingDefinitions import settings_fields
    field = next(f for f in settings_fields(tts['settings_config'][0]['fields']) if f.get('key') == 'tts_model')
    assert field['type'] == 'search_select'
    labels = {o['value']: o['label'] for o in plugin.search_settings_options(field['search_callback'], '', 10)}
    assert labels['speech/free'].endswith('(Free)')
    assert '(Free)' not in labels['speech/unknown']
    assert 'private/voice' in labels
    assert config['plugin_settings'][guid]['tts_model'] == 'private/voice'
    assert '7 models cached' in plugin.settings_config['grids'][0]['fields'][0]['content']
    assert emitted[-2][0] == 'plugin_settings_configs'
    assert emitted[-1][0] == 'plugin_model_providers'
    manager.search_settings_options({'request_id': 'catalog-search', 'plugin_guid': guid,
                                     'callback': field['search_callback'], 'query': 'speech/free'})
    assert emitted[-1][0] == 'plugin_search_results'
    assert emitted[-1][1]['error'] is None
    assert emitted[-1][1]['options'][0]['value'] == 'speech/free'
    config['tts_provider'] = 'none'
    manager.on_settings_changed(config)
    assert 'paused' in plugin.settings_config['grids'][0]['fields'][0]['content']
    fetch.return_value = io.StringIO(json.dumps({'data': [model()]}))
    manager.on_settings_button(guid, 'refresh_models')
    assert len(workers) == 1
    workers.pop()()
    assert plugin._catalog.timer is None


def test_fuzzy_search_ranking_and_limits():
    from plugins.ProviderPluginHelpers import search_options
    options = [{'value': value, 'label': value, 'key': value, 'disabled': False} for value in (
        'openai/gpt-4o-mini', 'openai/gpt-4o', 'google/gemini-pro', 'google/gemini-flash', 'fish-audio/s3-pro',
    )]
    assert search_options(options, 'openai/gpt-4o', 1)[0]['value'] == 'openai/gpt-4o'
    assert search_options(options, 'gemni', 10)[0]['value'].startswith('google/gemini')
    assert search_options(options, 'GPT4M', 10)[0]['value'] == 'openai/gpt-4o-mini'
    assert search_options(options, 'google flash', 10)[0]['value'] == 'google/gemini-flash'
    assert len(search_options(options, '', 2)) == 2
    assert search_options(options, 'zzzzzzz', 10) == []
