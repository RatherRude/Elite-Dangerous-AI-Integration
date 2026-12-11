import json
from pathlib import Path
import sys

import httpx
from openai import OpenAI
import pytest
import speech_recognition as sr

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from lib.PluginBase import PluginManifest
from lib.PluginSettingDefinitions import settings_fields
from plugins.OpenRouterPlugin import OpenRouterPlugin, OPENROUTER_PLUGIN_GUID, MODEL_PICKS


def plugin():
    return OpenRouterPlugin(PluginManifest(json.dumps({'guid': OPENROUTER_PLUGIN_GUID, 'name': 'OpenRouter'})))


def schema_defaults(instance):
    return {field['key']: field['default_value']
            for provider in instance.model_providers for grid in provider['settings_config']
            for field in settings_fields(grid['fields'])
            if 'default_value' in field and field['key'] != 'api_key'}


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
    assert instance.request_overrides == {'provider': {'sort': 'latency'}}


def test_migration_preserves_existing_model_selections():
    settings = {'llm_model': 'my/custom-model', 'tts_model': 'legacy/tts'}
    plugin().migrate_settings(settings, 1)
    assert settings['llm_preset'] == 'custom'
    assert settings['llm_model'] == 'my/custom-model'
    assert settings['tts_preset'] == 'custom'
    assert settings['tts_model'] == 'legacy/tts'


def test_free_stt_is_default_without_changing_explicit_selections():
    from plugins.OpenRouterPlugin import FREE_STT_PRESET
    instance = plugin()
    provider = next(p for p in instance.model_providers if p['id'] == 'stt')
    preset = next(f for f in provider['settings_config'][0]['fields'] if f['key'] == 'stt_preset')
    detection = instance.model_providers[0]['api_key_detection']
    assert 'settings_defaults' not in detection
    assert schema_defaults(instance)['stt_preset'] == FREE_STT_PRESET
    assert preset['default_value'] == FREE_STT_PRESET
    assert preset['select_options'][0]['value'] == FREE_STT_PRESET
    assert preset['select_options'][0]['label'].startswith('Free')
    assert instance.create_model('stt', {}).model_name == FREE_STT_PRESET
    settings = {}
    instance.migrate_settings(settings, 1)
    assert settings['stt_preset'] == FREE_STT_PRESET
    for paid in MODEL_PICKS['stt'][1:]:
        assert instance.create_model('stt', {'stt_preset': paid}).model_name == paid
        assert instance.create_model('stt', {'stt_model': paid}).model_name == paid
    # Do not advertise or send unsupported latency-sort controls for transcription.
    assert instance.create_model('stt', {}).request_overrides == {}


def test_key_detection_resets_all_global_openrouter_defaults():
    from plugins.OpenRouterPlugin import FREE_STT_PRESET, DEFAULT_PRESETS, CUSTOM_MODEL_DEFAULTS
    instance = plugin()
    defaults = schema_defaults(instance)
    for prefix, picks in MODEL_PICKS.items():
        assert defaults[f'{prefix}_preset'] == DEFAULT_PRESETS[prefix]
        assert defaults[f'{prefix}_request_parameters'] == '{}'
        assert defaults[f'{prefix}_model'] == CUSTOM_MODEL_DEFAULTS[prefix]
    for prefix in ('llm', 'agent_llm', 'vlm'):
        assert defaults[f'{prefix}_temperature'] == 1.0
        assert defaults[f'{prefix}_reasoning_effort'] == ('none' if prefix == 'llm' else 'high')
    for prefix in ('llm', 'agent_llm'):
        assert defaults[f'{prefix}_tools_enabled'] is True
    assert defaults['stt_language'] == ''
    assert defaults['stt_preset'] == FREE_STT_PRESET
    assert 'api_key' not in defaults
    assert 'voice' not in defaults
    assert 'settings_version' not in defaults


