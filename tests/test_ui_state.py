"""Logica di stato della GUI (senza aprire nessuna finestra)."""

from __future__ import annotations

import threading
import time

import pytest

from vox.live import LiveEvent
from vox.ui import app as gui


@pytest.fixture
def live(monkeypatch):
    """Stato dell'ascolto pulito per ogni test (a livello di modulo sarebbe condiviso)."""
    state = gui._Live()
    monkeypatch.setattr(gui, "_live", state)
    monkeypatch.setattr(gui, "_notes", [])   # le notifiche (anche quelle di errore) non escono dal test

    def no_real_claude(_lines):
        raise AssertionError("nei test non si lancia il vero `claude`: va sostituito con un finto")

    monkeypatch.setattr(gui.cleaner, "clean_lines", no_real_claude)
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


# --- pulizia del testo -------------------------------------------------------------

def test_stopped_con_frasi_nuove_chiede_la_pulizia(live):
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", True, 1
    live.lines = ["vecchia", "nuova"]
    gui._apply_live_event(LiveEvent("stopped"))
    assert live.clean_requested


def test_stopped_senza_frasi_nuove_non_chiede_la_pulizia(live):
    # Annulla durante il caricamento, o ascolto senza parlato: nulla da ripulire.
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", True, 1
    live.lines = ["vecchia"]
    gui._apply_live_event(LiveEvent("stopped"))
    assert not live.clean_requested


def test_stopped_con_casella_spenta_non_chiede_la_pulizia(live):
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", False, 0
    live.lines = ["nuova"]
    gui._apply_live_event(LiveEvent("stopped"))
    assert not live.clean_requested


def test_la_pulizia_riesce_e_il_testo_ripulito_compare(live, monkeypatch):
    seen: list[list[str]] = []
    monkeypatch.setattr(gui.cleaner, "clean_lines", lambda lines: seen.append(list(lines)) or ["Domani porto il preventivo."])
    live.lines = ["Ehm, domani, domani porto il preventivo."]
    gui._start_cleaning()
    assert live.cleaning and "Ripulisco" in live.status
    event = live.clean_events.get(timeout=5)
    assert seen == [["Ehm, domani, domani porto il preventivo."]]
    assert gui._apply_clean_event(event) is None
    assert (live.cleaned, live.cleaned_count, live.cleaning, live.status) == (["Domani porto il preventivo."], 1, False, "Fermo.")


def test_la_pulizia_fallita_lascia_l_originale_e_avvisa(live, monkeypatch):
    def fail(_lines):
        raise gui.cleaner.CleanError("Not logged in")

    monkeypatch.setattr(gui.cleaner, "clean_lines", fail)
    live.lines = ["Ehm, ciao."]
    gui._start_cleaning()
    note = gui._apply_clean_event(live.clean_events.get(timeout=5))
    assert note is not None and note[1] == "warning" and "Not logged in" in note[0]
    assert (live.cleaned, live.cleaned_count, live.cleaning) == ([], 0, False)
    assert gui._transcript_text() == "Ehm, ciao."


def test_un_errore_imprevisto_della_pulizia_non_resta_nel_thread(live, monkeypatch):
    def boom(_lines):
        raise RuntimeError("guasto")

    monkeypatch.setattr(gui.cleaner, "clean_lines", boom)
    live.lines = ["Ehm, ciao."]
    gui._start_cleaning()
    note = gui._apply_clean_event(live.clean_events.get(timeout=5))
    assert note is not None and "guasto" in note[0]


def test_un_risultato_vecchio_viene_scartato(live):
    live.clean_gen, live.cleaning = 2, True
    assert gui._apply_clean_event((1, "done", (["vecchio"], 1))) is None
    assert live.cleaned == [] and live.cleaning   # la pulizia 2 è ancora in corso


def test_pulisci_scarta_il_risultato_in_arrivo(live):
    live.state, live.lines, live.cleaning, live.clean_gen = "idle", ["a"], True, 3
    live.status = "Fermo. Ripulisco il testo..."
    gui._clear_transcript()
    assert gui._apply_clean_event((3, "done", (["a"], 1))) is None
    assert (live.lines, live.cleaned, live.cleaned_count, live.cleaning, live.status) == ([], [], 0, False, "Fermo.")


def test_copia_e_salva_usano_il_ripulito_senza_perdere_le_frasi_successive(live):
    live.lines = ["Ehm, uno.", "Ehm, due.", "Tre."]
    assert gui._transcript_text() == "Ehm, uno.\nEhm, due.\nTre."       # prima della pulizia: l'originale
    live.cleaned, live.cleaned_count = ["Uno e due."], 2
    assert gui._transcript_text() == "Uno e due.\nTre."                  # la terza è arrivata dopo: resta com'è


