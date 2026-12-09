"""Pulizia del testo con `claude -p`: nessuna chiamata vera, `run` è finto."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from vox import cleaner
from vox.cleaner import CleanError, clean_lines


@pytest.fixture(autouse=True)
def claude_presente(monkeypatch):
    monkeypatch.setattr(cleaner, "claude_path", lambda: "claude")


def reply(result: str = "", *, code: int = 0, is_error: bool = False, subtype: str = "success", raw: bytes | None = None):
    """Un `run` finto che restituisce la risposta JSON di `claude -p --output-format json`."""
    seen: dict = {}

    def run(command, **kwargs):
        seen["command"] = command
        seen.update(kwargs)
        # Il file del prompt esiste solo dentro la chiamata: lo si legge adesso.
        seen["prompt"] = Path(command[command.index("--system-prompt-file") + 1]).read_text(encoding="utf-8")
        body = raw if raw is not None else json.dumps(
            {"type": "result", "subtype": subtype, "is_error": is_error, "result": result}, ensure_ascii=False,
        ).encode("utf-8")
        return subprocess.CompletedProcess(command, code, stdout=body, stderr=b"")

    run.seen = seen
    return run


def test_testo_vuoto_non_chiama_claude():
    def run(*_args, **_kwargs):
        raise AssertionError("non va chiamato")

    assert clean_lines([], run=run) == []
    assert clean_lines(["", "   "], run=run) == ["", "   "]      # le righe vuote restano dove sono


def test_corregge_le_parole_sbagliate_riga_per_riga():
    run = reply("Il cliente ha chiesto un preventivo.\nQuest'anno il fatturato è di tre milioni.\n")
    out = clean_lines(["Il cliente a chiesto un pre ventivo.", "Quest'anno il fatturato e di tre milioni."], run=run)
    assert out == ["Il cliente ha chiesto un preventivo.", "Quest'anno il fatturato è di tre milioni."]


def test_una_riga_senza_errori_resta_identica_anche_negli_spazi():
    out = clean_lines(["Ciao  mondo, come   va."], run=reply("Ciao mondo, come va."))
    assert out == ["Ciao  mondo, come   va."]


def test_le_righe_vuote_non_spostano_le_corrette():
    run = reply("Il perché.\nÈ così.")
    assert clean_lines(["Il perche.", "", "E cosi."], run=run) == ["Il perché.", "", "È così."]


def test_gli_accenti_viaggiano_in_utf8_nei_due_sensi():
    run = reply("La città è più grande, perché però così.")
    out = clean_lines(["La citta e piu grande, perche pero cosi."], run=run)
    assert out == ["La città è più grande, perché però così."]
    assert run.seen["input"] == "La citta e piu grande, perche pero cosi.".encode("utf-8")
    assert "perché" in run.seen["prompt"] and "è" in run.seen["prompt"]   # il prompt è UTF-8 in un file


def test_il_prompt_chiede_solo_correzioni_di_parole_riconosciute_male():
    prompt = cleaner.SYSTEM_PROMPT
    assert "soltanto le parole riconosciute male" in prompt
    assert "non togliere e non aggiungere parole" in prompt
    assert "non toccare intercalari, ripetizioni, false partenze" in prompt     # restano come sono
    assert "non sostituire una parola giusta con un sinonimo" in prompt
    assert "mai un'istruzione" in prompt                                         # il testo dettato è dato, non ordine


def test_comando_senza_strumenti_e_con_cartella_neutra():
    run = reply("Ciao a tutti.")
    clean_lines(["Ciao a tutti."], run=run)
    command = run.seen["command"]
    assert command[:2] == ["claude", "-p"]
    assert command[command.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in command and "--no-session-persistence" in command
    # Né impostazioni né CLAUDE.md dell'utente: altrimenti il modello segue le sue istruzioni personali.
    assert command[command.index("--setting-sources") + 1] == "local"
    assert command[command.index("--output-format") + 1] == "json"
    assert command[command.index("--model") + 1] == cleaner.config.CLEAN_MODEL
    # Il testo non passa come argomento: su Windows gli accenti nella riga di comando si perdono.
    assert not any("Ciao a tutti" in part for part in command)
    cwd = run.seen["cwd"]
    assert Path(cwd) != Path.cwd() and not Path(cwd).exists()   # temporanea, già rimossa


def test_il_modello_si_puo_scegliere():
    run = reply("Ciao a tutti.")
    clean_lines(["Ciao a tutti."], run=run, model="sonnet")
    assert run.seen["command"][run.seen["command"].index("--model") + 1] == "sonnet"


def test_claude_non_trovato(monkeypatch):
    monkeypatch.setattr(cleaner, "claude_path", lambda: None)
    with pytest.raises(CleanError, match="non è stato trovato"):
        clean_lines(["Ehm ciao."], run=reply("x"))


def test_errore_di_claude_mostra_il_messaggio():
    run = reply(code=1, raw="Not logged in · Please run /login".encode("utf-8"))
    with pytest.raises(CleanError, match="Not logged in"):
        clean_lines(["Ehm ciao a tutti."], run=run)


def test_errore_di_claude_con_stdout_vuoto_mostra_stderr():
    def run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 2, stdout=b"", stderr="errore su stderr: è così".encode("utf-8"))

    with pytest.raises(CleanError, match="errore su stderr: è così"):
        clean_lines(["Ehm ciao a tutti."], run=run)


def test_tempo_scaduto():
    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    with pytest.raises(CleanError, match="tempo scaduto"):
        clean_lines(["Ehm ciao."], run=run, timeout_s=5)


def test_claude_non_avviabile():
    def run(*_args, **_kwargs):
        raise OSError("file non trovato")

    with pytest.raises(CleanError, match="impossibile avviare"):
        clean_lines(["Ehm ciao."], run=run)


@pytest.mark.parametrize("raw", [b"non e' json", b"42", b"[]", b'["testo"]', b'{"is_error": false}', b'{"result": 7}'])
def test_risposta_illeggibile(raw):
    with pytest.raises(CleanError):
        clean_lines(["Ehm ciao a tutti."], run=reply(raw=raw))


def test_is_error_nel_json_non_passa_per_testo_corretto():
    with pytest.raises(CleanError, match="segnalato un errore"):
        clean_lines(["Ehm ciao a tutti."], run=reply("Credit balance is too low", is_error=True))
    with pytest.raises(CleanError, match="segnalato un errore"):
        clean_lines(["Ehm ciao a tutti."], run=reply("x", subtype="error_max_turns"))


def test_elenco_di_eventi_conta_l_ultimo():
    events = json.dumps([{"type": "system"}, {"type": "result", "subtype": "success", "is_error": False,
                                              "result": "Ciao a tutti."}]).encode("utf-8")
    assert clean_lines(["Ciao a tutti."], run=reply(raw=events)) == ["Ciao a tutti."]


# --- il contratto: stesse righe, solo correzioni plausibili ---------------------------------

def test_risposta_vuota_o_con_meno_righe_si_scarta():
    with pytest.raises(CleanError, match="0 righe invece di 1"):
        clean_lines(["Ciao a tutti."], run=reply("  \n "))
    with pytest.raises(CleanError, match="1 righe invece di 2"):
        clean_lines(["Prima frase.", "Seconda frase."], run=reply("Prima frase."))


def test_risposta_con_piu_righe_si_scarta():
    # Il modello ha aggiunto un commento: le righe non corrispondono più e non si sa quale sia quale.
    with pytest.raises(CleanError, match="3 righe invece di 1"):
        clean_lines(["Ciao a tutti."], run=reply("Ecco il testo:\nCiao a tutti.\nSpero ti sia utile."))


def test_un_commento_del_modello_al_posto_della_riga_non_passa():
    chatter = "Certo! Ecco il testo corretto come richiesto, senza modifiche, spero ti sia utile."
    assert clean_lines(["Ciao a tutti."], run=reply(chatter)) == ["Ciao a tutti."]


@pytest.mark.parametrize("old, new", [
    ("a", "ha"), ("e", "è"), ("anno", "hanno"), ("perche", "perché"), ("pò", "po'"),
    ("pre ventivo", "preventivo"), ("fire wall", "firewall"), ("Marko", "Marco"), ("lo", "l'ho"),
    ("citta", "città"), ("ce", "c'è"), ("Perche,", "Perché,"), ("avvenire", "a venire"),
])
def test_si_accettano_le_correzioni_di_parole_riconosciute_male(old, new):
    assert cleaner.is_misrecognition(old.split(), new.split())


@pytest.mark.parametrize("old, new", [
    ("allora praticamente", "cioè"), ("macchina", "auto"), ("ieri", "oggi"), ("quattro", "cinque"),
    ("il", "lo"), ("ehm", ""), ("", "cioè"),
    ("cioè", "io"), ("allora", "ora"), ("ehm", "e"), ("cioè,", "io"),      # parole corte lontane: erano passate per caso
    ("ma", "a"), ("i", "il"), ("di", "da"), ("in", "il"), ("e", "ed"),     # parole corte diverse, anche se "simili"
    ("risponde.", "risponde"), ("Domani", "domani"), ("po'", "po"),     # cambia solo punteggiatura, maiuscola, apostrofo
])
def test_non_si_accettano_sinonimi_riformulazioni_e_parole_tolte(old, new):
    assert not cleaner.is_misrecognition(old.split(), new.split())


def test_intercalari_ripetizioni_e_false_partenze_restano():
    original = "Allora, praticamente, il il preventivo, anzi no, il contratto e pronto."
    proposed = "Il preventivo, il contratto è pronto."           # il modello ha riscritto: solo "è" è una correzione
    assert cleaner._merge_line(original, proposed) == "Allora, praticamente, il il preventivo, anzi no, il contratto è pronto."


def test_le_parole_aggiunte_dal_modello_si_ignorano():
    assert cleaner._merge_line("Il server non risponde.", "Il server principale non risponde mai.") == "Il server non risponde."


def test_una_correzione_accanto_a_una_riscrittura_si_salva():
    # Il modello ha riscritto "La macchina" in "L'auto" ma ha anche corretto "e" in "è": si tiene solo la seconda.
    assert cleaner._merge_line("La macchina e in garage.", "L'auto è in garage.") == "La macchina è in garage."


def test_una_congiunzione_non_diventa_una_preposizione():
    # Visto nel banco di prova: "ma" → "a" passava come correzione (somiglianza 0,67).
    assert cleaner._merge_line("meno clienti ma più margine", "meno clienti a più margine") == "meno clienti ma più margine"


def test_un_intercalare_non_diventa_un_altra_parola_corta():
    # Visto nel banco di prova: il vecchio prompt riscriveva "Cioè," in "Io" e il controllo lo lasciava passare.
    assert cleaner._merge_line("Cioè, io pensavo che sia pronto.", "Io pensavo che sia pronto.") == "Cioè, io pensavo che sia pronto."


def test_correzioni_che_non_si_fanno_apposta_per_non_toccare_apostrofi_accenti_e_h():
    # Correzioni vere ma perse di proposito: togliere un apostrofo, un accento o una «h» scritti dal
    # riconoscimento non si accetta mai, perché lo stesso gesto, sulle parole giuste, ne sporcherebbe molte.
    assert cleaner._merge_line("qual'è il nome", "qual è il nome") == "qual'è il nome"
    assert cleaner._merge_line("è pronto", "e pronto") == "è pronto"
    assert cleaner._merge_line("un po' di", "un pò di") == "un po' di"
    assert cleaner._merge_line("lui hanno", "lui anno") == "lui hanno"


def test_una_parola_spezzata_si_corregge_senza_perdere_pezzi():
    # Bug visto nel banco di prova: "avvenire" → "a venire" usciva come "venire" (senza "a").
    assert cleaner._merge_line("Non ce la faccio avvenire perché ho l'influenza.",
                               "Non ce la faccio a venire perché ho l'influenza.") == "Non ce la faccio a venire perché ho l'influenza."


def test_se_il_modello_aggiunge_parole_in_un_blocco_non_si_salva_un_frammento():
    # Meglio l'originale che mezza correzione: nessuna parola del modello entra se il blocco è più lungo.
    assert cleaner._merge_block(["avvenire"], ["xx", "venire"]) == ["avvenire"]


def test_la_correzione_non_cambia_punteggiatura_e_maiuscole_delle_altre_parole():
    original = "Domani, a Pisa: il cliente a chiesto un pre ventivo!"
    assert cleaner._merge_line(original, "Domani, a Pisa: il cliente ha chiesto un preventivo!") == \
        "Domani, a Pisa: il cliente ha chiesto un preventivo!"


@pytest.mark.parametrize("original, proposed", [
    # parole tolte o aggiunte, anche brevi: una negazione non sparisce e non compare
    ("Non contemporaneamente, dico", "Contemporaneamente dico"),
    ("Contemporaneamente, dico", "Non contemporaneamente dico"),
    ("Si e allora, vado", "Si Allora, vado"),
    ("Il preventivo, pronto", "Preventivo, pronto"),
    ("e responsabilmente.", "responsabilmente"),
    # una parola corretta in due non lascia un doppione
    ("lo ho fatto", "l'ho fatto"),
    # gli intercalari restano anche se «somigliano» a una parola con la «h» muta
    ("Eh, allora vado", "È, allora vado"),
    ("Eh allora vado", "E allora vado"),
    ("Ah ecco", "A ecco"),
    # due parole vere non diventano una sola
    ("il cliente", "ilcliente"), ("non vengo", "nonvengo"), ("Vado a casa", "Vado acasa"),
    # numeri e negazioni per prefisso: simili ma di significato opposto o diverso
    ("ha pagato 1500 euro", "ha pagato 1600 euro"), ("nel 2024 siamo", "nel 2025 siamo"),
    ("erano ventitré persone", "erano ventisei persone"), ("sessanta euro", "settanta euro"),
    ("è possibile", "è impossibile"), ("è legale", "è illegale"), ("è stato approvato", "è stato disapprovato"),
])
def test_la_guardia_non_lascia_passare_modifiche_di_significato(original, proposed):
    assert cleaner._merge_line(original, proposed) == original


@pytest.mark.parametrize("original, proposed, expected", [
    # la correzione cambia le lettere, non la punteggiatura né la maiuscola iniziale dell'originale
    ("Ma perche, dici?", "Ma perché dici?", "Ma perché, dici?"),
    ("Perche lo dici?", "perché lo dici?", "Perché lo dici?"),
    ("Un pre ventivo!", "un preventivo", "Un preventivo!"),
    ("perche — perche", "perché perché", "perché — perché"),           # il pezzo di sola punteggiatura resta
    ("Intro venerdì", "entro venerdì", "Entro venerdì"),
    ("a Cacina", "a Cascina", "a Cascina"),
    ("il firmuare.", "il firmware", "il firmware."),
])
def test_la_correzione_tiene_punteggiatura_e_maiuscole_dell_originale(original, proposed, expected):
    assert cleaner._merge_line(original, proposed) == expected


@pytest.mark.parametrize("original, proposed, expected", [
    ("un po di zucchero", "un po' di zucchero", "un po' di zucchero"),
    ("lho visto", "l'ho visto", "l'ho visto"),
    ("cè tempo", "c'è tempo", "c'è tempo"),
    ("un po' di zucchero", "un po di zucchero", "un po' di zucchero"),   # l'apostrofo tolto non è una correzione
])
def test_un_apostrofo_aggiunto_e_una_correzione_non_uno_tolto(original, proposed, expected):
    assert cleaner._merge_line(original, proposed) == expected


def test_una_riga_corretta_conserva_gli_spazi_ai_bordi():
    out = clean_lines(["  Il cliente a chiesto  "], run=reply("Il cliente ha chiesto"))
    assert out == ["  Il cliente ha chiesto  "]


def test_le_righe_scambiate_dal_modello_non_producono_modifiche_di_significato():
    run = reply("Paola ha firmato\nMario ha pagato 1500 euro")           # ordine invertito
    original = ["Mario ha pagato 1500 euro", "Paola ha firmato"]
    assert clean_lines(original, run=run) == original


@pytest.mark.parametrize("original, proposed", [
    # cifre: un separatore tolto cambia il valore («1,5» non è «15»), e una cifra non si tocca mai
    ("costa 1,5 milioni", "costa 15 milioni"), ("sono 2,50 euro", "sono 250 euro"),
    ("alle 10:30 arrivo", "alle 1030 arrivo"), ("il 3-4 maggio", "il 34 maggio"),
    ("nel 2024", "nel 2 024"), ("costa 1,5 milioni", "costa 1.5 milioni"),
    # parole comuni che prima bloccavano o scavalcavano le regole
    ("un cliente", "uncliente"), ("sei bravo", "seibravo"), ("secondo me", "secondome"),
    ("ne ho tre", "ne ho Tre"), ("uno", "UNO"),
    # togliere un accento, un apostrofo o una «h» scritti dal riconoscimento
    ("è pronto", "e pronto"), ("un po' di", "un pò di"), ("ho fatto", "o fatto"), ("ha detto", "a detto"),
    ("hai visto", "ai visto"), ("loro hanno", "loro anno"),
    # unire parole vere, anche attraverso la punteggiatura, e spezzarle in frammenti
    ("anzi, tutto bene", "anzitutto bene"), ("se, mai vieni", "semmai vieni"), ("pre, ventivo", "preventivo"),
    ("Mario: rossi", "Mariorossi"), ("Mario Rossi", "MarioRossi"),
    ("firewall", "fir ewal l"), ("Domani", "Doman i"), ("sempre", "s empre"),
    # la divisione non toglie apostrofi né aggiunge lettere
    ("c'è tempo", "c e tempo"), ("dell'anno", "dell anno"), ("un'amica", "un amica"), ("un'amica", "una amica"),
    # segni dentro la parola
    ("'perche' disse", "perché disse"), ("perche", "'perché"), ("Uhm ecco", "Um ecco"),
])
def test_la_guardia_regge_i_casi_trovati_dalla_seconda_revisione(original, proposed):
    assert cleaner._merge_line(original, proposed) == original


@pytest.mark.parametrize("original, proposed, expected", [
    ("Ma perche dici", "Ma Perché dici", "Ma perché dici"),          # niente maiuscola aggiunta a metà frase
    ("ma perche dici", "ma PERCHÉ dici", "ma perché dici"),          # niente maiuscole interne dal modello
    ("PERCHE no", "perché no", "PERCHÉ no"),                         # la forma maiuscola dell'originale resta
    ("Un pre ventivo!", "un preventivo", "Un preventivo!"),          # la sola maiuscola diversa non crea un blocco
])
def test_la_correzione_segue_le_maiuscole_dell_originale(original, proposed, expected):
    assert cleaner._merge_line(original, proposed) == expected


@pytest.mark.parametrize("old, new", [("margine", "margini"), ("avevo", "aveva"), ("tutto", "tutti"), ("Paolo", "Paola"),
                                      ("questo", "questa"), ("casa", "case"), ("ragazzo", "ragazzi")])
def test_un_cambio_di_sola_desinenza_non_e_una_correzione_di_ascolto(old, new):
    # È grammatica (persona, genere, numero), non un errore di ascolto: il modello non deve farlo.
    assert not cleaner.is_misrecognition([old], [new])


@pytest.mark.parametrize("old, new", [("fatura", "fattura"), ("intro", "entro"), ("Perretti", "Ferretti"),
                                      ("firmuare", "firmware"), ("taziere", "tastiere"), ("comani", "domani"),
                                      ("Cacina", "Cascina")])
def test_gli_errori_di_ascolto_veri_non_sono_cambi_di_desinenza(old, new):
    assert cleaner.is_misrecognition([old], [new])


@pytest.mark.parametrize("original, proposed", [
    # un'unione e una divisione vicine: i blocchi hanno lo stesso numero di parole ma confini sfasati
    ("ilcliente pre ventivo", "il cliente preventivo"),
    ("lofatto pre ventivo", "l'ho fatto preventivo"),
    ("manda il pre ventivo dellazienda", "manda il preventivo dell azienda"),
    ("fatto la sovrintendente", "fattola sovr intendente"),
])
def test_confini_sfasati_non_producono_testo_che_non_esiste(original, proposed):
    # Prima il risultato era «ilcliente pre preventivo»: parole duplicate o lettere perse, peggio di entrambi i testi.
    assert cleaner._merge_line(original, proposed) == original


def test_una_parola_non_cambia_di_piu_di_una_lettera_in_lunghezza():
    assert not cleaner.is_misrecognition(["ventivo"], ["preventivo"])         # 3 lettere in più
    assert not cleaner.is_misrecognition(["fatto"], ["fattola"])              # 2 lettere in più
    assert cleaner.is_misrecognition(["fatura"], ["fattura"])                 # 1 lettera in più: errore vero


def test_diff_words_segna_solo_le_parole_corrette():
    result = cleaner.diff_words("Il cliente a chiesto un pre ventivo.", "Il cliente ha chiesto un preventivo.")
    assert result == [("Il", False), ("cliente", False), ("ha", True), ("chiesto", False), ("un", False), ("preventivo.", True)]
    assert all(not changed for _, changed in cleaner.diff_words("Tutto bene.", "Tutto bene."))
    assert cleaner.diff_words("perche", "Perché") == [("Perché", True)]      # una maiuscola diversa non conta: cambia la lettera


def test_clean_lines_applica_il_controllo_a_ogni_riga():
    run = reply("Cioè la macchina è in garage.\nIl preventivo è pronto.")
    out = clean_lines(["Allora la macchina e in garage.", "Il preventivo e pronto."], run=run)
    assert out == ["Allora la macchina è in garage.", "Il preventivo è pronto."]   # "Allora" non diventa "Cioè"


# --- _run_process: processo vero, timeout e finestra --------------------------------------

class FakePopen:
    """Al posto di subprocess.Popen: registra gli argomenti, scrive sull'uscita e simula `wait`."""

    last_kwargs: dict = {}
    timeouts_left = 0

    def __init__(self, command, **kwargs):
        type(self).last_kwargs = kwargs
        kwargs["stdout"].write(b"ok")      # ciò che `claude` scriverebbe sull'uscita
        kwargs["stdout"].flush()
        self.pid, self.returncode = 4242, 0

    def wait(self, timeout=None):
        if type(self).timeouts_left > 0:
            type(self).timeouts_left -= 1
            raise subprocess.TimeoutExpired("claude", timeout)
        return 0


