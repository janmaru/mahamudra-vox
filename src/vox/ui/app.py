"""Interfaccia grafica di Vox: una sola schermata.

    ┌ Vox · Voice to text ─────────────── [Da file audio] [Impostazioni] ┐
    │ [Registra]  00:12  ▮▮▮▮▯▯  In ascolto   [Italiano | English | Auto] │
    │ Testo                         [Salva .txt] [Copia] [Pulisci]        │
    │ ┌─────────────────────────────────────────────────────────────────┐ │
    │ │ testo trascritto: definitivo in nero, provvisorio in grigio     │ │
    │ └─────────────────────────────────────────────────────────────────┘ │
    └──────────────────────────────────────────────────────────────────────┘

Registra e lingua sono sempre in vista; microfono e qualità stanno nelle Impostazioni;
la trascrizione di file è una finestra a parte. La schermata riempie la finestra
qualunque ne sia l'altezza: nessun pulsante finisce fuori vista.

Alla fine di ogni registrazione (se la casella delle Impostazioni è accesa) il testo viene
ripulito con `claude -p` (vox.cleaner): l'originale resta in alto, in grigio, e sotto compare
il testo ripulito in un altro colore. Copia e Salva .txt usano il ripulito, dove c'è.

Il motore (vox.live) lavora in thread propri e comunica per eventi, che finiscono in
code. Un timer globale (`app.timer`, indipendente dalle pagine aperte) le svuota e applica
gli eventi allo stato, che vive a livello di modulo: un ricaricamento della pagina, o una
seconda scheda del browser, non perde né l'ascolto in corso né il testo già trascritto.
Ogni pagina ha i propri widget e un proprio timer che li allinea allo stato e mostra le
notifiche nuove: tutte le pagine vedono tutto, una sola volta.
"""

from __future__ import annotations

import html
import itertools
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from nicegui import app, ui

from vox import cleaner, config
from vox.audio import AudioError, FileSource, InputDevice, MicSource, list_input_devices
from vox.files import transcribe_files
from vox.live import LiveEvent, LiveSettings, LiveTranscriber
from vox.segmenter import SegmenterConfig, silero_vad
from vox.transcriber import Cancelled, Transcriber

log = logging.getLogger(__name__)

_DEFAULT_DEVICE = -1   # chiave del "predefinito di sistema" nel selettore
_LIVE_QUALITY_LABELS = {"balanced": "Bilanciata (consigliata)", "fast": "Veloce"}
_FILE_QUALITY_LABELS = {"fast": "Veloce", "balanced": "Bilanciata (consigliata)", "high": "Alta (più lenta)"}
_AUDIO_FILE_TYPES = (
    "Audio (" + ";".join(f"*{ext}" for ext in sorted(config.AUDIO_EXTENSIONS)) + ")",
    "Tutti i file (*.*)",
)
_LOG_CLASSES = {"ok": "text-green-600", "warn": "text-orange-600", "error": "text-red-600"}
_STATUS_IDLE = "Fermo."
_STATUS_CLEANING = "Fermo. Ripulisco il testo..."
_STATUS_WARMING = "Carico i modelli (la prima volta li scarica)..."   # una riga sola: il layout non deve spostarsi
_STYLE = """
<style>
  .vox-header { border-bottom: 1px solid rgba(128,128,128,.28); }
  .vox-mono { font-variant-numeric: tabular-nums; }
  .vox-text { border: 1px solid rgba(128,128,128,.35); border-radius: 8px; }
  .vox-text .q-scrollarea__content { padding: .75rem 1rem; }
  .vox-line { margin-bottom: .45rem; font-size: 1.15rem; line-height: 1.5; }
  .vox-prov { opacity: .55; font-style: italic; font-size: 1.15rem; line-height: 1.5; }
  .vox-empty { opacity: .5; font-size: 1.05rem; }
  .vox-cap { font-size: .75rem; text-transform: uppercase; letter-spacing: .06em; opacity: .55; margin-bottom: .35rem; }
  .vox-cap-clean { margin-top: 1rem; padding-top: .7rem; border-top: 1px solid rgba(128,128,128,.28); }
  .vox-orig { opacity: .6; }
  .vox-clean { color: var(--q-primary); }
  .vox-later { font-size: .85rem; font-style: italic; opacity: .6; }
  .vox-fix { background: rgba(255, 193, 7, .38); border-radius: 3px; padding: 0 .18em; font-weight: 600; }
</style>
"""


# --- stato (livello di modulo) ------------------------------------------------

@dataclass
class _Options:
    native: bool = True
    simulate_file: Path | None = None


