import queue
import threading
import traceback
from concurrent.futures import Future
from time import perf_counter, time
from typing import Callable, final

import speech_recognition as sr
from pysilero_vad import SileroVoiceActivityDetector

from .Audio import PCMInput
from .Logger import bind_usage_recorder
from .Logger import (
    AudioUsageStats,
    LatencyUsageStats,
    TextUsageStats,
    log,
    log_stt_usage,
    observe,
    show_chat_message,
)
from .Models import LLMError, STTModel, StreamingSTTModel


class _StreamingUtterance:
    """Run streaming inference away from the microphone read loop."""

    def __init__(self):
        self.chunks: queue.Queue[bytes | None] = queue.Queue()
        self.cancelled = threading.Event()
        self.ready = threading.Event()
        self.result: Future[tuple[str, float]] = Future()
        self.result.add_done_callback(lambda _: self.ready.set())

    def decode(self, model: StreamingSTTModel) -> None:
        if not self.result.set_running_or_notify_cancel():
            return
        try:
            result = self._decode(model)
        except BaseException as error:
            self.result.set_exception(error)
        else:
            self.result.set_result(result)

    def _decode(self, model: StreamingSTTModel) -> tuple[str, float]:
        if self.cancelled.is_set():
            return "", 0.0
        started = perf_counter()
        stream = model.create_stream()
        elapsed = perf_counter() - started
        while not self.cancelled.is_set():
            pcm = self.chunks.get()
            if self.cancelled.is_set():
                break
            started = perf_counter()
            if pcm is None:
                text = stream.finish()
                return text, elapsed + perf_counter() - started
            stream.accept_audio(pcm)
            elapsed += perf_counter() - started
        return "", elapsed

    def accept_audio(self, pcm: bytes) -> None:
        if not self.result.done():
            self.chunks.put(pcm)

    def finish(self) -> tuple[str, float]:
        self.chunks.put(None)
        self.ready.wait()
        if self.cancelled.is_set():
            return "", 0.0
        return self.result.result()

    def cancel(self) -> None:
        self.cancelled.set()
        self.result.cancel()
        self.chunks.put(None)
        self.ready.set()


def _decode_streaming_utterances(
    model: StreamingSTTModel, utterances: queue.SimpleQueue[_StreamingUtterance | None],
) -> None:
    while (utterance := utterances.get()) is not None:
        utterance.decode(model)


@final
class STTResult:
    def __init__(self, text: str, audio: sr.AudioData, timestamp: float):
        self.text = text
        self.audio = audio
        self.timestamp = timestamp

    def __str__(self):
        return self.text

    def __repr__(self):
        return self.text


class _ResultQueue(queue.Queue[STTResult]):
    def __init__(self, notify: Callable[[], None]):
        super().__init__()
        self._notify = notify

    def put(self, item: STTResult, block: bool = True, timeout: float | None = None) -> None:
        super().put(item, block, timeout)
        self._notify()


