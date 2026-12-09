import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import httpx
from openai import OpenAI
import pytest
import speech_recognition as sr

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import plugins.OpenRouterFreeSTT as module
import plugins.OpenRouterPlugin as plugin_module
from lib.Models import LLMError
from lib.PluginBase import PluginManifest
from plugins.OpenRouterFreeSTT import FreeSTTSelector, is_free_model
from plugins.OpenRouterPlugin import FREE_STT_PRESET, OpenRouterPlugin


def entry(id, price='0', **extra):
    return {'id': id, 'architecture': {'input_modalities': ['audio'], 'output_modalities': ['transcription']},
            'pricing': {'prompt': price, 'completion': price}, **extra}


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    now = [1_800_000_000.0]
    timers = []

    class Timer:
        def __init__(self, delay, callback):
            self.delay, self.callback, self.cancelled = delay, callback, False
            timers.append(self)
        def start(self): pass
        def cancel(self): self.cancelled = True

    monkeypatch.setattr(module.threading, 'Timer', Timer)
    monkeypatch.setattr(module.time, 'time', lambda: now[0])
    monkeypatch.setattr(plugin_module, 'get_cn_appdata_path', lambda: str(tmp_path))
    plugin = OpenRouterPlugin(PluginManifest(json.dumps({'guid': 'test', 'name': 'OpenRouter'})))
    plugin._catalog.models = [entry('free/fast'), entry('free/slow'), entry('free/unknown'), entry('paid/model', '0.1')]
    plugin._catalog.updated_at = now[0]
    plugin._catalog.ready.set()
    plugin._stt_selector.metrics = {
        'free/fast': {'latency': 0.1, 'remote_updated_at': now[0]},
        'free/slow': {'latency': 0.5, 'remote_updated_at': now[0]},
    }
    return plugin, now, timers


def audio(): return sr.AudioData(b'\0\0' * 1600, 16000, 2)


