import base64
from math import ceil
from httpx import Response
import pytest
from unittest.mock import MagicMock
import threading
from time import sleep
from src.lib.Config import map_character_tts_postprocessing
from src.lib.TTS import TTS
from src.lib.Models import OpenAITTSModel
from src.plugins.EdgeTTSPlugin import EdgeTTSModel
from src.plugins.MistralPlugin import MistralTTSModel
import numpy as np


def dominant_frequency(samples: np.ndarray, sample_rate: int = 24_000) -> float:
    window = np.hanning(samples.shape[0])
    spectrum = np.fft.rfft(samples * window)
    frequencies = np.fft.rfftfreq(samples.shape[0], d=1.0 / sample_rate)
    return float(frequencies[int(np.argmax(np.abs(spectrum)))])


def band_rms(samples: np.ndarray, sample_rate: int, min_hz: float, max_hz: float) -> float:
    spectrum = np.fft.rfft(samples)
    frequencies = np.fft.rfftfreq(samples.shape[0], d=1.0 / sample_rate)
    band = spectrum * ((frequencies >= min_hz) & (frequencies <= max_hz))
    filtered = np.fft.irfft(band, n=samples.shape[0])
    return float(np.sqrt(np.mean(filtered * filtered)))

@pytest.fixture
def mock_audio_output(monkeypatch):
    instances = []
    original_init = TTS.__init__

    def initialize(instance, *args, **kwargs):
        original_init(instance, *args, **kwargs)
        instances.append(instance)

    monkeypatch.setattr(TTS, '__init__', initialize)
    factory = MagicMock()
    stream = MagicMock()
    factory.return_value = stream
    monkeypatch.setattr('src.lib.TTS.PCMOutput', factory)
    yield {'audio': factory, 'stream': stream}
    for instance in instances:
        instance.quit()

def gen_audio_response(data: bytes):
    """Generate audio response"""
    yield 


class AudioResponse(object):
    def __init__(self, data):
        self.data = data
    
    def __enter__(self):
        return Response(200, content=self.data)

    def __exit__(self, *args):
        pass

    def iter_bytes(self, chunk_size):
        yield self.data

@pytest.fixture
def mock_openai():
    """Mock OpenAI client"""
    mock_client = MagicMock()
    mock_client.audio.speech.with_streaming_response.create.side_effect = lambda **quarks: AudioResponse(b'\x00\x00' * 24_000)
    return mock_client

@pytest.fixture
def mock_edge_tts(monkeypatch):
    """Mock Edge-TTS client"""
    mock_client = MagicMock()
    mock_client.Communicate.side_effect = lambda text, voice, rate: MagicMock(stream_sync=lambda: gen_audio_response(b'\x00\x00' * 24_000))
    
    monkeypatch.setattr('edge_tts', mock_client)
    return mock_client

@pytest.fixture
def mock_miniaudio(monkeypatch):
    """Mock miniaudio"""
    mock_stream = MagicMock()
    mock_stream.stream_any.return_value = [np.int16([0,0]), np.int16([0,0])]
    
    monkeypatch.setattr('miniaudio.stream_any', mock_stream.stream_any)
    return mock_stream

def test_openai_tts_playback(mock_audio_output, mock_openai):
    """Test OpenAI TTS playback"""
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.client = mock_openai
    mock_model.synthesize.return_value = [b'\x00\x00' * 1024] * ceil(2*24_000/1024)
    
    tts = TTS(mock_model, voice="nova", speed=1.0)
    tts.say("Hello world")
    
    while not mock_model.synthesize.called:
        sleep(0.1)
    
    while not mock_audio_output['stream'].write.call_count == ceil(2*24_000/1024):
        sleep(0.1)
        
    assert mock_audio_output['stream'].write.call_count == ceil(2*24_000/1024)


def test_playback_passes_model_for_plugin_usage_attribution(mock_audio_output, monkeypatch):
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.plugin_name = "Speech Plugin"
    mock_model.model_name = "synthesis-model"
    mock_model.synthesize.return_value = [b'\x00\x00' * 24_000]
    usage_logger = MagicMock()
    monkeypatch.setattr('src.lib.TTS.log_tts_usage', usage_logger)
    tts = TTS(mock_model, voice="nova")

    tts._playback_one("Hello", MagicMock(), context="assistant")

    usage_logger.assert_called_once()
    args, kwargs = usage_logger.call_args
    assert args == ("assistant",)
    assert kwargs["tts_model"] is mock_model
    assert kwargs["audio_usage"].output_audio_duration_ms == 1000
    assert kwargs["text_usage"].input_chars == 5


def test_tts_passes_character_voice_settings_and_applies_voice_override(mock_audio_output):
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.synthesize_with_settings.return_value = [b'pcm']
    tts = TTS(
        mock_model,
        voice="configured-voice",
        voice_settings={"voice": "configured-voice", "instructions": "Sound calm."},
    )

    assert list(tts._stream_audio("Hello", voice_override="actor-voice")) == [b'pcm']
    mock_model.synthesize_with_settings.assert_called_once_with("Hello", {
        "voice": "actor-voice",
        "instructions": "Sound calm.",
    })
    mock_model.synthesize.assert_not_called()


