"""Trascrizione con faster-whisper (CTranslate2, su CPU in int8)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from vox import config


class Cancelled(Exception):
    """Operazione annullata dall'utente."""


@dataclass(frozen=True)
class Transcription:
    text: str
    language: str              # lingua rilevata (o quella imposta)
    language_probability: float
    decode_s: float            # secondi spesi dal modello


class SpeechToText(Protocol):
    """Quello che serve al motore live: facile da sostituire nei test."""

    def ensure_loaded(self, model: str) -> None: ...

    def transcribe_array(
        self, audio: np.ndarray, *, model: str, language: str | None, beam_size: int,
    ) -> Transcription: ...


class FileTranscriber(Protocol):
    def transcribe_file(
        self,
        path: Path,
        *,
        model: str,
        language: str | None,
        should_cancel: Callable[[], bool] | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> Transcription: ...


class Transcriber:
    """Carica i modelli al primo uso e li tiene in memoria."""

    def __init__(self, *, cpu_threads: int | None = None) -> None:
        self._cpu_threads = cpu_threads or config.cpu_threads()
        self._models: dict[str, object] = {}
        self._lock = threading.Lock()

    def ensure_loaded(self, model: str) -> None:
        """Carica il modello; la prima volta lo scarica da Hugging Face (può richiedere minuti)."""
        self._get(model)

    def _get(self, name: str):
        if name not in config.MODELS:
            raise ValueError(f"Modello sconosciuto: {name!r} (disponibili: {', '.join(config.MODELS)}).")
        with self._lock:
            model = self._models.get(name)
            if model is None:
                from faster_whisper import WhisperModel  # import lento, solo se serve

                model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=self._cpu_threads)
                self._models[name] = model
            return model

    def transcribe_array(
        self, audio: np.ndarray, *, model: str, language: str | None, beam_size: int,
    ) -> Transcription:
        """Audio float32 mono a 16 kHz già ritagliato sul parlato (dal VAD del live)."""
        whisper = self._get(model)
        start = time.perf_counter()
        segments, info = whisper.transcribe(
            audio,
            language=language,
            beam_size=beam_size,
            vad_filter=False,
            # Ogni frase è indipendente: il testo precedente non serve e può
            # innescare ripetizioni.
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        text = " ".join(s.text.strip() for s in segments).strip()  # il generatore si consuma qui
        return Transcription(text, info.language, info.language_probability, time.perf_counter() - start)

    def transcribe_file(
        self,
        path: Path,
        *,
        model: str,
        language: str | None,
        should_cancel: Callable[[], bool] | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> Transcription:
        """Un file intero: un segmento per riga. Il VAD salta i silenzi (meno allucinazioni)."""
        whisper = self._get(model)
        start = time.perf_counter()
        segments, info = whisper.transcribe(str(path), language=language, beam_size=5, vad_filter=True)
        lines: list[str] = []
        for segment in segments:
            if should_cancel is not None and should_cancel():
                raise Cancelled
            text = segment.text.strip()
            if text:
                lines.append(text)
            if on_progress is not None and info.duration > 0:
                on_progress(min(segment.end / info.duration, 1.0))
        return Transcription("\n".join(lines), info.language, info.language_probability, time.perf_counter() - start)
