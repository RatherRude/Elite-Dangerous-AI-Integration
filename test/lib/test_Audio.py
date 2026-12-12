import array
import json
import sys
import threading
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock

import miniaudio as real_miniaudio
import pytest

from src.lib import Audio


class _FakeCaptureDevice:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.running = False
        self.closed = False
        self.stop_callback = None
        self.callback = None
        self._context = object()

    def start(self, callback):
        self.callback = callback
        self.running = True

    def push(self, chunk):
        assert self.callback is not None
        try:
            self.callback.send(chunk)
        except StopIteration:
            self.callback = None

    def trigger_stop(self):
        self.running = False
        if self.stop_callback is not None:
            self.stop_callback()

    def close(self):
        self.running = False
        self.closed = True


class _FakePlaybackDevice:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.running = False
        self.closed = False
        self.stop_callback = None
        self.callback = None
        self._context = object()

    def start(self, callback):
        self.callback = callback
        self.running = True

    def pull(self, frames: int) -> bytes:
        if self.callback is None:
            return b""
        try:
            return self.callback.send(frames)
        except StopIteration:
            self.callback = None
            return b""

    def trigger_stop(self):
        self.running = False
        if self.stop_callback is not None:
            self.stop_callback()

    def close(self):
        self.running = False
        self.closed = True


@pytest.fixture
def backend(monkeypatch):
    input_token = object()
    output_token = object()
    devices = {
        'input': [Audio.AudioDevice(id='source-usb', name='USB', device_id=input_token, is_default=True)],
        'output': [Audio.AudioDevice(id='sink-usb', name='USB', device_id=output_token, is_default=True)],
    }
    captured_devices: list[_FakeCaptureDevice] = []
    playback_devices: list[_FakePlaybackDevice] = []
    uninited_contexts: list[object] = []

    class FakeCapture(_FakeCaptureDevice):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            captured_devices.append(self)

    class FakePlayback(_FakePlaybackDevice):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            playback_devices.append(self)

    fake_miniaudio = SimpleNamespace(
        Backend=real_miniaudio.Backend,
        SampleFormat=real_miniaudio.SampleFormat,
        MiniaudioError=real_miniaudio.MiniaudioError,
        CaptureDevice=FakeCapture,
        PlaybackDevice=FakePlayback,
        ffi=SimpleNamespace(NULL=None),
        lib=SimpleNamespace(ma_context_uninit=lambda ctx: uninited_contexts.append(ctx)),
    )

    monkeypatch.setitem(sys.modules, 'miniaudio', fake_miniaudio)
    monkeypatch.setattr(Audio, 'list_devices', lambda direction: list(devices[direction]))
    monkeypatch.setattr(Audio.sys, 'platform', 'linux')
    return SimpleNamespace(
        miniaudio=fake_miniaudio,
        devices=devices,
        input_token=input_token,
        output_token=output_token,
        captured_devices=captured_devices,
        playback_devices=playback_devices,
        uninited_contexts=uninited_contexts,
    )


@pytest.mark.parametrize('direction,identifier,token_attr', [
    ('input', 'source-usb', 'input_token'),
    ('output', 'sink-usb', 'output_token'),
])
def test_exact_independent_device_routing(backend, direction, identifier, token_attr):
    resolved = Audio.resolve_device(identifier, direction)
    assert resolved is getattr(backend, token_attr)


@pytest.mark.parametrize('selection', ['USB', 'usb', 'sink', 'removed-device', 'source-usb'])
def test_invalid_output_selection_uses_default_without_fuzzy_matching(backend, selection):
    assert Audio.resolve_device(selection, 'output') is None


def test_invalid_input_selection_uses_default_and_warns(backend, monkeypatch):
    from src.lib import Logger

    warning = MagicMock()
    monkeypatch.setattr(Logger, 'log', warning)
    assert Audio.resolve_device('old microphone name', 'input') is None
    assert warning.call_args.args[0] == 'warn'
    assert 'system default' in warning.call_args.args[1]


