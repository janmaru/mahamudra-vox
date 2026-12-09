"""Motore della trascrizione live: microfono -> frasi -> testo provvisorio e definitivo.

    sorgente audio --> thread di controllo (VAD + segmentazione) --> coda lavori
                                                                       |
                       eventi per la UI <-- worker Whisper (uno solo) <-+

Due livelli di testo, come nei sistemi di dettatura:
- provvisorio: mentre si parla, ogni ~1 s la frase in corso viene ritrascritta
  con un modello piccolo e veloce (beam 1). Può cambiare: la UI lo mostra in grigio.
- definitivo: a fine frase (pausa) la frase intera viene ritrascritta con un
  modello migliore (beam 5) e sostituisce il provvisorio.

Il worker è uno solo: i due modelli non si contendono la CPU. Il definitivo ha
la precedenza e non si perde mai; di provvisori ne resta in coda uno solo (il più
recente), gli altri sono superati e vengono scartati.
"""

from __future__ import annotations

import logging
import math
import threading
import time
import wave
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np

from vox import config
from vox.audio import AudioSource
from vox.segmenter import Segmenter, SegmenterConfig, SegmentEvent, VadFunc, silero_vad
from vox.transcriber import SpeechToText

log = logging.getLogger(__name__)

EventKind = Literal[
    "loading", "ready", "level", "speech", "provisional", "final", "discard", "warning", "error", "stopped",
]

_FINAL_BEAM = 5
_PROVISIONAL_BEAM = 1
_LEVEL_INTERVAL_S = 0.1
_BACKLOG_WARNING_INTERVAL_S = 15.0
_NO_AUDIO_S = 3.0                 # senza blocchi dalla sorgente per tanto: avviso
_OVERFLOW_WARNING_INTERVAL_S = 10.0


@dataclass(frozen=True)
class LiveEvent:
    """Evento verso la UI o la CLI. Arriva da thread diversi da quello chiamante."""

    kind: EventKind
    text: str = ""          # testo, oppure il messaggio di loading / warning / error
    seq: int = 0            # numero della frase
    level: float = 0.0      # 0..1, solo per "level"
    language: str = ""
    audio_s: float = 0.0    # durata dell'audio trascritto
    decode_s: float = 0.0   # tempo del modello
    latency_s: float = 0.0  # dalla fine della frase al testo pronto (comprende l'attesa in coda)


@dataclass(frozen=True)
class LiveSettings:
    language: str = config.DEFAULT_LANGUAGE   # it | en | auto
    provisional_model: str = config.DEFAULT_PROVISIONAL_MODEL
    final_model: str = config.DEFAULT_FINAL_MODEL
    segmenter: SegmenterConfig = field(default_factory=SegmenterConfig)
    record_wav: Path | None = None            # se indicato, salva l'audio ascoltato
    backlog_warning: int = 3                  # frasi in attesa oltre le quali si avvisa

    def __post_init__(self) -> None:
        if self.language not in config.LANGUAGES:
            raise ValueError(f"Lingua non valida: {self.language!r} (valide: {', '.join(config.LANGUAGES)}).")


@dataclass
class LiveStats:
    finals: int = 0
    provisionals: int = 0
    discards: int = 0
    provisionals_dropped: int = 0
    final_decode_total_s: float = 0.0
    final_decode_max_s: float = 0.0
    final_latency_total_s: float = 0.0
    final_latency_max_s: float = 0.0
    provisional_decode_total_s: float = 0.0
    provisional_decode_max_s: float = 0.0
    max_backlog: int = 0

    def summary(self) -> str:
        lines = [f"Frasi definitive: {self.finals} (scartate: {self.discards}), aggiornamenti provvisori: {self.provisionals}"]
        if self.finals:
            lines.append(
                f"Definitivo: decodifica media {self.final_decode_total_s / self.finals:.2f} s "
                f"(max {self.final_decode_max_s:.2f}), dalla pausa al testo media "
                f"{self.final_latency_total_s / self.finals:.2f} s (max {self.final_latency_max_s:.2f})"
            )
        if self.provisionals:
            lines.append(
                f"Provvisorio: decodifica media {self.provisional_decode_total_s / self.provisionals:.2f} s "
                f"(max {self.provisional_decode_max_s:.2f}), scartati perché superati: {self.provisionals_dropped}"
            )
        lines.append(f"Frasi in coda al massimo: {self.max_backlog}")
        return "\n".join(lines)


@dataclass(frozen=True)
class _Job:
    seq: int
    audio: np.ndarray
    requested_at: float  # time.monotonic() al momento della richiesta


