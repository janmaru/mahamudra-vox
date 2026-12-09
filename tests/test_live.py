from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

import numpy as np

from tests.conftest import fake_vad, signal, silence, speech
from vox.audio import AudioError, FileSource
from vox.config import SAMPLE_RATE
from vox.live import LiveEvent, LiveSettings, LiveTranscriber
from vox.transcriber import Transcription


class FakeSTT:
    """Finto Whisper: il testo dice quanti secondi di audio ha ricevuto."""

    def __init__(self, *, final_delay: float = 0.0, provisional_delay: float = 0.0, fail_on_call: int | None = None):
        self.loaded: list[str] = []
        self.calls: list[tuple[str, str | None, int, float]] = []   # modello, lingua, beam, secondi
        self.final_delay = final_delay
        self.provisional_delay = provisional_delay
        self.fail_on_call = fail_on_call
        self._lock = threading.Lock()

    def ensure_loaded(self, model: str) -> None:
        self.loaded.append(model)

    def transcribe_array(self, audio, *, model, language, beam_size):
        with self._lock:
            self.calls.append((model, language, beam_size, len(audio) / SAMPLE_RATE))
            number = len(self.calls)
        time.sleep(self.final_delay if beam_size > 1 else self.provisional_delay)
        if self.fail_on_call == number:
            raise RuntimeError("modello in errore")
        return Transcription(f"{len(audio) / SAMPLE_RATE:.1f}s", "en", 0.9, 0.01)


class Collector:
    def __init__(self) -> None:
        self.events: list[LiveEvent] = []
        self.stopped = threading.Event()

    def __call__(self, event: LiveEvent) -> None:
        self.events.append(event)
        if event.kind == "stopped":
            self.stopped.set()

    def of(self, kind: str) -> list[LiveEvent]:
        return [e for e in self.events if e.kind == kind]


def run_engine(audio, stt, settings=None, *, realtime=False, timeout=20) -> Collector:
    collector = Collector()
    engine = LiveTranscriber(
        FileSource(audio, realtime=realtime, tail_silence_s=1.5), stt, settings or LiveSettings(),
        collector, vad=fake_vad,
    )
    engine.start()
    assert collector.stopped.wait(timeout), "il motore non si è fermato"
    return collector


def two_phrases():
    return signal(silence(0.5), speech(2.0), silence(1.0), speech(1.5), silence(0.5))


def test_sequenza_di_eventi_e_modelli_usati():
    stt = FakeSTT()
    out = run_engine(two_phrases(), stt)
    kinds = [e.kind for e in out.events]
    assert kinds[0] == "loading" and kinds.count("loading") == 2
    assert "ready" in kinds and kinds[-1] == "stopped"
    assert stt.loaded == ["base", "small"]
    assert [e.seq for e in out.of("final")] == [1, 2]
    # definitivo: modello "small", beam 5, lingua impostata
    assert {c[:3] for c in stt.calls if c[2] == 5} == {("small", "it", 5)}
    # provvisorio: modello "base", beam 1
    assert {c[:3] for c in stt.calls if c[2] == 1} <= {("base", "it", 1)}


def test_il_provvisorio_non_arriva_dopo_il_definitivo_della_stessa_frase():
    stt = FakeSTT(final_delay=0.05, provisional_delay=0.05)
    out = run_engine(signal(speech(4.0), silence(1.0), speech(4.0), silence(1.0)), stt)
    done: set[int] = set()
    for event in out.events:
        if event.kind == "final":
            done.add(event.seq)
        if event.kind == "provisional":
            assert event.seq not in done


def test_lingua_auto_il_provvisorio_segue_l_ultima_frase():
    stt = FakeSTT()
    run_engine(two_phrases(), stt, LiveSettings(language="auto"))
    finals = [c for c in stt.calls if c[2] == 5]
    assert all(c[1] is None for c in finals)     # definitivo: lingua rilevata da Whisper
    provisionals = [c for c in stt.calls if c[2] == 1]
    assert all(c[1] in (None, "en") for c in provisionals)


def test_errore_del_modello_non_ferma_le_frasi_successive():
    stt = FakeSTT(fail_on_call=1)
    out = run_engine(signal(speech(1.5), silence(1.0), speech(1.5), silence(0.5)), stt,
                     LiveSettings(segmenter=_no_provisional()))
    assert len(out.of("error")) == 1
    assert [e.seq for e in out.of("final")] == [2]


def _no_provisional():
    from vox.segmenter import SegmenterConfig

    return SegmenterConfig(provisional_interval_s=1000.0, soft_limit_s=500.0, hard_limit_s=1000.0)


def test_avviso_quando_il_definitivo_resta_indietro():
    stt = FakeSTT(final_delay=0.4)
    audio = signal(*[p for _ in range(6) for p in (speech(1.0), silence(1.0))])
    out = run_engine(audio, stt, LiveSettings(backlog_warning=2, segmenter=_no_provisional()))
    assert out.of("warning")
    assert [e.seq for e in out.of("final")] == [1, 2, 3, 4, 5, 6]   # nessuna frase persa


