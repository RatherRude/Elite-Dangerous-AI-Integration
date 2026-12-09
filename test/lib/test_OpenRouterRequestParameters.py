import json
from pathlib import Path
import sys

import httpx
from openai import OpenAI
import pytest
import speech_recognition as sr

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from lib.PluginBase import PluginManifest
from plugins.OpenRouterPlugin import OpenRouterPlugin, OPENROUTER_PLUGIN_GUID, MODEL_PICKS


def plugin():
    return OpenRouterPlugin(PluginManifest(json.dumps({'guid': OPENROUTER_PLUGIN_GUID, 'name': 'OpenRouter'})))


@pytest.mark.parametrize('provider', ['llm', 'agent-llm', 'vlm', 'tts', 'embedding', 'stt'])
def test_custom_parameters_override_the_final_wire_body(provider):
    prefix = 'agent_llm' if provider == 'agent-llm' else provider
    overrides = {'model': 'wire/model', 'custom_flag': 'yes'}
    if provider in ('llm', 'agent-llm', 'vlm'):
        overrides.update(temperature=0.25, tools=[], provider={'sort': 'latency'})
    if provider == 'stt':
        overrides.update(language='de', prompt='override')
    if provider == 'tts':
        overrides.update(voice='custom-voice', input='override')
    if provider == 'embedding':
        overrides.update(input='override', dimensions=64)
    settings = {f'{prefix}_preset': 'custom', f'{prefix}_model': 'selected/model',
                f'{prefix}_request_parameters': json.dumps(overrides), 'stt_language': 'en'}
    instance = plugin().create_model(provider, settings)
    requests = []

    def handle(request):
        requests.append(request)
        if provider == 'stt':
            body = request.read()
            for key, value in overrides.items():
                assert f'name="{key}"\r\n\r\n{value}'.encode() in body
            return httpx.Response(200, json={'text': 'recognized'})
        body = json.loads(request.read())
        for key, value in overrides.items():
            assert body[key] == value
        assert 'extra_body' not in body
        if provider == 'tts':
            assert body['response_format'] == 'pcm'
            return httpx.Response(200, content=b'\0\0', headers={'content-type': 'audio/pcm'})
        if provider == 'embedding':
            assert body['encoding_format'] == 'float'
            return httpx.Response(200, json={'object': 'list', 'model': 'wire/model',
                'data': [{'object': 'embedding', 'index': 0, 'embedding': [0.5]}],
                'usage': {'prompt_tokens': 1, 'total_tokens': 1}})
        return httpx.Response(200, json={'id': 'test', 'object': 'chat.completion', 'created': 0,
            'model': 'wire/model', 'choices': [{'index': 0, 'finish_reason': 'stop',
                'message': {'role': 'assistant', 'content': 'ok'}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})

    instance.client = OpenAI(base_url='https://openrouter.ai/api/v1/', api_key='test',
                            http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    if provider == 'stt':
        assert instance.transcribe(sr.AudioData(b'\0\0' * 1600, 16000, 2)) == 'recognized'
    elif provider == 'tts':
        assert b''.join(instance.synthesize('original', 'Kore')) == b'\0\0'
    elif provider == 'embedding':
        assert instance.create_embedding('original')[1] == [0.5]
    else:
        assert instance.generate([{'role': 'user', 'content': 'hello'}], tools=[{
            'type': 'function', 'function': {'name': 'test', 'parameters': {'type': 'object'}}}])[0] == 'ok'
    assert len(requests) == 1


@pytest.mark.parametrize('raw', ['[]', 'null', 'true', '1', '"text"', '{bad}', '{"x": NaN}', '{"x": 1e400}'])
def test_invalid_parameters_are_rejected(raw):
    with pytest.raises(ValueError, match='JSON object'):
        plugin().create_model('llm', {'llm_preset': 'custom', 'llm_request_parameters': raw})


def test_presets_ignore_saved_custom_parameters_and_custom_model():
    instance = plugin().create_model('llm', {'llm_preset': 'openrouter/free', 'llm_model': 'custom/model',
                                           'llm_request_parameters': '{invalid}'})
    assert instance.model_name == 'openrouter/free'
    assert instance.request_overrides == {}


def test_migration_preserves_existing_model_selections():
    settings = {'llm_model': 'my/custom-model', 'tts_model': MODEL_PICKS['tts'][0]}
    plugin().migrate_settings(settings, 1)
    assert settings['llm_preset'] == 'custom'
    assert settings['llm_model'] == 'my/custom-model'
    assert settings['tts_preset'] == MODEL_PICKS['tts'][0]
