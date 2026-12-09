"""Segmentazione del parlato in frasi per la trascrizione live.

Logica pura e sincrona: riceve blocchi audio, restituisce eventi. Il tempo è
quello dell'audio ricevuto (campioni), non l'orologio: il comportamento è
deterministico e si prova senza modelli, passando un VAD finto.

Il VAD Silero di faster-whisper dà una probabilità di parlato per ogni finestra
di 512 campioni, senza stato tra le finestre: basta calcolarla sulle finestre
nuove (più la precedente, che fa da contesto).

Ciclo di una frase:
    inattivo --(>= start_s di parlato)--> in ascolto
    in ascolto --(ogni provisional_interval_s)--> evento "provisional"
    in ascolto --(silence_s di silenzio, o hard_limit_s)--> evento "final"
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from vox.config import SAMPLE_RATE, WINDOW_S, WINDOW_SAMPLES

# Riceve audio mono float32 (lunghezza multipla di WINDOW_SAMPLES) e restituisce
# una probabilità di parlato per ogni finestra.
VadFunc = Callable[[np.ndarray], np.ndarray]


def silero_vad() -> VadFunc:
    """VAD Silero incluso in faster-whisper (ONNX, senza torch)."""
    from faster_whisper.vad import get_vad_model

    model = get_vad_model()
    padding = np.zeros(WINDOW_SAMPLES, dtype=np.float32)

    def vad(audio: np.ndarray) -> np.ndarray:
        # SileroVADModel.__call__ azzera sul posto gli ultimi 64 campioni dell'ultima finestra
        # dell'array che riceve (verificato con faster-whisper 1.2.1): falserebbe la probabilità
        # di una finestra su otto. Si passa una copia con una finestra di silenzio in coda, che
        # subisce l'alterazione al posto dell'audio vero; la sua probabilità si scarta.
        probs = np.asarray(model(np.concatenate([audio, padding])), dtype=np.float32).reshape(-1)
        return probs[:-1]

    return vad


@dataclass(frozen=True)
class SegmenterConfig:
    threshold: float = 0.5               # probabilità da cui una finestra è parlato
    neg_threshold: float = 0.35          # sotto questa è silenzio (in mezzo: non conta)
    start_s: float = 0.096               # parlato continuo per aprire una frase (3 finestre)
    silence_s: float = 0.7               # silenzio che chiude la frase
    short_silence_s: float = 0.25        # silenzio che chiude una frase già lunga (oltre soft_limit_s)
    soft_limit_s: float = 15.0
    hard_limit_s: float = 25.0           # taglio forzato, Whisper lavora su finestre da 30 s
    min_speech_s: float = 0.25           # sotto questo parlato la frase è scartata (rumore, colpi)
    preroll_s: float = 0.3               # audio conservato prima dell'inizio rilevato
    end_pad_s: float = 0.3               # audio conservato dopo l'ultimo parlato
    provisional_interval_s: float = 1.0  # ogni quanto parlato si chiede un testo provvisorio
    tick_windows: int = 8                # il VAD gira ogni 8 finestre nuove (~256 ms)

    def __post_init__(self) -> None:
        if not 0 < self.neg_threshold <= self.threshold < 1:
            raise ValueError("Servono 0 < neg_threshold <= threshold < 1.")
        for name in ("start_s", "silence_s", "short_silence_s", "min_speech_s", "provisional_interval_s"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} deve essere positivo.")
        if self.preroll_s < 0 or self.end_pad_s < 0:
            raise ValueError("preroll_s e end_pad_s non possono essere negativi.")
        if not 0 < self.soft_limit_s < self.hard_limit_s:
            raise ValueError("Serve 0 < soft_limit_s < hard_limit_s.")
        if self.tick_windows < 1:
            raise ValueError("tick_windows deve essere almeno 1.")


@dataclass(frozen=True)
class SegmentEvent:
    """kind: "start" (inizio frase), "provisional" (audio finora), "final" (frase
    chiusa), "discard" (frase troppo breve, da ignorare)."""

    kind: Literal["start", "provisional", "final", "discard"]
    seq: int
    audio: np.ndarray | None = None


class _AudioBuffer:
    """Audio conservato, indicizzato con posizioni assolute dall'inizio del flusso."""

    def __init__(self) -> None:
        self._data = np.zeros(SAMPLE_RATE * 40, dtype=np.float32)
        self.start = 0   # posizione assoluta del primo campione conservato
        self.length = 0

    @property
    def end(self) -> int:
        return self.start + self.length

    def append(self, block: np.ndarray) -> None:
        n = len(block)
        if self.length + n > len(self._data):
            grown = np.zeros(max(len(self._data) * 2, self.length + n), dtype=np.float32)
            grown[: self.length] = self._data[: self.length]
            self._data = grown
        self._data[self.length : self.length + n] = block
        self.length += n

    def slice(self, begin: int, end: int) -> np.ndarray:
        begin = max(begin, self.start)
        end = min(end, self.end)
        if end <= begin:
            return np.zeros(0, dtype=np.float32)
        return self._data[begin - self.start : end - self.start].copy()

    def drop_before(self, position: int) -> None:
        drop = min(max(position - self.start, 0), self.length)
        if drop == 0:
            return
        keep = self.length - drop
        self._data[:keep] = self._data[drop : drop + keep]
        self.start += drop
        self.length = keep