def test_tts_does_not_inject_legacy_voice_into_provider_settings(mock_audio_output):
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.synthesize_with_settings.return_value = [b'pcm']
    tts = TTS(
        mock_model,
        voice="legacy-voice",
        voice_settings={"description": "Warm and conversational."},
    )

    assert list(tts._stream_audio("Hello", voice_override="actor-voice")) == [b'pcm']
    mock_model.synthesize_with_settings.assert_called_once_with("Hello", {
        "description": "Warm and conversational.",
    })


@pytest.mark.parametrize("voice_settings,voice,expected_settings", [
    ({"voice": "commentator", "instructions": "Sound cheerful."}, None,
     {"voice": "commentator", "instructions": "Sound cheerful."}),
    ({"voice": "commentator", "instructions": "Sound cheerful."}, "actor",
     {"voice": "actor", "instructions": "Sound cheerful."}),
    ({"description": "Warm and conversational."}, "actor",
     {"description": "Warm and conversational."}),
    ({}, None, {}),
    (None, None, {"voice": "default", "instructions": "Sound calm."}),
])
def test_tts_queued_voice_settings_override_preserves_defaults_and_postprocessing(
    mock_audio_output, monkeypatch, voice_settings, voice, expected_settings,
):
    monkeypatch.setattr("src.lib.TTS.threading.Thread.start", lambda _thread: None)
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.synthesize_with_settings.return_value = [b'\x00\x00']
    default_settings = {"voice": "default", "instructions": "Sound calm."}
    tts = TTS(mock_model, voice_settings=default_settings)
    monkeypatch.setattr(tts._thread, "join", MagicMock())
    tts._postprocess_audio = MagicMock(side_effect=lambda audio, _config: audio)
    postprocessing = {"volume": 0.5}
    original_settings = dict(voice_settings) if voice_settings is not None else None
    line = tts.say("Hello", voice=voice, voice_settings=voice_settings, postprocessing=postprocessing)
    if voice_settings is not None:
        voice_settings["queued_mutation"] = True

    def stop_loop(_delay):
        raise RuntimeError("stop playback loop")

    monkeypatch.setattr(tts._queue_changed, "wait", stop_loop)
    with pytest.raises(RuntimeError, match="stop playback loop"):
        tts._playback_loop()

    mock_model.synthesize_with_settings.assert_called_once_with("Hello", expected_settings)
    mock_model.synthesize.assert_not_called()
    assert tts._postprocess_audio.call_args.args[1] == map_character_tts_postprocessing(postprocessing)
    assert tts.voice_settings == default_settings
    assert default_settings == {"voice": "default", "instructions": "Sound calm."}
    assert line.is_completed()
    assert tts._normalize_queue_item("Next line")["voice_settings"] is None
    assert tts._normalize_queue_item(None)["voice_settings"] is None
    if voice_settings is not None:
        voice_settings.pop("queued_mutation")
        assert voice_settings == original_settings

    mock_model.synthesize_with_settings.reset_mock()
    tts.say("Next line")
    with pytest.raises(RuntimeError, match="stop playback loop"):
        tts._playback_loop()
    mock_model.synthesize_with_settings.assert_called_once_with("Next line", default_settings)


@pytest.mark.parametrize('interrupted', [False, True])
def test_line_speed_is_restored_after_synthesis(mock_audio_output, interrupted):
    model = MagicMock(spec=OpenAITTSModel)
    model.speed = 1.25
    observed = []

    def synthesize(text, settings):
        observed.append((text, model.speed, settings))
        yield b'pcm'

    model.synthesize_with_settings.side_effect = synthesize
    tts = TTS(model, voice_settings={'voice': 'pilot'})
    plugin_line = tts._stream_audio('Plugin', voice_settings_override={}, speed=0.75)
    if interrupted:
        next(plugin_line)
        plugin_line.close()
    else:
        assert list(plugin_line) == [b'pcm']
    assert model.speed == 1.25
    assert list(tts._stream_audio('Pilot')) == [b'pcm']
    assert observed == [('Plugin', 0.75, {}), ('Pilot', 1.25, {'voice': 'pilot'})]


def test_interruption_keeps_only_opted_in_waiting_lines_in_order(mock_audio_output, monkeypatch):
    tts = TTS(None)
    spoken = []
    playing = threading.Event()
    release = threading.Event()
    stopped = threading.Event()
    finished = threading.Event()

    def play(text, *args, **kwargs):
        spoken.append((text, kwargs.get("speed")))
        if text == "Active":
            playing.set()
            assert release.wait(3)

    monkeypatch.setattr(tts, "_playback_one", play)
    try:
        active = tts.say("Active", retain_on_interrupt=True, on_complete=stopped.set)
        assert playing.wait(3)
        first = tts.say("First alert", retain_on_interrupt=True, speed=0.75)
        dropped = tts.say("Old answer")
        second = tts.say("Second alert", retain_on_interrupt=True, speed=1.5, on_complete=finished.set)
        tts.set_playback_paused(True)
        tts.abort(preserve_retained=True)
        tts.abort(preserve_retained=True)
        release.set()
        assert stopped.wait(3)
        assert active.is_completed() and dropped.is_completed()
        assert not first.is_speaking() and not second.is_speaking()
        assert not first.is_completed() and not second.is_completed()
        tts.set_playback_paused(False)
        assert finished.wait(3)
        assert spoken == [("Active", None), ("First alert", 0.75), ("Second alert", 1.5)]
        assert first.is_completed() and second.is_completed()
    finally:
        release.set()
        tts.quit()


