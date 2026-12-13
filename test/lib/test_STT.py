from pathlib import Path
import subprocess
import sys
import time
from typing import Mapping
import pytest
from unittest.mock import MagicMock, patch, ANY
import io
from threading import Event, Thread
from time import sleep
import openai
from src.lib.Models import StreamingSTTModel
from src.lib.STT import STT, STTResult

def read_no_voice(x):
    """Return silence"""
    time.sleep(float(x)/160000)
    return b'\x00\x00' * x

def read_voice(x):
    """Return voice"""
    time.sleep(float(x)/160000)
    return b'\xff\xff' * x

@pytest.fixture
def mock_audio_input(monkeypatch):
    mock_stream = MagicMock()
    mock_stream.read.side_effect = read_no_voice
    factory = MagicMock(return_value=mock_stream)
    monkeypatch.setattr('src.lib.STT.PCMInput', factory)
    return {'audio': factory, 'stream': mock_stream}

@pytest.fixture
def mock_vad():
    """Mock SileroVAD"""
    mock = MagicMock()

    # Make the VAD callable - returns voice activity score based on audio content
    # This is used by _listen_continuous_loop which calls self.vad(buffer)
    def vad_call_side_effect(audio_bytes):
        # Check if audio contains voice (non-zero values)
        if audio_bytes and audio_bytes[0] != 0:
            return 1.0  # Voice detected (above threshold)
        return 0.0  # No voice (below threshold)
    mock.side_effect = vad_call_side_effect

    # process_chunks is used by _transcribe to filter silent audio
    def process_chunks_side_effect(audio_bytes):
        if audio_bytes and audio_bytes[0] != 0:
            return [1.0]  # Voice detected (above threshold)
        return [0.0]  # No voice (below threshold)
    mock.process_chunks.side_effect = process_chunks_side_effect
    mock.chunk_bytes.return_value = 512 * 2  # frames * sample_size
    return mock

class MockTextResponse:
    """Mock OpenAI response"""
    def __init__(self, text):
        self.text = text

@pytest.fixture
def mock_stt_model():
    mock = MagicMock()
    mock.transcribe.return_value = "Test transcription via API"
    return mock

@pytest.fixture
def mock_openai():
    """Mock OpenAI client (not used but referenced by test signatures)"""
    mock = MagicMock()
    return mock

@pytest.fixture
def stt(mock_stt_model, mock_vad, mock_audio_input, monkeypatch):
    """Create STT instances without loading the real voice detector."""
    monkeypatch.setattr("src.lib.STT.SileroVoiceActivityDetector", lambda: mock_vad)
    instance = STT(mock_stt_model, "TestDevice")
    yield instance
    instance.quit()


def test_transcripts_are_isolated_between_sessions(stt):
    other = STT(None, "OtherDevice")
    result = STTResult("first session", MagicMock(), 1.0)
    stt.resultQueue.put(result)

    assert other.resultQueue.empty()
    assert stt.resultQueue.get_nowait() is result


def test_state_callback_observes_recording_and_results(stt):
    states = []
    stt.set_state_callback(lambda: states.append((stt.recording, stt.resultQueue.qsize())))
    stt.recording = True
    stt.recording = True
    stt.resultQueue.put_nowait(STTResult("transcript", MagicMock(), 1.0))
    stt.recording = False
    stt.set_state_callback(None)
    stt.resultQueue.put(STTResult("another transcript", MagicMock(), 2.0))

    assert states == [(True, 0), (True, 1), (False, 1)]


def test_quit_wakes_blocked_capture_and_joins_worker(stt, mock_audio_input):
    reading = Event()
    interrupted = Event()
    source = mock_audio_input["stream"]

    def read(_frames):
        reading.set()
        assert interrupted.wait(2)
        return b""

    source.read.side_effect = read
    source.interrupt.side_effect = interrupted.set
    stt.listen_once_start()
    assert reading.wait(2)
    stt.quit()
    stt.listen_once_start()
    stt.listen_continuous()

    assert not stt._worker.is_alive()
    assert not stt.recording
    source.close.assert_called_once()
    assert stt.resultQueue.empty()
    stt.stt_model.transcribe.assert_not_called()


def test_quit_releases_capture_during_streaming_transcription(stt, mock_audio_input):
    finishing = Event()
    release = Event()
    capture_closed = Event()
    stream = MagicMock()

    def finish():
        finishing.set()
        assert release.wait(2)
        return "late transcript"

    stream.finish.side_effect = finish
    model = MagicMock(spec=StreamingSTTModel)
    model.create_stream.return_value = stream
    stt.stt_model = model
    source = mock_audio_input["stream"]
    source.close.side_effect = capture_closed.set
    silence = b"\x00\x00" * stt.frames_per_buffer
    speech = b"\xff\xff" * stt.frames_per_buffer
    source.read.side_effect = [speech] * 20 + [silence] * 32

    stt.listen_continuous()
    shutdown = Thread(target=stt.quit)
    try:
        assert finishing.wait(2)
        shutdown.start()
        assert capture_closed.wait(2)
    finally:
        release.set()
        if shutdown.ident is not None:
            shutdown.join(2)

    assert not shutdown.is_alive()
    assert not stt._worker.is_alive()
    assert not stt.recording
    assert stt.resultQueue.empty()