@final
class STT:
    def __init__(self, stt_model: STTModel | None, input_device_name, required_word=None):
        self._shutdown = threading.Event()
        self._worker_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._source: PCMInput | None = None
        self._utterance: _StreamingUtterance | None = None
        self._state_callback: Callable[[], None] | None = None
        self.listening = False
        self._recording = False
        self.resultQueue: queue.Queue[STTResult] = _ResultQueue(self._notify_state)
        self.stt_model = stt_model
        self._log_usage = bind_usage_recorder(log_stt_usage)
        self.vad = SileroVoiceActivityDetector()
        self.input_device_name = input_device_name
        self.required_word = required_word
        self.continuous_listening_paused = False
        self.continuous_listening_paused_for_response = False

        self.rate=16000
        self.sample_width = 2
        self.frames_per_buffer=self.vad.chunk_bytes() // 2

        self.vad_threshold = 0.2
        self.phrase_end_pause = 1.0

    def set_state_callback(self, callback: Callable[[], None] | None) -> None:
        """Set a wakeup callback that may run on the microphone worker."""
        self._state_callback = callback

    def _notify_state(self) -> None:
        callback = getattr(self, "_state_callback", None)
        if callback is not None:
            try:
                callback()
            except Exception as error:
                log("warn", "STT state callback failed", error)

    @property
    def recording(self) -> bool:
        return getattr(self, "_recording", False)

    @recording.setter
    def recording(self, recording: bool) -> None:
        changed = self.recording != recording
        self._recording = recording
        if changed:
            self._notify_state()

    def _start_worker(self, target: Callable[[], None]) -> None:
        with self._worker_lock:
            if self.stt_model is None or self._shutdown.is_set() or self.listening:
                return
            if self._worker is not None and self._worker.is_alive():
                return
            self.listening = True
            self._worker = threading.Thread(target=target, name="stt", daemon=True)
            self._worker.start()

    def listen_once_start(self):
        log('debug', 'listen_once_start')
        self._start_worker(self._listen_once_thread)

    def listen_once_end(self):
        log('debug', 'listen_once_end')
        self.listening = False

    def _listen_once_thread(self):
        """
        Push to talk like functionality, immediately records audio and sends it to the OpenAI API, bypassing the VAD.
        """
        # print('Running STT in PTT mode')
        log('debug', 'listen_once_thread start')
        source = None
        text = None
        try:
            if self._shutdown.is_set():
                return
            source = self._open_capture()
            if self._shutdown.is_set():
                return
            self.recording = True
            timestamp = time()
            frames = []
            while self.listening:
                buffer = self._read_stream_buffer(source)
                if len(buffer) == 0: break  # reached end of the stream
                frames.append(buffer)
            capture, source = source, None
            self._close_capture(capture)

            if self._shutdown.is_set():
                return
            audio_raw = b''.join(frames)
            audio_data = sr.AudioData(audio_raw, self.rate, self.sample_width)
            text = self._transcribe(audio_data)
            if text:
                self.resultQueue.put(STTResult(text, audio_data, timestamp))
        except Exception as error:
            log('error', 'Speech recognition error', error, traceback.format_exc())
            show_chat_message('error', 'Speech recognition error:', error)
        finally:
            try:
                if source is not None:
                    self._close_capture(source)
            finally:
                self.listening = False
                # Publish before releasing the recording gate for the next reply.
                if text and not self._shutdown.is_set():
                    self.resultQueue.put(STTResult(text, audio_data, timestamp))
                self.recording = False
        
        log('debug', 'listen_once_thread end')

    def listen_continuous(self):
        self._start_worker(self._listen_continuous_thread)
                        
    def _listen_continuous_thread(self):
        backoff = 1
        while self.listening:
            try: 
                self._listen_continuous_loop()
            except Exception as e:
                if self._shutdown.is_set():
                    break
                self.recording = False
                log('error', 'An error occurred during speech recognition', e, traceback.format_exc())
                show_chat_message('error', 'Speech recognition error:', e)
                if self._shutdown.wait(min(backoff, 30)):
                    break
                log('info', 'Attempting to restart speech recognition after failure')
                backoff *= 2

    def _listen_continuous_loop(self):
        source = self._open_capture()
        model = self.stt_model
        pending_streams: queue.SimpleQueue[_StreamingUtterance | None] | None = None
        utterance: _StreamingUtterance | None = None
        decoder: threading.Thread | None = None
        try:
            if isinstance(model, StreamingSTTModel):
                pending_streams = queue.SimpleQueue()
                # Match the microphone thread's lifetime, including during model initialization.
                decoder = threading.Thread(
                    target=_decode_streaming_utterances,
                    args=(model, pending_streams),
                    name="streaming-stt",
                    daemon=True,
                )
                decoder.start()

            timestamp = time()
            frames = []
            activity = []
            while self.listening:
                buffer = self._read_stream_buffer(source)
                if not buffer or self._shutdown.is_set():
                    break
                if self.continuous_listening_paused or self.continuous_listening_paused_for_response:
                    self.recording = False
                    if pending_streams is not None:
                        if utterance is not None:
                            utterance.cancel()
                            utterance = None
                            self._set_active_utterance(None)
                        frames.clear()
                        activity.clear()
                        timestamp = time()
                    continue
                frames.append(buffer)
                frames_duration = len(frames) * self.frames_per_buffer / self.rate
                activity.append(self.vad(buffer))
                if utterance is not None:
                    utterance.accept_audio(buffer)
                elif pending_streams is not None and activity[-1] >= self.vad_threshold:
                    utterance = _StreamingUtterance()
                    self._set_active_utterance(utterance)
                    utterance.accept_audio(b"".join(frames))
                    pending_streams.put(utterance)
                if frames_duration > 0.5:
                    if all([v < self.vad_threshold for v in activity]):
                        # no voice detected in the recording so far, so clear the buffer
                        # and keep only last 0.1 seconds of audio for the next iteration
                        #log('debug','no voice detected, clearing buffer')
                        keep = int(0.1 * self.rate / self.frames_per_buffer)
                        frames = frames[-keep:]
                        activity = activity[-keep:]
                        timestamp = time()
                        continue
                    else:
                        self.recording = True
                        # we have voice activity in current recording
                        # check if there is voice in the last phrase_end_pause seconds
                        #log('debug','voice detected, checking for pause in the last phrase_end_pause seconds')
                        end_slice = int(self.phrase_end_pause * self.rate / self.frames_per_buffer)
                        activity_end_slice = activity[-end_slice:]
                        if all([v < self.vad_threshold for v in activity_end_slice]):
                            audio_data = sr.AudioData(b"".join(frames), self.rate, self.sample_width)
                            if utterance is None:
                                text = self._transcribe(audio_data)
                            else:
                                text = self._finish_streaming_transcription(utterance, frames_duration)
                                utterance = None
                                self._set_active_utterance(None)
                            frames = []
                            activity = []
                            if text and not self._shutdown.is_set():
                                self.resultQueue.put(STTResult(text, audio_data, timestamp))
                            self.recording = False
        finally:
            if utterance is not None:
                utterance.cancel()
                self._set_active_utterance(None)
            if pending_streams is not None:
                pending_streams.put(None)
            try:
                self._close_capture(source)
            finally:
                self.recording = False
                if decoder is not None:
                    decoder.join()

    def _open_capture(self) -> PCMInput:
        source = self._get_microphone()
        with self._worker_lock:
            self._source = source
            if self._shutdown.is_set():
                source.interrupt()
        return source

    def _close_capture(self, source: PCMInput) -> None:
        with self._worker_lock:
            self._source = None
        source.close()

    def _set_active_utterance(self, utterance: _StreamingUtterance | None) -> None:
        with self._worker_lock:
            self._utterance = utterance
            if utterance is not None and self._shutdown.is_set():
                utterance.cancel()

    def quit(self) -> None:
        with self._worker_lock:
            self._shutdown.set()
            self.listening = False
            if self._source is not None:
                self._source.interrupt()
            if self._utterance is not None:
                self._utterance.cancel()
            worker = self._worker
        if worker is not None and threading.current_thread() is not worker:
            worker.join(timeout=2)
            if worker.is_alive():
                log("warn", "Speech recognition worker is still waiting for a backend call to return")

    def _read_stream_buffer(self, source: PCMInput) -> bytes:
        return source.read(self.frames_per_buffer)

    def _get_microphone(self) -> PCMInput:
        return PCMInput(self.input_device_name, samplerate=self.rate, blocksize=self.frames_per_buffer)

    @observe()
    def _transcribe(self, audio: sr.AudioData) -> str:
        log('debug', 'Transcribing audio...')
        if self.stt_model is None:
            raise ValueError('Speech recognition is disabled')
        
        audio_raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
        audio_length = len(audio_raw) / 2 / 16000
        if audio_length < 0.2:
            log('debug', 'skipping short audio')
            return ''
        if all([a < self.vad_threshold for a in self.vad.process_chunks(audio_raw)]):
            log('debug', 'skipping audio without voice')
            return ''


        text = None
        start_time = time()
        
        try:
            text = self.stt_model.transcribe(audio)
        except LLMError as e:
            log('error', 'STT Error:', e)
            show_chat_message('error', 'STT Error:', str(e))
            return ''
        except Exception as e:
            log('error', 'STT Error:', e, traceback.format_exc())
            return ''

        return self._finalize_transcription(text, audio_length, time() - start_time)

    def _finish_streaming_transcription(self, utterance: _StreamingUtterance, audio_length: float) -> str:
        try:
            text, processing_time = utterance.finish()
        except Exception as error:
            log("error", "STT Error:", error, traceback.format_exc())
            show_chat_message("error", "STT Error:", str(error))
            return ""
        return self._finalize_transcription(text, audio_length, processing_time)

    def _finalize_transcription(self, text: str | None, audio_length: float, processing_time: float) -> str:
        log("debug", "Response time STT", processing_time)

        filter = ['', 'COVAS, give me a status update... and throw in something inspiring, would you?']
        if not text or text.strip() in filter:
            return ''
        
        if self.required_word and self.required_word.lower() not in text.lower():
            return ''

        self._log_usage(
            "speech",
            stt_model=self.stt_model,
            latency_usage=LatencyUsageStats(response_ms=processing_time * 1000),
            audio_usage=AudioUsageStats(input_audio_duration_ms=audio_length * 1000),
            text_usage=TextUsageStats(output_chars=len(text)),
        )

        # print("transcription received", text)
        return text

    def pause_continuous_listening(self, pause: bool):
        self.continuous_listening_paused = pause

    def pause_continuous_listening_for_response(self, pause: bool):
        self.continuous_listening_paused_for_response = pause

# if __name__ == "__main__":
#     openai_audio = openai.OpenAI()

#     stt = STT(openai_client=openai_audio)

#     stt.listen_once_start()
#     sleep(5)
#     stt.listen_once_end()

#     stt.listen_continuous()

#     while True:
#         sleep(0.25)
#         while not stt.resultQueue.empty():
#             result = stt.resultQueue.get()
#             print(result)