@dataclass
class _Live:
    engine: LiveTranscriber | None = None
    events: queue.SimpleQueue[LiveEvent] = field(default_factory=queue.SimpleQueue)
    state: str = "idle"                  # idle | loading | listening | stopping
    status: str = "Pronto"
    level: float = 0.0
    started_at: float = 0.0              # time.monotonic() quando l'ascolto è partito
    lines: list[str] = field(default_factory=list)   # frasi definitive
    provisional: str = ""
    provisional_seq: int = 0
    info: str = ""
    warning: str = ""
    # Pulizia del testo (vox.cleaner). `cleaned` è la versione ripulita di lines[:cleaned_count].
    # `clean_enabled` è la scelta della casella: sta qui, non nella pagina, perché un
    # ricaricamento (o un'altra scheda) non deve riaccenderla di nascosto.
    clean_enabled: bool = True
    cleaned: list[str] = field(default_factory=list)
    cleaned_count: int = 0
    cleaning: bool = False
    clean_gen: int = 0                   # cambia a ogni pulizia e a ogni Pulisci: i risultati vecchi si scartano
    clean_on_stop: bool = False          # la casella delle Impostazioni, fotografata all'avvio dell'ascolto
    clean_requested: bool = False        # "stopped" con frasi nuove: il timer avvia la pulizia
    lines_at_start: int = 0              # quante frasi c'erano quando è partito questo ascolto
    clean_events: queue.SimpleQueue[tuple[int, str, Any]] = field(default_factory=queue.SimpleQueue)


@dataclass
class _FileJob:
    thread: threading.Thread | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    events: queue.SimpleQueue[tuple[str, Any]] = field(default_factory=queue.SimpleQueue)
    running: bool = False
    progress: tuple[float, str] = (0.0, "")
    log_lines: list[tuple[str, str]] = field(default_factory=list)
    log_epoch: int = 0                   # cambia quando il registro viene azzerato (nuovo job)
    last_dir: Path | None = None


@dataclass
class _Warmup:
    """Caricamento anticipato dei modelli, all'apertura dell'app. Finché è in corso il pulsante
    Registra è bloccato: premuto prima, l'ascolto partirebbe solo a caricamento finito e le
    prime parole andrebbero perse."""

    state: str = "loading"               # loading | ready | error
    error: str = ""                      # messaggio da mostrare (lo prende il timer globale)


@dataclass(frozen=True)
class _Note:
    id: int
    message: str
    kind: str


@dataclass
class _Widgets:
    """Widget di UNA pagina (ogni caricamento della pagina ne ha di propri)."""

    # barra di registrazione
    record: ui.button | None = None
    timer: ui.label | None = None
    status: ui.label | None = None
    level: ui.linear_progress | None = None
    language: ui.toggle | None = None
    warning: ui.label | None = None
    # testo
    save: ui.button | None = None
    info: ui.label | None = None
    scroll: ui.scroll_area | None = None
    transcript: ui.html | None = None
    rendered: str = ""
    # intestazione
    file_btn: ui.button | None = None
    # finestra Impostazioni
    settings_dialog: ui.dialog | None = None
    device: ui.select | None = None
    quality: ui.select | None = None
    pause_ms: ui.number | None = None
    save_wav: ui.checkbox | None = None
    clean: ui.checkbox | None = None
    clean_available: bool = False
    # finestra Da file audio
    file_dialog: ui.dialog | None = None
    f_input: ui.input | None = None
    f_output: ui.input | None = None
    f_language: ui.toggle | None = None
    f_quality: ui.select | None = None
    f_overwrite: ui.checkbox | None = None
    f_run: ui.button | None = None
    f_cancel: ui.button | None = None
    f_open: ui.button | None = None
    f_progress: ui.linear_progress | None = None
    f_progress_text: ui.label | None = None
    f_log: ui.log | None = None
    log_epoch: int = -1
    log_shown: int = 0
    seen_note: int = 0


_options = _Options()
_live = _Live()
_file = _FileJob()
_notes: list[_Note] = []
_note_ids = itertools.count(1)
_transcriber: Transcriber | None = None
_transcriber_lock = threading.Lock()   # il caricamento anticipato e un job di file possono chiamarlo insieme
_warm = _Warmup()


def _get_transcriber() -> Transcriber:
    global _transcriber
    with _transcriber_lock:
        if _transcriber is None:
            _transcriber = Transcriber()
        return _transcriber


def _warm_up() -> None:
    """Porta in memoria i modelli del live (di tutte le qualità: base e small) e il VAD, così
    «Registra» parte subito. Se fallisce (rete assente, modello non scaricabile) il pulsante si
    sblocca comunque: «Registra» riproverà a caricarli e dirà l'errore."""
    try:
        stt = _get_transcriber()
        for name in dict.fromkeys(name for pair in config.LIVE_QUALITY.values() for name in pair):
            stt.ensure_loaded(name)
        silero_vad()
    except Exception as exc:
        log.exception("Caricamento anticipato dei modelli non riuscito")
        _warm.error = str(exc)           # prima dello stato: il timer lo mostra al primo giro utile
        _warm.state = "error"
    else:
        _warm.state = "ready"