@pytest.mark.parametrize('selection', Audio.DEFAULT_ALIASES)
@pytest.mark.parametrize('direction', ['input', 'output'])
def test_intentional_default_aliases(backend, selection, direction):
    assert Audio.resolve_device(selection, direction) is None


def test_duplicate_names_remain_distinct(backend):
    other_token = object()
    backend.devices['output'].append(Audio.AudioDevice(id='sink-other', name='USB', device_id=other_token))
    labels = Audio.device_labels('output')
    assert list(labels) == ['default', 'sink-usb', 'sink-other']
    assert labels['sink-usb'] == labels['sink-other'] == 'USB'
    assert Audio.resolve_device('sink-other', 'output') is other_token


def test_windows_system_message_preserves_unicode_audio_labels(backend, monkeypatch):
    from src.lib.Config import get_system_info
    from src.lib.UI import emit_message

    monkeypatch.setattr(Audio.sys, 'platform', 'win32')
    backend.devices['input'] = [Audio.AudioDevice(id='source-usb', name='Mikrofon (Külső eszköz)', device_id=backend.input_token)]
    backend.devices['output'] = [Audio.AudioDevice(id='sink-usb', name='Hangszórók (Creative SB X-Fi)', device_id=backend.output_token)]
    output = StringIO()
    emit_message('system', stream=output, system=get_system_info())

    system = json.loads(output.getvalue())['system']
    assert system['input_device_labels']['source-usb'] == 'Mikrofon (Külső eszköz)'
    assert system['output_device_labels']['sink-usb'] == 'Hangszórók (Creative SB X-Fi)'


def test_invalid_device_fallback_opens_streams_on_default(backend):
    source = Audio.PCMInput('legacy microphone')
    assert backend.captured_devices[-1].kwargs['device_id'] is None
    source.close()

    output = Audio.PCMOutput('legacy speaker', lambda: False)
    output._open()
    assert backend.playback_devices[-1].kwargs['device_id'] is None
    output.close()


@pytest.mark.parametrize('backend_attr,raw,expected', [
    (
        'ma_backend_wasapi',
        '{0.0.1.00000000}.{12345678-1234-1234-1234-123456789abc}'.encode('utf-16-le').ljust(256, b'\x00'),
        '{0.0.1.00000000}.{12345678-1234-1234-1234-123456789abc}',
    ),
    (
        'ma_backend_pulseaudio',
        b'alsa_input.usb-mic.mono-fallback\x00' + b'\xff' * 20,
        'alsa_input.usb-mic.mono-fallback',
    ),
    (
        'ma_backend_coreaudio',
        b'BuiltInMicrophoneDevice\x00' + b'\x00' * 100,
        'coreaudio:BuiltInMicrophoneDevice',
    ),
    (
        'ma_backend_alsa',
        b'default\x00' + b'\x00' * 100,
        'alsa:default',
    ),
    (
        'ma_backend_dsound',
        bytes(range(16)) + b'\x00' * 240,
        'dsound:000102030405060708090a0b0c0d0e0f',
    ),
    (
        'ma_backend_winmm',
        (3).to_bytes(4, sys.byteorder) + b'\x00' * 252,
        'winmm:3',
    ),
    (
        'ma_backend_jack',
        (1).to_bytes(4, sys.byteorder, signed=True) + b'\x00' * 252,
        'jack:1',
    ),
])
def test_decode_persistent_device_ids_across_backends(backend_attr, raw, expected):
    backend_id = getattr(real_miniaudio.lib, backend_attr)
    assert Audio._decode_device_id(real_miniaudio, backend_id, raw, index=0) == expected


def test_decode_device_id_never_collides_with_default():
    backend_id = real_miniaudio.lib.ma_backend_pulseaudio
    assert Audio._decode_device_id(real_miniaudio, backend_id, b'default\x00', index=4) == f'miniaudio:{backend_id}:4'
    assert Audio._decode_device_id(real_miniaudio, backend_id, b'\x00' * 16, index=2) == f'miniaudio:{backend_id}:2'