def test_stop_trascrive_comunque_la_frase_in_corso():
    stt = FakeSTT()
    collector = Collector()
    engine = LiveTranscriber(FileSource(signal(speech(30.0)), realtime=True, speed=10.0), stt,
                             LiveSettings(), collector, vad=fake_vad)
    engine.start()
    deadline = time.monotonic() + 10
    while not collector.of("speech") and time.monotonic() < deadline:
        time.sleep(0.02)
    engine.stop(wait=True, timeout=10)
    assert collector.stopped.is_set()
    assert len(collector.of("final")) >= 1
    assert not engine.running


def test_sorgente_che_non_si_apre_segnala_errore_e_si_ferma():
    class BrokenSource:
        finished = False

        def start(self):
            raise AudioError("nessun microfono")

        def stop(self):
            raise AssertionError("stop non va chiamato se start è fallita")

        def read(self, timeout=0.1):
            return None

    collector = Collector()
    LiveTranscriber(BrokenSource(), FakeSTT(), LiveSettings(), collector, vad=fake_vad).start()
    assert collector.stopped.wait(10)
    assert [e.text for e in collector.of("error")] == ["nessun microfono"]


class _StubSource:
    """Sorgente minima per i casi anomali."""

    overflows = 0

    def __init__(self, *, finished: bool, stop_error: Exception | None = None, overflows: int = 0) -> None:
        self.finished = finished
        self._stop_error = stop_error
        self.overflows = overflows
        self.stop_calls = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stop_calls += 1
        if self._stop_error is not None:
            raise self._stop_error

    def read(self, timeout: float = 0.1):
        time.sleep(min(timeout, 0.05))
        return None


def test_stopped_arriva_anche_se_la_chiusura_della_sorgente_fallisce():
    # Senza "stopped" la UI resterebbe bloccata in "chiusura" e il pulsante disabilitato.
    collector = Collector()
    source = _StubSource(finished=True, stop_error=OSError("microfono scollegato"))
    LiveTranscriber(source, FakeSTT(), LiveSettings(), collector, vad=fake_vad).start()
    assert collector.stopped.wait(10)
    assert source.stop_calls == 1     # la chiusura è stata davvero tentata


def test_stop_durante_il_caricamento_dei_modelli():
    # Il download non si interrompe: il motore finisce il caricamento in corso, poi si ferma
    # senza mai dichiararsi pronto né aprire la sorgente.
    class SlowLoad(FakeSTT):
        def ensure_loaded(self, model: str) -> None:
            time.sleep(0.3)
            super().ensure_loaded(model)

    collector = Collector()
    source = _StubSource(finished=False)
    stt = SlowLoad()
    engine = LiveTranscriber(source, stt, LiveSettings(), collector, vad=fake_vad)
    engine.start()
    engine.stop()
    assert collector.stopped.wait(10)
    assert not collector.of("ready")
    assert stt.loaded == ["base"]     # il secondo modello non viene nemmeno iniziato
    assert source.stop_calls == 0     # la sorgente non era stata aperta


def test_avviso_se_il_microfono_non_manda_piu_audio(monkeypatch):
    import vox.live as live

    monkeypatch.setattr(live, "_NO_AUDIO_S", 0.3)
    collector = Collector()
    engine = LiveTranscriber(_StubSource(finished=False), FakeSTT(), LiveSettings(), collector, vad=fake_vad)
    engine.start()
    deadline = time.monotonic() + 10
    while not collector.of("warning") and time.monotonic() < deadline:
        time.sleep(0.02)
    engine.stop(wait=True, timeout=10)
    assert any("Nessun audio" in e.text for e in collector.of("warning"))
    assert len(collector.of("warning")) == 1     # una volta sola, non a ogni lettura vuota


def test_avviso_se_l_audio_viene_perso():
    class Dropping(FileSource):
        @property
        def overflows(self) -> int:
            return 3

    collector = Collector()
    engine = LiveTranscriber(Dropping(speech(1.0), realtime=False), FakeSTT(), LiveSettings(), collector, vad=fake_vad)
    engine.start()
    assert collector.stopped.wait(20)
    assert any("non tiene il passo con l'audio" in e.text for e in collector.of("warning"))


def test_salvataggio_wav(tmp_path: Path):
    target = tmp_path / "sessione" / "audio.wav"
    audio = two_phrases()
    run_engine(audio, FakeSTT(), LiveSettings(record_wav=target))
    with wave.open(str(target), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, SAMPLE_RATE)
        assert wav.getnframes() >= len(audio)     # più la coda di silenzio della sorgente


def test_statistiche():
    stt = FakeSTT()
    collector = Collector()
    engine = LiveTranscriber(FileSource(two_phrases(), realtime=False), stt, LiveSettings(), collector, vad=fake_vad)
    engine.start()
    assert collector.stopped.wait(20)
    stats = engine.stats
    assert stats.finals == 2
    assert "Frasi definitive: 2" in stats.summary()


def test_lingua_non_valida_rifiutata():
    import pytest

    with pytest.raises(ValueError):
        LiveSettings(language="fr")


def test_livello_audio_emesso():
    out = run_engine(signal(speech(1.0), silence(1.0)), FakeSTT(), realtime=True)
    levels = [e.level for e in out.of("level")]
    assert levels and max(levels) > 0.5 and all(0.0 <= v <= 1.0 for v in levels)
    assert np.isclose(min(levels), 0.0, atol=0.05)