def _start_warmup() -> None:
    threading.Thread(target=_warm_up, name="vox-warmup", daemon=True).start()


def _live_active() -> bool:
    return _live.state != "idle"


def _add_note(message: str, kind: str) -> None:
    _notes.append(_Note(next(_note_ids), message, kind))
    del _notes[:-20]


# --- applicazione degli eventi (timer globale, senza widget) ------------------------

def _apply_live_event(event: LiveEvent) -> tuple[str, str] | None:
    """Aggiorna lo stato; restituisce (messaggio, tipo) se serve una notifica."""
    s = _live
    if event.kind in {"loading", "ready"}:
        if s.state == "stopping":   # un evento in ritardo non deve riaprire il pulsante
            return None
        if event.kind == "loading":
            s.state, s.status = "loading", event.text
        else:
            s.state, s.status, s.started_at = "listening", "In ascolto: parla pure.", time.monotonic()
    elif event.kind == "level":
        s.level = event.level
    elif event.kind == "provisional":
        s.provisional, s.provisional_seq = event.text, event.seq
    elif event.kind == "final":
        s.lines.append(event.text)
        if s.provisional_seq <= event.seq:
            s.provisional = ""
        language = f" · {event.language}" if event.language else ""
        s.info = (f"Frase {event.seq}: {event.audio_s:.1f} s di audio · confermata in "
                  f"{event.latency_s:.1f} s dalla pausa{language}")
    elif event.kind == "discard":
        if s.provisional_seq == event.seq:
            s.provisional = ""
    elif event.kind == "warning":
        s.warning = event.text
        return event.text, "warning"
    elif event.kind == "error":
        return event.text, "negative"
    elif event.kind == "stopped":
        # Se una pulizia precedente è ancora in corso (Registra e subito Annulla), lo stato lo dice ancora.
        s.state, s.status, s.level, s.provisional = "idle", _STATUS_CLEANING if s.cleaning else _STATUS_IDLE, 0.0, ""
        s.engine = None
        if s.clean_on_stop and len(s.lines) > s.lines_at_start:   # solo se questo ascolto ha dato frasi
            s.clean_requested = True
    return None


def _apply_clean_event(event: tuple[int, str, Any]) -> tuple[str, str] | None:
    """Applica l'esito di una pulizia; restituisce (messaggio, tipo) se serve una notifica."""
    generation, kind, payload = event
    s = _live
    if generation != s.clean_gen:   # superata da una pulizia più recente, o da Pulisci
        return None
    s.cleaning = False
    if s.state == "idle":
        s.status = _STATUS_IDLE
    if kind == "done":
        s.cleaned, s.cleaned_count = payload
        return None
    return f"Pulizia del testo non riuscita, resta l'originale: {payload}", "warning"


def _apply_file_event(kind: str, payload: Any) -> tuple[str, str] | None:
    job = _file
    if kind == "log":
        job.log_lines.append(payload)
    elif kind == "progress":
        job.progress = payload
    elif kind == "done":
        status, detail = payload
        job.running = False
        if status == "ok":
            result, out_dir = detail
            job.last_dir = out_dir
            job.progress = (1.0, result.summary())
            return result.summary(), "negative" if result.errors else "positive"
        job.progress = (job.progress[0], "Annullato." if status == "cancelled" else str(detail))
        return job.progress[1], "warning" if status == "cancelled" else "negative"
    return None


def _apply_pending() -> None:
    """Svuota le code dei thread e applica gli eventi. Gira ogni 0,1 s, con o senza pagine aperte."""
    if _warm.error:
        _add_note(f"Non sono riuscito a caricare i modelli: {_warm.error}. «Registra» riproverà.", "warning")
        _warm.error = ""
    while True:
        try:
            event = _live.events.get_nowait()
        except queue.Empty:
            break
        if (note := _apply_live_event(event)) is not None:
            _add_note(*note)
    if _live.clean_requested:
        _live.clean_requested = False
        _start_cleaning()
    while True:
        try:
            clean_event = _live.clean_events.get_nowait()
        except queue.Empty:
            break
        if (note := _apply_clean_event(clean_event)) is not None:
            _add_note(*note)
    while True:
        try:
            kind, payload = _file.events.get_nowait()
        except queue.Empty:
            break
        if (note := _apply_file_event(kind, payload)) is not None:
            _add_note(*note)


# --- azioni -------------------------------------------------------------------------

