import json
from pathlib import Path
from typing import override

import numpy as np
import onnxruntime as ort

from lib.Models import STTAudioStream


SAMPLE_RATE = 16_000
WINDOW = 320
HOP = 160
MEL_BINS = 64
MAX_SYMBOLS_PER_FRAME = 10
MODEL_PREFIX = "v4_rnnt_640ms"


def _mel_filter_bank() -> np.ndarray:
    frequencies = np.linspace(0, SAMPLE_RATE / 2, WINDOW // 2 + 1, dtype=np.float32)
    highest_mel = 2595 * np.log10(1 + (SAMPLE_RATE / 2) / 700)
    edges = 700 * (10 ** (np.linspace(0, highest_mel, MEL_BINS + 2, dtype=np.float32) / 2595) - 1)
    widths = np.diff(edges)
    slopes = edges[None, :] - frequencies[:, None]
    return np.maximum(0, np.minimum(-slopes[:, :-2] / widths[:-1], slopes[:, 2:] / widths[1:]))


def _run(session: ort.InferenceSession, *inputs: np.ndarray) -> list[np.ndarray]:
    return session.run(None, dict(zip((node.name for node in session.get_inputs()), inputs, strict=True)))


class GigaAMStreamingRecognizer:
    """CPU runtime for the fixed-context GigaAM v4 RNN-T export."""

    def __init__(self, model_dir: Path) -> None:
        manifest = json.loads((model_dir / "streaming.json").read_text(encoding="utf-8"))
        self.chunk_frames = (
            int(manifest["future_context_ms"] / manifest["frame_shift_ms"])
            * manifest["subsampling_factor"]
        )
        self.frontend_shapes = [item["shape"] for item in manifest["frontend"]["states"]]
        self.encoder_shapes = [item["shape"] for item in manifest["states"]]
        self.tokens: dict[int, str] = {}
        for line in (model_dir / "tokens.e2e.txt").read_text(encoding="utf-8").splitlines():
            piece, token_id = line.rsplit(" ", 1)
            self.tokens[int(token_id)] = piece
        self.blank = next(token_id for token_id, piece in self.tokens.items() if piece == "<blk>")

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        self.frontend, self.encoder, self.decoder, self.joint = (
            ort.InferenceSession(str(model_dir / name), sess_options=opts, providers=["CPUExecutionProvider"])
            for name in (
                manifest["frontend"]["file"],
                manifest["step"]["file"],
                f"{MODEL_PREFIX}_e2e_decoder.onnx",
                f"{MODEL_PREFIX}_e2e_joint.onnx",
            )
        )
        self.window = np.hanning(WINDOW + 1)[:-1].astype(np.float32)
        self.mel_filters = _mel_filter_bank()

    def create_stream(self) -> "GigaAMAudioStream":
        return GigaAMAudioStream(self)


class GigaAMAudioStream(STTAudioStream):
    def __init__(self, model: GigaAMStreamingRecognizer) -> None:
        self.model = model
        self.samples = np.empty(0, dtype=np.float32)
        self.features = np.empty((1, MEL_BINS, 0), dtype=np.float32)
        self.frontend_state = [np.zeros(shape, dtype=np.float32) for shape in model.frontend_shapes]
        self.encoder_state = [np.zeros(shape, dtype=np.float32) for shape in model.encoder_shapes]
        self.position = np.zeros(1, dtype=np.int64)
        self.valid = np.zeros(1, dtype=np.int64)
        self.tokens: list[int] = []
        self.decoder_state = [np.zeros((1, 1, 320), dtype=np.float32) for _ in range(2)]
        self.prediction = self._predict(model.blank)

    @override
    def accept_audio(self, pcm: bytes) -> None:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        self.samples = np.concatenate((self.samples, samples))
        if len(self.samples) >= WINDOW:
            frames = np.lib.stride_tricks.sliding_window_view(self.samples, WINDOW)[::HOP]
            fft = np.fft.rfft(frames * self.model.window)
            power = (fft.real ** 2 + fft.imag ** 2).astype(np.float32)
            mel = np.log(np.clip(power @ self.model.mel_filters, 1e-9, 1e9))
            self.features = np.concatenate((self.features, mel.T[None, :, :]), axis=2)
            self.samples = self.samples[len(frames) * HOP:]

        chunk_size = self.model.chunk_frames
        while self.features.shape[2] >= chunk_size:
            self._decode_chunk(self.features[:, :, :chunk_size])
            self.features = self.features[:, :, chunk_size:]

    def _decode_chunk(self, mel: np.ndarray) -> None:
        length = mel.shape[2]
        mel = np.pad(mel, ((0, 0), (0, 0), (0, self.model.chunk_frames - length)))
        encoded, lengths, *self.frontend_state = _run(
            self.model.frontend, mel, np.array([length], dtype=np.int64), *self.frontend_state,
        )
        frames, lengths, self.position, self.valid, *self.encoder_state = _run(
            self.model.encoder, encoded, lengths, self.position, self.valid, *self.encoder_state,
        )
        self._decode_tokens(frames[:, :, :int(lengths[0])])

    def _decode_tokens(self, frames: np.ndarray) -> None:
        for index in range(frames.shape[2]):
            frame = frames[:, :, index:index + 1]
            for _ in range(MAX_SYMBOLS_PER_FRAME):
                scores, = _run(self.model.joint, frame, self.prediction)
                token = int(scores.argmax())
                if token == self.model.blank:
                    break
                self.tokens.append(token)
                self.prediction = self._predict(token)

    def _predict(self, token: int) -> np.ndarray:
        prediction, *self.decoder_state = _run(
            self.model.decoder, np.array([[token]], dtype=np.int64), *self.decoder_state,
        )
        return prediction.transpose(0, 2, 1)

    @property
    def text(self) -> str:
        pieces = (self.model.tokens[token] for token in self.tokens)
        return "".join(pieces).replace("<unk>", "⁇").replace("▁", " ").strip()

    @override
    def finish(self) -> str:
        if self.features.shape[2]:
            self._decode_chunk(self.features)
            self.features = self.features[:, :, :0]
        return self.text
