from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import kinds, run_segmenter, signal, silence, speech
from vox.config import SAMPLE_RATE
from vox.segmenter import Segmenter, SegmenterConfig


def seconds(audio: np.ndarray | None) -> float:
    assert audio is not None
    return len(audio) / SAMPLE_RATE


def finals(events):
    return [e for e in events if e.kind == "final"]


def test_silenzio_non_produce_eventi():
    assert run_segmenter(silence(5)) == []


def test_una_frase_produce_start_provvisori_e_final():
    events = run_segmenter(signal(silence(0.5), speech(2.0), silence(1.5)))
    assert events[0].kind == "start"
    assert events[-1].kind == "final"
    assert "provisional" in kinds(events)
    # 2 s di parlato + preroll (0,3 s) + coda (0,3 s)
    assert 2.4 <= seconds(events[-1].audio) <= 2.8


def test_il_provvisorio_cresce_con_la_frase():
    events = run_segmenter(signal(silence(0.5), speech(5.0), silence(1.5)))
    lengths = [seconds(e.audio) for e in events if e.kind == "provisional"]
    assert len(lengths) >= 3
    assert lengths == sorted(lengths)
    assert lengths[-1] > lengths[0] + 1.5


def test_zona_incerta_non_fa_ripetere_il_provvisorio_a_vuoto():
    # Probabilità tra le due soglie: né parlato né silenzio. Senza parlato nuovo
    # non ha senso ritrascrivere ogni secondo lo stesso audio.
    def three_level_vad(audio):
        level = np.abs(audio.reshape(-1, 512)).mean(axis=1)
        return np.where(level > 0.3, 0.9, np.where(level > 0.01, 0.4, 0.0)).astype(np.float32)

    segmenter = Segmenter(three_level_vad)
    uncertain = np.full(SAMPLE_RATE * 4, 0.05, dtype=np.float32)
    audio = signal(speech(1.0), uncertain)
    events = []
    for begin in range(0, len(audio), 512):
        events.extend(segmenter.feed(audio[begin : begin + 512]))
    assert kinds(events).count("provisional") == 1
    assert "final" not in kinds(events)


def test_rumore_breve_viene_scartato():
    events = run_segmenter(signal(silence(0.5), speech(0.12), silence(2.0)))
    assert kinds(events) == ["start", "discard"]


def test_due_frasi_separate_da_una_pausa_lunga():
    events = run_segmenter(signal(speech(1.5), silence(1.0), speech(1.5), silence(1.5)))
    done = finals(events)
    assert [e.seq for e in done] == [1, 2]


def test_pausa_breve_non_spezza_la_frase():
    events = run_segmenter(signal(speech(1.5), silence(0.4), speech(1.5), silence(1.5)))
    done = finals(events)
    assert len(done) == 1
    assert seconds(done[0].audio) > 3.2   # include la pausa interna


def test_pausa_oltre_soglia_personalizzata():
    config = SegmenterConfig(silence_s=0.3)
    events = run_segmenter(signal(speech(1.5), silence(0.5), speech(1.5), silence(1.5)), config=config)
    assert len(finals(events)) == 2


def test_frase_lunga_si_chiude_con_pausa_piu_breve():
    # Oltre soft_limit_s basta una pausa da 0,25 s per chiudere la frase.
    events = run_segmenter(signal(speech(16.0), silence(0.4), speech(3.0), silence(1.5)))
    assert len(finals(events)) == 2


def test_taglio_forzato_oltre_il_limite_massimo():
    events = run_segmenter(signal(speech(30.0), silence(1.5)))
    done = finals(events)
    assert len(done) == 2
    assert 24.5 <= seconds(done[0].audio) <= 25.5
    # La seconda parte riprende dal taglio, senza ripetere l'audio già trascritto.
    assert 4.5 <= seconds(done[1].audio) <= 6.0
    assert kinds(events).count("start") == 2


def test_flush_chiude_la_frase_aperta():
    events = run_segmenter(signal(silence(0.5), speech(2.0)), flush=True)
    assert kinds(events)[-1] == "final"
    assert len(finals(events)) == 1


def test_il_risultato_non_dipende_dalla_dimensione_dei_blocchi():
    audio = signal(silence(0.5), speech(2.0), silence(1.0), speech(1.5), silence(1.5))
    reference = [(e.kind, e.seq) for e in run_segmenter(audio, block=512)]
    for block in (160, 1000, 4096):
        assert [(e.kind, e.seq) for e in run_segmenter(audio, block=block)] == reference


def test_dopo_il_reset_riparte_da_zero():
    segmenter = Segmenter(lambda a: np.zeros(len(a) // 512, dtype=np.float32))
    segmenter.feed(speech(1.0))
    segmenter.reset()
    assert not segmenter.speaking


def test_vad_con_lunghezza_sbagliata_solleva_errore():
    segmenter = Segmenter(lambda a: np.zeros(1, dtype=np.float32))
    with pytest.raises(RuntimeError):
        segmenter.feed(speech(1.0))


def test_audio_non_mono_rifiutato():
    with pytest.raises(ValueError):
        Segmenter(lambda a: a).feed(np.zeros((512, 2), dtype=np.float32))


@pytest.mark.parametrize("kwargs", [
    {"threshold": 0.3, "neg_threshold": 0.4},
    {"silence_s": 0},
    {"soft_limit_s": 30, "hard_limit_s": 25},
    {"tick_windows": 0},
    {"preroll_s": -1},
])
def test_configurazione_incoerente_rifiutata(kwargs):
    with pytest.raises(ValueError):
        SegmenterConfig(**kwargs)