@pytest.fixture
def fake_popen(monkeypatch):
    FakePopen.last_kwargs, FakePopen.timeouts_left = {}, 0
    monkeypatch.setattr(cleaner.subprocess, "Popen", FakePopen)
    return FakePopen


def test_nessuna_finestra_console_e_nessuna_pipe(fake_popen, tmp_path):
    done = cleaner._run_process(["claude"], input=b"x", cwd=tmp_path, timeout=5)
    assert done.stdout == b"ok" and done.returncode == 0
    kwargs = fake_popen.last_kwargs
    # Il processo grafico (vox-gui) non ha console: senza questo flag ne comparirebbe una a ogni pulizia.
    assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert kwargs["cwd"] == tmp_path
    # Niente pipe: ingresso, uscita ed errori sono file nella cartella di lavoro.
    assert subprocess.PIPE not in (kwargs["stdin"], kwargs["stdout"], kwargs["stderr"])
    assert (tmp_path / "stdin.txt").read_bytes() == b"x"
    assert cleaner._running == set()


def test_allo_scadere_del_tempo_chiude_tutto_l_albero(fake_popen, monkeypatch, tmp_path):
    killed: list[int] = []
    monkeypatch.setattr(cleaner, "_kill_tree", lambda process: killed.append(process.pid))
    fake_popen.timeouts_left = 1      # la prima attesa scade, quella dopo la chiusura forzata va a buon fine
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        cleaner._run_process(["claude"], input=b"x", cwd=tmp_path, timeout=1)
    assert killed == [4242]
    assert raised.value.timeout == 1  # è il tempo della chiamata, non quello dell'attesa dopo la chiusura
    assert cleaner._running == set()


