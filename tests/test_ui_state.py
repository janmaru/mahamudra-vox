"""Logica di stato della GUI (senza aprire nessuna finestra)."""

from __future__ import annotations

import time

import pytest

from vox.live import LiveEvent
from vox.ui import app as gui


@pytest.fixture
def live(monkeypatch):
    """Stato dell'ascolto pulito per ogni test (a livello di modulo sarebbe condiviso)."""
    state = gui._Live()
    monkeypatch.setattr(gui, "_live", state)
    return state


def test_timer_zero_se_l_ascolto_non_e_mai_partito():
    # Annulla durante il caricamento: started_at è 0 e non va mostrato "tempo da quando il PC è acceso".
    assert gui._elapsed_s("stopping", 0.0) == 0.0
    assert gui._elapsed_s("loading", 0.0) == 0.0


def test_timer_conta_solo_in_ascolto_e_in_chiusura():
    started = time.monotonic() - 5
    assert gui._elapsed_s("listening", started) == pytest.approx(5, abs=0.5)
    assert gui._elapsed_s("stopping", started) == pytest.approx(5, abs=0.5)
    assert gui._elapsed_s("idle", started) == 0.0


def test_orologio():
    assert gui._clock(0) == "00:00"
    assert gui._clock(75.9) == "01:15"
    assert gui._clock(3600) == "60:00"


def test_ready_imposta_l_inizio_dell_ascolto(live):
    gui._apply_live_event(LiveEvent("loading", text="Caricamento..."))
    assert live.state == "loading"
    gui._apply_live_event(LiveEvent("ready"))
    assert live.state == "listening" and live.started_at > 0


def test_eventi_in_ritardo_non_riaprono_il_pulsante_dopo_lo_stop(live):
    live.state = "stopping"
    gui._apply_live_event(LiveEvent("loading", text="x"))
    gui._apply_live_event(LiveEvent("ready"))
    assert live.state == "stopping" and live.started_at == 0.0


def test_la_frase_definitiva_sostituisce_il_provvisorio(live):
    gui._apply_live_event(LiveEvent("provisional", text="ciao mon", seq=1))
    assert live.provisional == "ciao mon"
    gui._apply_live_event(LiveEvent("final", text="Ciao mondo.", seq=1, language="it", audio_s=1.2, latency_s=2.0))
    assert live.lines == ["Ciao mondo."] and live.provisional == ""


def test_il_provvisorio_della_frase_successiva_resta(live):
    gui._apply_live_event(LiveEvent("provisional", text="seconda", seq=2))
    gui._apply_live_event(LiveEvent("final", text="Prima.", seq=1))
    assert live.provisional == "seconda"


def test_stopped_riporta_a_riposo(live):
    live.state, live.provisional, live.level = "stopping", "x", 0.5
    gui._apply_live_event(LiveEvent("stopped"))
    assert (live.state, live.provisional, live.level, live.engine) == ("idle", "", 0.0, None)


def test_il_testo_trascritto_e_protetto_dall_html(live):
    live.lines = ["<script>alert(1)</script> & altro"]
    rendered = gui._render_transcript()
    assert "<script>" not in rendered and "&lt;script&gt;" in rendered and "&amp;" in rendered


def test_segnaposto_quando_non_c_e_testo(live):
    assert "Premi Registra" in gui._render_transcript()
