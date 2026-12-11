# Vox

Voice to text, in italiano e in inglese.

- **Dal microfono, in tempo reale**: mentre parli vedi il testo comparire in grigio, poi
  confermarsi quando fai una pausa.
- **Da file audio**: un file o un'intera cartella, un `.txt` per ogni file.
- **Finestra** e **riga di comando**.

Nasce come estrazione della sola parte "audio → testo" della repo `ai_tools`, che invece
usa un container Docker (una richiesta per volta, nessun live). Qui il riconoscimento gira
tutto in locale e non serve Docker (vedi sotto, per i dettagli tecnici). Fa eccezione la
**pulizia del testo** a fine registrazione (corregge le parole riconosciute male), facoltativa e
accesa di default, che manda il testo ad Anthropic: vedi [Pulizia del testo](#pulizia-del-testo).

## Indice

1. [Installazione](#installazione)
2. [Uso](#uso)
3. [Eseguibile](#eseguibile)
4. [Come funziona il testo live](#come-funziona-il-testo-live)
5. [Configurazione](#configurazione)
6. [Misure](#misure)
7. [Test](#test)
8. [Limiti noti](#limiti-noti)
9. [Struttura](#struttura)

## Installazione

Python 3.12 o più recente (provato con 3.13 su Windows 11).

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**Il venv è legato al percorso della cartella.** L'installazione `-e` e i programmi `vox.exe` e
`vox-gui.exe` (in `.venv\Scripts`) conservano il percorso in cui sono stati creati. Se la cartella
del progetto viene rinominata o spostata (è già successo: da `vToTx` a `vox`), il venv non funziona
più, e in modo poco evidente:

- `vox.exe` e `vox-gui.exe` escono subito, senza finestra e senza messaggi;
- `.\.venv\Scripts\python.exe -m vox.cli gui` dà `No module named 'vox'`.

Rimedio: **ricrea il venv** con i due comandi qui sopra, dalla cartella nuova (serve la rete: i
pacchetti si riscaricano). Per usare l'app nell'attesa, senza toccare il venv, dalla cartella del
progetto:

```powershell
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m vox.cli gui
```

Non servono ffmpeg né Docker: `faster-whisper` decodifica l'audio con PyAV, che include
le librerie FFmpeg. Il primo uso di un modello lo **scarica da Hugging Face** nella cache
dell'utente (`tiny` 75 MB, `base` 141 MB, `small` 464 MB, misurati); poi lavora offline.

La **pulizia del testo** (facoltativa) richiede Claude Code (comando `claude`) installato e con
l'accesso già effettuato. Se `claude` non si trova, la casella nelle Impostazioni resta spenta e
disattivata.

`av` è fissato `<19` in `pyproject.toml`: `faster-whisper 1.2.1` dichiara `av>=11` senza
limite, ma con `av 19` la lettura dei file audio fallisce (`TypeError` su
`metadata_errors`).

**Linux**: non provato. `sounddevice` richiede `libportaudio2` (`sudo apt install libportaudio2`)
e la finestra le librerie Qt descritte nel README di `ai_tools`.

## Uso

Dalla cartella del progetto, **attiva il venv e lancia l'app con un solo comando**:

```powershell
.\.venv\Scripts\Activate.ps1; vox-gui
```

L'attivazione vale per quella finestra di PowerShell: finché resta aperta, `vox` e `vox-gui` si
lanciano senza percorso, ed è così che sono scritti gli esempi della riga di comando più sotto.
Provato in PowerShell. Senza attivare il venv (o se PowerShell rifiuta lo script) si usano i
percorsi completi, come qui sotto.

### Finestra

```powershell
vox-gui                                  # con il venv attivato; la finestra nativa
vox gui --browser                        # nel browser invece che in una finestra nativa
.\.venv\Scripts\vox-gui.exe              # senza attivare: percorso completo (o: .\.venv\Scripts\vox.exe gui)
.\.venv\Scripts\vox.exe gui --browser
```

Una sola schermata, che riempie la finestra qualunque ne sia l'altezza (nessun pulsante
finisce fuori vista):

```
┌ Vox · Voice to text ────────────────── [Da file audio] [Impostazioni] ┐
│ [Registra]  00:12  ▮▮▮▮▯▯  In ascolto               [IT | EN | Auto]   │
│ Testo                [Modifica] [Salva .txt] [Copia] [Pulisci]         │
│ ┌────────────────────────────────────────────────────────────────────┐ │
│ │ testo trascritto: definitivo in nero, provvisorio in grigio        │ │
│ └────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────┘
```

- **Registra** e la **lingua** (Italiano / English / Auto) sono sempre in vista. Il pulsante
  dice lo stato vero: *Preparo...* (bloccato, grigio), *Registra*, *Annulla* (mentre parte),
  *Ferma*, *Chiusura...*. Accanto ci sono il timer e l'indicatore del livello della voce.
- **Modelli caricati all'apertura.** Appena si apre la finestra, i modelli di riconoscimento
  (`base` e `small`, quelli di entrambe le qualità) e il VAD si caricano in background: per circa
  2-3 secondi il pulsante resta **bloccato** su *Preparo...* e lo stato dice «Carico i modelli».
  Quando diventa *Registra* l'ascolto parte subito (0,01-0,12 s misurati con i modelli già in
  memoria; quasi 3 s con i modelli da caricare), senza perdere le prime parole. Se il caricamento
  fallisce (per esempio senza rete al primo avvio) compare un avviso e il pulsante si sblocca
  comunque: *Registra* riprova a caricarli e dice l'errore. Il primo avvio in assoluto scarica i
  modelli (vedi Installazione).
- **Testo**: in testa ci sono **Modifica**, **Salva .txt**, **Copia** e **Pulisci**. Gli ultimi
  tre lavorano sul testo definitivo (quello ripulito, se c'è: vedi
  [Pulizia del testo](#pulizia-del-testo)). Dopo **Ferma** il testo resta.
- **Modifica**: a registrazione ferma (e a pulizia finita) il blocco del testo diventa un'area di
  testo, dove correggi a mano il testo definitivo (il ripulito, se c'è). **Applica** lo rende il
  testo da copiare e salvare, **Annulla** scarta la bozza. Ogni riga è una frase, e le righe vuote
  restano (servono a separare i paragrafi). Mentre modifichi, Registra, Salva .txt, Copia e Pulisci
  sono bloccati. Dopo Applica compare un solo blocco, con l'etichetta «Modificato a mano» e senza più
  il confronto Originale/Ripulito, e **la pulizia automatica è sospesa fino a Pulisci**: le frasi
  registrate dopo restano come sono, senza passare da Claude. Se nel frattempo un'altra scheda ha
  registrato, Applica viene rifiutato e la bozza resta nell'area di testo (selezionala e copiala con
  Ctrl+C). Vale per il testo dal microfono, non per i `.txt` di «Da file audio».
- **Impostazioni**: microfono, qualità (*Bilanciata* o *Veloce*), durata della pausa che
  chiude una frase, salvataggio dell'audio in WAV, pulizia del testo con Claude. Si cambiano
  a registrazione ferma.
- **Da file audio**: finestra a parte con file o cartella, lingua (parte da quella scelta in
  alto), qualità (*Veloce*, *Bilanciata*, *Alta*) e cartella dei `.txt`. I file già trascritti
  si saltano (salvo "Rigenera"). Un file illeggibile non ferma gli altri. Il lavoro prosegue
  anche se chiudi la finestra: il pulsante in alto mostra che è in corso.

Un'attività alla volta: finché registri, "Da file audio" è bloccato, e viceversa.

Nella finestra i livelli di qualità sostituiscono i nomi dei modelli: *Bilanciata* usa `base`
per il provvisorio e `small` per il definitivo; *Veloce* usa `base` per entrambi (non è stata
misurata dal vivo); per i file *Veloce* = `base`, *Bilanciata* = `small`, *Alta* = `medium`.
La riga di comando accetta ancora i nomi dei modelli (anche `tiny` e `turbo`).

**Modalità `--browser`**: il server ascolta solo su `127.0.0.1` (la pagina comanda il microfono
e legge percorsi del disco, non deve essere raggiungibile dalla rete). Lo stato è unico per
tutto il programma: più schede mostrano lo stesso ascolto e lo stesso testo, e **chiudere una
scheda non ferma il microfono**: si ferma con **Ferma** o chiudendo il programma (Ctrl+C).
Nella finestra nativa, chiudere la finestra ferma tutto.

### Pulizia del testo

A fine registrazione (**Ferma**) il testo viene passato a `claude -p` (Claude Code in modalità non
interattiva), che **corregge solo le parole riconosciute male**: omofoni («a» al posto di «ha»,
«e» al posto di «è»), accenti e apostrofi («perche», «giovedi»), parole spezzate o attaccate
(«pre ventivo», «partitaiva»), parole storpiate quando il contesto rende sicura quella giusta.
**Non riscrive e non toglie nulla**: intercalari, ripetizioni, false partenze, punteggiatura e
maiuscole restano come sono («allora praticamente» non diventa «cioè»).

- Una sola chiamata per registrazione, con tutto il testo. Mentre lavora, lo stato dice
  «Fermo. Ripulisco il testo...» e si può già leggere l'originale.
- L'**originale** resta in alto, in grigio; sotto compare il testo **ripulito**, in un altro
  colore. **Salva .txt** e **Copia** usano il ripulito, dove c'è. Poiché la correzione cambia poche
  parole, i due blocchi si somigliano molto: per questo **le parole corrette sono evidenziate in
  giallo** nel blocco «Ripulito». Se non c'erano errori da correggere, i due blocchi sono identici e
  non c'è nessuna evidenziazione.
- Se hai modificato il testo a mano (**Modifica**, **Applica**), la pulizia automatica non parte più
  alle registrazioni successive, finché non premi **Pulisci**: la tua correzione vale più di quella di
  Claude, e non viene rimandata ad Anthropic.
- La casella «Ripulisci il testo con Claude a fine registrazione» è nelle Impostazioni, **accesa
  di default**. Togli la spunta per restare tutto in locale. La scelta vale per tutte le schede e
  resta se ricarichi la pagina, ma **non** tra un avvio e l'altro (le Impostazioni non si salvano):
  a ogni avvio la casella è di nuovo accesa.
- **Il testo trascritto lascia il PC**: va ad Anthropic tramite `claude`. L'audio no.
- **Il contratto lo fa rispettare il codice, non solo il prompt.** La risposta deve avere le stesse
  righe (altrimenti si scarta tutto e resta l'originale, con un avviso). Dentro ogni riga si accetta
  una sostituzione solo se è una parola «pulita» (lettere e apostrofi, mai cifre o segni) e somiglia
  a un errore di ascolto: stessa parola con un accento o un apostrofo in più, parola molto simile
  (somiglianza di almeno 0,75 e al più una lettera di differenza in lunghezza), parola spezzata o attaccata con le stesse lettere; nelle parole
  corte solo la «h» non sentita («a»/«ha», «lo»/«l'ho»). **Non passa mai**: togliere un accento, un
  apostrofo o una «h»; parole tolte o aggiunte (una negazione compresa); un sinonimo; «ma» al posto
  di «a»; due parole vere unite («il cliente» → «ilcliente»); un intercalare cambiato («Eh» →
  «È»); numeri in lettere diversi o cifre diverse («1,5» → «15»); una negazione per prefisso
  («possibile» → «impossibile»); il cambio della sola vocale finale («margine» → «margini»,
  «avevo» → «aveva»), che è grammatica e non ascolto. La parola corretta mantiene la punteggiatura
  e la forma delle maiuscole dell'originale. La prudenza costa qualche correzione vera, persa di
  proposito («qual'è» → «qual è», «madrea» → «madre»): è il compromesso scelto.
- Se la correzione non riesce (accesso non effettuato, tempo scaduto, risposta con un numero di
  righe diverso) resta l'originale e compare un avviso: non fa perdere testo. **Pulisci** scarta
  anche un risultato ancora in arrivo. Le frasi registrate dopo l'ultima correzione restano come
  sono: sotto «Ripulito» una riga dice quante sono, e Copia e Salva .txt le includono.
- `claude` parte in una cartella temporanea e **senza** le impostazioni, gli hook e il `CLAUDE.md`
  personali dell'utente (`--setting-sources local`): senza, il modello li seguirebbe invece di
  correggere. Il testo dettato è trattato come dato, non come istruzione.
- Modello `haiku`, tempo massimo 300 s (`CLEAN_MODEL` e `CLEAN_TIMEOUT_S` in `config.py`). Tempi
  misurati, una sola esecuzione per caso: 6 frasi in circa 3 s; 24 righe in 12-16 s per chiamata
  (la durata cresce con la lunghezza del testo).

**Quanto corregge davvero.** Misurato su un banco di errori veri di Whisper `small` (il modello
del testo definitivo): 24 frasi senza numeri, lette da due voci sintetiche a due velocità, pulite
e con rumore, trascritte e confrontate con il testo di partenza. Delle 105 frasi uniche (80 con
errori, 25 giuste), con le impostazioni finali e una prova con `haiku`:

| Cosa | Risultato |
|---|---|
| Parole sbagliate prima / dopo | 251 → 219: **32 corrette (13%)** |
| Frasi con errori (80) | 12 sistemate del tutto, 14 migliorate in parte, 52 invariate, 0 peggiorate |
| Frasi già giuste (25) | 0 cambiate |
| 12 righe di parlato pieno di intercalari che il vecchio prompt riscriveva tutte | con il nuovo contratto ne cambiano 2, quelle con parole davvero sbagliate |

Corretti: «partitaiva» → «partita IVA», «taziere» → «tastiere», «intro» → «entro», «advocato
Perretti» → «avvocato Ferretti», «avvenire» → «a venire», «Ponte D'Era» → «Pontedera». Non
corretti: le frasi storpiate oltre il riconoscibile («Amio Fariri, Emanuele Mandare, ve lo
diciamo tu» per «A mio parere è meglio rimandare, però decidi tu»), nomi che il testo non permette
di indovinare («Cacina» per «Cascina») e le correzioni troppo lontane dalla parola sentita, che il
controllo rifiuta apposta. Con una versione precedente, un poco meno severa, due prove con `haiku`
corressero il 20% e una con `sonnet` il 20%: un modello più forte non ha migliorato il risultato.
I numeri variano tra una prova e l'altra e il banco è sintetico: non dicono nulla sul parlato
vero del tuo microfono.

### Riga di comando

Con il venv attivato (vedi sopra); altrimenti `.\.venv\Scripts\vox.exe` al posto di `vox`.

```powershell
vox devices                                  # elenca i microfoni
vox live -l it                               # dal microfono; Ctrl+C per fermare
vox live -l auto --final-model base --wav registrazione.wav
vox file registrazioni\ -l en -m small -o C:\Testi
vox file nota.m4a --overwrite
vox live --from-file audio.wav              # prova senza parlare: usa un file come microfono
```

Codici di uscita: `0` ok, `1` errore, `130` interrotto.

## Eseguibile

`dist\Vox.exe` è un unico file per Windows (PyInstaller, come `Friedrich.exe` di md_viewer), senza
console e con l'icona di Vox: si apre con un doppio clic ed è pensato per non richiedere Python sul PC (non provato su un
PC che non ce l'ha). Contiene la
finestra; `vox live`, `vox file` e `vox devices` restano nel venv.

Per costruirlo (dalla cartella del progetto):

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\.venv\Scripts\python.exe -m PyInstaller vox.spec --noconfirm --clean
```

Dura un paio di minuti e produce circa 124 MiB. `build\` e `dist\` sono ignorati da git.
L'icona `app_icon.ico` è già nel repository; per rifarla:
`.\.venv\Scripts\python.exe scripts\generate_icon.py` (disegna un microfono con Pillow).
Chiudi `Vox.exe` prima di ricostruire: un exe in esecuzione blocca `dist\`.

Cosa c'è da sapere:

- **I modelli non sono nell'exe.** Al primo avvio `base` e `small` (circa 600 MB) si scaricano da
  Hugging Face nella cache dell'utente, come dal venv. La rete serve solo la prima volta.
- **L'avvio è lento.** L'exe è un file unico (*onefile*): a ogni avvio si estrae in una cartella
  temporanea, e la finestra compare dopo circa 8-9 s su questo PC (modelli già in cache). La cartella
  `%TEMP%\_MEI...` sparisce alla chiusura normale; se il processo viene ucciso resta lì (circa 300 MB ciascuna)
  e si può cancellare. Se l'attesa pesa, in `vox.spec` si passa a una cartella (*onedir*).
- **Il log è l'unico posto dove vedere cosa succede.** Senza console l'output va in
  `%LOCALAPPDATA%\Vox\vox.log` (all'avvio, se supera 1 MB, diventa `vox.log.1`): errori, avvisi di Hugging Face e
  l'avanzamento del download.
- **Con argomenti passa alla riga di comando**: `Vox.exe gui --browser --no-open --port 8099`.
  I comandi che stampano (`devices`, `file`) scrivono nel log e non sul terminale: usali dal venv.
  Un argomento non valido (anche un file trascinato sull'icona) non apre nessuna finestra: l'errore
  è nel log.
- **Non è firmato.** SmartScreen o Defender possono avvisare o bloccare un exe non firmato di questa
  dimensione. Non è stato provato su un altro PC.
- **La pulizia con Claude** resta com'è: serve `claude` nel `PATH` dell'utente. Senza, la casella
  nelle Impostazioni è disattivata (provato con l'exe).

File coinvolti: `vox.spec`, `vox_exe.py` (ingresso dell'exe), `app_icon.ico`,
`scripts/generate_icon.py`. Dettagli in [docs/technical-analysis.md](docs/technical-analysis.md#141-windows-executable).

## Come funziona il testo live

Whisper non lavora in streaming: il "live" si ottiene a livelli.

```mermaid
flowchart LR
    MIC[Microfono 16 kHz] --> CTRL[Thread di controllo: VAD Silero e segmentazione in frasi]
    CTRL -->|ogni circa 1 s di parlato| PROV[Provvisorio: modello base, beam 1]
    CTRL -->|pausa: frase chiusa| FIN[Definitivo: modello small, beam 5]
    PROV --> W[Worker Whisper unico: il definitivo ha la precedenza]
    FIN --> W
    W --> UI[Finestra o CLI]
```

- **Provvisorio**: mentre parli, ogni secondo circa la frase in corso viene ritrascritta
  con un modello piccolo. Può cambiare man mano.
- **Definitivo**: dopo una pausa (700 ms di default) la frase intera viene ritrascritta con
  un modello migliore e sostituisce il provvisorio. Le frasi definitive non si perdono mai;
  dei provvisori ne resta in coda solo l'ultimo.
- **Un solo worker**: i due modelli non si contendono la CPU.
- **Frasi lunghe**: oltre 15 s basta una pausa da 250 ms per chiuderle; a 25 s il taglio è
  forzato (Whisper lavora su finestre da 30 s) e la frase riprende senza ripetere audio.
- **Rumore**: parlato sotto 250 ms o frasi senza parlato nuovo non fanno lavorare Whisper.
- **Lingua `auto`**: il definitivo la rileva da solo; il provvisorio segue quella
  dell'ultima frase definitiva, perché su pochi secondi di audio il rilevamento sbaglia più spesso.

## Configurazione

| Cosa | Dove | Default |
|---|---|---|
| Cartella di output | variabile `VOX_OUTPUT`, `--output-dir` | `<Documenti>\Vox` |
| Modelli disponibili | `config.MODELS` | tiny, base, small, medium, turbo |
| Modello provvisorio / definitivo / file | `config.py`, GUI, CLI | base / small / small |
| Thread della CPU | `config.cpu_threads()` | `min(8, core logici)` |
| Soglie del VAD, pausa, limiti, intervallo del provvisorio | `SegmenterConfig` in `segmenter.py` | vedi il file |
| Pulizia del testo: modello, tempo massimo | `config.CLEAN_MODEL`, `config.CLEAN_TIMEOUT_S` | haiku, 300 s |
| Pulizia del testo: accesa o spenta | casella nelle Impostazioni | accesa (se `claude` c'è) |

## Misure

Misurate su un portatile con Intel i5-1335U (12 thread logici, nessuna GPU), 32 GB di RAM,
CPU in `int8`, `cpu_threads=8`. Script: `scripts/bench_models.py`.

| Modello / uso | Finestra | Italiano | Inglese |
|---|---|---|---|
| `tiny`, beam 1 | 4 s | 0,36 s | 0,30 s |
| `base`, beam 1 (provvisorio) | 4 s | 0,62 s | 0,56 s |
| `small`, beam 1 | 4 s | 2,02 s | 1,85 s |
| `base`, beam 5 | 10 s | 0,92 s | 0,61 s |
| `small`, beam 5 (definitivo) | 10 s | 2,83 s | 2,00 s |

- Il tempo per chiamata cambia poco con la durata dell'audio: `base` impiega circa 0,6 s anche
  su 4 s di audio. Per questo il provvisorio non può aggiornarsi più spesso di così e `small`
  (circa 2 s a chiamata) non può guidare il testo live.
- Con 4 thread invece di 8 i tempi salgono in genere del 25-30%.
- Ogni cella è **una sola esecuzione** su un brano pulito: indicativa, non una statistica.

### Simulazione live con i modelli veri

`vox live --from-file`, al ritmo reale, con VAD Silero, `base` per il provvisorio e `small`
per il definitivo, entrambi caricati e attivi insieme (stessa macchina, `cpu_threads=8`):

| Audio | Frasi definitive | Provvisori | Decodifica definitivo, media (max) | Dalla pausa al testo definitivo, media (max) | Decodifica provvisorio, media (max) | Coda max |
|---|---|---|---|---|---|---|
| Italiano, 78 s di parlato continuo | 5 | 65 | 3,47 s (4,15) | 3,70 s (4,59) | 0,74 s (0,95) | 2 |
| Inglese, 128 s con molte pause | 29 | 57 | 2,10 s (2,42) | 2,42 s (3,17) | 0,75 s (2,73) | 2 |

Numeri rimisurati sul codice finale (dopo la correzione del VAD): sono in linea con una
prima misura fatta prima, quindi la correzione non cambia i tempi.

- Nessuna frase persa, nessun avviso di ritardo, nessun testo inventato sulle pause (verifica
  a occhio sul testo prodotto, non automatica).
- **Il testo definitivo arriva circa 2,4 s dopo la pausa con frasi brevi e circa 3,7 s (fino a
  4,6 s) con frasi lunghe (15-25 s)**, più i 700 ms della pausa stessa. Il provvisorio invece
  compare durante il parlato, con un ritardo di circa 1-2 s. Con `base` come modello definitivo
  l'attesa scenderebbe (nel benchmark `base` con beam 5 impiega circa 1 s), a scapito della
  qualità: non provato dal vivo.
- Il provvisorio è più lento che nel benchmark (circa 0,75 s contro 0,6 s) perché lavora su
  tutta la frase in corso, fino a 15-25 s di audio, non su 4 s.
- Con molte pause lunghe a metà frase (inglese di prova) le frasi si spezzano a ogni pausa;
  allungare la pausa nelle Impostazioni riduce il problema.
- Il parlato di prova è registrato e pulito: **non** dice nulla sul microfono del portatile.

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest
```

I test non usano modelli né microfono: il VAD è finto (decide dall'ampiezza del segnale),
quindi la segmentazione e il motore multi-thread si provano in modo deterministico.

## Limiti noti

- **Provato** su Windows con un microfono reale solo fino all'apertura dello stream a 16 kHz;
  la qualità del riconoscimento dal microfono del portatile (rumore, distanza) **non è stata
  misurata**. La prova "live" completa è stata fatta con file audio al ritmo reale
  (`--from-file`, e `gui --simulate-file` per la finestra).
- **Finestra nativa**: la GUI è stata verificata a fondo nel browser (modalità `--browser`);
  la finestra nativa (pywebview) è stata solo avviata, e i selettori di file e il salvataggio
  con la finestra di dialogo di sistema non sono stati provati. Lo stesso vale per **Modifica**,
  provato solo in Chrome senza finestra (headless), compreso il caso di due schede.
- **Modifica**: una bozza non applicata si perde se ricarichi la pagina. Dopo Applica non c'è
  annullamento (solo Pulisci azzera tutto). La pulizia automatica resta sospesa per tutto il testo
  fino a Pulisci, anche per le frasi registrate dopo: non si può ripulire solo la parte nuova.
- **Microfono muto o scollegato**: dopo 3 s senza audio compare un avviso, ma l'ascolto non si
  ferma da solo. Se il sistema perde audio (computer sotto carico) compare un altro avviso.
  Se l'ascolto si interrompe per un errore, la frase in corso non viene trascritta. Non è stato
  provato che **Ferma** risponda se il microfono viene scollegato durante l'ascolto.
- **Primo scaricamento di un modello**: non si può interrompere; premere Ferma in quel momento
  annulla solo a caricamento finito.
- **Auto**: su frasi brevi il rilevamento della lingua può sbagliare.
- **Modelli medium e turbo**: pensati per i file; dal vivo su CPU sono troppo lenti.
- **Uso prolungato**: su un portatile a basso consumo il calo di prestazioni per il calore è
  possibile e non è stato misurato oltre qualche minuto.
- **Le due lingue nella stessa frase** non sono gestite: Whisper sceglie una lingua per frase.
- **Pulizia del testo**: corregge circa il 13-20% delle parole sbagliate sul banco sintetico (vedi
  Uso), non il parlato vero del microfono, e non le frasi troppo storpiate per essere riconosciute.
  L'originale resta sempre visibile per controllare. Il risultato può cambiare da una chiamata
  all'altra sullo stesso testo. Il controllo non distingue un errore di
  ascolto da un verbo o un nome simile con una lettera diversa in mezzo («perso» → «preso»), e non
  vede due correzioni vicine (una può andare persa) né due parole comuni unite in una. L'attesa
  dopo **Ferma** cresce con la lunghezza del testo. Se una seconda registrazione parte con la
  casella spenta, il ripulito resta quello delle frasi precedenti e le frasi nuove restano
  originali. Se fai Registra e Ferma mentre una correzione è ancora in corso, la prima viene
  scartata: se la seconda fallisce, il lavoro della prima non si recupera (il testo originale sì).
  Allo scadere del tempo massimo, e alla chiusura dell'app, viene chiuso anche il processo `node`
  lanciato da `claude.CMD` (provato con uno shim `.cmd` e con processi di prova, non con una vera
  richiesta bloccata).
- **Linux e macOS**: non provati.
- **Eseguibile**: costruito dalla cartella di lavoro, quindi comprende anche le modifiche non
  ancora salvate in git. Provato solo su questo PC, dove Python è installato: non su un PC pulito.
  Verificato: la finestra si apre e si chiude pulita, `file` dà lo stesso testo del venv, i
  microfoni vengono elencati, il primo scaricamento di un modello da una cache vuota funziona
  (provato con `tiny`). **Non verificato**: l'ascolto dal microfono vero. L'ascolto simulato nella
  finestra nativa è stato ripetuto 5 volte: 2 complete, 1 ferma alla seconda frase dopo averla
  tagliata (non riprodotta e non spiegata), 2 non leggibili dallo script di prova.

## Struttura

```
src/vox/
├── config.py        # costanti e default
├── segmenter.py     # frasi dal parlato (VAD), logica pura e testabile
├── audio.py         # microfono (sounddevice) e file come sorgente di prova
├── transcriber.py   # faster-whisper: carica i modelli e trascrive
├── live.py          # motore live: thread di controllo, worker, eventi
├── files.py         # trascrizione di file e cartelle
├── cleaner.py       # correzione delle parole sbagliate con `claude -p` (facoltativa)
├── cli.py           # vox live | file | devices | gui
└── ui/app.py        # finestra NiceGUI
scripts/bench_models.py
scripts/generate_icon.py   # disegna app_icon.ico (Pillow, extra `build`)
tests/
vox_exe.py           # ingresso di Vox.exe (log, freeze_support, finestra o CLI)
vox.spec             # PyInstaller: dist\Vox.exe
app_icon.ico         # icona dell'exe
```