@pytest.mark.parametrize('platform,expected', [
    ('win32', [real_miniaudio.Backend.WASAPI, real_miniaudio.Backend.DSOUND, real_miniaudio.Backend.WINMM]),
    ('darwin', [real_miniaudio.Backend.COREAUDIO]),
    ('linux', [real_miniaudio.Backend.PULSEAUDIO, real_miniaudio.Backend.ALSA, real_miniaudio.Backend.JACK]),
])
def test_platform_backends_exclude_null(monkeypatch, platform, expected):
    monkeypatch.setattr(Audio.sys, 'platform', platform)
    backends = Audio._platform_backends(real_miniaudio)
    assert backends == expected
    assert real_miniaudio.Backend.NULL not in backends


def test_capture_buffers_variable_callbacks_and_cleans_up_context(backend):
    source = Audio.PCMInput('source-usb', samplerate=16000, blocksize=512)
    device = backend.captured_devices[-1]
    assert device.kwargs['input_format'] == real_miniaudio.SampleFormat.SIGNED16
    assert device.kwargs['nchannels'] == 1
    assert device.kwargs['sample_rate'] == 16000
    assert device.kwargs['buffersize_msec'] == 32
    assert device.kwargs['device_id'] is backend.input_token

    # Push both bytearray (miniaudio 1.61) and array.array (newer pyminiaudio) chunks.
    device.push(bytearray(b'\x01\x00\x02\x00'))
    device.push(array.array('h', [3, 4, 5]))
    assert source.read(4) == b'\x01\x00\x02\x00\x03\x00\x04\x00'
    assert source.read(1) == b'\x05\x00'

    source.close()
    source.close()
    assert device.closed is True
    assert len(backend.uninited_contexts) == 1


def test_capture_caps_buffer_preserving_sample_alignment(backend):
    source = Audio.PCMInput('default', samplerate=100, blocksize=10)
    source._max_buffer_bytes = 8
    device = backend.captured_devices[-1]
    device.push(bytearray(b'\x01\x00\x02\x00\x03\x00\x04\x00\x05\x00\x06\x00'))
    assert source.read(4) == b'\x03\x00\x04\x00\x05\x00\x06\x00'
    source.close()


def test_capture_returns_eof_on_stop_or_close(backend):
    source = Audio.PCMInput('default')
    device = backend.captured_devices[-1]
    device.trigger_stop()
    assert source.read(4) == b''
    source.close()


def test_capture_interrupt_discards_buffer_without_closing_native_device(backend):
    source = Audio.PCMInput('default')
    device = backend.captured_devices[-1]
    device.push(bytearray(b'\x01\x00'))

    source.interrupt()

    assert source.read(1) == b''
    assert not device.closed
    source.close()
    assert device.closed


def test_capture_start_failure_closes_device_and_uninitializes_context(backend):
    class FailingStartCapture(_FakeCaptureDevice):
        def start(self, callback):
            raise RuntimeError('Device disconnected')

    backend.miniaudio.CaptureDevice = FailingStartCapture
    with pytest.raises(RuntimeError, match='disconnected'):
        Audio.PCMInput('source-usb')
    assert len(backend.uninited_contexts) == 1


def test_capture_init_failure_uninitializes_partial_context(backend):
    class FailingInitCapture(_FakeCaptureDevice):
        def __init__(self, **kwargs):
            self._context = object()
            self._device = object()
            raise real_miniaudio.MiniaudioError('failed to init device', -1)

    backend.miniaudio.CaptureDevice = FailingInitCapture
    with pytest.raises(real_miniaudio.MiniaudioError, match='failed to init device'):
        Audio.PCMInput('source-usb')
    assert len(backend.uninited_contexts) == 1


def test_output_streams_short_clip_drains_and_cleans_up(backend):
    output = Audio.PCMOutput('sink-usb', lambda: False, samplerate=24000, blocksize=480)
    payload = b'\x00\x80\x00\x00\xff\x7f'
    output.write(payload)
    device = backend.playback_devices[-1]
    assert device.kwargs['output_format'] == real_miniaudio.SampleFormat.SIGNED16
    assert device.kwargs['nchannels'] == 1
    assert device.kwargs['sample_rate'] == 24000
    assert device.kwargs['buffersize_msec'] == 20
    assert device.kwargs['device_id'] is backend.output_token

    received = bytearray()

    def pump_audio():
        while not device.closed:
            chunk = device.pull(480)
            received.extend(chunk)
            if device.callback is None:
                break

    worker = threading.Thread(target=pump_audio)
    worker.start()
    output.finish()
    worker.join(timeout=2)

    assert bytes(received) == payload
    assert device.closed is True
    assert len(backend.uninited_contexts) == 1