def test_get_microphone_device_selection(mock_audio_input, stt):
    stream = stt._get_microphone()
    mock_audio_input['audio'].assert_called_once_with('TestDevice', samplerate=16000, blocksize=512)
    assert stream == mock_audio_input['stream']


def test_get_microphone_does_not_fall_back(mock_audio_input, stt):
    mock_audio_input['audio'].side_effect = ValueError('Device missing')
    with pytest.raises(ValueError, match='Device missing'):
        stt._get_microphone()
    assert mock_audio_input['audio'].call_count == 1

def test_continuous_listening(stt, mock_audio_input: dict[str, MagicMock], mock_vad: MagicMock, mock_openai, monkeypatch):
    """Test continuous listening flow"""
    monkeypatch.setattr('src.lib.STT.STT._transcribe', lambda self, audio: "Test transcription sdf")
    mock_audio_input['stream'].read.side_effect = read_no_voice

    stt.listen_continuous()
    mock_vad.return_value = 0.1

    # Wait for audio to be read
    while mock_audio_input['stream'].read.call_count < 1:
        sleep(0.001)

    # Simulate receiving voice
    mock_audio_input['stream'].read.reset()
    mock_audio_input['stream'].read.side_effect = read_voice
    while mock_audio_input['stream'].read.call_count < 16000 * 4 / 1600: # 4 seconds of audio
        sleep(0.001)
    # Voice ends after 4 seconds
    mock_audio_input['stream'].read.side_effect = read_no_voice

    # Wait for transcription
    while stt.resultQueue.empty():
        sleep(0.001)

    # Check if transcription was requested
    #assert mock_openai.audio.transcriptions.create.called

    # Verify result in queue
    result = stt.resultQueue.get()
    assert isinstance(result, STTResult)
    assert result.text == "Test transcription sdf"

def test_voice_detection_streams_audio_before_the_end_of_the_phrase(stt, mock_audio_input):
    received_audio = Event()
    stream = MagicMock()
    stream.accept_audio.side_effect = lambda pcm: received_audio.set()
    stream.finish.return_value = "Streaming transcription"
    model = MagicMock(spec=StreamingSTTModel)
    model.create_stream.return_value = stream
    stt.stt_model = model
    stt.listening = True

    silence = b"\x00\x00" * stt.frames_per_buffer
    speech = b"\xff\xff" * stt.frames_per_buffer

    def incoming_audio():
        yield silence
        yield speech
        assert received_audio.wait(2)
        stream.finish.assert_not_called()
        assert stt.resultQueue.empty()
        yield from [speech] * 20
        yield from [silence] * 32
        yield b""

    mock_audio_input["stream"].read.side_effect = incoming_audio()
    stt._listen_continuous_loop()

    result = stt.resultQueue.get_nowait()
    assert result.text == "Streaming transcription"
    assert stream.accept_audio.call_args_list[0].args == (silence + speech,)
    assert b"".join(call.args[0] for call in stream.accept_audio.call_args_list) == result.audio.frame_data
    stream.finish.assert_called_once()
    model.transcribe.assert_not_called()


