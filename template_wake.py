"""Correspondência de palavra de ativação por template (DTW + MFCC).

O usuário grava "Élie" três vezes; o daemon compara o áudio recente com esses
templates usando DTW. Não precisa treinar modelo nem usar serviço externo.
"""

from __future__ import annotations

import wave
from pathlib import Path

import librosa
import numpy as np

RATE = 16000
FRAME = 160  # 10 ms


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        if wf.getframerate() != RATE or wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise ValueError(f"{path}: use WAV 16 kHz, mono, 16 bits")
        data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    return data.astype(np.float32) / 32768.0


def mfcc(audio: np.ndarray) -> np.ndarray:
    return librosa.feature.mfcc(
        y=audio,
        sr=RATE,
        n_mfcc=13,
        n_fft=400,
        hop_length=160,
        n_mels=26,
        fmin=50,
        fmax=7800,
    ).T.astype(np.float32)


def stats(features: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    joined = np.vstack(features)
    return joined.mean(axis=0), joined.std(axis=0) + 1e-8


def normalize(feature: np.ndarray, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    return ((feature - mean) / std).astype(np.float32)


def subsequence_dtw(query: np.ndarray, template: np.ndarray) -> float:
    """Distância do melhor trecho de `query` que casa com `template`."""
    n, m = len(query), len(template)
    if n < m or m == 0:
        return float("inf")
    diff = query[:, None, :] - template[None, :, :]
    local = np.einsum("ijk,ijk->ij", diff, diff)
    inf = np.float64(1e18)
    previous = np.full(m + 1, inf, dtype=np.float64)
    previous[0] = 0.0
    best = inf
    for i in range(1, n + 1):
        current = np.full(m + 1, inf, dtype=np.float64)
        current[0] = 0.0
        for j in range(1, m + 1):
            current[j] = local[i - 1, j - 1] + min(previous[j], previous[j - 1], current[j - 1])
        previous = current
        if current[m] < best:
            best = current[m]
    return float(best / m)


def speech_segments(audio: np.ndarray, min_ms: int = 250, max_ms: int = 2500) -> list[np.ndarray]:
    count = len(audio) // FRAME
    if count == 0:
        return []
    frames = audio[: count * FRAME].reshape(count, FRAME)
    levels = np.sqrt((frames.astype(np.float32) ** 2).mean(axis=1))
    noise = float(np.percentile(levels, 20))
    limit = max(0.008, noise * 2.5)
    voiced = levels > limit
    segments: list[tuple[int, int]] = []
    start = None
    for index, flag in enumerate(voiced):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            segments.append((start, index))
            start = None
    if start is not None:
        segments.append((start, count))

    merged: list[tuple[int, int]] = []
    for begin, end in segments:
        if merged and (begin - merged[-1][1]) * 10 < 300:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((begin, end))

    result: list[np.ndarray] = []
    for begin, end in merged:
        duration = (end - begin) * 10
        if min_ms <= duration <= max_ms:
            pad = 10
            begin = max(0, begin - pad)
            end = min(count, end + pad)
            result.append(audio[begin * FRAME : end * FRAME])
    return result


class TemplateMatcher:
    def __init__(self, directory: Path, threshold: float = 4.5):
        self.threshold = threshold
        paths = sorted(directory.glob("trigger-*.wav")) or sorted(directory.glob("trigger*.wav"))
        if not paths:
            raise RuntimeError(f"nenhuma gravação de gatilho em {directory}")
        raw = [mfcc(load_wav(path)) for path in paths]
        self.sources = [path.name for path in paths]
        self.mean, self.std = stats(raw)
        self.templates = [normalize(item, self.mean, self.std) for item in raw]

    def _prep(self, audio: np.ndarray) -> np.ndarray:
        return normalize(mfcc(audio), self.mean, self.std)

    def distance(self, audio: np.ndarray) -> float:
        return min(self.distances(audio))

    def distances(self, audio: np.ndarray) -> list[float]:
        query = self._prep(audio)
        return [subsequence_dtw(query, template) for template in self.templates]

    def best_window(self, audio: np.ndarray, window_s: float = 2.2, hop_s: float = 0.1) -> tuple[float, float]:
        window = int(window_s * RATE)
        hop = int(hop_s * RATE)
        best = float("inf")
        at = 0.0
        for start in range(0, max(1, len(audio) - window + 1), hop):
            value = self.distance(audio[start : start + window])
            if value < best:
                best, at = value, start / RATE
        return best, at

    def calibrate(self, example: Path) -> dict:
        audio = load_wav(example)
        best, at = self.best_window(audio)
        pairwise = []
        for i in range(len(self.templates)):
            for j in range(i + 1, len(self.templates)):
                pairwise.append(subsequence_dtw(self.templates[i], self.templates[j]))
        same = max(pairwise) if pairwise else 0.0
        suggested = min(6.0, max(2.5, 1.5 * max(same, best)))
        return {
            "example_distance": round(best, 3),
            "example_at": round(at, 2),
            "template_distance_max": round(same, 3),
            "suggested_threshold": round(suggested, 2),
        }
