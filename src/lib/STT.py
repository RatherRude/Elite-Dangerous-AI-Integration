import queue
import threading
import traceback
from concurrent.futures import Future
from time import perf_counter, sleep, time
from typing import Literal, final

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
        self.result: Future[tuple[str, float]] = Future()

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
        return self.result.result()

    def cancel(self) -> None:
        self.cancelled.set()
        self.result.cancel()
        self.chunks.put(None)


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

@final
class STT:
    listening = False
    recording = False
    resultQueue = queue.Queue()

    def __init__(self, stt_model: STTModel | None, input_device_name, required_word=None):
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

    def listen_once_start(self):
        log('debug', 'listen_once_start')
        if self.stt_model is None:
            return
        if self.listening:
            return
        self.listening = True
        threading.Thread(target=self._listen_once_thread, daemon=True).start()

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
        self.recording = True
        text = None
        try:
            source = self._get_microphone()
            timestamp = time()
            frames = []
            while self.listening:
                buffer = self._read_stream_buffer(source)
                if len(buffer) == 0: break  # reached end of the stream
                frames.append(buffer)
            source.close()
            source = None

            audio_raw = b''.join(frames)
            audio_data = sr.AudioData(audio_raw, self.rate, self.sample_width)
            text = self._transcribe(audio_data)
        except Exception as error:
            log('error', 'Speech recognition error', error, traceback.format_exc())
            show_chat_message('error', 'Speech recognition error:', error)
        finally:
            try:
                if source is not None:
                    source.close()
            finally:
                self.listening = False
                self.recording = False
        
        if text:
            self.resultQueue.put(STTResult(text, audio_data, timestamp))
        
        log('debug', 'listen_once_thread end')

    def listen_continuous(self):
        if self.stt_model is None:
            return
        self.listening = True
        threading.Thread(target=self._listen_continuous_thread, daemon=True).start()
                        
    def _listen_continuous_thread(self):
        backoff = 1
        while self.listening:
            try: 
                self._listen_continuous_loop()
            except Exception as e:
                self.recording = False
                log('error', 'An error occurred during speech recognition', e, traceback.format_exc())
                show_chat_message('error', 'Speech recognition error:', e)
                sleep(backoff)
                log('info', 'Attempting to restart speech recognition after failure')
                backoff *= 2

    def _listen_continuous_loop(self):
        source: PCMInput = self._get_microphone()
        model = self.stt_model
        pending_streams: queue.SimpleQueue[_StreamingUtterance | None] | None = None
        utterance: _StreamingUtterance | None = None
        try:
            if isinstance(model, StreamingSTTModel):
                pending_streams = queue.SimpleQueue()
                # Match the microphone thread's lifetime, including during model initialization.
                threading.Thread(
                    target=_decode_streaming_utterances,
                    args=(model, pending_streams),
                    name="streaming-stt",
                    daemon=True,
                ).start()

            timestamp = time()
            frames = []
            activity = []
            while self.listening:
                buffer = self._read_stream_buffer(source)
                if self.continuous_listening_paused or self.continuous_listening_paused_for_response:
                    self.recording = False
                    if pending_streams is not None:
                        if utterance is not None:
                            utterance.cancel()
                            utterance = None
                        frames.clear()
                        activity.clear()
                        timestamp = time()
                    continue
                if len(buffer) == 0: break  # reached end of the stream
                frames.append(buffer)
                frames_duration = len(frames) * self.frames_per_buffer / self.rate
                activity.append(self.vad(buffer))
                if utterance is not None:
                    utterance.accept_audio(buffer)
                elif pending_streams is not None and activity[-1] >= self.vad_threshold:
                    utterance = _StreamingUtterance()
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
                            frames = []
                            activity = []
                            if text:
                                self.resultQueue.put(STTResult(text, audio_data, timestamp))
                            self.recording = False
        finally:
            if utterance is not None:
                utterance.cancel()
            if pending_streams is not None:
                pending_streams.put(None)
            try:
                source.close()
            finally:
                self.recording = False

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