def test_shutdown_drops_even_retained_lines(mock_audio_output, monkeypatch):
    monkeypatch.setattr(threading.Thread, 'start', lambda _thread: None)
    tts = TTS(None)
    monkeypatch.setattr(tts._thread, 'join', MagicMock())
    alert = tts.say('Important', retain_on_interrupt=True)
    tts.quit()
    assert alert.is_completed() and not alert.is_speaking()
    assert not tts.has_queued_items()


def test_queued_line_snapshots_settings_and_can_disable_all_effects(mock_audio_output, monkeypatch):
    monkeypatch.setattr('src.lib.TTS.threading.Thread.start', lambda _thread: None)
    tts = TTS(None, postprocessing_config={'volume': 0.4})
    monkeypatch.setattr(tts._thread, 'join', MagicMock())
    effects = [{'volume': 0.6}]
    voice_settings = {'options': {'voice': 'original'}}
    tts.say('Pilot', speed=1.5, voice_settings=voice_settings, postprocessing_layers=effects)
    effects[0]['volume'] = 1.8
    voice_settings['options']['voice'] = 'changed'
    queued = tts._normalize_queue_item(tts.read_queue.get_nowait())
    assert queued['speed'] == 1.5
    assert queued['postprocessing_layers'] == [{'volume': 0.6}]
    assert queued['voice_settings'] == {'options': {'voice': 'original'}}
    assert tts._get_effective_postprocessing_config(None, []) == map_character_tts_postprocessing(None)
    assert tts._get_effective_postprocessing_config(None)['volume'] == 0.4


def test_openai_tts_playback_with_voice_instructions(mock_audio_output, mock_openai):
    """Test OpenAI TTS playback with voice instructions"""
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.client = mock_openai
    mock_model.voice_instructions = "Speak normally..."
    mock_model.synthesize.return_value = [b'\x00\x00' * 1024] * ceil(2*24_000/1024)
    
    tts = TTS(mock_model, voice="nova", speed=1.0)
    tts.say("Hello world")

    while not mock_model.synthesize.called:
        sleep(0.1)

    while not mock_audio_output['stream'].write.call_count == ceil(2 * 24_000 / 1024):
        sleep(0.1)

    assert mock_audio_output['stream'].write.call_count == ceil(2 * 24_000 / 1024)


def test_mistral_tts_streams_base64_float32_pcm():
    source_samples = np.array(
        [-1.0, -0.5, 0.0, 0.5, 1.0, np.nan, np.inf, -np.inf],
        dtype="<f4",
    ).tobytes()

    first_delta = base64.b64encode(source_samples[:3]).decode("ascii")
    second_delta = base64.b64encode(source_samples[3:]).decode("ascii")
    response = MagicMock()
    response.iter_lines.return_value = iter([
        "event: speech.audio.delta",
        f'data: {{"type":"speech.audio.delta","audio_data":"{first_delta}"}}',
        "",
        "event: speech.audio.delta",
        f'data: {{"type":"speech.audio.delta","audio_data":"{second_delta}"}}',
        "",
        "event: speech.audio.done",
        'data: {"type":"speech.audio.done","usage":{}}',
        "",
    ])
    stream_context = MagicMock()
    stream_context.__enter__.return_value = response
    model = MistralTTSModel(
        base_url="https://api.mistral.ai/v1",
        api_key="test-key",
        model_name="voxtral-mini-tts-2603",
        default_voice="en_paul_neutral",
    )
    model.client = MagicMock()
    model.client.stream.return_value = stream_context

    output = b"".join(model.synthesize("Hello world", "en_diana_happy"))

    call = model.client.stream.call_args
    assert call.args == ("POST", "audio/speech")
    assert call.kwargs["headers"] == {"Accept": "text/event-stream"}
    request = call.kwargs["json"]
    assert request == {
        "model": "voxtral-mini-tts-2603",
        "voice": "en_diana_happy",
        "input": "Hello world",
        "response_format": "pcm",
        "stream": True,
    }
    assert np.frombuffer(output, dtype="<i2").tolist() == [
        -32767,
        -16383,
        0,
        16383,
        32767,
        0,
        32767,
        -32767,
    ]


def test_openai_tts_request_includes_speed(mock_openai):
    model = OpenAITTSModel(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model_name="tts-1",
        speed=1.5,
        provider_name="openai",
    )
    model.client = mock_openai

    assert list(model.synthesize("Hello world", "nova"))

    request = mock_openai.audio.speech.with_streaming_response.create.call_args.kwargs
    assert request["speed"] == 1.5


def test_openai_tts_request_includes_supported_voice_instructions(mock_openai):
    model = OpenAITTSModel(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model_name="gpt-4o-mini-tts",
    )
    model.client = mock_openai

    assert list(model.synthesize_with_settings("Hello world", {
        "voice": "nova", "instructions": "Speak calmly.",
    }))

    request = mock_openai.audio.speech.with_streaming_response.create.call_args.kwargs
    assert request["instructions"] == "Speak calmly."