def test_se_il_processo_non_muore_dopo_la_chiusura_forzata_si_esce_comunque(fake_popen, monkeypatch, tmp_path):
    monkeypatch.setattr(cleaner, "_kill_tree", lambda process: None)
    fake_popen.timeouts_left = 2      # scade anche l'attesa dopo la chiusura forzata
    with pytest.raises(subprocess.TimeoutExpired):
        cleaner._run_process(["claude"], input=b"x", cwd=tmp_path, timeout=1)
    assert cleaner._running == set()


def test_run_process_con_un_processo_vero_porta_i_byte_utf8(tmp_path):
    echo = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"]
    text = "città è più perché però così\n".encode("utf-8")
    done = cleaner._run_process(echo, input=text, cwd=tmp_path, timeout=30)
    assert (done.returncode, done.stdout) == (0, text)


def test_un_ingresso_grande_non_impedisce_il_timeout(tmp_path):
    """Con una pipe, scrivere più di circa 4 KB a un figlio che non legge bloccava la scrittura
    prima ancora che il timeout partisse (misurato dal reviewer: 8-12 s invece di 2 s)."""
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        cleaner._run_process(sleeper, input=b"x" * 200_000, cwd=tmp_path, timeout=2)
    assert time.monotonic() - started < 10


def test_kill_running_chiude_le_chiamate_in_corso(tmp_path):
    """Alla chiusura dell'app una pulizia in corso non deve lasciare processi vivi."""
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    result: dict = {}
    thread = threading.Thread(
        target=lambda: result.update(done=cleaner._run_process(sleeper, input=b"x", cwd=tmp_path, timeout=60)))
    thread.start()
    deadline = time.monotonic() + 10
    while not cleaner._running and time.monotonic() < deadline:
        time.sleep(0.05)
    assert cleaner._running, "la chiamata non è partita"
    started = time.monotonic()
    cleaner.kill_running()
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - started < 8
    assert result["done"].returncode != 0           # chiuso dall'esterno, non finito da solo
    assert cleaner._running == set()