class LiveTranscriber:
    """Avvia con `start()`, ferma con `stop()`. `on_event` è chiamata da thread interni:
    deve solo passare l'evento altrove (es. in una coda) e tornare subito."""

    def __init__(
        self,
        source: AudioSource,
        stt: SpeechToText,
        settings: LiveSettings,
        on_event: Callable[[LiveEvent], None],
        *,
        vad: VadFunc | None = None,
    ) -> None:
        self._source = source
        self._stt = stt
        self._settings = settings
        self._on_event = on_event
        self._vad = vad
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Stato condiviso tra thread di controllo e worker, protetto da _cond.
        self._cond = threading.Condition()
        self._finals: deque[_Job] = deque()
        self._provisional: _Job | None = None
        self._last_final_seq = 0   # ultima frase di cui è stato richiesto il definitivo
        self._busy = False
        self._closing = False
        self._stats = LiveStats()
        self._last_language: str | None = None   # solo il worker lo usa
        self._last_backlog_warning = float("-inf")

    # --- API pubblica -----------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("LiveTranscriber già avviato.")
        self._thread = threading.Thread(target=self._run, name="vox-live", daemon=True)
        self._thread.start()

    def stop(self, *, wait: bool = False, timeout: float | None = None) -> None:
        """Ferma l'ascolto. La frase in corso e quelle in coda vengono comunque trascritte;
        l'evento "stopped" segnala la fine."""
        self._stop.set()
        if wait and self._thread is not None:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def stats(self) -> LiveStats:
        with self._cond:
            return LiveStats(**vars(self._stats))

    # --- thread di controllo ------------------------------------------------

    def _emit(self, event: LiveEvent) -> None:
        try:
            self._on_event(event)
        except Exception:  # un difetto della UI non deve fermare la trascrizione
            log.exception("Errore nel gestore degli eventi")

    def _run(self) -> None:
        worker: threading.Thread | None = None
        wav: wave.Wave_write | None = None
        source_started = False
        try:
            self._load_models()
            if self._stop.is_set():
                return
            segmenter = Segmenter(self._vad or silero_vad(), self._settings.segmenter)
            wav = self._open_wav()
            self._source.start()
            source_started = True
            worker = threading.Thread(target=self._worker_loop, name="vox-worker", daemon=True)
            worker.start()
            self._emit(LiveEvent("ready"))
            self._listen(segmenter, wav)
            for event in segmenter.flush():
                self._dispatch(event)
        except Exception as exc:
            # Se l'errore nasce nell'ascolto la frase in corso non viene trascritta.
            log.exception("Errore nel motore live")
            self._emit(LiveEvent("error", text=str(exc)))
        finally:
            self._shutdown(source_started, wav, worker)

    def _shutdown(self, source_started: bool, wav: wave.Wave_write | None, worker: threading.Thread | None) -> None:
        """Chiude passo per passo: l'errore di un passo (microfono scollegato, disco pieno)
        non deve impedire gli altri né l'evento "stopped", altrimenti la UI resta bloccata."""
        if source_started:
            try:
                self._source.stop()
            except Exception:
                log.exception("Errore alla chiusura della sorgente audio")
        if wav is not None:
            try:
                wav.close()
            except Exception:
                log.exception("Errore alla chiusura del file WAV")
        with self._cond:
            self._closing = True
            self._provisional = None
            self._cond.notify_all()
        if worker is not None:
            worker.join()
        self._emit(LiveEvent("stopped"))

    def _load_models(self) -> None:
        for name in dict.fromkeys((self._settings.provisional_model, self._settings.final_model)):
            if self._stop.is_set():
                return
            self._emit(LiveEvent(
                "loading", text=f"Caricamento del modello «{name}» (la prima volta viene scaricato)...",
            ))
            self._stt.ensure_loaded(name)

    def _open_wav(self) -> wave.Wave_write | None:
        path = self._settings.record_wav
        if path is None:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        wav = wave.open(str(path), "wb")
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(config.SAMPLE_RATE)
        return wav

    def _listen(self, segmenter: Segmenter, wav: wave.Wave_write | None) -> None:
        peak_sq = 0.0
        last_level = last_block = time.monotonic()
        stalled = False
        overflows_seen, last_overflow_warning = 0, float("-inf")
        while not self._stop.is_set():
            block = self._source.read(0.1)
            now = time.monotonic()
            if block is None:
                if self._source.finished:
                    return
                if not stalled and now - last_block >= _NO_AUDIO_S:
                    stalled = True   # microfono scollegato o bloccato: la callback non arriva più
                    self._emit(LiveEvent(
                        "warning", text=f"Nessun audio dal microfono da {_NO_AUDIO_S:.0f} secondi: è scollegato o bloccato?",
                    ))
                continue
            last_block, stalled = now, False
            dropped = self._source.overflows
            if dropped > overflows_seen and now - last_overflow_warning >= _OVERFLOW_WARNING_INTERVAL_S:
                # Audio perso: i tempi del segmentatore (campioni ricevuti) restano indietro e
                # qualche parola può mancare.
                last_overflow_warning = now
                self._emit(LiveEvent("warning", text="Il computer non tiene il passo con l'audio: qualche parola può mancare."))
            overflows_seen = dropped
            if wav is not None:
                wav.writeframes((np.clip(block, -1.0, 1.0) * 32767).astype("<i2").tobytes())
            peak_sq = max(peak_sq, float(np.mean(block * block)))
            if now - last_level >= _LEVEL_INTERVAL_S:
                db = 10 * math.log10(peak_sq + 1e-12)       # dBFS, da -60 (silenzio) a 0
                self._emit(LiveEvent("level", level=min(max((db + 60) / 60, 0.0), 1.0)))
                peak_sq, last_level = 0.0, now
            for event in segmenter.feed(block):
                self._dispatch(event)

    def _dispatch(self, event: SegmentEvent) -> None:
        if event.kind == "start":
            self._emit(LiveEvent("speech", seq=event.seq))
        elif event.kind == "discard":
            self._emit(LiveEvent("discard", seq=event.seq))
        elif event.kind == "provisional":
            self._submit_provisional(_Job(event.seq, event.audio, time.monotonic()))
        else:
            self._submit_final(_Job(event.seq, event.audio, time.monotonic()))

    def _submit_final(self, job: _Job) -> None:
        warn = False
        with self._cond:
            self._finals.append(job)
            self._last_final_seq = max(self._last_final_seq, job.seq)
            if self._provisional is not None and self._provisional.seq <= self._last_final_seq:
                self._provisional = None   # superato dal definitivo
            backlog = len(self._finals) + (1 if self._busy else 0)
            self._stats.max_backlog = max(self._stats.max_backlog, backlog)
            now = time.monotonic()
            if backlog >= self._settings.backlog_warning and now - self._last_backlog_warning >= _BACKLOG_WARNING_INTERVAL_S:
                self._last_backlog_warning = now
                warn = True
            self._cond.notify()
        if warn:
            self._emit(LiveEvent(
                "warning",
                text=f"Il modello definitivo non tiene il passo ({backlog} frasi in coda): "
                     "scegline uno più piccolo o fai pause più lunghe.",
            ))

    def _submit_provisional(self, job: _Job) -> None:
        with self._cond:
            if job.seq <= self._last_final_seq:
                return
            if self._provisional is not None:
                self._stats.provisionals_dropped += 1
            self._provisional = job
            self._cond.notify()

    # --- worker Whisper -----------------------------------------------------

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._finals and self._provisional is None and not self._closing:
                    self._cond.wait()
                if self._finals:
                    job, final = self._finals.popleft(), True
                elif self._provisional is not None:
                    job, final = self._provisional, False
                    self._provisional = None
                else:
                    return   # chiusura e niente da fare
                self._busy = True
            try:
                self._process(job, final)
            except Exception as exc:  # un errore del modello non deve fermare le frasi successive
                log.exception("Errore di trascrizione")
                self._emit(LiveEvent("error", text=f"Trascrizione non riuscita: {exc}", seq=job.seq))
            finally:
                with self._cond:
                    self._busy = False

    def _process(self, job: _Job, final: bool) -> None:
        settings = self._settings
        if final:
            model, beam = settings.final_model, _FINAL_BEAM
            language = None if settings.language == "auto" else settings.language
        else:
            model, beam = settings.provisional_model, _PROVISIONAL_BEAM
            # In auto il provvisorio segue la lingua dell'ultima frase definitiva: su
            # pochi secondi di audio il rilevamento da solo sbaglia più spesso.
            language = self._last_language if settings.language == "auto" else settings.language
        result = self._stt.transcribe_array(job.audio, model=model, language=language, beam_size=beam)
        latency = time.monotonic() - job.requested_at
        audio_s = len(job.audio) / config.SAMPLE_RATE

        if not final:
            with self._cond:
                stale = job.seq <= self._last_final_seq
                self._stats.provisionals += 1
                self._stats.provisional_decode_total_s += result.decode_s
                self._stats.provisional_decode_max_s = max(self._stats.provisional_decode_max_s, result.decode_s)
            if not stale and result.text:
                self._emit(LiveEvent(
                    "provisional", text=result.text, seq=job.seq, language=result.language,
                    audio_s=audio_s, decode_s=result.decode_s, latency_s=latency,
                ))
            return

        if settings.language == "auto":
            self._last_language = result.language
        with self._cond:
            if result.text:
                self._stats.finals += 1
                self._stats.final_decode_total_s += result.decode_s
                self._stats.final_decode_max_s = max(self._stats.final_decode_max_s, result.decode_s)
                self._stats.final_latency_total_s += latency
                self._stats.final_latency_max_s = max(self._stats.final_latency_max_s, latency)
            else:
                self._stats.discards += 1
        if result.text:
            self._emit(LiveEvent(
                "final", text=result.text, seq=job.seq, language=result.language,
                audio_s=audio_s, decode_s=result.decode_s, latency_s=latency,
            ))
        else:
            self._emit(LiveEvent("discard", seq=job.seq))