def _start_live(w: _Widgets) -> None:
    if _warm.state == "loading":   # il pulsante è bloccato: questo vale per una pagina rimasta indietro
        ui.notify("Sto ancora caricando i modelli: aspetta qualche secondo.", type="warning")
        return
    if _file.running:
        ui.notify("Una trascrizione di file è in corso.", type="warning")
        return
    try:
        provisional_model, final_model = config.LIVE_QUALITY[w.quality.value]
        settings = LiveSettings(
            language=w.language.value,
            provisional_model=provisional_model,
            final_model=final_model,
            segmenter=SegmenterConfig(silence_s=float(w.pause_ms.value or 700) / 1000),
            record_wav=_wav_path() if w.save_wav.value else None,
        )
        if _options.simulate_file is not None:
            source = FileSource.from_file(_options.simulate_file, realtime=True)
        else:
            device = w.device.value
            source = MicSource(None if device == _DEFAULT_DEVICE else device)
        engine = LiveTranscriber(source, _get_transcriber(), settings, _live.events.put)
        engine.start()
    except Exception as exc:   # impostazioni non valide, file di prova illeggibile, avvio fallito
        ui.notify(f"Impossibile avviare l'ascolto: {exc}", type="negative")
        return
    # Lo stato cambia solo ad avvio riuscito. Gli eventi del motore si applicano al tick
    # successivo, nello stesso thread di questa funzione: nessuna corsa.
    _live.engine = engine
    _live.warning = ""
    _live.started_at = 0.0   # lo imposta "ready": se si annulla prima, il timer non ha un tempo vecchio
    _live.state, _live.status = "loading", "Avvio..."
    # Le impostazioni non si cambiano durante l'ascolto: la scelta vale fino a "Ferma".
    _live.clean_on_stop = _live.clean_enabled and w.clean_available
    _live.lines_at_start = len(_live.lines)


def _stop_live() -> None:
    if _live.engine is not None and _live.state in {"loading", "listening"}:
        # Il primo scaricamento di un modello non si può interrompere: lo si dice.
        _live.status = (
            "Annullo appena il modello è pronto (lo scaricamento non si può interrompere)..."
            if _live.state == "loading" else "Chiusura: trascrivo le ultime frasi..."
        )
        _live.state = "stopping"
        _live.engine.stop()


def _toggle_live(w: _Widgets) -> None:
    if _live.state == "idle":
        _start_live(w)
    else:
        _stop_live()


def _set_clean_enabled(value: bool) -> None:
    _live.clean_enabled = value


def _start_cleaning() -> None:
    """Pulisce tutto il testo in un thread. Il risultato torna per `clean_events`."""
    s = _live
    s.clean_gen += 1
    generation, lines = s.clean_gen, list(s.lines)
    s.cleaning = True
    s.status = _STATUS_CLEANING

    def work() -> None:
        try:
            cleaned = cleaner.clean_lines(lines)
        except cleaner.CleanError as exc:
            s.clean_events.put((generation, "error", str(exc)))
        except Exception as exc:  # errore imprevisto: va mostrato, non perso nel thread
            log.exception("Errore nella pulizia del testo")
            s.clean_events.put((generation, "error", f"errore imprevisto: {exc}"))
        else:
            s.clean_events.put((generation, "done", (cleaned, len(lines))))

    threading.Thread(target=work, name="vox-cleaner", daemon=True).start()


def _wav_path() -> Path:
    return config.output_dir() / "registrazioni" / f"{datetime.now():%Y%m%d-%H%M%S}.wav"


def _export_lines() -> list[str]:
    """Il testo da copiare o salvare: ripulito dove c'è, originale per il resto (le frasi
    arrivate dopo l'ultima pulizia non si perdono)."""
    s = _live
    if not s.cleaned_count:
        return list(s.lines)
    return [*s.cleaned, *s.lines[s.cleaned_count:]]


def _transcript_text() -> str:
    return "\n".join(_export_lines())


def _render_transcript() -> str:
    s = _live
    escape = html.escape
    cleaned_shown = s.cleaned_count > 0
    line_class = "vox-line vox-orig" if cleaned_shown else "vox-line"   # con il ripulito sotto, l'originale passa in grigio
    parts = [f'<div class="{line_class}">{escape(line)}</div>' for line in s.lines]
    if s.provisional:
        parts.append(f'<div class="vox-prov">{escape(s.provisional)} …</div>')
    if not parts:
        return '<div class="vox-empty">Premi Registra e parla: il testo comparirà qui.</div>'
    if cleaned_shown:
        parts.insert(0, '<div class="vox-cap">Originale</div>')
        parts.append('<div class="vox-cap vox-cap-clean">Ripulito</div>')
        for original, corrected in zip(s.lines, s.cleaned):   # una riga ripulita per ogni riga originale
            words = " ".join(
                f'<mark class="vox-fix">{escape(word)}</mark>' if fixed else escape(word)
                for word, fixed in cleaner.diff_words(original, corrected)
            )
            parts.append(f'<div class="vox-line vox-clean">{words}</div>')
        if (later := len(s.lines) - s.cleaned_count) > 0:
            # Frasi arrivate dopo l'ultima pulizia: non sono "Ripulito", ma Copia e Salva le includono.
            note = (f"{later} frase non ancora ripulita: Copia e Salva .txt la includono così com'è." if later == 1
                    else f"{later} frasi non ancora ripulite: Copia e Salva .txt le includono così come sono.")
            parts.append(f'<div class="vox-later">{note}</div>')
    return "".join(parts)


