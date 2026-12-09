"""Sorgenti audio per la trascrizione live: microfono e file (simulazione)."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from vox.config import SAMPLE_RATE, WINDOW_SAMPLES

# Blocchi accodati dal microfono prima di perderne: ~60 s di audio.
_MIC_QUEUE_BLOCKS = 2000


class AudioError(Exception):
    """Il microfono non si apre o non funziona."""


class AudioSource(Protocol):
    """Flusso di blocchi float32 mono a 16 kHz."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def read(self, timeout: float = 0.1) -> np.ndarray | None:
        """Il prossimo blocco, o None se non ne arrivano entro `timeout`."""
        ...

    @property
    def finished(self) -> bool:
        """True quando una sorgente finita (un file) ha consegnato tutto. Il microfono: mai."""
        ...

    @property
    def overflows(self) -> int:
        """Blocchi persi finora perché chi legge non teneva il passo (solo il microfono)."""
        ...


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    is_default: bool


def list_input_devices() -> list[InputDevice]:
    """Ingressi audio del sistema, solo dell'API audio di default (evita i doppioni)."""
    import sounddevice as sd

    try:
        host = sd.query_hostapis(sd.default.hostapi)
        default_index = sd.default.device[0]
        devices: list[InputDevice] = []
        for index in host["devices"]:
            info = sd.query_devices(index)
            if info["max_input_channels"] <= 0:
                continue
            # "Sound Mapper" è solo un rimando al dispositivo predefinito di Windows.
            if info["name"].startswith("Microsoft Sound Mapper"):
                continue
            devices.append(InputDevice(index, info["name"], index == default_index))
        return devices
    except Exception as exc:  # PortAudio può fallire in molti modi (nessun audio, driver)
        raise AudioError(f"Impossibile leggere i dispositivi audio: {exc}") from exc


class MicSource:
    """Microfono (sounddevice/PortAudio), aperto direttamente a 16 kHz."""

    def __init__(self, device: int | None = None) -> None:
        self._device = device
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=_MIC_QUEUE_BLOCKS)
        self._stream = None
        self.overflows = 0  # blocchi persi: il consumatore non tiene il passo

    def start(self) -> None:
        import sounddevice as sd

        try:
            self._stream = sd.InputStream(
                device=self._device, samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                blocksize=WINDOW_SAMPLES, callback=self._callback,
            )
            self._stream.start()
        except Exception as exc:
            self._stream = None
            raise AudioError(
                f"Impossibile aprire il microfono: {exc}. Controlla che sia collegato e che il "
                "sistema permetta alle app desktop di usarlo (Windows: Impostazioni > Privacy > Microfono)."
            ) from exc

    def _callback(self, indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
        if status:  # input_overflow: il sistema ha perso audio prima di noi
            self.overflows += 1
        try:
            self._queue.put_nowait(indata[:, 0].copy())
        except queue.Full:
            self.overflows += 1

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    def read(self, timeout: float = 0.1) -> np.ndarray | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def finished(self) -> bool:
        return False


class FileSource:
    """Un file audio consegnato a blocchi, come se arrivasse dal microfono.

    Serve a provare la trascrizione live senza parlare. `realtime`: i blocchi
    arrivano al ritmo dell'audio (x `speed`); altrimenti il più in fretta
    possibile. In coda si aggiunge un po' di silenzio, che chiude l'ultima frase.
    """

    def __init__(
        self, audio: np.ndarray, *, realtime: bool = True, speed: float = 1.0, tail_silence_s: float = 2.0,
    ) -> None:
        if speed <= 0:
            raise ValueError("speed deve essere positivo.")
        tail = np.zeros(int(tail_silence_s * SAMPLE_RATE), dtype=np.float32)
        self._audio = np.concatenate([np.asarray(audio, dtype=np.float32), tail])
        self._realtime = realtime
        self._speed = speed
        self._queue: queue.Queue[np.ndarray] = queue.Queue()
        self._stop = threading.Event()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    @classmethod
    def from_file(cls, path: Path, **kwargs: object) -> FileSource:
        from faster_whisper.audio import decode_audio

        return cls(decode_audio(str(path), sampling_rate=SAMPLE_RATE), **kwargs)  # type: ignore[arg-type]

    def start(self) -> None:
        self._thread = threading.Thread(target=self._pump, name="vox-file-source", daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        block_s = WINDOW_SAMPLES / SAMPLE_RATE
        t0 = time.monotonic()
        for n, begin in enumerate(range(0, len(self._audio), WINDOW_SAMPLES), start=1):
            if self._stop.is_set():
                break
            self._queue.put(self._audio[begin : begin + WINDOW_SAMPLES])
            if self._realtime:
                delay = t0 + n * block_s / self._speed - time.monotonic()
                if delay > 0:
                    self._stop.wait(delay)
        self._done.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def read(self, timeout: float = 0.1) -> np.ndarray | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def finished(self) -> bool:
        return self._done.is_set() and self._queue.empty()

    @property
    def overflows(self) -> int:
        return 0