def test_main_free_llm_default_prioritizes_latency_and_disables_reasoning():
    instance = plugin()
    defaults = schema_defaults(instance)
    assert defaults['llm_preset'] == 'openrouter/free'
    assert defaults['llm_reasoning_effort'] == 'none'
    model = instance.create_model('llm', {})
    captured = []
    def handle(request):
        body = json.loads(request.read())
        captured.append(body)
        assert body['model'] == 'openrouter/free'
        assert body['provider'] == {'sort': 'latency'}
        assert body['reasoning_effort'] == 'none'
        return httpx.Response(200, json={'id': 'test', 'object': 'chat.completion', 'created': 0,
            'model': 'free/model', 'choices': [{'index': 0, 'finish_reason': 'stop',
                'message': {'role': 'assistant', 'content': 'ok'}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    model.client = OpenAI(base_url='https://openrouter.ai/api/v1/', api_key='test',
                         http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    assert model.generate([{'role': 'user', 'content': 'hello'}])[0] == 'ok'
    assert len(captured) == 1
    assert instance.create_model('llm', {'llm_reasoning_effort': 'high'}).reasoning_effort == 'high'
    assert instance.create_model('agent-llm', {}).request_overrides == {}
    custom = instance.create_model('llm', {'llm_preset': 'custom', 'llm_model': 'openrouter/free',
                                         'llm_request_parameters': '{"provider":{"sort":"price"}}'})
    assert custom.request_overrides == {'provider': {'sort': 'price'}}


def test_role_presets_and_pasted_key_defaults():
    from plugins.OpenRouterPlugin import FREE_STT_PRESET
    instance = plugin()
    providers = {p['id']: p for p in instance.model_providers}
    for id, prefix in [('llm', 'llm'), ('agent-llm', 'agent_llm'), ('vlm', 'vlm')]:
        field = next(f for f in providers[id]['settings_config'][0]['fields'] if f['key'] == f'{prefix}_preset')
        options = [(o['label'], o['value']) for o in field['select_options']]
        if id == 'llm':
            assert options == [('Free (prefer lowest latency)', 'openrouter/free'),
                               ('Auto (prefer lowest latency)', 'openrouter/auto'), ('Custom', 'custom')]
        else:
            assert options == [('Free (prefer reasoning)', 'openrouter/free'), ('Auto (prefer reasoning)', 'openrouter/auto'),
                               ('Auto-coding (prefer reasoning)', 'openrouter/auto-code'), ('Custom', 'custom')]
        assert field['default_value'] == 'openrouter/free'
        for model in MODEL_PICKS[prefix]:
            result = instance.create_model(id, {f'{prefix}_preset': model})
            assert result.model_name == model
            if id == 'llm':
                assert result.reasoning_effort == 'none'
                assert result.request_overrides == {'provider': {'sort': 'latency'}}
            else:
                assert result.reasoning_effort == 'high'
                assert result.request_overrides == {}
    detection = providers['llm']['api_key_detection']
    defaults = schema_defaults(instance)
    assert defaults['llm_reasoning_effort'] == 'none'
    assert defaults['agent_llm_reasoning_effort'] == defaults['vlm_reasoning_effort'] == 'high'
    assert defaults['stt_preset'] == FREE_STT_PRESET
    assert 'tts_provider' not in detection['provider_selections']
    assert 'embedding_provider' not in detection['provider_selections']


def test_removed_main_llm_preset_becomes_custom_without_losing_model():
    settings = {'llm_preset': 'openrouter/auto-code', 'llm_model': 'older/custom-id',
                'agent_llm_preset': 'openrouter/auto-code', 'llm_request_parameters': '{"model":"unrelated/old-custom"}'}
    plugin().migrate_settings(settings, 3)
    assert settings['llm_preset'] == 'custom'
    assert settings['llm_model'] == 'openrouter/auto-code'
    assert settings['agent_llm_preset'] == 'openrouter/auto-code'
    assert settings['llm_request_parameters'] == '{}'
    assert plugin().create_model('llm', settings).model_name == 'openrouter/auto-code'


def test_speech_presets_have_no_hardcoded_models_and_custom_ids_start_empty():
    instance = plugin()
    providers = {p['id']: p for p in instance.model_providers}
    for id, expected in [('stt', ['Free (prefer lowest latency)', 'Custom']), ('tts', ['Custom'])]:
        fields = providers[id]['settings_config'][0]['fields']
        preset = next(f for f in fields if f['key'] == f'{id}_preset')
        assert [o['label'] for o in preset['select_options']] == expected
        condition = next(f for f in fields if f['type'] == 'condition')
        assert condition['condition']['default_show'] is (id == 'tts')
        custom = condition['fields']
        assert next(f for f in custom if f['key'] == f'{id}_model')['default_value'] == ''
    settings = {'stt_preset': 'old/transcribe', 'tts_preset': 'old/speech'}
    instance.migrate_settings(settings, 4)
    for id, model in [('stt', 'old/transcribe'), ('tts', 'old/speech')]:
        assert settings[f'{id}_preset'] == 'custom'
        assert settings[f'{id}_model'] == model
    with pytest.raises(ValueError, match='full model ID'):
        instance.create_model('stt', {'stt_preset': 'custom'})
    with pytest.raises(ValueError, match='full model ID'):
        instance.create_model('tts', {})
