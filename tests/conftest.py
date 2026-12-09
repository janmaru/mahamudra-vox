"""Strumenti comuni ai test: audio sintetico e VAD finto (nessun modello)."""

from __future__ import annotations

import numpy as np

from vox.config import SAMPLE_RATE, WINDOW_SAMPLES
from vox.segmenter import Segmenter, SegmenterConfig, SegmentEvent

SPEECH_LEVEL = 0.5


def fake_vad(audio: np.ndarray) -> np.ndarray:
    """1.0 per le finestre con ampiezza media alta (il "parlato" dei test), 0.0 per le altre."""
    windows = audio.reshape(-1, WINDOW_SAMPLES)
    return (np.abs(windows).mean(axis=1) > 0.1).astype(np.float32)


def speech(seconds: float) -> np.ndarray:
    return np.full(round(seconds * SAMPLE_RATE), SPEECH_LEVEL, dtype=np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * SAMPLE_RATE), dtype=np.float32)


def signal(*parts: np.ndarray) -> np.ndarray:
    return np.concatenate(parts)


def run_segmenter(
    audio: np.ndarray,
    *,
    config: SegmenterConfig | None = None,
    block: int = WINDOW_SAMPLES,
    flush: bool = False,
) -> list[SegmentEvent]:
    """Fa passare l'audio nel Segmenter a blocchi, come farebbe il microfono."""
    segmenter = Segmenter(fake_vad, config)
    events: list[SegmentEvent] = []
    for begin in range(0, len(audio), block):
        events.extend(segmenter.feed(audio[begin : begin + block]))
    if flush:
        events.extend(segmenter.flush())
    return events


def kinds(events: list[SegmentEvent]) -> list[str]:
    return [e.kind for e in events]