def test_l_originale_resta_in_alto_in_grigio_e_il_ripulito_sotto(live):
    live.lines = ["Ehm, <uno>."]
    before = gui._render_transcript()
    assert 'class="vox-line"' in before and "Ripulito" not in before    # prima: nero, come sempre
    live.cleaned, live.cleaned_count = ["Uno & due."], 1
    after = gui._render_transcript()
    assert after.index("Originale") < after.index("vox-orig") < after.index("Ripulito") < after.index("vox-clean")
    assert "&lt;uno&gt;" in after and "&amp;" in after and "<script" not in after   # il testo è protetto dall'HTML


def test_le_parole_corrette_sono_evidenziate_e_le_altre_no(live):
    live.lines = ["Il cliente a chiesto un pre ventivo, intro venerdì."]
    live.cleaned, live.cleaned_count = ["Il cliente ha chiesto un preventivo, entro venerdì."], 1
    rendered = gui._render_transcript()
    after = rendered[rendered.index("Ripulito"):]
    for word in ("ha", "preventivo,", "entro"):
        assert f'<mark class="vox-fix">{word}</mark>' in after                  # le parole corrette
    for word in ("Il", "cliente", "chiesto", "un", "venerdì."):
        assert f'<mark class="vox-fix">{word}</mark>' not in after              # le altre restano normali
    assert "<mark" not in rendered[: rendered.index("Ripulito")]                # l'originale non ha evidenziazioni


def test_se_non_c_e_nulla_da_correggere_non_c_e_nessuna_evidenziazione(live):
    live.lines = ["Il preventivo è pronto."]
    live.cleaned, live.cleaned_count = ["Il preventivo è pronto."], 1
    assert "<mark" not in gui._render_transcript()


def test_le_parole_evidenziate_sono_protette_dall_html(live):
    live.lines = ["a <b>x</b>"]
    live.cleaned, live.cleaned_count = ["ha <b>x</b>"], 1
    rendered = gui._render_transcript()
    assert "<b>" not in rendered and "&lt;b&gt;x&lt;/b&gt;" in rendered


def test_il_provvisorio_resta_nel_blocco_dell_originale(live):
    live.lines, live.provisional = ["Ehm, uno."], "seconda"
    live.cleaned, live.cleaned_count = ["Uno."], 1
    rendered = gui._render_transcript()
    assert rendered.index("seconda") < rendered.index("Ripulito")


def test_il_blocco_ripulito_non_mostra_frasi_non_ripulite(live):
    # Seconda registrazione fatta con la pulizia spenta (o fallita): le frasi nuove restano originali.
    live.lines, live.cleaned, live.cleaned_count = ["Ehm, uno.", "Ehm, due."], ["Uno."], 1
    rendered = gui._render_transcript()
    before, after = rendered[: rendered.index("Ripulito")], rendered[rendered.index("Ripulito"):]
    assert "Ehm, due." in before and "Ehm, due." not in after          # solo in alto, tra gli originali
    assert "Uno." in after and "1 frase non ancora ripulita" in after  # e il blocco dice cosa manca
    assert gui._transcript_text() == "Uno.\nEhm, due."                  # Copia e Salva non perdono nulla


def test_le_frasi_non_ancora_ripulite_sono_contate_al_plurale(live):
    live.lines, live.cleaned, live.cleaned_count = ["a", "b", "c"], ["A."], 1
    assert "2 frasi non ancora ripulite" in gui._render_transcript()


def test_nessuna_nota_se_tutto_il_testo_e_ripulito(live):
    live.lines, live.cleaned, live.cleaned_count = ["Ehm, uno."], ["Uno."], 1
    assert "non ancora" not in gui._render_transcript()


def test_apply_pending_collega_stop_pulizia_e_risultato(live, monkeypatch):
    release = threading.Event()

    def slow_clean(_lines):   # il finto aspetta il test: lo stato intermedio resta osservabile
        release.wait(5)
        return ["Domani porto il preventivo."]

    monkeypatch.setattr(gui.cleaner, "clean_lines", slow_clean)
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", True, 0
    live.lines = ["Ehm, domani porto il preventivo."]
    live.events.put(LiveEvent("stopped"))
    gui._apply_pending()
    assert live.cleaning and live.status == gui._STATUS_CLEANING and not live.clean_requested
    assert live.cleaned == []              # il testo ripulito non c'è ancora: si legge l'originale
    release.set()
    deadline = time.monotonic() + 5
    while live.cleaning and time.monotonic() < deadline:   # il thread risponde, il timer applica
        gui._apply_pending()
        time.sleep(0.01)
    assert (live.cleaned, live.cleaned_count, live.cleaning, live.status) == (
        ["Domani porto il preventivo."], 1, False, gui._STATUS_IDLE)


