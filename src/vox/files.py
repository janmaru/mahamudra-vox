"""Trascrizione di file audio (uno o una cartella) in file .txt."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from vox import config
from vox.transcriber import Cancelled, FileTranscriber

LogFn = Callable[[str, str], None]          # (messaggio, livello: info | ok | warn | error)
ProgressFn = Callable[[float, str], None]   # (frazione 0..1, testo)


def _no_log(message: str, level: str = "info") -> None:
    pass


def _no_progress(fraction: float, text: str) -> None:
    pass


def _never() -> bool:
    return False


@dataclass(frozen=True)
class FileBatchResult:
    total: int
    written: list[Path] = field(default_factory=list)  # file creati ora
    skipped: list[Path] = field(default_factory=list)  # .txt già esistenti, non rigenerati
    errors: int = 0

    def summary(self) -> str:
        parts = [f"Trascritti {len(self.written)}/{self.total} file"]
        if self.skipped:
            parts.append(f"già presenti {len(self.skipped)}")
        if self.errors:
            parts.append(f"errori {self.errors}")
        return ", ".join(parts) + "."


def collect_audio_files(source: Path) -> list[Path]:
    """Un file vale sempre (qualunque estensione); in una cartella solo le estensioni audio."""
    if source.is_file():
        return [source]
    return sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in config.AUDIO_EXTENSIONS)


def output_names(files: list[Path]) -> dict[Path, str]:
    """`<nome>.txt`; se due file differiscono solo per l'estensione (a.mp3, a.wav) si tiene
    l'estensione per non sovrascrivere l'uno con l'altro."""
    stems = Counter(f.stem.lower() for f in files)
    return {f: f"{f.name}.txt" if stems[f.stem.lower()] > 1 else f"{f.stem}.txt" for f in files}


def transcribe_files(
    source: Path,
    out_dir: Path,
    *,
    stt: FileTranscriber,
    model: str,
    language: str | None,
    overwrite: bool = False,
    log: LogFn = _no_log,
    progress: ProgressFn = _no_progress,
    should_cancel: Callable[[], bool] = _never,
) -> FileBatchResult:
    """Un errore su un file non ferma gli altri. Solleva Cancelled se annullato."""
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(f"Percorso inesistente: {source}")
    try:
        files = collect_audio_files(source)
    except OSError as exc:
        raise ValueError(f"Impossibile leggere {source}: {exc}") from exc
    if not files:
        raise ValueError(f"Nessun file audio supportato in {source}")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Impossibile creare la cartella di output {out_dir}: {exc}") from exc
    names = output_names(files)

    written: list[Path] = []
    skipped: list[Path] = []
    errors = 0
    total = len(files)
    for index, src in enumerate(files):
        if should_cancel():
            raise Cancelled
        target = out_dir / names[src]
        if target.exists() and not overwrite:
            log(f"{src.name}: già trascritto, saltato", "info")
            skipped.append(target)
            continue
        progress(index / total, f"Trascrizione {index + 1}/{total}: {src.name}")

        def on_progress(fraction: float, index: int = index, name: str = src.name) -> None:
            progress((index + fraction) / total, f"Trascrizione {index + 1}/{total}: {name}")

        try:
            result = stt.transcribe_file(
                src, model=model, language=language, should_cancel=should_cancel, on_progress=on_progress,
            )
        except Cancelled:
            raise
        except Exception as exc:  # file illeggibile o decodifica fallita: si va avanti
            errors += 1
            log(f"{src.name}: {exc}", "error")
            continue
        if not result.text:
            # Niente file vuoto: alla riesecuzione risulterebbe "già trascritto".
            errors += 1
            log(f"{src.name}: nessun parlato riconosciuto", "warn")
            continue
        try:
            target.write_text(result.text + "\n", encoding="utf-8")
        except OSError as exc:   # disco pieno, cartella non scrivibile: gli altri file proseguono
            errors += 1
            log(f"{target}: scrittura non riuscita: {exc}", "error")
            continue
        log(f"{src.name} -> {target.name} (lingua: {result.language})", "ok")
        written.append(target)

    progress(1.0, "Completato")
    return FileBatchResult(total=total, written=written, skipped=skipped, errors=errors)