def _clear_transcript() -> None:
    s = _live
    s.lines.clear()
    s.provisional, s.info = "", ""
    s.cleaned, s.cleaned_count, s.lines_at_start = [], 0, 0
    s.clean_gen += 1   # un risultato in arrivo non appartiene più a questo testo
    if s.cleaning:
        s.cleaning = False
        if s.state == "idle":
            s.status = _STATUS_IDLE


async def _copy_transcript() -> None:
    text = _transcript_text()
    if not text:
        ui.notify("Non c'è ancora testo da copiare.", type="warning")
        return
    ui.clipboard.write(text)
    ui.notify("Testo copiato negli appunti.", type="positive")


async def _save_transcript() -> None:
    text = _transcript_text()
    if not text:
        ui.notify("Non c'è ancora testo da salvare.", type="warning")
        return
    if not _options.native:
        ui.download.content(text + "\n", "trascrizione.txt")
        return
    import webview

    window = app.native.main_window
    if window is None:   # finestra non ancora pronta o già chiusa: meglio dirlo che non fare nulla
        ui.notify("Impossibile aprire la finestra di salvataggio. Riprova, oppure usa Copia.", type="warning")
        return
    selected = await window.create_file_dialog(
        webview.FileDialog.SAVE, directory=str(_existing_dir(config.output_dir())),
        save_filename="trascrizione.txt", file_types=("Testo (*.txt)",),
    )
    if not selected:
        return
    target = Path(selected if isinstance(selected, str) else selected[0])
    if not target.suffix:
        target = target.with_suffix(".txt")
    try:
        target.write_text(text + "\n", encoding="utf-8")
    except OSError as exc:
        ui.notify(f"Salvataggio non riuscito: {exc}", type="negative")
        return
    ui.notify(f"Salvato: {target}", type="positive")


def _start_file_job(w: _Widgets) -> None:
    if _file.running:   # il pulsante si disabilita al tick dopo: un doppio clic non deve avviare due job
        return
    if _live_active():
        ui.notify("Ferma prima la registrazione dal microfono.", type="warning")
        return
    source_text = (w.f_input.value or "").strip().strip('"')
    if not source_text:
        ui.notify("Indica un file audio o una cartella.", type="warning")
        return
    source = Path(source_text).expanduser()
    out_dir = Path((w.f_output.value or "").strip().strip('"') or config.output_dir()).expanduser()
    language = None if w.f_language.value == "auto" else w.f_language.value
    model, overwrite = config.FILE_QUALITY[w.f_quality.value], bool(w.f_overwrite.value)

    job = _file
    job.cancel.clear()
    job.running, job.last_dir = True, None
    job.progress = (0.0, "Avvio...")
    job.log_lines.clear()
    job.log_epoch += 1

    def log_fn(message: str, level: str = "info") -> None:
        job.events.put(("log", (message, level)))

    def work() -> None:
        try:
            stt = _get_transcriber()
            log_fn(f"Caricamento del modello «{model}» (la prima volta viene scaricato)...")
            stt.ensure_loaded(model)
            result = transcribe_files(
                source, out_dir, stt=stt, model=model, language=language, overwrite=overwrite, log=log_fn,
                progress=lambda fraction, text: job.events.put(("progress", (fraction, text))),
                should_cancel=job.cancel.is_set,
            )
            job.events.put(("done", ("ok", (result, out_dir))))
        except Cancelled:
            job.events.put(("done", ("cancelled", None)))
        except (OSError, ValueError) as exc:
            job.events.put(("done", ("error", str(exc))))
        except Exception as exc:  # errore imprevisto: va mostrato, non perso nel thread
            log.exception("Errore nella trascrizione dei file")
            job.events.put(("done", ("error", f"Errore imprevisto: {exc}")))

    job.thread = threading.Thread(target=work, name="vox-file-job", daemon=True)
    job.thread.start()


def _cancel_file_job() -> None:
    if _file.running:
        _file.cancel.set()
        _file.progress = (_file.progress[0], "Annullamento...")


def _open_file_dialog(w: _Widgets) -> None:
    if not _file.running:   # la lingua scelta in alto è quella di partenza, modificabile qui
        w.f_language.value = w.language.value
    w.file_dialog.open()


def _existing_dir(path: Path) -> Path:
    """Il primo antenato esistente (per aprire i selettori di file in un posto sensato)."""
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return Path.home()


