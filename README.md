# Vox

Voice to text, in italiano e in inglese.

- **Dal microfono, in tempo reale**: mentre parli vedi il testo comparire in grigio, poi
  confermarsi quando fai una pausa.
- **Da file audio**: un file o un'intera cartella, un `.txt` per ogni file.
- **Finestra** e **riga di comando**.

Nasce come estrazione della sola parte "audio → testo" della repo `ai_tools`, che invece
usa un container Docker (una richiesta per volta, nessun live). Qui tutto gira in locale e
non serve Docker (vedi sotto, per i dettagli tecnici).

## Indice

1. [Installazione](#installazione)
2. [Uso](#uso)
3. [Come funziona il testo live](#come-funziona-il-testo-live)
4. [Configurazione](#configurazione)
5. [Misure](#misure)
6. [Test](#test)
7. [Limiti noti](#limiti-noti)
8. [Struttura](#struttura)

## Installazione

Python 3.12 o più recente (provato con 3.13 su Windows 11).

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Non servono ffmpeg né Docker: `faster-whisper` decodifica l'audio con PyAV, che include
le librerie FFmpeg. Il primo uso di un modello lo **scarica da Hugging Face** nella cache
dell'utente (`tiny` 75 MB, `base` 141 MB, `small` 464 MB, misurati); poi lavora offline.

`av` è fissato `<19` in `pyproject.toml`: `faster-whisper 1.2.1` dichiara `av>=11` senza
limite, ma con `av 19` la lettura dei file audio fallisce (`TypeError` su
`metadata_errors`).

**Linux**: non provato. `sounddevice` richiede `libportaudio2` (`sudo apt install libportaudio2`)
e la finestra le librerie Qt descritte nel README di `ai_tools`.

## Uso

### Finestra

```powershell
.\.venv\Scripts\vox-gui.exe          # oppure: .\.venv\Scripts\vox.exe gui
.\.venv\Scripts\vox.exe gui --browser   # nel browser invece che in una finestra nativa
```

Una sola schermata, che riempie la finestra qualunque ne sia l'altezza (nessun pulsante
finisce fuori vista):

```
┌ Vox · Voice to text ────────────────── [Da file audio] [Impostazioni] ┐
│ [Registra]  00:12  ▮▮▮▮▯▯  In ascolto               [IT | EN | Auto]   │
│ Testo                            [Salva .txt] [Copia] [Pulisci]        │
│ ┌────────────────────────────────────────────────────────────────────┐ │
│ │ testo trascritto: definitivo in nero, provvisorio in grigio        │ │
│ └────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────┘
```

- **Registra** e la **lingua** (Italiano / English / Auto) sono sempre in vista. Il pulsante
  dice lo stato vero: *Registra*, *Annulla* (mentre parte), *Ferma*, *Chiusura...*. Accanto
  ci sono il timer e l'indicatore del livello della voce.
- **Testo**: in testa ci sono **Salva .txt**, **Copia** e **Pulisci**, che lavorano sul
  testo definitivo. Dopo **Ferma** il testo resta.
- **Impostazioni**: microfono, qualità (*Bilanciata* o *Veloce*), durata della pausa che
  chiude una frase, salvataggio dell'audio in WAV. Si cambiano a registrazione ferma.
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

### Riga di comando

```powershell
vox devices                                  # elenca i microfoni
vox live -l it                               # dal microfono; Ctrl+C per fermare
vox live -l auto --final-model base --wav registrazione.wav
vox file registrazioni\ -l en -m small -o C:\Testi
vox file nota.m4a --overwrite
vox live --from-file audio.wav              # prova senza parlare: usa un file come microfono
```

Codici di uscita: `0` ok, `1` errore, `130` interrotto.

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
  con la finestra di dialogo di sistema non sono stati provati.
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
- **Linux e macOS**: non provati.

## Struttura

```
src/vox/
├── config.py        # costanti e default
├── segmenter.py     # frasi dal parlato (VAD), logica pura e testabile
├── audio.py         # microfono (sounddevice) e file come sorgente di prova
├── transcriber.py   # faster-whisper: carica i modelli e trascrive
├── live.py          # motore live: thread di controllo, worker, eventi
├── files.py         # trascrizione di file e cartelle
├── cli.py           # vox live | file | devices | gui
└── ui/app.py        # finestra NiceGUI
scripts/bench_models.py
tests/
```