def test_openai_tts_request_omits_unsupported_voice_instructions(mock_openai):
    model = OpenAITTSModel(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model_name="tts-1",
    )
    model.client = mock_openai

    assert list(model.synthesize_with_settings("Hello world", {
        "voice": "nova", "instructions": "Speak calmly.",
    }))

    request = mock_openai.audio.speech.with_streaming_response.create.call_args.kwargs
    assert "instructions" not in request

def test_edge_tts_playback(mock_audio_output, mock_miniaudio, mock_openai):
    """Test Edge-TTS playback"""
    mock_model = MagicMock(spec=EdgeTTSModel)
    mock_model.synthesize.return_value = [b'\x00\x00' * 1024, b'\x00\x00' * 1024]
    
    tts = TTS(mock_model, voice="en-US-AvaMultilingualNeural", speed=1.0)
    tts.say("Hello world")
    
    while not mock_audio_output['stream'].write.call_count >= 2:
        sleep(0.1)
    
    assert mock_model.synthesize.call_count == 1
    assert mock_audio_output['stream'].write.call_count == 2


def test_tts_say_returns_line_lifecycle(mock_audio_output):
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.synthesize.return_value = [b'\x00\x00' * 1024]

    tts = TTS(mock_model, voice="nova", speed=1.0)
    line = tts.say("Hello world")

    assert line.wait_for_speaking() is True
    assert line.is_speaking()

    line.wait_for_completion()

    assert line.is_completed()


def test_tts_dropped_line_completes_without_speaking(mock_audio_output):
    mock_model = MagicMock(spec=OpenAITTSModel)

    tts = TTS(mock_model, voice="nova", speed=1.0)
    line = tts.say("Hello world", drop_if=lambda: True)

    assert line.wait_for_speaking() is False
    line.wait_for_completion()

    assert line.is_completed()
    assert mock_model.synthesize.call_count == 0


def test_completion_waits_for_backend_finish(mock_audio_output):
    entered = threading.Event()
    release = threading.Event()

    def finish():
        entered.set()
        assert release.wait(2)

    mock_audio_output['stream'].finish.side_effect = finish
    mock_model = MagicMock(spec=OpenAITTSModel)
    mock_model.synthesize.return_value = [bytes(2)]
    tts = TTS(mock_model)
    completed = threading.Event()
    line = tts.say('Short clip', on_complete=completed.set)
    try:
        assert entered.wait(2)
        assert not line.is_completed()
        assert not completed.is_set()
    finally:
        release.set()
    line.wait_for_completion()
    assert completed.wait(2)
    mock_audio_output['stream'].close.assert_called()


def test_auxiliary_audio_file_uses_pcm_output(mock_audio_output, monkeypatch, tmp_path):
    path = tmp_path / 'clip.wav'
    path.touch()
    import miniaudio
    monkeypatch.setattr(miniaudio, 'stream_file', MagicMock(return_value=[np.array([32767, -32768], dtype=np.int16)]))
    tts = TTS(None)
    tts._playback_audio_file(str(path), mock_audio_output['stream'])
    mock_audio_output['stream'].write.assert_called_once_with(np.array([32767, -32768], dtype=np.int16).tobytes())


def test_quit_stops_worker(mock_audio_output):
    tts = TTS(None)
    tts.quit()
    assert not tts._thread.is_alive()


def test_quit_cancels_playback_and_notifies_queue_and_playing_changes(mock_audio_output, monkeypatch):
    writing = threading.Event()
    release = threading.Event()
    provider_closed = threading.Event()
    idle = threading.Event()
    output = mock_audio_output["stream"]

    def write(_pcm):
        writing.set()
        assert release.wait(2)

    output.write.side_effect = write

    def synthesize(_text, _voice):
        try:
            yield b"\x00\x00"
            pytest.fail("A cancelled line requested another provider chunk")
        finally:
            provider_closed.set()

    model = MagicMock(spec=OpenAITTSModel)
    model.synthesize.side_effect = synthesize
    tts = TTS(model)
    monkeypatch.setattr(tts, "_get_effective_postprocessing_config", lambda *args: None)
    monkeypatch.setattr("src.lib.TTS.log_tts_usage", MagicMock())
    states = []

    def record_state():
        state = (tts.get_is_playing(), tts.has_queued_items())
        states.append(state)
        if state == (False, False):
            idle.set()

    tts.set_state_callback(record_state)
    active = tts.say("Active")
    shutdown = threading.Thread(target=tts.quit)
    try:
        assert writing.wait(2)
        pending = tts.say("Pending")
        assert (True, True) in states
        shutdown.start()
        assert tts._shutdown.wait(2)
    finally:
        release.set()
        if shutdown.ident is not None:
            shutdown.join(2)

    assert not shutdown.is_alive()
    assert not tts._thread.is_alive()
    assert active.is_completed()
    assert pending.is_completed()
    assert provider_closed.is_set()
    assert idle.is_set()
    assert states[-1] == (False, False)
    output.close.assert_called_once()


