"""Speaker embeddings: does one recording sound like the same person as another?

A small speaker-verification network (CAM++, run on the CPU with onnxruntime) turns a stretch of speech
into a vector; the cosine of two vectors is high when the same person is speaking. The vectors are
biometric data, so nothing in this module writes them anywhere: callers compare them in memory and keep
only the resulting similarity figures. See services/identity_checks.py for how they are used.

The input features are 80-band log mel filterbanks, computed the way Kaldi does (which is what the
network was trained on), in plain numpy.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, List, Optional, Tuple

import numpy as np

SAMPLE_RATE = 16_000
_FRAME = 400  # 25 ms
_HOP = 160  # 10 ms
_FFT = 512
_MELS = 80
_LOW_HZ = 20.0

# Loudness is judged in blocks of this many samples (30 ms) to leave pauses out of the fingerprint.
_BLOCK = 480
_SPEECH_BELOW_PEAK_DB = 30.0
_SILENCE_DB = -55.0


@lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """Triangular filters, evenly spaced on the mel scale from 20 Hz to 8 kHz: (80, FFT bins)."""

    def mel(hz: Any) -> Any:
        return 1127.0 * np.log(1.0 + np.asarray(hz) / 700.0)

    bins = mel(np.arange(_FFT // 2 + 1) * SAMPLE_RATE / _FFT)
    edges = np.linspace(mel(_LOW_HZ), mel(SAMPLE_RATE / 2), _MELS + 2)
    left, centre, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    return np.maximum(0.0, np.minimum((bins - left) / (centre - left), (right - bins) / (right - centre)))


@lru_cache(maxsize=1)
def _window() -> np.ndarray:
    """Kaldi's "povey" window."""
    n = np.arange(_FRAME)
    return (0.5 - 0.5 * np.cos(2 * np.pi * n / (_FRAME - 1))) ** 0.85


def fbank(samples: np.ndarray) -> np.ndarray:
    """Mean-normalised log mel features, one row per 10 ms: (frames, 80)."""
    if len(samples) < _FRAME:
        return np.zeros((0, _MELS), dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples.astype(np.float64), _FRAME)[::_HOP]
    frames = frames - frames.mean(axis=1, keepdims=True)
    emphasised = np.empty_like(frames)
    emphasised[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    emphasised[:, 0] = frames[:, 0] * 0.03
    power = np.abs(np.fft.rfft(emphasised * _window(), _FFT, axis=1)) ** 2
    feats = np.log(np.maximum(power @ _mel_bank().T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


def speech_blocks(samples: np.ndarray) -> np.ndarray:
    """For each 30 ms block: is someone speaking? (Loud enough relative to this recording's own peaks.)"""
    n = len(samples) // _BLOCK
    if not n:
        return np.zeros(0, dtype=bool)
    rms = np.sqrt(np.mean(samples[: n * _BLOCK].reshape(n, _BLOCK).astype(np.float64) ** 2, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-8))
    return db > max(float(np.percentile(db, 95)) - _SPEECH_BELOW_PEAK_DB, _SILENCE_DB)


def speech_only(samples: np.ndarray) -> np.ndarray:
    """The recording with its pauses cut out."""
    mask = speech_blocks(samples)
    return samples[: len(mask) * _BLOCK].reshape(-1, _BLOCK)[mask].reshape(-1)


def speech_windows(samples: np.ndarray, window_s: float, hop_s: float) -> List[Tuple[float, float, np.ndarray]]:
    """Windows holding `window_s` of actual speech, as (start, end, samples) with times in the recording."""
    mask = speech_blocks(samples)
    where = np.flatnonzero(mask)
    blocks = samples[: len(mask) * _BLOCK].reshape(-1, _BLOCK)
    size, hop = round(window_s * SAMPLE_RATE / _BLOCK), max(1, round(hop_s * SAMPLE_RATE / _BLOCK))
    seconds = _BLOCK / SAMPLE_RATE
    return [
        (
            float(where[i] * seconds),
            float((where[i + size - 1] + 1) * seconds),
            blocks[where[i : i + size]].reshape(-1),
        )
        for i in range(0, len(where) - size + 1, hop)
    ]


class VoicePrinter:
    """Loads the speaker network once and embeds speech. Not shared between threads while in use."""

    def __init__(self, model_path: Path) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2  # leave the CPU to the vivas that are still running
        options.inter_op_num_threads = 1
        self._session: Any = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
        self._input = self._session.get_inputs()[0].name

    def embed(self, speech: np.ndarray) -> Optional[np.ndarray]:
        """A unit-length voice vector, or None when there is too little audio to make one."""
        feats = fbank(speech)
        if len(feats) < 50:
            return None
        vector = np.asarray(self._session.run(None, {self._input: feats[None]})[0][0], dtype=np.float64)
        return vector / max(float(np.linalg.norm(vector)), 1e-9)