def test_output_backpressure_bounds_queue_ahead_for_large_chunks(backend):
    output = Audio.PCMOutput('sink-usb', lambda: False, samplerate=24000, blocksize=480)
    total = bytes(range(256)) * 100  # 25600 bytes (> max buffer)
    received = bytearray()
    max_buffered_seen = 0

    def writer():
        output.write(total)
        output.finish()

    thread = threading.Thread(target=writer)
    thread.start()

    while not backend.playback_devices:
        threading.Event().wait(0.001)
    device = backend.playback_devices[-1]

    while thread.is_alive():
        max_buffered_seen = max(max_buffered_seen, len(output._buffer))
        received.extend(device.pull(480))
        threading.Event().wait(0.001)

    thread.join(timeout=2)
    assert bytes(received) == total
    assert max_buffered_seen <= output._max_buffer_bytes


def test_output_abort_stops_submitting_chunks_and_skips_drain(backend):
    aborted = [False]
    output = Audio.PCMOutput('sink-usb', lambda: aborted[0], samplerate=24000, blocksize=480)
    output._open()
    device = backend.playback_devices[-1]
    output.write(b'\x01\x00' * 100)
    aborted[0] = True
    # Next callback clears buffer and terminates without draining.
    assert device.pull(480) == b''
    assert device.callback is None
    output.finish()
    assert device.closed is True
    assert len(backend.uninited_contexts) == 1


def test_output_can_be_reused_across_utterances(backend):
    output = Audio.PCMOutput('sink-usb', lambda: False, samplerate=24000, blocksize=480)
    for expected in (b'\x10\x00\x20\x00', b'\x30\x00\x40\x00'):
        output.write(expected)
        device = backend.playback_devices[-1]
        received = bytearray()

        def pump():
            while device.callback is not None:
                received.extend(device.pull(480))

        thread = threading.Thread(target=pump)
        thread.start()
        output.finish()
        thread.join(timeout=2)
        assert bytes(received) == expected
    assert len(backend.playback_devices) == 2
    assert len(backend.uninited_contexts) == 2


def test_output_unexpected_stop_raises_on_write_and_unblocks_finish(backend):
    output = Audio.PCMOutput('sink-usb', lambda: False, samplerate=24000, blocksize=480)
    output._open()
    device = backend.playback_devices[-1]
    device.trigger_stop()
    with pytest.raises(RuntimeError, match='stopped unexpectedly'):
        output.write(b'\x00\x00' * 10)
    output.finish()
    assert device.closed is True
    assert len(backend.uninited_contexts) == 1


def test_output_start_failure_closes_device_and_context(backend):
    class FailingStartPlayback(_FakePlaybackDevice):
        def start(self, callback):
            raise RuntimeError('Disconnected')

    backend.miniaudio.PlaybackDevice = FailingStartPlayback
    output = Audio.PCMOutput('sink-usb', lambda: False)
    with pytest.raises(RuntimeError, match='Disconnected'):
        output.write(b'\x00\x00' * 10)
    assert output._device is None
    assert len(backend.uninited_contexts) == 1


def test_real_miniaudio_context_enumeration_smoke():
    """Verify real miniaudio CFFI enumeration cleans up cleanly when a backend is available."""
    try:
        inputs = Audio.device_labels('input')
        outputs = Audio.device_labels('output')
    except real_miniaudio.MiniaudioError:
        pytest.skip('No native audio backend available in this environment')
    assert inputs[Audio.DEFAULT_DEVICE] == 'System default'
    assert outputs[Audio.DEFAULT_DEVICE] == 'System default'