def test_submissions_after_quit_are_not_queued(mock_audio_output):
    model = MagicMock(spec=OpenAITTSModel)
    tts = TTS(model)
    tts.quit()
    on_start = MagicMock()
    on_complete = MagicMock()
    line = tts.say('Too late', on_start=on_start, on_complete=on_complete)
    tts.play_audio_file('late.wav', on_start=on_start, on_complete=on_complete)
    assert line.is_completed()
    assert line.wait_for_speaking() is False
    line.wait_for_completion()
    assert not tts.has_queued_items()
    assert not tts.get_is_playing()
    model.synthesize.assert_not_called()
    on_start.assert_not_called()
    on_complete.assert_not_called()


@pytest.mark.parametrize('submission', ['speech', 'audio_file'])
def test_shutdown_drains_submission_already_holding_queue_lock(mock_audio_output, monkeypatch, submission):
    tts = TTS(None)
    entered = threading.Event()
    release = threading.Event()
    original_put = tts.read_queue.put
    lines = []

    def blocked_put(item):
        entered.set()
        assert release.wait(2)
        original_put(item)

    def submit():
        if submission == 'speech':
            lines.append(tts.say('Racing shutdown'))
        else:
            tts.play_audio_file('racing.wav')

    monkeypatch.setattr(tts.read_queue, 'put', blocked_put)
    producer = threading.Thread(target=submit)
    shutdown = threading.Thread(target=tts.quit)
    producer.start()
    try:
        assert entered.wait(2)
        shutdown.start()
        assert tts._shutdown.wait(2)
    finally:
        release.set()
        producer.join(2)
        if shutdown.ident is not None:
            shutdown.join(2)
    assert not producer.is_alive()
    assert not shutdown.is_alive()
    assert not tts._thread.is_alive()
    assert not tts.has_queued_items()
    assert all(line.is_completed() for line in lines)


def test_postprocess_audio_applies_volume_and_distortion(mock_audio_output):
    """Test TTS postprocessing reshapes synthesized audio"""
    tts = TTS(
        None,
        postprocessing_config={
            "volume": 0.5,
            "effects": {
                "distortion": {
                    "enabled": True,
                    "drive": 3.0,
                    "clip": 0.25,
                    "mode": "hard",
                },
            },
        },
    )

    source = np.array([20000, -20000, 4000, -4000], dtype=np.int16)
    processed_chunks = list(tts._postprocess_audio(iter([source.tobytes()]), tts.postprocessing_config))
    processed = np.frombuffer(processed_chunks[0], dtype=np.int16)

    assert processed.dtype == np.int16
    assert processed.shape == source.shape
    assert not np.array_equal(processed, source)
    assert np.max(np.abs(processed)) <= np.iinfo(np.int16).max


def test_postprocess_audio_distortion_mix_blends_dry_and_wet(mock_audio_output):
    """Test distortion mix interpolates between dry and distorted output"""
    source = np.array([4000, -4000, 12000, -12000], dtype=np.int16)
    base_config = {
        "volume": 1.0,
        "effects": {
            "distortion": {
                "enabled": True,
                "drive": 4.0,
                "clip": 0.35,
                "mode": "tanh",
            },
        },
    }

    dry = np.frombuffer(
        b"".join(TTS(None)._postprocess_audio(iter([source.tobytes()]), {
            **base_config,
            "effects": {
                "distortion": {
                    **base_config["effects"]["distortion"],
                    "mix": 0.0,
                },
            },
        })),
        dtype=np.int16,
    )
    half = np.frombuffer(
        b"".join(TTS(None)._postprocess_audio(iter([source.tobytes()]), {
            **base_config,
            "effects": {
                "distortion": {
                    **base_config["effects"]["distortion"],
                    "mix": 0.5,
                },
            },
        })),
        dtype=np.int16,
    )
    wet = np.frombuffer(
        b"".join(TTS(None)._postprocess_audio(iter([source.tobytes()]), {
            **base_config,
            "effects": {
                "distortion": {
                    **base_config["effects"]["distortion"],
                    "mix": 1.0,
                },
            },
        })),
        dtype=np.int16,
    )

    assert np.array_equal(dry, source)
    assert not np.array_equal(wet, source)
    assert not np.array_equal(half, dry)
    assert not np.array_equal(half, wet)
    assert np.all(np.abs(half.astype(np.float32) - dry.astype(np.float32)) < np.abs(wet.astype(np.float32) - dry.astype(np.float32)))


def test_postprocess_audio_distortion_stabilizes_output_level(mock_audio_output):
    """Test distortion compensates output level toward the dry signal"""
    source = np.array([1000, -1000, 4000, -4000, 9000, -9000], dtype=np.int16)
    processed = np.frombuffer(
        b"".join(TTS(None)._postprocess_audio(iter([source.tobytes()]), {
            "volume": 1.0,
            "effects": {
                "distortion": {
                    "enabled": True,
                    "drive": 12.0,
                    "clip": 0.35,
                    "mix": 1.0,
                    "mode": "tanh",
                },
            },
        })),
        dtype=np.int16,
    ).astype(np.float32)
    dry = source.astype(np.float32)

    dry_rms = float(np.sqrt(np.mean(dry * dry)))
    processed_rms = float(np.sqrt(np.mean(processed * processed)))

    assert processed_rms > 0
    assert 0.8 <= processed_rms / dry_rms <= 1.2


