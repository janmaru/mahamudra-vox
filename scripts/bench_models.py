"""Benchmark dei modelli Whisper su CPU, per scegliere i modelli del live.

Simula i due usi del live:
- provvisorio: finestra da 4 s, beam 1 (veloce)
- definitivo : finestra da 10 s, beam 5 (qualità)

Uso:
    python scripts/bench_models.py --it parlato_it.mp3 --en parlato_en.wav [--out risultati.txt]

RTF = tempo / durata dell'audio (sotto 1 = più veloce del tempo reale). Il tempo per
chiamata cambia poco con la durata della finestra: conta il valore assoluto.
Ogni cella è una sola esecuzione: indicativa, non una statistica.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio

SAMPLE_RATE = 16_000
OFFSET_S = 5
# (etichetta, secondi di finestra, beam_size)
SCENARIOS = [("provvisorio", 4, 1), ("definitivo", 10, 5)]


def transcribe(model: WhisperModel, audio: np.ndarray, language: str, beam: int) -> tuple[float, str]:
    start = time.perf_counter()
    segments, _info = model.transcribe(
        audio, language=language, beam_size=beam, vad_filter=False,
        condition_on_previous_text=False, without_timestamps=True,
    )
    text = " ".join(s.text.strip() for s in segments)   # il generatore si consuma qui
    return time.perf_counter() - start, text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--it", type=Path, required=True, help="audio in italiano (almeno 15 s)")
    parser.add_argument("--en", type=Path, required=True, help="audio in inglese (almeno 15 s)")
    parser.add_argument("--models", nargs="+", default=["tiny", "base", "small"])
    parser.add_argument("--threads", nargs="+", type=int, default=[4, 8])
    parser.add_argument("--out", type=Path, default=None, help="salva i risultati in questo file")
    args = parser.parse_args()

    lines: list[str] = []

    def emit(text: str = "") -> None:
        print(text, flush=True)
        lines.append(text)

    audio_by_lang = {
        lang: decode_audio(str(path), sampling_rate=SAMPLE_RATE) for lang, path in (("it", args.it), ("en", args.en))
    }
    emit(f"cpu logici: {os.cpu_count()}")
    for lang, audio in audio_by_lang.items():
        emit(f"[{lang}] {len(audio) / SAMPLE_RATE:.1f} s")
    emit()
    emit("modello | thr | lingua | scenario    | audio_s | tempo_s | RTF  | testo")
    emit("-" * 100)

    for name in args.models:
        for threads in args.threads:
            t0 = time.perf_counter()
            model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads)
            emit(f"# {name} cpu_threads={threads}: caricamento {time.perf_counter() - t0:.1f} s "
                 "(la prima volta include il download)")
            transcribe(model, audio_by_lang["en"][: 2 * SAMPLE_RATE], "en", 1)   # riscaldamento, non misurato
            for lang, audio in audio_by_lang.items():
                for label, window_s, beam in SCENARIOS:
                    start = OFFSET_S * SAMPLE_RATE
                    chunk = audio[start : start + window_s * SAMPLE_RATE]
                    if len(chunk) < window_s * SAMPLE_RATE:
                        emit(f"{name} | {threads} | {lang} | {label} | audio troppo corto, saltato")
                        continue
                    elapsed, text = transcribe(model, chunk, lang, beam)
                    emit(f"{name:<7} | {threads:<3} | {lang:<6} | {label:<11} | {window_s:<7} | "
                         f"{elapsed:<7.2f} | {elapsed / window_s:<4.2f} | {text[:150]}")
            del model

    if args.out:
        args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