async def _pick(mode: str, current: str) -> str | None:
    """mode: "file" o "folder". Solo nella finestra nativa."""
    window = app.native.main_window if _options.native else None
    if window is None:
        ui.notify("I selettori sono disponibili solo nella finestra nativa: scrivi il percorso.", type="warning")
        return None
    import webview

    current_path = Path(current).expanduser() if current else Path.home()
    directory = str(current_path if current_path.is_dir() else _existing_dir(current_path))
    if mode == "folder":
        selected = await window.create_file_dialog(webview.FileDialog.FOLDER, directory=directory)
    else:
        selected = await window.create_file_dialog(
            webview.FileDialog.OPEN, directory=directory, file_types=_AUDIO_FILE_TYPES,
        )
    if not selected:
        return None
    return selected if isinstance(selected, str) else selected[0]


def _open_in_file_manager(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - cartella scelta dall'utente
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except OSError as exc:
        ui.notify(f"Impossibile aprire {path}: {exc}", type="negative")


# --- pagina ----------------------------------------------------------------------------

def _device_options() -> dict[int, str]:
    options = {_DEFAULT_DEVICE: "Predefinito di sistema"}
    try:
        devices: list[InputDevice] = list_input_devices()
    except AudioError as exc:
        ui.notify(str(exc), type="warning")
        return options
    for device in devices:
        options[device.index] = device.name + ("  (predefinito)" if device.is_default else "")
    return options


def _build_header(w: _Widgets) -> None:
    with ui.row().classes("w-full items-center no-wrap gap-3 px-4 py-2 vox-header"):
        ui.label("Vox").classes("text-2xl font-bold")
        ui.label("Voice to text").classes("text-sm opacity-60")
        if _options.simulate_file is not None:
            ui.label(f"Simulazione: {_options.simulate_file.name}").classes("text-sm text-orange-600")
        ui.space()
        w.file_btn = ui.button("Da file audio", icon="audio_file", on_click=lambda: _open_file_dialog(w)).props("flat")
        ui.button(icon="settings", on_click=lambda: w.settings_dialog.open()).props("flat round").tooltip("Impostazioni")


def _build_record_bar(w: _Widgets) -> None:
    with ui.column().classes("w-full gap-1 px-4 py-3"):
        with ui.row().classes("w-full items-center no-wrap gap-4"):
            # Il pulsante nasce già nello stato giusto: se partisse sempre come «Registra» attivo e
            # si bloccasse solo al primo aggiornamento (0,1 s dopo), in quel lampo si potrebbe premere
            # prima che i modelli siano pronti.
            label, icon, color, enabled = _record_button(_live.state, _file.running, _warm.state)
            # Larghezza minima: cambiando etichetta (Registra/Ferma/Annulla) il timer non deve spostarsi.
            w.record = ui.button(label, icon=icon, on_click=lambda: _toggle_live(w)).props(
                f"size=lg unelevated color={color}").classes("min-w-[11rem]")
            w.record.set_enabled(enabled)
            w.timer = ui.label("00:00").classes("text-xl vox-mono")
            with ui.column().classes("grow gap-1"):
                warming = _live.state == "idle" and _warm.state == "loading"
                w.status = ui.label(_STATUS_WARMING if warming else _live.status).classes("text-sm")
                w.level = ui.linear_progress(value=0, show_value=False, size="8px")
            w.language = ui.toggle(config.LANGUAGES, value=config.DEFAULT_LANGUAGE)
        w.warning = ui.label("").classes("text-sm text-orange-600")


def _build_text_panel(w: _Widgets) -> None:
    with ui.column().classes("w-full grow min-h-0 gap-2 px-4 pb-4 no-wrap"):
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            ui.label("Testo").classes("text-sm font-medium opacity-70")
            w.info = ui.label("").classes("text-xs opacity-60")
            ui.space()
            w.save = ui.button("Salva .txt", icon="save", on_click=_save_transcript).props("unelevated")
            w.save.tooltip("Salva il testo in un file .txt")
            ui.button("Copia", icon="content_copy", on_click=_copy_transcript).props("outline")
            ui.button("Pulisci", icon="delete_sweep", on_click=_clear_transcript).props("flat")
        w.scroll = ui.scroll_area().classes("w-full grow min-h-0 vox-text")
        with w.scroll:
            w.transcript = ui.html(_render_transcript(), sanitize=False)


def _build_settings_dialog(w: _Widgets) -> None:
    with ui.dialog() as w.settings_dialog, ui.card().classes("w-[30rem] gap-3").style("max-width: 92vw"):
        ui.label("Impostazioni").classes("text-lg font-medium")
        if _options.simulate_file is None:
            with ui.row().classes("w-full items-center no-wrap"):
                w.device = ui.select(_device_options(), value=_DEFAULT_DEVICE, label="Microfono").classes("grow")

                def refresh_devices() -> None:
                    w.device.set_options(_device_options(), value=_DEFAULT_DEVICE)

                ui.button(icon="refresh", on_click=refresh_devices).props("flat round dense").tooltip(
                    "Aggiorna l'elenco dei microfoni")
        w.quality = ui.select(_LIVE_QUALITY_LABELS, value=config.DEFAULT_QUALITY, label="Qualità").classes("w-full")
        ui.label("Veloce conferma il testo prima, ma è meno preciso.").classes("text-xs opacity-60")
        w.pause_ms = ui.number(
            "Pausa tra le frasi (ms)", value=700, min=250, max=3000, step=50, precision=0,
        ).classes("w-full")
        ui.label("Una pausa di questa durata chiude la frase e ne conferma il testo.").classes("text-xs opacity-60")
        w.save_wav = ui.checkbox("Salva anche l'audio (WAV)")
        w.clean_available = cleaner.is_available()
        w.clean = ui.checkbox(
            "Ripulisci il testo con Claude a fine registrazione",
            value=_live.clean_enabled and w.clean_available,
            on_change=lambda e: _set_clean_enabled(bool(e.value)),
        )
        ui.label(
            "Corregge solo le parole riconosciute male (accenti, omofoni, parole spezzate o storpiate), "
            "con «claude -p»: non riscrive e non toglie nulla, intercalari e ripetizioni restano. "
            "Il testo trascritto viene inviato ad Anthropic: spegni la casella per restare tutto in locale."
        ).classes("text-xs opacity-60")
        if not w.clean_available:
            ui.label("Il comando «claude» non è stato trovato: la pulizia non è disponibile.").classes(
                "text-xs text-orange-600")
        ui.label("Le impostazioni si cambiano a registrazione ferma.").classes("text-xs opacity-60")
        with ui.row().classes("w-full justify-end"):
            ui.button("Chiudi", on_click=w.settings_dialog.close).props("flat")


def _build_file_dialog(w: _Widgets) -> None:
    async def pick_into(field_: ui.input, mode: str) -> None:
        if (path := await _pick(mode, field_.value or "")):
            field_.value = path

    def open_output() -> None:
        if _file.last_dir is not None:
            _open_in_file_manager(_file.last_dir)

    with ui.dialog() as w.file_dialog, ui.card().classes("w-[46rem] gap-3").style("max-width: 92vw"):
        ui.label("Trascrivi file audio").classes("text-lg font-medium")
        ui.label("Un file o una cartella: viene creato un file .txt per ogni file audio.").classes("text-xs opacity-60")
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            w.f_input = ui.input("File audio o cartella").classes("grow")
            ui.button("File…", on_click=lambda: pick_into(w.f_input, "file")).props("flat")
            ui.button("Cartella…", on_click=lambda: pick_into(w.f_input, "folder")).props("flat")
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            w.f_output = ui.input("Salva i .txt in", value=str(config.output_dir())).classes("grow")
            ui.button("Cartella…", on_click=lambda: pick_into(w.f_output, "folder")).props("flat")
        with ui.row().classes("w-full items-center gap-4"):
            w.f_language = ui.toggle(config.LANGUAGES, value=config.DEFAULT_LANGUAGE)
            w.f_quality = ui.select(_FILE_QUALITY_LABELS, value=config.DEFAULT_QUALITY, label="Qualità").classes("min-w-[13rem]")
            w.f_overwrite = ui.checkbox("Rigenera anche i file già trascritti")
        w.f_progress = ui.linear_progress(value=0, show_value=False)
        w.f_progress_text = ui.label("").classes("text-sm")
        w.f_log = ui.log(max_lines=500).classes("w-full h-40")
        with ui.row().classes("w-full items-center"):
            w.f_open = ui.button("Apri la cartella dei .txt", icon="folder_open", on_click=open_output).props("flat")
            ui.space()
            w.f_cancel = ui.button("Annulla", on_click=_cancel_file_job, color="negative").props("flat")
            ui.button("Chiudi", on_click=w.file_dialog.close).props("flat")
            w.f_run = ui.button("Trascrivi", icon="play_arrow", on_click=lambda: _start_file_job(w))


def _clock(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"


def _elapsed_s(state: str, started_at: float) -> float:
    """Secondi di ascolto. 0 se l'ascolto non è mai partito (Annulla durante il caricamento)."""
    if started_at and state in {"listening", "stopping"}:
        return time.monotonic() - started_at
    return 0.0


def _record_button(state: str, file_job_running: bool, warm_state: str) -> tuple[str, str, str, bool]:
    """Testo, icona, colore e abilitazione del pulsante Registra. Dice sempre cosa succede
    davvero (e cosa farà se premuto). Resta bloccato mentre i modelli si caricano; se il
    caricamento è fallito si sblocca, perché «Registra» riprova e riferisce l'errore."""
    if state == "idle":
        if warm_state == "loading":
            return "Preparo...", "hourglass_empty", "grey", False
        return "Registra", "mic", "primary", not file_job_running
    return {
        "loading": ("Annulla", "close", "negative", True),
        "listening": ("Ferma", "stop", "negative", True),
        "stopping": ("Chiusura...", "hourglass_empty", "grey", False),
    }[state]


def _refresh(w: _Widgets) -> None:
    """Allinea i widget di questa pagina allo stato."""
    s, job = _live, _file
    label, icon, color, enabled = _record_button(s.state, job.running, _warm.state)
    w.record.set_text(label)
    w.record.props(f"icon={icon} color={color}")
    w.record.set_enabled(enabled)
    w.timer.set_text(_clock(_elapsed_s(s.state, s.started_at)))
    for widget in (w.language, w.device, w.quality, w.pause_ms, w.save_wav):
        if widget is not None:
            widget.set_enabled(s.state == "idle")
    if w.clean is not None:
        desired = s.clean_enabled and w.clean_available   # la scelta è di tutte le pagine
        if w.clean.value != desired:
            w.clean.value = desired
        w.clean.set_enabled(s.state == "idle" and w.clean_available)
    w.status.set_text(_STATUS_WARMING if s.state == "idle" and _warm.state == "loading" else s.status)
    w.level.value = s.level
    w.warning.set_text(s.warning)
    w.warning.set_visibility(bool(s.warning))
    w.info.set_text(s.info)
    rendered = _render_transcript()
    if rendered != w.rendered:
        w.rendered = rendered
        w.transcript.set_content(rendered)
        w.scroll.scroll_to(percent=1.0)

    w.file_btn.set_text("Trascrizione file in corso..." if job.running else "Da file audio")
    w.file_btn.set_enabled(not _live_active())
    if job.running:
        w.file_btn.props("loading")
    else:
        w.file_btn.props(remove="loading")
    for widget in (w.f_input, w.f_output, w.f_language, w.f_quality, w.f_overwrite):
        widget.set_enabled(not job.running)
    w.f_run.set_enabled(not job.running and not _live_active())
    w.f_cancel.set_visibility(job.running)
    w.f_progress.value = job.progress[0]
    w.f_progress_text.set_text(job.progress[1])
    w.f_open.set_visibility(job.last_dir is not None and not job.running)
    if w.log_epoch != job.log_epoch:      # nuovo job (o pagina nuova): il registro riparte
        w.f_log.clear()
        w.log_epoch, w.log_shown = job.log_epoch, 0
    for message, level in job.log_lines[w.log_shown:]:
        w.f_log.push(message, classes=_LOG_CLASSES.get(level, ""))
    w.log_shown = len(job.log_lines)


def _page_tick(w: _Widgets) -> None:
    for note in _notes:
        if note.id > w.seen_note:
            ui.notify(note.message, type=note.kind, multi_line=True)
            w.seen_note = note.id
    _refresh(w)


def _build_page() -> None:
    w = _Widgets(seen_note=_notes[-1].id if _notes else 0)   # le notifiche vecchie non si ripetono
    ui.add_head_html(_STYLE)
    ui.query(".nicegui-content").classes("p-0 gap-0")      # la schermata occupa tutta la finestra
    with ui.column().classes("w-full h-screen no-wrap gap-0"):
        _build_header(w)
        _build_record_bar(w)
        _build_text_panel(w)
    _build_settings_dialog(w)
    _build_file_dialog(w)
    ui.timer(0.1, lambda: _page_tick(w))


def _on_shutdown() -> None:
    # Chiusura dell'app: ferma il microfono e i job, senza lasciare thread attivi.
    if _live.engine is not None:
        _live.engine.stop(wait=True, timeout=10)
    _file.cancel.set()
    cleaner.kill_running()   # una pulizia in corso non deve lasciare cmd e node vivi


def run(*, browser: bool = False, port: int = 8080, simulate_file: Path | None = None, open_browser: bool = True) -> None:
    _options.native = not browser
    _options.simulate_file = simulate_file
    app.on_startup(_start_warmup)   # solo nel processo del server, non nella finestra nativa
    app.on_shutdown(_on_shutdown)
    app.timer(0.1, _apply_pending)
    ui.run(
        _build_page,
        title="Vox",
        native=not browser,
        # Attenzione: in NiceGUI passare window_size attiva comunque la modalità nativa,
        # anche con native=False. In modalità browser non va passato.
        window_size=None if browser else (1000, 780),
        reload=False,
        show=browser and open_browser,
        # Solo da questo PC: la pagina comanda il microfono e legge percorsi del disco,
        # NiceGUI in modalità browser altrimenti ascolta su tutte le interfacce.
        host="127.0.0.1",
        port=port if browser else None,
        show_welcome_message=False,
    )


def main() -> None:
    run()


if __name__ in {"__main__", "__mp_main__"}:
    main()