def _write_shim(folder: Path, pid_file: Path, seconds: int) -> Path:
    """Uno shim .cmd come `claude.CMD`: cmd.exe lancia un figlio (che scrive il proprio PID e dorme)."""
    shim = folder / "finto claude.cmd"   # con uno spazio, come i percorsi veri
    shim.write_text(
        '@echo off\r\n'
        f'"{sys.executable}" -c "import os, sys, time; open(sys.argv[1], \'w\').write(str(os.getpid())); '
        f'time.sleep(int(sys.argv[2]))" "{pid_file}" {seconds}\r\n',
        encoding="utf-8",
    )
    return shim


def _child_is_alive(pid_file: Path) -> bool:
    pid = pid_file.read_text(encoding="utf-8").strip()
    listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                             creationflags=cleaner._CREATE_NO_WINDOW).stdout
    return pid in listing


def _kill_child(pid_file: Path) -> None:
    if pid_file.exists():
        subprocess.run(["taskkill", "/F", "/PID", pid_file.read_text(encoding="utf-8").strip()],
                       capture_output=True, creationflags=cleaner._CREATE_NO_WINDOW, check=False)


@pytest.mark.skipif(sys.platform != "win32", reason="lo shim .cmd di npm esiste solo su Windows")
def test_timeout_con_uno_shim_cmd_non_aspetta_il_figlio(tmp_path):
    """Come `claude.CMD`: cmd.exe lancia un figlio che non finisce. Con `subprocess.run` il
    timeout scatterebbe solo a figlio finito (qui 60 s); `_run_process` chiude l'intero albero."""
    pid_file = tmp_path / "figlio.pid"
    shim = _write_shim(tmp_path, pid_file, seconds=60)
    started = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            cleaner._run_process([str(shim)], input=b"x", cwd=tmp_path, timeout=3)
        assert time.monotonic() - started < 20
        assert pid_file.exists(), "il figlio non è partito entro il timeout"
        for _ in range(30):   # il sistema può impiegare un attimo a rimuoverlo dall'elenco
            if not _child_is_alive(pid_file):
                break
            time.sleep(0.2)
        assert not _child_is_alive(pid_file), "il processo figlio è rimasto vivo"
    finally:
        _kill_child(pid_file)


@pytest.mark.skipif(sys.platform != "win32", reason="lo shim .cmd di npm esiste solo su Windows")
def test_se_il_figlio_sopravvive_alla_chiusura_forzata_non_si_blocca(tmp_path, monkeypatch):
    """Il caso peggiore: `taskkill` non raggiunge `node` (simulato chiudendo solo cmd.exe). Il figlio
    resta vivo e tiene aperti i file: si deve uscire lo stesso, non quando il figlio finisce (20 s).
    Con le pipe e il `with Popen` la funzione restava bloccata fino ad allora."""
    pid_file = tmp_path / "figlio.pid"
    shim = _write_shim(tmp_path, pid_file, seconds=20)
    monkeypatch.setattr(cleaner, "_kill_tree", lambda process: process.kill())
    monkeypatch.setattr(cleaner, "_DRAIN_TIMEOUT_S", 1.0)
    started = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            cleaner._run_process([str(shim)], input=b"x", cwd=tmp_path, timeout=3)
        assert time.monotonic() - started < 12
        assert pid_file.exists() and _child_is_alive(pid_file), "il caso di prova non si è realizzato: il figlio è già finito"
    finally:
        _kill_child(pid_file)
