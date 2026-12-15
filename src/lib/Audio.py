"""Miniaudio device routing and the application's mono PCM16 boundary."""

from contextlib import contextmanager
from dataclasses import dataclass
import sys
import threading
from typing import Any


DEFAULT_DEVICE = "default"
DEFAULT_ALIASES = (None, "", "default", "pulse")
APP_NAME = "COVAS:NEXT"
BYTES_PER_SAMPLE = 2  # mono signed 16-bit little-endian PCM
PLAYBACK_DRAIN_SECONDS = 0.08
PLAYBACK_MAX_BUFFER_SECONDS = 0.1
CAPTURE_MAX_BUFFER_SECONDS = 2.0
WAIT_POLL_SECONDS = 0.02


@dataclass(frozen=True)
class AudioDevice:
    id: str
    name: str
    device_id: Any
    is_default: bool = False


def _platform_backends(miniaudio) -> list[Any]:
    Backend = miniaudio.Backend
    if sys.platform == "win32":
        return [Backend.WASAPI, Backend.DSOUND, Backend.WINMM]
    if sys.platform == "darwin":
        return [Backend.COREAUDIO]
    return [Backend.PULSEAUDIO, Backend.ALSA, Backend.JACK]


def _decode_device_id(miniaudio, backend: int, raw: bytes, index: int = 0) -> str:
    lib = miniaudio.lib
    identifier = ""
    if backend == lib.ma_backend_wasapi:
        # ma_device_id.wasapi is ma_wchar_win32[64] (128 bytes of UTF-16LE).
        identifier = raw[:128].decode("utf-16-le", errors="replace").split("\x00", 1)[0]
    elif backend == lib.ma_backend_pulseaudio:
        identifier = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    elif backend == lib.ma_backend_coreaudio:
        uid = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        if uid:
            identifier = f"coreaudio:{uid}"
    elif backend == lib.ma_backend_alsa:
        alsa_id = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        if alsa_id:
            identifier = f"alsa:{alsa_id}"
    elif backend == lib.ma_backend_dsound:
        identifier = f"dsound:{raw[:16].hex()}"
    elif backend == lib.ma_backend_winmm:
        identifier = f"winmm:{int.from_bytes(raw[:4], sys.byteorder)}"
    elif backend == lib.ma_backend_jack:
        identifier = f"jack:{int.from_bytes(raw[:4], sys.byteorder, signed=True)}"
    else:
        trimmed = raw.rstrip(b"\x00")
        if trimmed:
            identifier = f"miniaudio:{backend}:{trimmed.hex()}"

    if not identifier or identifier == DEFAULT_DEVICE:
        return f"miniaudio:{backend}:{index}"
    return identifier


def _uninit_context(miniaudio, device) -> None:
    context = getattr(device, "_context", None)
    if context is not None and context != miniaudio.ffi.NULL:
        device._context = None
        miniaudio.lib.ma_context_uninit(context)


def _close_device(device) -> None:
    import miniaudio

    try:
        device.close()
    finally:
        _uninit_context(miniaudio, device)


def _open_managed_device(miniaudio, base_cls, **kwargs):
    if not isinstance(base_cls, type):
        return base_cls(**kwargs)

    class _ManagedDevice(base_cls):
        def __init__(self, **init_kwargs):
            try:
                super().__init__(**init_kwargs)
            except BaseException:
                self._device = None
                _uninit_context(miniaudio, self)
                raise

        def close(self) -> None:
            try:
                super().close()
            finally:
                _uninit_context(miniaudio, self)

    return _ManagedDevice(**kwargs)


@contextmanager
def _audio_context():
    import miniaudio

    ffi = miniaudio.ffi
    lib = miniaudio.lib
    backends = _platform_backends(miniaudio)
    context_config = lib.ma_context_config_init()
    app_name = APP_NAME.encode("utf-8")
    context_config.pulse.pApplicationName = ffi.from_buffer(app_name)
    context_config.jack.pClientName = ffi.from_buffer(app_name)
    backends_mem = ffi.new("ma_backend[]", len(backends))
    for i, backend in enumerate(backends):
        backends_mem[i] = backend.value

    context = ffi.new("ma_context*")
    result = lib.ma_context_init(backends_mem, len(backends), ffi.addressof(context_config), context)
    if result != lib.MA_SUCCESS:
        raise miniaudio.MiniaudioError("cannot init audio context", result)
    try:
        if context[0].backend == lib.ma_backend_null:
            raise miniaudio.MiniaudioError("no suitable audio backend found")
        yield miniaudio, context
    finally:
        lib.ma_context_uninit(context)