def test_registra_durante_la_pulizia_il_risultato_arriva_mentre_si_ascolta(live):
    live.lines, live.clean_gen, live.cleaning = ["Ehm, uno."], 1, True
    live.state, live.status = "listening", "In ascolto: parla pure."
    live.lines.append("Ehm, due.")   # frase della nuova registrazione, arrivata prima del risultato
    assert gui._apply_clean_event((1, "done", (["Uno."], 1))) is None
    assert (live.cleaned, live.cleaned_count, live.cleaning) == (["Uno."], 1, False)
    assert live.status == "In ascolto: parla pure."   # non si tocca lo stato di un ascolto in corso
    assert gui._transcript_text() == "Uno.\nEhm, due."


def test_un_secondo_ferma_scarta_la_prima_pulizia_e_applica_la_seconda(live):
    live.lines, live.clean_gen, live.cleaning, live.state = ["Ehm, uno.", "Ehm, due."], 2, True, "idle"
    assert gui._apply_clean_event((1, "done", (["Uno."], 1))) is None
    assert live.cleaned == [] and live.cleaning                         # la prima è superata
    assert gui._apply_clean_event((2, "done", (["Uno.", "Due."], 2))) is None
    assert (live.cleaned, live.cleaned_count, live.cleaning) == (["Uno.", "Due."], 2, False)


def test_pulisci_durante_la_registrazione_non_impedisce_la_pulizia_al_ferma(live):
    live.state, live.clean_on_stop = "listening", True
    live.lines, live.lines_at_start = ["a", "b"], 1
    gui._clear_transcript()
    assert live.lines_at_start == 0
    live.lines.append("nuova")
    live.state = "stopping"
    gui._apply_live_event(LiveEvent("stopped"))
    assert live.clean_requested


def test_annullare_una_seconda_registrazione_non_nasconde_la_pulizia_in_corso(live):
    live.state, live.cleaning = "stopping", True
    gui._apply_live_event(LiveEvent("stopped"))
    assert live.status == gui._STATUS_CLEANING
    live.state, live.cleaning = "stopping", False
    gui._apply_live_event(LiveEvent("stopped"))
    assert live.status == gui._STATUS_IDLE


