"""Costanti e valori di default dell'app."""

from __future__ import annotations

import os
from pathlib import Path

# Whisper e il VAD Silero lavorano a 16 kHz, mono.
SAMPLE_RATE = 16_000
# Una finestra del VAD Silero: 512 campioni = 32 ms.
WINDOW_SAMPLES = 512
WINDOW_S = WINDOW_SAMPLES / SAMPLE_RATE

# Lingua del parlato: codice Whisper -> etichetta. "auto" = la rileva Whisper.
LANGUAGES: dict[str, str] = {"it": "Italiano", "en": "English", "auto": "Auto"}
DEFAULT_LANGUAGE = "it"

# Modelli faster-whisper selezionabili. Per il live su CPU contano solo i più
# piccoli: medium e turbo sono pensati per i file (vedi README, sezione Misure).
MODELS: tuple[str, ...] = ("tiny", "base", "small", "medium", "turbo")
DEFAULT_PROVISIONAL_MODEL = "base"
DEFAULT_FINAL_MODEL = "small"
DEFAULT_FILE_MODEL = "small"

# Livelli di qualità mostrati nella finestra, al posto dei nomi dei modelli (la CLI usa
# i modelli). Live: (modello provvisorio, modello definitivo). "fast" non è stato misurato
# dal vivo: nel benchmark ci sono solo i singoli modelli (vedi README, sezione Misure).
LIVE_QUALITY: dict[str, tuple[str, str]] = {"balanced": ("base", "small"), "fast": ("base", "base")}
FILE_QUALITY: dict[str, str] = {"fast": "base", "balanced": "small", "high": "medium"}
DEFAULT_QUALITY = "balanced"

# Pulizia del testo con `claude -p` (vedi vox.cleaner): modello (alias di Claude Code) e
# tempo massimo di una chiamata. Misurato: 6 frasi brevi in circa 3 s (una sola esecuzione).
CLEAN_MODEL = "haiku"
CLEAN_TIMEOUT_S = 300.0

# Estensioni cercate quando si sceglie una cartella (un file singolo vale sempre).
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma"})


def cpu_threads() -> int:
    """Thread di CTranslate2: 8 è risultato più veloce di 4 sul PC di prova (12 logici)."""
    return min(8, os.cpu_count() or 4)


def output_dir() -> Path:
    """Cartella di output di default: `VOX_OUTPUT`, altrimenti <Documenti>/Vox."""
    env = os.environ.get("VOX_OUTPUT")
    if env:
        return Path(env).expanduser()
    documents = Path.home() / "Documents"
    return (documents if documents.is_dir() else Path.home()) / "Vox"