def list_devices(direction: str) -> list[AudioDevice]:
    if direction not in ("input", "output"):
        raise ValueError(f"Unsupported audio direction: {direction}")
    with _audio_context() as (miniaudio, context):
        ffi = miniaudio.ffi
        lib = miniaudio.lib
        infos = ffi.new("ma_device_info**")
        count = ffi.new("ma_uint32*")
        if direction == "output":
            result = lib.ma_context_get_devices(context, infos, count, ffi.NULL, ffi.NULL)
        else:
            result = lib.ma_context_get_devices(context, ffi.NULL, ffi.NULL, infos, count)
        if result != lib.MA_SUCCESS:
            raise miniaudio.MiniaudioError("cannot enumerate audio devices", result)

        backend = int(context[0].backend)
        devices: list[AudioDevice] = []
        seen_ids: set[str] = set()
        for index in range(count[0]):
            info = infos[0][index]
            copied_id = ffi.new("ma_device_id *", info.id)
            raw_id = bytes(ffi.buffer(copied_id))
            identifier = _decode_device_id(miniaudio, backend, raw_id, index)
            if identifier in seen_ids:
                identifier = f"{identifier}#{index}"
            seen_ids.add(identifier)
            name = ffi.string(info.name).decode("utf-8", errors="replace")
            devices.append(
                AudioDevice(
                    id=identifier,
                    name=name,
                    device_id=copied_id,
                    is_default=bool(info.isDefault),
                )
            )
        return devices


def device_labels(direction: str) -> dict[str, str]:
    labels = {DEFAULT_DEVICE: "System default"}
    for device in list_devices(direction):
        labels[device.id] = device.name
    return labels


def resolve_device(selection, direction: str):
    if selection in DEFAULT_ALIASES:
        return None
    matches = [device for device in list_devices(direction) if device.id == selection]
    if len(matches) != 1:
        from .Logger import log

        log(
            "warn",
            f"Saved audio {direction} device is unavailable; using system default. Select a device again in Settings.",
        )
        return None
    return matches[0].device_id


class PCMInput:
    def __init__(self, selection, samplerate=16000, blocksize=512):
        import miniaudio

        self.samplerate = samplerate
        self.blocksize = blocksize
        self._condition = threading.Condition()
        self._buffer = bytearray()
        self._closed = False
        self._stopped = False
        self._device = None
        self._device_id = resolve_device(selection, "input")
        self._max_buffer_bytes = max(
            blocksize * BYTES_PER_SAMPLE * 8,
            int(samplerate * CAPTURE_MAX_BUFFER_SECONDS) * BYTES_PER_SAMPLE,
        )

        buffersize_msec = max(10, round(blocksize * 1000 / samplerate))
        device = _open_managed_device(
            miniaudio,
            miniaudio.CaptureDevice,
            input_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=samplerate,
            buffersize_msec=buffersize_msec,
            device_id=self._device_id,
            backends=_platform_backends(miniaudio),
            app_name=APP_NAME,
        )
        try:
            device.stop_callback = self._on_stop
            callback = self._capture_callback()
            next(callback)
            device.start(callback)
            self._device = device
        except BaseException:
            _close_device(device)
            raise

    def _on_stop(self) -> None:
        with self._condition:
            self._stopped = True
            self._condition.notify_all()

    def _capture_callback(self):
        while True:
            chunk = yield
            if not chunk:
                continue
            raw = memoryview(chunk).tobytes()
            with self._condition:
                if self._closed or self._stopped:
                    return
                self._buffer.extend(raw)
                if len(self._buffer) > self._max_buffer_bytes:
                    excess = len(self._buffer) - self._max_buffer_bytes
                    excess += excess % BYTES_PER_SAMPLE
                    del self._buffer[:excess]
                self._condition.notify_all()

    def read(self, frames: int) -> bytes:
        needed = frames * BYTES_PER_SAMPLE
        if needed <= 0:
            return b""
        with self._condition:
            while len(self._buffer) < needed:
                if self._closed or self._stopped:
                    return b""
                device = self._device
                if device is not None and not getattr(device, "running", True):
                    self._stopped = True
                    return b""
                self._condition.wait(timeout=WAIT_POLL_SECONDS)
            chunk = bytes(self._buffer[:needed])
            del self._buffer[:needed]
            return chunk

    def interrupt(self) -> None:
        """Wake a blocked read so the capture worker can close its device."""
        with self._condition:
            self._stopped = True
            self._buffer.clear()
            self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._buffer.clear()
            self._condition.notify_all()
        device, self._device = self._device, None
        if device is not None:
            _close_device(device)