def test_postprocess_audio_reverb_adds_tail(mock_audio_output):
    """Test reverb adds an audible tail beyond the source chunk"""
    tts = TTS(None)
    source = np.zeros(1024, dtype=np.int16)
    source[0] = 16000

    processed_chunks = list(tts._postprocess_audio(
        iter([source.tobytes()]),
        {
            "volume": 1.0,
            "effects": {
                "reverb": {
                    "enabled": True,
                    "mix": 1.0,
                    "tail": 0.12,
                },
            },
        },
    ))

    assert len(processed_chunks) > 1
    tail_chunk = np.frombuffer(processed_chunks[1], dtype=np.int16)
    assert np.max(np.abs(tail_chunk)) > 0


def test_postprocess_audio_chorus_is_chunk_consistent(mock_audio_output):
    """Test chorus block processing stays consistent across chunk boundaries"""
    sample_rate = 24_000
    time_axis = np.arange(2048, dtype=np.float32) / sample_rate
    source = (0.35 * np.sin(2 * np.pi * 440.0 * time_axis)).astype(np.float32)
    source_pcm = (source * 32767.0).astype(np.int16)
    config = {
        "volume": 1.0,
        "effects": {
            "chorus": {
                "enabled": True,
                "delay_ms": 18.0,
                "depth_ms": 6.0,
                "rate_hz": 0.6,
                "mix": 0.45,
            },
        },
    }

    whole_tts = TTS(None)
    split_tts = TTS(None)
    whole = b"".join(whole_tts._postprocess_audio(iter([source_pcm.tobytes()]), config))
    split = b"".join(split_tts._postprocess_audio(
        iter([source_pcm[:1024].tobytes(), source_pcm[1024:].tobytes()]),
        config,
    ))

    whole_audio = np.frombuffer(whole, dtype=np.int16).astype(np.float32)
    split_audio = np.frombuffer(split, dtype=np.int16).astype(np.float32)
    assert whole_audio.shape == split_audio.shape
    assert np.max(np.abs(whole_audio - split_audio)) <= 2.0


def test_postprocess_audio_lowpass_reduces_high_frequency_energy(mock_audio_output):
    """Test lowpass attenuates highs while preserving low-frequency content"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = (
        0.45 * np.sin(2 * np.pi * 250.0 * time_axis)
        + 0.35 * np.sin(2 * np.pi * 3200.0 * time_axis)
    ).astype(np.float32)
    source_pcm = (source * 32767.0).astype(np.int16)

    processed = b"".join(tts._postprocess_audio(
        iter([source_pcm.tobytes()]),
        {
            "volume": 1.0,
            "effects": {
                "lowpass": {
                    "enabled": True,
                    "cutoff": 500.0,
                },
            },
        },
    ))
    processed_audio = np.frombuffer(processed, dtype=np.int16).astype(np.float32) / 32768.0

    original_low = band_rms(source, sample_rate, 100.0, 500.0)
    original_high = band_rms(source, sample_rate, 2000.0, 5000.0)
    filtered_low = band_rms(processed_audio, sample_rate, 100.0, 500.0)
    filtered_high = band_rms(processed_audio, sample_rate, 2000.0, 5000.0)

    assert filtered_low > original_low * 0.55
    assert filtered_high < original_high * 0.3
    assert filtered_high / max(filtered_low, 1e-6) < original_high / max(original_low, 1e-6) * 0.4


def test_postprocess_audio_highpass_reduces_low_frequency_energy(mock_audio_output):
    """Test highpass attenuates lows while preserving high-frequency content"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = (
        0.45 * np.sin(2 * np.pi * 140.0 * time_axis)
        + 0.30 * np.sin(2 * np.pi * 2400.0 * time_axis)
    ).astype(np.float32)
    source_pcm = (source * 32767.0).astype(np.int16)

    processed = b"".join(tts._postprocess_audio(
        iter([source_pcm.tobytes()]),
        {
            "volume": 1.0,
            "effects": {
                "highpass": {
                    "enabled": True,
                    "cutoff": 800.0,
                },
            },
        },
    ))
    processed_audio = np.frombuffer(processed, dtype=np.int16).astype(np.float32) / 32768.0

    original_low = band_rms(source, sample_rate, 60.0, 400.0)
    original_high = band_rms(source, sample_rate, 1500.0, 4000.0)
    filtered_low = band_rms(processed_audio, sample_rate, 60.0, 400.0)
    filtered_high = band_rms(processed_audio, sample_rate, 1500.0, 4000.0)

    assert filtered_low < original_low * 0.3
    assert filtered_high > original_high * 0.55
    assert filtered_high / max(filtered_low, 1e-6) > original_high / max(original_low, 1e-6) * 2.5


def test_reverb_tail_highpass_reduces_low_end_over_time(mock_audio_output):
    """Test tail highpass keeps reducing sustained low energy over time"""
    tts = TTS(None)
    constant_signal = np.full(2048, 0.5, dtype=np.float32)

    first = tts._apply_reverb_tail_highpass(constant_signal, 24_000)
    second = tts._apply_reverb_tail_highpass(constant_signal, 24_000)

    assert abs(float(first[-1])) < abs(float(first[128]))
    assert abs(float(second[-1])) < 0.01


