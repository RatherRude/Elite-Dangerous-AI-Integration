from queue import Queue
from threading import Event
from unittest.mock import MagicMock

import pytest

from src.lib.TTSPreview import TTSPreview


@pytest.fixture
def preview(monkeypatch):
    messages = Queue()
    monkeypatch.setattr('src.lib.TTSPreview.emit_message', lambda kind, **data: messages.put(data))
    output = MagicMock()
    monkeypatch.setattr('src.lib.TTS.PCMOutput', output)
    plugins = MagicMock()
    plugins.get_plugin_provider.return_value = {}
    provider = 'plugin:demo:voice'
    config = {'tts_provider': provider, 'output_device_name': 'Headset', 'output_volume_multiplier': 0.5,
              'plugin_settings': {'demo': {'voice': 'global'}}}
    request = {'request_id': 'a', 'text': 'Hello', 'character': {
        'tts_voice_settings': {provider: {'voice': 'draft'}}, 'tts_speed': '1.2',
        'tts_postprocessing': {'volume': 0.5},
    }}
    service = TTSPreview(plugins)
    yield service, config, request, plugins, output, messages
    service.stop()


def test_preview_uses_draft_and_both_volume_controls(preview):
    service, config, request, plugins, output, messages = preview
    model = plugins.create_plugin_model.return_value
    model.synthesize_with_settings.return_value = [b'\x00\x10' * 1024]
    service.start(config, request)
    assert messages.get(timeout=3)['status'] == 'done'
    plugins.create_plugin_model.assert_called_once_with('demo', 'voice', 'tts')
    model.synthesize_with_settings.assert_called_once_with('Hello', {'voice': 'draft'})
    assert model.speed == 1.2
    assert output.call_args.args == ('Headset',)
    assert output.return_value.write.call_args.args[0][:2] == b'\x00\x04'
    output.return_value.close.assert_called_once()


def test_preview_failure_does_not_retry_or_expose_provider_error(preview):
    service, config, request, plugins, output, messages = preview
    synthesize = plugins.create_plugin_model.return_value.synthesize_with_settings
    synthesize.side_effect = ValueError('sensitive details')
    service.start(config, request)
    result = messages.get(timeout=3)
    assert result['status'] == 'error' and 'sensitive' not in result['message']
    synthesize.assert_called_once()
    output.return_value.close.assert_called_once()


def test_stop_during_synthesis_discards_late_audio(preview):
    service, config, request, plugins, output, messages = preview
    started, release, closed = Event(), Event(), Event()

    def generate(*args):
        started.set()
        release.wait(3)
        yield b'\x00\x10' * 1024

    plugins.create_plugin_model.return_value.synthesize_with_settings.side_effect = generate
    output.return_value.close.side_effect = closed.set
    service.start(config, request)
    assert started.wait(3)
    service.stop()
    release.set()
    assert closed.wait(3)
    output.return_value.write.assert_not_called()