class PCMOutput:
    """Thread-owned player; abort requests never touch a native stream."""

    def __init__(self, selection, interrupted, samplerate=24000, blocksize=480):
        self.selection = selection
        self.interrupted = interrupted
        self.samplerate = samplerate
        self.blocksize = blocksize
        self._condition = threading.Condition()
        self._buffer = bytearray()
        self._device = None
        self._device_id = None
        self._finishing = False
        self._drained = False
        self._stopped = False
        self._closed = False
        self._drain_frames_remaining = 0
        self._max_buffer_bytes = max(
            blocksize * BYTES_PER_SAMPLE * 4,
            int(samplerate * PLAYBACK_MAX_BUFFER_SECONDS) * BYTES_PER_SAMPLE,
        )

    def _open(self) -> None:
        import miniaudio

        with self._condition:
            self._buffer.clear()
            self._finishing = False
            self._drained = False
            self._stopped = False
            self._closed = False
            self._drain_frames_remaining = 0

        self._device_id = resolve_device(self.selection, "output")
        buffersize_msec = max(10, round(self.blocksize * 1000 / self.samplerate))
        device = _open_managed_device(
            miniaudio,
            miniaudio.PlaybackDevice,
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=self.samplerate,
            buffersize_msec=buffersize_msec,
            device_id=self._device_id,
            backends=_platform_backends(miniaudio),
            app_name=APP_NAME,
        )
        try:
            device.stop_callback = self._on_stop
            callback = self._playback_callback()
            next(callback)
            device.start(callback)
            self._device = device
        except BaseException:
            _close_device(device)
            raise

    def _on_stop(self) -> None:
        with self._condition:
            self._stopped = True
            self._condition.notify_all()

    def _playback_callback(self):
        framecount = yield b""
        while True:
            requested_frames = max(0, int(framecount))
            requested_bytes = requested_frames * BYTES_PER_SAMPLE
            with self._condition:
                if self._closed or self.interrupted():
                    self._buffer.clear()
                    self._drained = True
                    self._condition.notify_all()
                    return
                available = len(self._buffer) - (len(self._buffer) % BYTES_PER_SAMPLE)
                if available > 0:
                    take = min(requested_bytes, available)
                    payload = bytes(self._buffer[:take])
                    del self._buffer[:take]
                    self._condition.notify_all()
                elif self._finishing:
                    self._drain_frames_remaining -= requested_frames
                    if self._drain_frames_remaining <= 0:
                        self._drained = True
                        self._condition.notify_all()
                        return
                    payload = b""
                else:
                    payload = b""
            framecount = yield payload

    def write(self, pcm: bytes) -> None:
        if not pcm or self.interrupted():
            return
        if self._device is None:
            self._open()
        view = memoryview(pcm)
        offset = 0
        chunk_limit = self.blocksize * BYTES_PER_SAMPLE
        while offset < len(view):
            if self.interrupted():
                with self._condition:
                    self._buffer.clear()
                    self._condition.notify_all()
                return
            with self._condition:
                while len(self._buffer) >= self._max_buffer_bytes:
                    if self.interrupted() or self._closed:
                        self._buffer.clear()
                        self._condition.notify_all()
                        return
                    if self._stopped or (self._device is not None and not getattr(self._device, "running", True)):
                        raise RuntimeError("Audio output device stopped unexpectedly")
                    self._condition.wait(timeout=WAIT_POLL_SECONDS)
                if self._stopped or (self._device is not None and not getattr(self._device, "running", True)):
                    raise RuntimeError("Audio output device stopped unexpectedly")
                space = self._max_buffer_bytes - len(self._buffer)
                take = min(chunk_limit, space, len(view) - offset)
                self._buffer.extend(view[offset:offset + take])
                offset += take
                self._condition.notify_all()

    def finish(self) -> None:
        if self._device is None:
            return
        try:
            if not self.interrupted():
                with self._condition:
                    self._finishing = True
                    self._drain_frames_remaining = max(
                        self.blocksize,
                        int(self.samplerate * PLAYBACK_DRAIN_SECONDS),
                    )
                    self._condition.notify_all()
                    while not self._drained and not self._closed and not self._stopped:
                        if self.interrupted():
                            self._buffer.clear()
                            break
                        if self._device is not None and not getattr(self._device, "running", True):
                            break
                        self._condition.wait(timeout=WAIT_POLL_SECONDS)
                    if self._buffer and not self._drained and not self._closed and not self.interrupted():
                        raise RuntimeError("Audio output device stopped unexpectedly")
        finally:
            self.close()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._buffer.clear()
            self._condition.notify_all()
        device, self._device = self._device, None
        if device is not None:
            _close_device(device)