def test_reverb_tail_highpass_preserves_more_highs_than_lows(mock_audio_output):
    """Test continuous tail highpass reduces lows more than highs"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(4096, dtype=np.float32) / sample_rate
    tail = (
        0.45 * np.sin(2 * np.pi * 160.0 * time_axis)
        + 0.20 * np.sin(2 * np.pi * 3200.0 * time_axis)
    ).astype(np.float32)
    shaped = tts._apply_reverb_tail_highpass(tail, sample_rate)

    original_low = band_rms(tail, sample_rate, 60.0, 400.0)
    original_high = band_rms(tail, sample_rate, 1800.0, 5000.0)
    shaped_low = band_rms(shaped, sample_rate, 60.0, 400.0)
    shaped_high = band_rms(shaped, sample_rate, 1800.0, 5000.0)

    assert shaped_low < original_low * 0.75
    assert shaped_high > original_high * 0.85
    assert shaped_high / max(shaped_low, 1e-6) > original_high / max(original_low, 1e-6)


def test_postprocess_audio_glitch_repeats_previous_chunk(mock_audio_output, monkeypatch):
    """Test glitch effect replays recent synthesized audio"""
    monkeypatch.setattr("src.lib.TTS.random.random", lambda: 0.0)
    monkeypatch.setattr("src.lib.TTS.random.randint", lambda _a, _b: 2)
    monkeypatch.setattr("src.lib.TTS.random.uniform", lambda _a, _b: 0.0)

    tts = TTS(None)
    config = {
        "volume": 1.0,
        "effects": {
            "glitch": {
                "enabled": True,
                "probability": 1.0,
                "repeat_min": 2,
                "repeat_max": 2,
            },
        },
    }
    first = np.array([1000, -1000], dtype=np.int16).tobytes()
    second = np.array([2000, -2000], dtype=np.int16).tobytes()

    processed_chunks = list(tts._postprocess_audio(iter([first, second]), config))

    assert len(processed_chunks) == 3
    assert processed_chunks[2] == first + first


def test_glitch_effect_applies_base_and_burst_detune(mock_audio_output, monkeypatch):
    """Test glitch effect adds subtle base detune and stronger glitch detune"""
    monkeypatch.setattr("src.lib.TTS.random.random", lambda: 0.0)
    monkeypatch.setattr("src.lib.TTS.random.randint", lambda _a, _b: 2)

    tts = TTS(None)
    pitch_shift_calls: list[float] = []
    shifted_lengths: list[int] = []
    detune_ranges: list[float] = []

    def fake_transform(audio_array, effect_config, _sample_rate):
        pitch_shift_calls.append(float(effect_config["pitch_shift_semitones"]))
        shifted_lengths.append(int(audio_array.shape[0]))
        return audio_array

    def fake_random_detune(semitone_range: float) -> float:
        detune_ranges.append(semitone_range)
        return 1.5 if semitone_range < 10 else -9.0

    monkeypatch.setattr(tts, "_transform_time_pitch_audio", fake_transform)
    monkeypatch.setattr(tts, "_get_random_glitch_detune", fake_random_detune)
    monkeypatch.setattr(tts, "_get_glitch_pitch_hold_bytes", lambda _config, _sample_rate: 32)

    config = {
        "volume": 1.0,
        "effects": {
            "glitch": {
                "enabled": True,
                "probability": 1.0,
                "repeat_min": 2,
                "repeat_max": 2,
                "detune_base": 3.0,
                "detune_peak": 7.0,
            },
        },
    }
    first = np.array([1000, -1000], dtype=np.int16).tobytes()
    second = np.array([2000, -2000], dtype=np.int16).tobytes()

    processed_chunks = list(tts._postprocess_audio(iter([first, second]), config))

    assert len(processed_chunks) == 3
    assert detune_ranges == [3.0, 7.0]
    assert pitch_shift_calls == pytest.approx([1.5, 1.5])
    assert shifted_lengths == [4, 4]


def test_glitch_config_maps_detune_ranges():
    """Test glitch config keeps detune range settings"""
    config = map_character_tts_postprocessing({
        "effects": {
            "glitch": {
                "enabled": True,
                "detune_base": 2.5,
                "detune_peak": 9.5,
            },
        },
    })

    assert config["effects"]["glitch"]["detune_base"] == pytest.approx(2.5)
    assert config["effects"]["glitch"]["detune_peak"] == pytest.approx(9.5)


def test_reverb_config_maps_mix_and_tail():
    """Test reverb config keeps mix and tail settings"""
    config = map_character_tts_postprocessing({
        "effects": {
            "reverb": {
                "enabled": True,
                "mix": 0.35,
                "tail": 0.42,
            },
        },
    })

    assert config["effects"]["reverb"]["mix"] == pytest.approx(0.35)
    assert config["effects"]["reverb"]["tail"] == pytest.approx(0.42)


def test_merge_effect_settings_combines_character_and_environment_layers(mock_audio_output):
    """Test layered postprocessing merges additive effect settings"""
    tts = TTS(None)

    merged = tts.merge_effect_settings([
        {
            "volume": 0.8,
            "effects": {
                "highpass": {
                    "enabled": True,
                    "cutoff": 180.0,
                },
                "time_pitch": {
                    "enabled": True,
                    "pitch_shift_semitones": 2.0,
                    "time_stretch": 1.1,
                },
                "reverb": {
                    "enabled": True,
                    "mix": 0.15,
                    "tail": 0.10,
                },
            },
        },
        {
            "volume": 0.5,
            "effects": {
                "highpass": {
                    "enabled": True,
                    "cutoff": 500.0,
                },
                "lowpass": {
                    "enabled": True,
                    "cutoff": 2600.0,
                },
                "time_pitch": {
                    "enabled": True,
                    "pitch_shift_semitones": -3.0,
                    "time_stretch": 0.9,
                },
                "reverb": {
                    "enabled": True,
                    "mix": 0.30,
                    "tail": 0.25,
                },
            },
        },
    ])

    assert merged["volume"] == pytest.approx(0.4)
    assert merged["effects"]["highpass"]["enabled"] is True
    assert merged["effects"]["highpass"]["cutoff"] == pytest.approx(500.0)
    assert merged["effects"]["lowpass"]["enabled"] is True
    assert merged["effects"]["lowpass"]["cutoff"] == pytest.approx(2600.0)
    assert merged["effects"]["time_pitch"]["enabled"] is True
    assert merged["effects"]["time_pitch"]["pitch_shift_semitones"] == pytest.approx(-1.0)
    assert merged["effects"]["time_pitch"]["time_stretch"] == pytest.approx(0.99)
    assert merged["effects"]["reverb"]["mix"] == pytest.approx(0.30)
    assert merged["effects"]["reverb"]["tail"] == pytest.approx(0.25)


def test_time_pitch_effect_stretches_audio_without_changing_pitch(mock_audio_output):
    """Test time stretch preserves dominant pitch while changing duration"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = (0.4 * np.sin(2 * np.pi * 440.0 * time_axis)).astype(np.float32)

    processed = tts._transform_time_pitch_audio(
        source,
        {
            "enabled": True,
            "pitch_shift_semitones": 0.0,
            "time_stretch": 1.5,
        },
        sample_rate,
    )

    assert abs(processed.shape[0] - int(round(source.shape[0] * 1.5))) <= 8
    assert dominant_frequency(processed, sample_rate) == pytest.approx(440.0, abs=20.0)