class Segmenter:
    def __init__(self, vad: VadFunc, config: SegmenterConfig | None = None) -> None:
        self._vad = vad
        self._cfg = config or SegmenterConfig()
        self._start_windows = max(1, math.ceil(self._cfg.start_s / WINDOW_S - 1e-9))
        self._preroll_windows = round(self._cfg.preroll_s / WINDOW_S)
        self._end_pad_windows = round(self._cfg.end_pad_s / WINDOW_S)
        self._seq = 0
        self.reset()

    def reset(self) -> None:
        self._buf = _AudioBuffer()
        self._next_window = 0       # prossima finestra da valutare col VAD
        self._speaking = False
        self._start_run = 0         # finestre di parlato consecutive, da inattivo
        self._utt_start_w = 0
        self._voiced_windows = 0
        self._last_voiced_w = 0
        self._silence_run = 0
        self._last_prov_w = 0       # lunghezza (finestre) al momento dell'ultimo provvisorio
        self._voiced_at_prov = 0    # finestre di parlato al momento dell'ultimo provvisorio

    @property
    def speaking(self) -> bool:
        return self._speaking

    def feed(self, block: np.ndarray) -> list[SegmentEvent]:
        """Aggiunge audio (float32 mono 16 kHz) e restituisce gli eventi maturati."""
        if block.ndim != 1:
            raise ValueError("L'audio deve essere mono (array a una dimensione).")
        self._buf.append(block.astype(np.float32, copy=False))
        return self._evaluate(force=False)

    def flush(self) -> list[SegmentEvent]:
        """Fine del flusso: valuta l'audio rimasto e chiude la frase in corso."""
        events = self._evaluate(force=True)
        if self._speaking:
            events.extend(self._close(self._next_window - 1, restart=False))
        return events

    # --- interno ----------------------------------------------------------

    def _evaluate(self, *, force: bool) -> list[SegmentEvent]:
        complete = self._buf.end // WINDOW_SAMPLES
        pending = complete - self._next_window
        if pending <= 0 or (pending < self._cfg.tick_windows and not force):
            return []
        first = self._next_window
        context = 1 if first > 0 else 0  # la finestra precedente dà il contesto al VAD
        audio = self._buf.slice((first - context) * WINDOW_SAMPLES, complete * WINDOW_SAMPLES)
        probs = np.asarray(self._vad(audio), dtype=np.float32).reshape(-1)[context:]
        if len(probs) != pending:
            raise RuntimeError(f"Il VAD ha restituito {len(probs)} probabilità, attese {pending}.")
        events: list[SegmentEvent] = []
        for offset, prob in enumerate(probs):
            events.extend(self._step(first + offset, float(prob)))
        self._next_window = complete
        self._trim()
        return events

    def _step(self, w: int, prob: float) -> list[SegmentEvent]:
        cfg = self._cfg
        voiced = prob >= cfg.threshold
        if not self._speaking:
            self._start_run = self._start_run + 1 if voiced else 0
            if self._start_run < self._start_windows:
                return []
            self._seq += 1
            self._speaking = True
            self._utt_start_w = max(w - self._start_run + 1 - self._preroll_windows, 0)
            self._voiced_windows = self._start_run
            self._last_voiced_w = w
            self._silence_run = 0
            self._last_prov_w = 0
            self._voiced_at_prov = 0
            self._start_run = 0
            return [SegmentEvent("start", self._seq)]

        if voiced:
            self._voiced_windows += 1
            self._last_voiced_w = w
            self._silence_run = 0
        elif prob < cfg.neg_threshold:
            self._silence_run += 1
        # tra neg_threshold e threshold: né parlato né silenzio

        length_w = w + 1 - self._utt_start_w
        length_s = length_w * WINDOW_S
        silence_limit = cfg.short_silence_s if length_s >= cfg.soft_limit_s else cfg.silence_s
        if self._silence_run * WINDOW_S >= silence_limit:
            return self._close(w, restart=False)
        if length_s >= cfg.hard_limit_s:
            return self._close(w, restart=True)
        # Il provvisorio serve solo con parlato a sufficienza e nuovo dall'ultimo: un colpo
        # di rumore o una pausa a metà frase non devono far lavorare Whisper a vuoto.
        if (
            (length_w - self._last_prov_w) * WINDOW_S >= cfg.provisional_interval_s
            and self._voiced_windows * WINDOW_S >= cfg.min_speech_s
            and self._voiced_windows > self._voiced_at_prov
        ):
            self._last_prov_w = length_w
            self._voiced_at_prov = self._voiced_windows
            audio = self._buf.slice(self._utt_start_w * WINDOW_SAMPLES, (w + 1) * WINDOW_SAMPLES)
            return [SegmentEvent("provisional", self._seq, audio)]
        return []

    def _close(self, w: int, *, restart: bool) -> list[SegmentEvent]:
        """Chiude la frase alla finestra w. restart: il parlato continua (taglio forzato)."""
        seq = self._seq
        end_w = min(self._last_voiced_w + 1 + self._end_pad_windows, w + 1)
        audio = self._buf.slice(self._utt_start_w * WINDOW_SAMPLES, end_w * WINDOW_SAMPLES)
        enough = self._voiced_windows * WINDOW_S >= self._cfg.min_speech_s
        events = [SegmentEvent("final", seq, audio) if enough else SegmentEvent("discard", seq)]
        self._speaking = False
        self._start_run = 0
        if restart:
            # Nessun preroll: la nuova frase riprende esattamente dove ha tagliato.
            self._seq += 1
            self._speaking = True
            self._utt_start_w = w + 1
            self._voiced_windows = 0
            self._last_voiced_w = w
            self._silence_run = 0
            self._last_prov_w = 0
            self._voiced_at_prov = 0
            events.append(SegmentEvent("start", self._seq))
        return events

    def _trim(self) -> None:
        if self._speaking:
            keep_w = self._utt_start_w - 1
        else:
            # Serve il preroll, più le finestre di una partenza già in corso e il contesto VAD.
            keep_w = self._next_window - (self._preroll_windows + self._start_windows + 2)
        self._buf.drop_before(max(keep_w, 0) * WINDOW_SAMPLES)
