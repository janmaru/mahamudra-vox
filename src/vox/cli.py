"""Riga di comando: `vox live | file | devices | gui`."""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
from pathlib import Path

from vox import __version__, config
from vox.live import LiveEvent


def _language_arg(value: str) -> str:
    if value not in config.LANGUAGES:
        raise argparse.ArgumentTypeError(f"scegli tra: {', '.join(config.LANGUAGES)}")
    return value


def _model_arg(value: str) -> str:
    if value not in config.MODELS:
        raise argparse.ArgumentTypeError(f"scegli tra: {', '.join(config.MODELS)}")
    return value


def _positive_int_arg(value: str) -> int:
    """Intero maggiore di zero: come il motore, che rifiuta una pausa nulla o negativa."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} non è un numero intero") from None
    if number <= 0:
        raise argparse.ArgumentTypeError("deve essere maggiore di 0")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vox", description="Vox: voice to text.")
    parser.add_argument("--version", action="version", version=f"vox {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    live = sub.add_parser("live", help="Trascrive dal microfono mentre parli (Ctrl+C per fermare).")
    live.add_argument("--language", "-l", type=_language_arg, default=config.DEFAULT_LANGUAGE,
                      help="it, en o auto (default: it)")
    live.add_argument("--device", "-d", type=int, default=None, help="indice del microfono (vedi `vox devices`)")
    live.add_argument("--provisional-model", type=_model_arg, default=config.DEFAULT_PROVISIONAL_MODEL)
    live.add_argument("--final-model", type=_model_arg, default=config.DEFAULT_FINAL_MODEL)
    live.add_argument("--silence-ms", type=_positive_int_arg, default=700,
                      help="pausa che chiude una frase, in ms, maggiore di 0 (default: 700)")
    live.add_argument("--wav", type=Path, default=None, help="salva anche l'audio ascoltato in questo file WAV")
    live.add_argument("--plain", action="store_true", help="solo le frasi definitive, senza riga provvisoria")
    live.add_argument("--from-file", type=Path, default=None, help="prova: usa questo file al posto del microfono")
    live.add_argument("--no-realtime", action="store_true", help="con --from-file: non rispettare il ritmo reale")
    live.set_defaults(func=_cmd_live)

    file = sub.add_parser("file", help="Trascrive file audio (uno o una cartella) in file .txt.")
    file.add_argument("input", type=Path, help="file audio o cartella")
    file.add_argument("--output-dir", "-o", type=Path, default=None, help=f"default: {config.output_dir()}")
    file.add_argument("--language", "-l", type=_language_arg, default=config.DEFAULT_LANGUAGE)
    file.add_argument("--model", "-m", type=_model_arg, default=config.DEFAULT_FILE_MODEL)
    file.add_argument("--overwrite", action="store_true", help="rigenera anche i .txt già presenti")
    file.set_defaults(func=_cmd_file)

    devices = sub.add_parser("devices", help="Elenca i microfoni.")
    devices.set_defaults(func=_cmd_devices)

    gui = sub.add_parser("gui", help="Apre la finestra.")
    gui.add_argument("--browser", action="store_true", help="nel browser invece che in una finestra nativa")
    gui.add_argument("--port", type=int, default=8080, help="porta, solo con --browser (default: 8080)")
    gui.add_argument("--no-open", action="store_true", help="con --browser: non aprire il browser da solo")
    gui.add_argument("--simulate-file", type=Path, default=None,
                     help="prova: la scheda microfono ascolta questo file invece del microfono")
    gui.set_defaults(func=_cmd_gui)
    return parser


class _LivePrinter:
    """Stampa gli eventi del live: le frasi definitive su righe nuove, il provvisorio su una riga che si riscrive."""

    def __init__(self, *, plain: bool) -> None:
        self._plain = plain
        self._lock = threading.Lock()
        self._shown = 0   # lunghezza della riga provvisoria a video
        self.failed = False

    def _clear(self) -> None:
        if self._shown:
            sys.stdout.write("\r" + " " * self._shown + "\r")
            self._shown = 0

    def on_event(self, event: LiveEvent) -> None:
        with self._lock:
            if event.kind in {"loading", "warning", "error"}:
                self._clear()
                print(event.text, file=sys.stderr, flush=True)
                self.failed = self.failed or event.kind == "error"
            elif event.kind == "ready":
                print("In ascolto... (Ctrl+C per fermare)", file=sys.stderr, flush=True)
            elif event.kind == "provisional" and not self._plain:
                width = max(shutil.get_terminal_size((100, 20)).columns - 4, 20)
                text = event.text if len(event.text) <= width else "…" + event.text[-(width - 1):]
                line = f"… {text}"
                sys.stdout.write("\r" + line.ljust(self._shown))
                sys.stdout.flush()
                self._shown = len(line)
            elif event.kind in {"final", "discard"}:
                self._clear()
                if event.kind == "final":
                    print(event.text, flush=True)


def _cmd_live(args: argparse.Namespace) -> int:
    from vox.audio import FileSource, MicSource
    from vox.live import LiveSettings, LiveTranscriber
    from vox.segmenter import SegmenterConfig
    from vox.transcriber import Transcriber

    settings = LiveSettings(
        language=args.language,
        provisional_model=args.provisional_model,
        final_model=args.final_model,
        segmenter=SegmenterConfig(silence_s=args.silence_ms / 1000),
        record_wav=args.wav,
    )
    if args.from_file:
        source = FileSource.from_file(args.from_file, realtime=not args.no_realtime)
    else:
        source = MicSource(args.device)
    printer = _LivePrinter(plain=args.plain)
    engine = LiveTranscriber(source, Transcriber(), settings, printer.on_event)
    engine.start()
    interrupted = False
    try:
        while engine.running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrotto: termino le frasi in coda...", file=sys.stderr, flush=True)
        engine.stop(wait=True)
    print("\n" + engine.stats.summary(), file=sys.stderr, flush=True)
    if interrupted:
        return 130
    return 1 if printer.failed else 0


def _cmd_file(args: argparse.Namespace) -> int:
    from vox.files import transcribe_files
    from vox.transcriber import Cancelled, Transcriber

    def log(message: str, level: str = "info") -> None:
        print(message, file=sys.stderr if level in {"warn", "error"} else sys.stdout, flush=True)

    if not args.input.exists():
        print(f"Percorso inesistente: {args.input}", file=sys.stderr)
        return 1
    stt = Transcriber()
    try:
        # Prima del ciclo sui file: se il download del modello fallisce è un errore solo, non uno per file.
        print(f"Caricamento del modello «{args.model}» (la prima volta viene scaricato)...", file=sys.stderr, flush=True)
        stt.ensure_loaded(args.model)
    except KeyboardInterrupt:
        print("Annullato.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Modello non disponibile: {exc}", file=sys.stderr)
        return 1
    try:
        result = transcribe_files(
            args.input,
            args.output_dir or config.output_dir(),
            stt=stt,
            model=args.model,
            language=None if args.language == "auto" else args.language,
            overwrite=args.overwrite,
            log=log,
        )
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except (Cancelled, KeyboardInterrupt):
        print("Annullato.", file=sys.stderr)
        return 130
    print(result.summary())
    return 1 if result.errors else 0


def _cmd_devices(_args: argparse.Namespace) -> int:
    from vox.audio import AudioError, list_input_devices

    try:
        devices = list_input_devices()
    except AudioError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not devices:
        print("Nessun microfono trovato.", file=sys.stderr)
        return 1
    for device in devices:
        print(f"{device.index:>3}  {device.name}{'  (predefinito)' if device.is_default else ''}")
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    from vox.ui import app

    app.run(browser=args.browser, port=args.port, simulate_file=args.simulate_file, open_browser=not args.no_open)
    return 0


def main(argv: list[str] | None = None) -> int:
    # Su Windows la console non è UTF-8 di default: gli accenti si romperebbero.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
