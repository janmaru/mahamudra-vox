"""Il VAD Silero vero (l'ONNX è incluso in faster-whisper: nessun download)."""

from __future__ import annotations

import numpy as np

from vox.config import WINDOW_SAMPLES
from vox.segmenter import silero_vad


def test_non_altera_l_audio_in_ingresso():
    # SileroVADModel azzera sul posto gli ultimi 64 campioni dell'ultima finestra: il
    # wrapper deve proteggere chi lo chiama (verificato con faster-whisper 1.2.1).
    rng = np.random.default_rng(1)
    audio = (rng.standard_normal(WINDOW_SAMPLES * 9) * 0.1).astype(np.float32)
    before = audio.copy()
    silero_vad()(audio)
    assert np.array_equal(audio, before)


def test_una_probabilita_per_finestra_tra_zero_e_uno():
    rng = np.random.default_rng(2)
    audio = (rng.standard_normal(WINDOW_SAMPLES * 9) * 0.1).astype(np.float32)
    probs = silero_vad()(audio)
    assert probs.shape == (9,)
    assert np.all((probs >= 0.0) & (probs <= 1.0))


def test_il_silenzio_non_e_parlato():
    probs = silero_vad()(np.zeros(WINDOW_SAMPLES * 10, dtype=np.float32))
    assert probs.max() < 0.2