def transport(instance, handler):
    instance.client = OpenAI(base_url='https://openrouter.ai/api/v1/', api_key='test',
                            http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_verified_free_filter_and_ranking(runtime):
    plugin, now, _ = runtime
    plugin._catalog.models.extend([
        entry('paid/audio', pricing={'prompt': '0', 'completion': '0', 'audio': '1'}),
        entry('unknown/price', pricing={}), entry('unknown/negative', '-1'),
        entry('unknown/nan', 'NaN'), entry('not/stt', architecture={'input_modalities': ['text'], 'output_modalities': ['text']}),
    ])
    selector = plugin._stt_selector
    assert selector.ranked() == ['free/fast', 'free/slow', 'free/unknown']
    selector.record('free/slow', 0.01, True)
    assert selector.ranked()[0] == 'free/slow'
    selector.record('free/slow', 0.0, False)
    assert selector.ranked() == ['free/fast', 'free/unknown', 'free/slow']
    now[0] += module.METRICS_RETRY + 1
    assert selector.ranked()[0] == 'free/slow'
    now[0] += module.METRICS_INTERVAL
    # Expired metrics become unknown; deterministic ordering breaks ties.
    assert selector.ranked() == sorted(selector.ranked())
    assert '0 with latency measurements' in selector.status()


def test_metrics_refresh_only_for_active_preset_and_persists(runtime, monkeypatch):
    plugin, now, timers = runtime
    selector = plugin._stt_selector
    fetch = Mock(return_value=io.StringIO(json.dumps({'data': {'endpoints': [
        {'status': 0, 'uptime_last_5m': 100, 'latency_last_30m': {'p50': 0.2}},
        {'status': 0, 'uptime_last_5m': 0, 'latency_last_30m': {'p50': 0.001}},
    ]}})))
    # Fresh response streams for each model.
    fetch.side_effect = lambda *a, **k: io.StringIO(json.dumps({'data': {'endpoints': [
        {'status': 0, 'uptime_last_5m': 100, 'latency_last_30m': {'p50': 0.2}},
        {'status': 0, 'uptime_last_5m': 0, 'latency_last_30m': {'p50': 0.001}},
    ]}}))
    monkeypatch.setattr(module, 'urlopen', fetch)
    selector.catalog_changed()
    assert not timers and not fetch.called
    selector.set_active(True)
    timers[-1].callback()
    assert fetch.call_count == 3
    assert all('paid/model' not in call.args[0] for call in fetch.call_args_list)
    assert selector.metrics['free/fast']['latency'] == 0.2
    assert timers[-1].delay == module.METRICS_INTERVAL
    restored = FreeSTTSelector(plugin._catalog, selector.path, Mock())
    assert restored.ranked() == selector.ranked()
    assert restored.metrics['free/fast']['latency'] == selector.metrics['free/fast']['latency']
    assert restored.updated_at == now[0]
    timer = timers[-1]
    selector.set_active(False)
    assert timer.cancelled
    timer.callback()
    assert fetch.call_count == 3


def test_metadata_failure_and_catalog_change_retain_cached_values(runtime, monkeypatch):
    plugin, now, timers = runtime
    selector = plugin._stt_selector
    selector.catalog_changed()
    selector.set_active(True)
    monkeypatch.setattr(module, 'urlopen', Mock(side_effect=OSError('offline')))
    timers[-1].callback()
    assert selector.metrics['free/fast']['latency'] == 0.1
    assert timers[-1].delay == module.METRICS_RETRY
    plugin._catalog.models.append(entry('new/free'))
    selector.catalog_changed()
    assert timers[-1].delay == 0


def test_ordered_native_fallbacks_and_local_failover(runtime):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    bodies = []
    def handle(request):
        assert request.url.path == '/api/v1/audio/transcriptions'
        body = json.loads(request.read())
        bodies.append(body)
        assert body['input_audio']['format'] == 'wav'
        if body['model'] == 'free/fast':
            assert body['models'] == ['free/slow', 'free/unknown']
            return httpx.Response(429, json={'error': {'message': 'rate limited'}})
        assert body['model'] == 'free/slow'
        assert body['models'] == ['free/unknown']
        return httpx.Response(200, json={'text': 'recognized', 'model': 'free/slow'})
    transport(instance, handle)
    assert instance.transcribe(audio()) == 'recognized'
    assert instance.model_name == 'free/slow'
    assert len(bodies) == 2
    assert plugin._stt_selector.ranked()[0] == 'free/slow'
    assert plugin._stt_selector.ranked()[-1] == 'free/fast'
    assert 'paid/model' not in json.dumps(bodies)


def test_native_fallback_success_uses_reported_model(runtime):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    handler = Mock(return_value=httpx.Response(200, json={'text': 'ok', 'model': 'free/slow'}))
    transport(instance, handler)
    assert instance.transcribe(audio()) == 'ok'
    assert handler.call_count == 1
    assert instance.model_name == 'free/slow'
    assert 'observed_latency' in plugin._stt_selector.metrics['free/slow']


@pytest.mark.parametrize('status', [400, 422])
def test_rejected_native_models_field_retries_without_it(runtime, status):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    bodies = []
    def handle(request):
        body = json.loads(request.read())
        bodies.append(body)
        if 'models' in body:
            return httpx.Response(status, json={'error': {'message': 'models is not supported'}})
        return httpx.Response(200, json={'text': 'ok'})
    transport(instance, handle)
    assert instance.transcribe(audio()) == 'ok'
    assert [body['model'] for body in bodies] == ['free/fast', 'free/fast']
    assert instance.native_fallbacks_supported is False
    assert 'models' not in bodies[-1]


def test_no_free_models_never_uses_bundled_or_paid_fallback(runtime):
    plugin, _, _ = runtime
    plugin._catalog.models = [entry('paid/model', '0.1')]
    instance = plugin.create_model('stt', {})
    handler = Mock()
    transport(instance, handler)
    with pytest.raises(LLMError, match='No verified free'):
        instance.transcribe(audio())
    handler.assert_not_called()


def test_auth_errors_do_not_retry_other_models(runtime):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    handler = Mock(return_value=httpx.Response(401, json={'error': {'message': 'bad key'}}))
    transport(instance, handler)
    with pytest.raises(LLMError, match='authentication'):
        instance.transcribe(audio())
    handler.assert_called_once()


def test_free_chain_is_rebuilt_per_request(runtime):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    plugin._catalog.models = [entry('new/free'), entry('paid/model', '0.1')]
    def handle(request):
        body = json.loads(request.read())
        assert body['model'] == 'new/free'
        assert 'models' not in body
        return httpx.Response(200, json={'text': 'new'})
    transport(instance, handle)
    assert instance.transcribe(audio()) == 'new'
    assert instance.model_name == 'new/free'


def test_time_budget_stops_additional_attempts(runtime, monkeypatch):
    plugin, _, _ = runtime
    instance = plugin.create_model('stt', {})
    elapsed = [0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: elapsed[0])
    def handle(request):
        elapsed[0] += module.REQUEST_BUDGET + 1
        return httpx.Response(503, json={'error': {'message': 'down'}})
    handler = Mock(side_effect=handle)
    transport(instance, handler)
    with pytest.raises(LLMError, match='time budget'):
        instance.transcribe(audio())
    handler.assert_called_once()


def test_preset_activity_and_migration(runtime):
    plugin, _, _ = runtime
    plugin.active_model_providers = {'stt': 'stt'}
    plugin.settings = {'stt_preset': FREE_STT_PRESET}
    plugin.on_settings_changed()
    assert plugin._stt_selector.active
    plugin.settings['stt_preset'] = 'custom'
    plugin.on_settings_changed()
    assert not plugin._stt_selector.active
    old = {'stt_preset': 'fish-audio/transcribe-2-pro:free'}
    plugin.migrate_settings(old, 2)
    assert old['stt_preset'] == FREE_STT_PRESET


def test_invalid_persisted_metrics_cannot_poison_ranking(runtime, tmp_path):
    plugin, now, _ = runtime
    path = tmp_path / 'malformed-metrics.json'
    path.write_text(json.dumps({'version': 1, 'updated_at': now[0], 'metrics': {
        'free/fast': {'latency': 'not a number', 'remote_updated_at': 'invalid', 'available': 'unknown'},
        'free/slow': {'latency': 0.3, 'remote_updated_at': now[0] + 100},
    }}))
    selector = FreeSTTSelector(plugin._catalog, path, Mock())
    assert selector.ranked() == ['free/fast', 'free/slow', 'free/unknown']
    assert '0 with latency measurements' in selector.status()


def test_local_latency_survives_restart(runtime):
    plugin, _, _ = runtime
    selector = plugin._stt_selector
    selector.record('free/slow', 0.01, True)
    restored = FreeSTTSelector(plugin._catalog, selector.path, Mock())
    assert restored.ranked()[0] == 'free/slow'