def test_time_pitch_effect_shifts_pitch_without_changing_duration(mock_audio_output):
    """Test pitch shift changes dominant pitch while preserving duration"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = (0.4 * np.sin(2 * np.pi * 440.0 * time_axis)).astype(np.float32)

    processed = tts._transform_time_pitch_audio(
        source,
        {
            "enabled": True,
            "pitch_shift_semitones": 12.0,
            "time_stretch": 1.0,
        },
        sample_rate,
    )

    assert abs(processed.shape[0] - source.shape[0]) <= 8
    assert dominant_frequency(processed, sample_rate) == pytest.approx(880.0, abs=35.0)


def test_time_pitch_effect_combines_independent_pitch_and_time(mock_audio_output):
    """Test combined time-pitch keeps requested duration and pitch targets"""
    tts = TTS(None)
    sample_rate = 24_000
    time_axis = np.arange(sample_rate, dtype=np.float32) / sample_rate
    source = (0.4 * np.sin(2 * np.pi * 440.0 * time_axis)).astype(np.float32)

    processed = tts._transform_time_pitch_audio(
        source,
        {
            "enabled": True,
            "pitch_shift_semitones": 12.0,
            "time_stretch": 1.5,
        },
        sample_rate,
    )

    assert abs(processed.shape[0] - int(round(source.shape[0] * 1.5))) <= 8
    assert dominant_frequency(processed, sample_rate) == pytest.approx(880.0, abs=35.0)


@pytest.mark.parametrize("reason", ["abort", "shutdown", "exception"])
def test_unstarted_item_never_emits_completion(mock_audio_output, reason):
    tts = TTS(None)
    started, completed = MagicMock(), MagicMock()
    checked = threading.Event()

    def before_start():
        checked.set()
        if reason == "exception":
            raise ValueError("predicate failed")
        if reason == "abort":
            tts.abort()
        else:
            tts.quit()
        return False

    try:
        line = tts.say("Skipped", drop_if=before_start, on_start=started, on_complete=completed)
        assert checked.wait(2)
    finally:
        tts.quit()
    assert not tts._thread.is_alive()
    assert line.is_completed()
    assert not line.wait_for_speaking()
    started.assert_not_called()
    completed.assert_not_called()


def test_cancelled_async_waiter_keeps_playback_available_to_other_waiters():
    import asyncio
    from src.lib.TTS import TTSLine

    line = TTSLine()

    async def scenario():
        waiter = asyncio.create_task(line.wait_completed())
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert not line.is_completed()
        await asyncio.to_thread(line.mark_completed)
        await asyncio.wait_for(line.wait_completed(), 1)

    asyncio.run(scenario())
    line.mark_completed()
    line.wait_for_completion()