def test_alla_chiusura_dell_app_si_chiudono_anche_le_pulizie_in_corso(live, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(gui.cleaner, "kill_running", lambda: calls.append(1))
    monkeypatch.setattr(gui, "_file", gui._FileJob())   # `_on_shutdown` ferma anche il job dei file
    gui._on_shutdown()
    assert calls == [1]


# --- modifica a mano -----------------------------------------------------------------

def test_durante_la_modifica_registra_e_bloccato_ma_solo_a_riposo():
    assert gui._record_button("idle", False, "ready", editing=True) == ("Registra", "mic", "primary", False)
    assert gui._record_button("idle", False, "ready", editing=False)[3] is True
    # Un'altra scheda ha avviato l'ascolto: da qui Ferma deve restare cliccabile.
    assert gui._record_button("listening", False, "ready", editing=True)[::3] == ("Ferma", True)
    assert gui._record_button("loading", False, "ready", editing=True)[::3] == ("Annulla", True)


def test_si_modifica_solo_a_riposo_e_a_pulizia_finita():
    assert gui._can_edit("idle", False)
    assert not gui._can_edit("idle", True)
    for state in ("loading", "listening", "stopping"):
        assert not gui._can_edit(state, False)


def test_applica_sostituisce_il_testo_e_copia_salva_usano_quello_scritto(live):
    live.lines, live.cleaned, live.cleaned_count = ["Ehm, uno.", "Ehm, due."], ["Uno.", "Due."], 2
    base = gui._transcript_text()
    live.clean_gen = 4
    assert gui._apply_edit("Uno e due.\n\nTre.", base) is None
    assert gui._transcript_text() == "Uno e due.\n\nTre."              # le righe vuote (paragrafi) restano
    assert (live.cleaned, live.cleaned_count, live.edited) == ([], 0, True)
    assert live.clean_gen == 5                                          # una pulizia vecchia non rimpiazza il testo


def test_applica_normalizza_i_fine_riga_e_toglie_i_vuoti_ai_bordi(live):
    assert gui._apply_edit("\r\n\r\nUno.\r\nDue.\r\n\r\n", "") is None
    assert live.lines == ["Uno.", "Due."]


def test_applica_tratta_le_righe_di_soli_spazi_come_righe_vuote(live):
    # Una riga di soli spazi non è `:empty` per il CSS: senza questa regola il paragrafo sparirebbe alla vista.
    assert gui._apply_edit("  \n\t \nUno.  \n   \nDue.\n \n", "") is None
    assert live.lines == ["Uno.", "", "Due."]


def test_applica_senza_aver_cambiato_nulla_non_tocca_lo_stato(live):
    # Modifica + Applica senza digitare: il blocco Originale/Ripulito resta e la pulizia non si sospende.
    live.lines, live.cleaned, live.cleaned_count, live.clean_gen = ["Ehm, uno."], ["Uno."], 1, 3
    base = gui._transcript_text()
    assert gui._apply_edit(base, base) is None
    assert (live.lines, live.cleaned, live.cleaned_count, live.edited, live.clean_gen) == (["Ehm, uno."], ["Uno."], 1, False, 3)
    assert "Originale" in gui._render_transcript() and "Modificato a mano" not in gui._render_transcript()


def test_applica_con_testo_vuoto_su_testo_vuoto_non_sospende_la_pulizia(live):
    assert gui._apply_edit("", "") is None
    assert (live.lines, live.edited) == ([], False)


def test_applica_un_testo_vuoto_equivale_a_pulisci(live):
    live.lines, live.edited = ["Uno."], True
    assert gui._apply_edit(" \n  \n", "Uno.") is None
    assert (live.lines, live.edited) == ([], False)                     # nessun testo da proteggere: la pulizia torna attiva


def test_applica_e_rifiutato_se_l_ascolto_o_la_pulizia_sono_ripartiti(live):
    live.lines = ["Uno."]
    for state, cleaning in (("loading", False), ("listening", False), ("stopping", False), ("idle", True)):
        live.state, live.cleaning = state, cleaning
        assert gui._apply_edit("Cambiato.", "Uno.") is not None
        assert (live.lines, live.edited) == (["Uno."], False)           # il testo non si tocca


def test_applica_e_rifiutato_se_un_altra_scheda_ha_cambiato_il_testo(live):
    # Scheda A apre l'editor su «Uno.»; la scheda B registra «Due.» e ferma; poi A preme Applica.
    live.lines = ["Uno."]
    base = gui._transcript_text()
    live.lines.append("Due.")
    reason = gui._apply_edit("Uno modificato.", base)
    assert reason is not None and "scheda" in reason
    assert live.lines == ["Uno.", "Due."] and not live.edited           # la frase di B non si perde


def test_dopo_una_modifica_lo_stop_non_chiede_la_pulizia(live):
    live.lines = ["Ehm, uno."]
    assert gui._apply_edit("Uno.", "Ehm, uno.") is None
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", True, 0
    live.lines.append("Ehm, due.")                                      # frase registrata dopo la modifica
    gui._apply_live_event(LiveEvent("stopped"))
    assert not live.clean_requested
    assert gui._transcript_text() == "Uno.\nEhm, due."                   # resta com'è, senza passare da Claude


def test_pulisci_riaccende_la_pulizia_automatica(live):
    live.lines = ["Ehm, uno."]
    gui._apply_edit("Uno.", "Ehm, uno.")
    gui._clear_transcript()
    assert not live.edited
    live.state, live.clean_on_stop, live.lines_at_start = "stopping", True, 0
    live.lines.append("Ehm, due.")
    gui._apply_live_event(LiveEvent("stopped"))
    assert live.clean_requested


def test_un_risultato_di_pulizia_arrivato_dopo_la_modifica_viene_scartato(live):
    live.lines, live.clean_gen = ["Ehm, uno."], 1
    gui._apply_edit("Uno a mano.", "Ehm, uno.")
    assert gui._apply_clean_event((1, "done", (["Uno di Claude."], 1))) is None
    assert gui._transcript_text() == "Uno a mano."


def test_il_testo_modificato_e_protetto_dall_html_e_ha_la_didascalia(live):
    live.lines = ["x"]
    gui._apply_edit("<script>alert(1)</script> & altro", "x")
    rendered = gui._render_transcript()
    assert "<script>" not in rendered and "&lt;script&gt;" in rendered and "&amp;" in rendered
    assert rendered.index("Modificato a mano") < rendered.index("&lt;script&gt;")
    assert "sospesa" in rendered                                         # dice perché la casella non fa più nulla


def test_senza_modifica_non_c_e_didascalia(live):
    live.lines = ["Uno."]
    assert "Modificato a mano" not in gui._render_transcript()


def test_una_riga_vuota_resta_una_riga_nel_blocco(live):
    live.lines = ["x"]
    gui._apply_edit("Uno.\n\nDue.", "x")
    assert '<div class="vox-line"></div>' in gui._render_transcript()   # il CSS le dà un'altezza


# --- caricamento anticipato dei modelli e blocco del pulsante Registra ---------------------

def test_registra_e_bloccato_finche_i_modelli_non_sono_pronti():
    label, icon, color, enabled = gui._record_button("idle", False, "loading")
    assert (label, enabled) == ("Preparo...", False)
    assert gui._record_button("idle", False, "ready") == ("Registra", "mic", "primary", True)


def test_se_il_caricamento_dei_modelli_fallisce_registra_si_sblocca():
    # «Registra» riproverà a caricarli e dirà l'errore: bloccarlo per sempre sarebbe peggio.
    assert gui._record_button("idle", False, "error") == ("Registra", "mic", "primary", True)


def test_gli_altri_stati_del_pulsante_non_dipendono_dai_modelli():
    for warm in ("loading", "ready", "error"):
        assert gui._record_button("loading", False, warm)[::3] == ("Annulla", True)   # (etichetta, abilitato)
        assert gui._record_button("listening", False, warm)[::3] == ("Ferma", True)
        assert gui._record_button("stopping", False, warm)[::3] == ("Chiusura...", False)
    assert gui._record_button("idle", True, "ready")[3] is False   # un job di file è in corso


class FakeStt:
    def __init__(self, fail: Exception | None = None):
        self.loaded: list[str] = []
        self.fail = fail

    def ensure_loaded(self, name):
        if self.fail:
            raise self.fail
        self.loaded.append(name)


def test_il_caricamento_anticipato_porta_in_memoria_i_modelli_e_sblocca(monkeypatch):
    stt, vad_calls = FakeStt(), []
    monkeypatch.setattr(gui, "_transcriber", stt)
    monkeypatch.setattr(gui, "silero_vad", lambda: vad_calls.append(1))
    monkeypatch.setattr(gui, "_warm", gui._Warmup())
    gui._warm_up()
    assert stt.loaded == ["base", "small"]          # i modelli di tutte le qualità, ciascuno una volta
    assert vad_calls == [1]
    assert gui._warm.state == "ready" and gui._warm.error == ""


def test_il_caricamento_anticipato_fallito_sblocca_e_avvisa_una_sola_volta(live, monkeypatch):
    monkeypatch.setattr(gui, "_transcriber", FakeStt(fail=OSError("rete assente")))
    monkeypatch.setattr(gui, "_warm", gui._Warmup())
    gui._warm_up()
    assert gui._warm.state == "error"
    gui._apply_pending()
    gui._apply_pending()                              # il secondo giro non ripete l'avviso
    assert [(n.kind, "rete assente" in n.message) for n in gui._notes] == [("warning", True)]
    assert gui._warm.error == ""


def test_il_caricamento_anticipato_parte_all_avvio_dell_app(monkeypatch):
    started: list[tuple] = []
    monkeypatch.setattr(gui.app, "on_startup", lambda handler: started.append(("startup", handler)))
    monkeypatch.setattr(gui.app, "on_shutdown", lambda handler: None)
    monkeypatch.setattr(gui.app, "timer", lambda *a, **k: None)
    monkeypatch.setattr(gui.ui, "run", lambda *a, **k: None)
    monkeypatch.setattr(gui, "_options", gui._Options())   # run() lo modifica: non deve restare tra i test
    gui.run(browser=True, open_browser=False)
    assert started == [("startup", gui._start_warmup)]


def test_due_chiamate_insieme_creano_un_solo_transcriber(monkeypatch):
    created: list[int] = []

    class SlowTranscriber:
        def __init__(self):
            created.append(1)
            time.sleep(0.2)            # allarga la finestra in cui una seconda chiamata potrebbe inserirsi

    monkeypatch.setattr(gui, "Transcriber", SlowTranscriber)
    monkeypatch.setattr(gui, "_transcriber", None)
    results: list[object] = []
    threads = [threading.Thread(target=lambda: results.append(gui._get_transcriber())) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(created) == 1 and len({id(r) for r in results}) == 1


def test_la_scelta_della_casella_sta_nello_stato_non_nella_pagina(live):
    assert live.clean_enabled is True          # accesa di default
    gui._set_clean_enabled(False)
    assert live.clean_enabled is False         # un ricaricamento della pagina la ritrova spenta
