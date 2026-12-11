"""Punto d'ingresso di Vox.exe (PyInstaller, vedi vox.spec).

Serve solo all'eseguibile: dal venv si usano `vox` e `vox-gui`.

- Senza argomenti apre la finestra, come `vox gui`.
- Con argomenti passa alla riga di comando: `Vox.exe gui --browser --no-open --port 8099`.
  L'exe non ha console, quindi `live`, `file` e `devices` non hanno dove scrivere (il testo va nel
  log): quei comandi si usano dal venv. Lo stesso vale per un argomento non valido, anche un file
  trascinato sull'icona: nessuna finestra, e l'errore di argparse è nel log.

L'ordine delle prime due righe di `main` conta, non invertirlo.
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

_LOG_MAX_BYTES = 1_000_000


def log_path() -> Path:
    """Il log dell'eseguibile: %LOCALAPPDATA%\\Vox\\vox.log (nella home se la variabile manca)."""
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home()) / "Vox" / "vox.log"


def attach_log_if_no_console() -> None:
    """Senza console (exe a finestra) `sys.stdout` e `sys.stderr` sono `None`: la barra di avanzamento
    del download dei modelli e i log di uvicorn ci scrivono e l'app cadrebbe. Li si porta su un file,
    che resta anche l'unico posto dove vedere un errore."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    # Il processo figlio della finestra nativa (multiprocessing) riceve questi argomenti: non deve
    # ruotare il log che il processo principale tiene aperto.
    is_child = any(arg.startswith("--multiprocessing") for arg in sys.argv)
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if not is_child and path.exists() and path.stat().st_size > _LOG_MAX_BYTES:
            try:
                os.replace(path, path.with_name("vox.log.1"))
            except OSError:
                # Un'altra istanza di Vox.exe tiene aperto il log (Windows non lo lascia rinominare):
                # si continua ad accodare. Se l'errore finisse nell'`except` esterno, tutto il log
                # andrebbe sul dispositivo nullo e un secondo avvio fallito non lascerebbe traccia.
                pass
        stream = path.open("a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        stream = Path(os.devnull).open("w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main() -> int:
    attach_log_if_no_console()
    # Prima di argparse: la finestra nativa parte come `Vox.exe --multiprocessing-fork ...`.
    multiprocessing.freeze_support()
    if len(sys.argv) == 1:
        from vox.ui import app

        app.run()
        return 0
    from vox.cli import main as cli_main

    return cli_main()


# Il processo della finestra riparte da questo script e arriva fin qui: in `main()`,
# `freeze_support()` lo gestisce ed esce prima di scegliere tra finestra e CLI.
if __name__ == "__main__":
    sys.exit(main())