def test_active_streaming_worker_allows_python_to_exit():
    child = r"""
from threading import Event
from unittest.mock import MagicMock, patch

from src.lib.Models import StreamingSTTModel
from src.lib.STT import STT

received_audio = Event()

class Model(StreamingSTTModel):
    def create_stream(self):
        stream = MagicMock()
        stream.accept_audio.side_effect = lambda pcm: received_audio.set()
        return stream

class Microphone:
    started = False

    def read(self, frames):
        if self.started:
            Event().wait()
        self.started = True
        return b"\x01\x00" * frames

with patch("src.lib.STT.SileroVoiceActivityDetector") as detector:
    detector.return_value.chunk_bytes.return_value = 1024
    detector.return_value.return_value = 1.0
    stt = STT(Model("streaming-shutdown-test"), "unused")

stt._get_microphone = lambda: Microphone()
stt.listen_continuous()
assert received_audio.wait(3), "Worker never received the first audio chunk"
"""
    result = subprocess.run(
        [sys.executable, "-c", child],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_push_to_talk(stt, mock_audio_input, mock_openai, monkeypatch):
    """Test push-to-talk flow"""
    monkeypatch.setattr('src.lib.STT.STT._transcribe', lambda self, audio: "Test transcription asd")
    mock_audio_input['stream'].read.side_effect = read_voice
    sleep(0.01)  # Simulate button press duration

    # Start listening
    stt.listen_once_start()
    while mock_audio_input['stream'].read.call_count < 16000 * 4 / 1600: # 4 seconds of audio
        sleep(0.001)
    stt.listen_once_end()

    # Wait for transcription
    while stt.resultQueue.empty():
        sleep(0.001)

    # Check result
    result = stt.resultQueue.get()
    assert isinstance(result, STTResult)
    assert result.text == "Test transcription asd"


def test_push_to_talk_publishes_once_per_recording_before_releasing_gate(stt, mock_audio_input, monkeypatch):
    mock_audio_input["stream"].read.side_effect = [b"", b""]
    monkeypatch.setattr(stt, "_transcribe", lambda audio: "Repeat")
    states = []
    stt.set_state_callback(lambda: states.append((stt.recording, stt.resultQueue.qsize())))

    for _ in range(2):
        stt.listening = True
        stt._listen_once_thread()
        assert stt.resultQueue.get_nowait().text == "Repeat"
        assert stt.resultQueue.empty()

    assert states == [(True, 0), (True, 1), (False, 1)] * 2


def test_transcribe(stt, mock_openai, mock_vad):
    """Test VAD filtering of silent audio"""
    import speech_recognition as sr

    audio = sr.AudioData(b'\x00\x00' * 16000, 16000, 2)
    res = stt._transcribe(audio)
    assert res == ''

    audio = sr.AudioData(b'\xff\xff' * 16000, 16000, 2)
    res = stt._transcribe(audio)
    assert res == 'Test transcription via API'


def test_transcribe_passes_model_for_plugin_usage_attribution(stt, monkeypatch):
    import speech_recognition as sr

    usage_logger = MagicMock()
    monkeypatch.setattr(stt, "_log_usage", usage_logger)
    stt.stt_model.plugin_name = "Speech Plugin"
    stt.stt_model.model_name = "transcription-model"
    audio = sr.AudioData(b'\xff\xff' * 16000, 16000, 2)

    assert stt._transcribe(audio) == 'Test transcription via API'

    usage_logger.assert_called_once()
    args, kwargs = usage_logger.call_args
    assert args == ("speech",)
    assert kwargs["stt_model"] is stt.stt_model
    assert kwargs["audio_usage"].input_audio_duration_ms == 1000
    assert kwargs["text_usage"].output_chars == len('Test transcription via API')


@pytest.mark.parametrize('manual_paused', [False, True])
@pytest.mark.parametrize('response_paused', [False, True])
def test_continuous_listening_honors_independent_pause_states(
    stt, mock_audio_input, mock_vad, manual_paused, response_paused
):
    stt.pause_continuous_listening(manual_paused)
    stt.pause_continuous_listening_for_response(response_paused)
    stt.listening = True
    stt.recording = True

    def read_buffer(*args, **kwargs):
        stt.listening = False
        return b'\xff\xff' * stt.frames_per_buffer

    mock_audio_input['stream'].read.side_effect = read_buffer

    stt._listen_continuous_loop()

    assert stt.continuous_listening_paused is manual_paused
    assert stt.continuous_listening_paused_for_response is response_paused
    if manual_paused or response_paused:
        mock_vad.assert_not_called()
    else:
        mock_vad.assert_called_once()
    assert stt.recording is False
    mock_audio_input['stream'].close.assert_called_once()


def test_read_stream_buffer(stt):
    source = MagicMock()
    source.read.return_value = b'audio'
    assert stt._read_stream_buffer(source) == b'audio'
    source.read.assert_called_once_with(stt.frames_per_buffer)


def test_continuous_read_failure_closes_source(stt, mock_audio_input):
    stt.listening = True
    mock_audio_input['stream'].read.side_effect = RuntimeError('Disconnected')
    with pytest.raises(RuntimeError, match='Disconnected'):
        stt._listen_continuous_loop()
    mock_audio_input['stream'].close.assert_called_once()
    assert not stt.recording


def test_push_to_talk_read_failure_closes_source(stt, mock_audio_input):
    stt.listening = True
    mock_audio_input['stream'].read.side_effect = RuntimeError('Disconnected')
    stt._listen_once_thread()
    mock_audio_input['stream'].close.assert_called_once()
    assert not stt.listening
    assert not stt.recording


def test_push_to_talk_worker_starting_after_shutdown_stays_idle(stt):
    states = []
    stt.set_state_callback(lambda: states.append(stt.recording))
    stt.quit()
    stt._listen_once_thread()
    assert states == []
    assert not stt.recording
