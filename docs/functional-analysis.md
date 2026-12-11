# Vox: functional analysis

This document describes what Vox does, for whom, and what the user should expect in each situation. It covers features, screens, UI states, functional rules, inputs and outputs, error behaviour as the user sees it, and limitations. It does not describe the code; for that see [technical-analysis.md](technical-analysis.md). The project history and the reasons for the main decisions are in [README.md](README.md).

UI labels are quoted in Italian, as they appear in the application. The English meaning is given once in the glossary in [section 4.1](#41-ui-labels-glossary).

## Table of contents

1. [Purpose](#1-purpose)
2. [Users and actors](#2-users-and-actors)
3. [Features](#3-features)
4. [Screens and UI states](#4-screens-and-ui-states)
5. [Functional rules](#5-functional-rules)
6. [Inputs and outputs](#6-inputs-and-outputs)
7. [Errors and warnings](#7-errors-and-warnings)
8. [Limitations and open points](#8-limitations-and-open-points)
9. [Reference apps](#9-reference-apps)

## 1. Purpose

Vox turns speech into text on the user's own computer, without a cloud service and without Docker.

Two uses:

- **Dictation**: the user speaks into the microphone and sees the text appear while speaking. Text that is still uncertain is shown in grey; text confirmed after a pause is shown in black.
- **File transcription**: the user gives one audio file, or a folder of audio files, and gets one `.txt` file per audio file.

Both uses work in Italian or English, and can detect the language automatically.

## 2. Users and actors

| Actor | Kind | Interacts through | Notes |
|---|---|---|---|
| Dictating user | Person | Window, or browser (`--browser`), or `vox live` | Speaks Italian or English; uses the microphone. |
| Transcription user | Person | "Da file audio" dialog, or `vox file` | Chooses files or folders and an output folder. |
| Developer or tester | Person | `vox live --from-file`, `vox gui --simulate-file` | Runs Vox with a recorded file in place of the microphone, to test without speaking. |
| Microphone | Physical device | Operating system audio input | Opened at 16 kHz, mono. Its absence or failure is reported to the user. |
| Hugging Face model hub | External service | Used by faster-whisper | Only the first use of each model needs it. Vox does not send audio or text to it. |
| Claude Code (`claude -p`) | External service (Anthropic) | Used by the optional text correction | Receives the transcribed text at the end of a recording, when the cleaning option is on (the default). The audio is never sent. See [section 5.12](#512-text-cleaning). |

Vox is a single-user, single-computer application. There are no accounts, no profiles and no sharing between users.

## 3. Features

| ID | Feature | Description | Surface |
|---|---|---|---|
| F1 | Live dictation | Transcribes the microphone while the user speaks, with provisional and final text. | Window, browser, CLI `live` |
| F2 | Language choice | Italiano, English, or Auto (automatic detection). | Window, CLI `--language` |
| F3 | Pause setting | Sets the pause that closes a sentence, 250 to 3000 ms (default 700 ms). | Settings dialog, CLI `--silence-ms` |
| F4 | Quality levels | Balanced (default) or Fast for live use; Fast, Balanced (default) or High for files. | Window, CLI takes model names |
| F5 | Save the audio | Optional WAV recording of what the microphone captured. | Settings dialog, CLI `--wav` |
| F6 | Save, copy, clear | Save the confirmed text to a `.txt` file, copy it to the clipboard, or clear it. | Text panel |
| F7 | File transcription | One file or a folder; one `.txt` per audio file; skips files already done. | "Da file audio" dialog, CLI `file` |
| F8 | Cancel a file job | Stops a running file job; files already written are kept. | "Da file audio" dialog |
| F9 | Microphone choice | Choose the input device, or the system default. | Settings dialog, CLI `live --device` |
| F10 | Device list | Lists microphones. | CLI `devices` |
| F11 | Test without speaking | Uses a recorded file as if it were the microphone. | CLI `live --from-file`, `gui --simulate-file` |
| F12 | Browser mode | Runs the window in a browser on the same computer. | `vox gui --browser` |
| F13 | Text cleaning | At the end of each recording, corrects only the words that the recognition got wrong (homophones, accents, split or joined words, mangled words) with `claude -p`; nothing is removed or rewritten. The original stays above the corrected text. | Settings dialog (checkbox), text panel |
| F14 | Manual editing | Edits the final text by hand in a plain text area, when no recording or cleaning is running. After an edit, the automatic cleaning is suspended until "Pulisci". | Text panel |

## 4. Screens and UI states

### 4.1 UI labels glossary

| Label (Italian, as shown) | English | Where |
|---|---|---|
| Vox / Voice to text | Vox / Voice to text | Header (name and subtitle, not translated) |
| Da file audio | From audio file | Header button; opens the file dialog |
| Impostazioni | Settings | Gear icon in the header (tooltip) |
| Preparo... | Preparing... | Main button, disabled and grey with an hourglass, while the models load after the window opens |
| Carico i modelli (la prima volta li scarica)... | Loading the models (the first time it downloads them)... | Status line while the models load after the window opens |
| Registra | Record | Main button when idle |
| Annulla | Cancel | Main button while the model is loading; file dialog; the editor (discards the draft) |
| Ferma | Stop | Main button while listening |
| Chiusura... | Closing... | Main button while the last sentences are finished |
| Pronto | Ready | Status when idle at start |
| Avvio... | Starting... | Status after Registra, before the engine is ready |
| In ascolto: parla pure. | Listening: go ahead and speak. | Status once the engine is ready |
| Fermo. | Stopped. | Status after stopping |
| Italiano / English / Auto | Italian / English / Auto | Language toggle |
| Testo | Text | Heading of the text panel |
| Testo · modifica in corso | Text · editing in progress | Heading of the text panel while the editor is open |
| Modifica | Edit | Text panel; opens the editor |
| Applica | Apply | Text panel while editing; makes the written text the final text |
| Modificato a mano | Edited by hand | Small caption above the text after an edit was applied |
| Salva .txt | Save .txt | Text panel |
| Copia / Pulisci | Copy / Clear | Text panel |
| Qualità | Quality | Settings and file dialog |
| Bilanciata (consigliata) | Balanced (recommended) | Quality level, default |
| Veloce | Fast | Quality level |
| Alta (più lenta) | High (slower) | File quality level |
| Pausa tra le frasi (ms) | Pause between sentences (ms) | Settings |
| Salva anche l'audio (WAV) | Also save the audio (WAV) | Settings |
| Microfono / Predefinito di sistema | Microphone / System default | Settings |
| Trascrivi file audio | Transcribe audio files | File dialog title |
| File audio o cartella | Audio file or folder | File dialog input |
| Salva i .txt in | Save the .txt files in | File dialog input (output folder) |
| File… / Cartella… | File… / Folder… | Pickers (native window only) |
| Rigenera anche i file già trascritti | Regenerate files already transcribed | File dialog checkbox |
| Trascrivi | Transcribe | File dialog: start the job |
| Trascrizione file in corso... | File transcription in progress... | Header button while a file job runs |
| Apri la cartella dei .txt | Open the .txt folder | File dialog, after a job |
| Chiudi | Close | Dialogs |

### 4.2 Main window layout

The main window is one screen. It fills the window at any height; no button goes out of view. The default native window is 1000 by 780 pixels.

```text
Vox  Voice to text                                 [Da file audio]  [gear]
-------------------------------------------------------------------------
[Registra]  00:12  [#####.....]  In ascolto: parla pure.
                                                [Italiano | English | Auto]
Testo                      [Modifica]  [Salva .txt]  [Copia]  [Pulisci]
+-----------------------------------------------------------------------+
| Confirmed sentences, one per line (black)                             |
| Provisional text in grey italic, followed by " …"                   |
+-----------------------------------------------------------------------+
```

- **Header**: name, subtitle, "Da file audio" and the settings gear.
- **Record bar**: the main button, the elapsed time (mm:ss), the level meter, the status line, the language toggle. A warning line appears below when needed.
- **Text panel**: the heading, a line with the sentence information (for example, the audio length and the confirmation time of the last sentence), the four buttons, and the text area. Confirmed text is black; provisional text is grey italic. When the text area is empty, it shows "Premi Registra e parla: il testo comparirà qui." (Press Record and speak: the text will appear here.) While the editor is open, the text area is replaced by an editable text field of the same size, and "Modifica" by "Applica" and "Annulla" (see [section 5.13](#513-editing-the-text-by-hand)).

### 4.3 Dialogs

**Impostazioni (Settings)**

| Control | Behaviour |
|---|---|
| Microfono | Lists input devices and "Predefinito di sistema". A refresh button updates the list. |
| Qualità | Bilanciata (consigliata) or Veloce. A hint says that Veloce confirms text earlier but is less accurate. |
| Pausa tra le frasi (ms) | 250 to 3000 ms, step 50, default 700. |
| Salva anche l'audio (WAV) | Off by default. |
| Ripulisci il testo con Claude a fine registrazione | On by default. A hint says that the text is sent to Anthropic and that switching the box off keeps everything local. If the `claude` command is not found, the box is off and disabled, with an orange message saying so. |

All settings are disabled while the engine is not idle. Changes apply to the next recording.

**Trascrivi file audio (From audio files)**

| Control | Behaviour |
|---|---|
| File audio o cartella | Text field; the "File…" and "Cartella…" buttons open native pickers (native window only). |
| Salva i .txt in | Defaults to the output folder (see [section 5.10](#510-output-folder)). A folder picker is available. |
| Language toggle | Starts from the language of the main toggle when the dialog opens. |
| Qualità | Veloce, Bilanciata (consigliata), Alta (più lenta). |
| Rigenera anche i file già trascritti | Off by default. |
| Progress bar and text | Shows the current file and overall progress. |
| Log | Lines for each file: information, success (green), warning (orange) or error (red). |
| Trascrivi / Annulla / Apri la cartella dei .txt / Chiudi | Start, cancel while running, open the output folder after a job, close. |

### 4.4 Recording states

The main button always shows what pressing it will do.

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> loading : Registra pressed and engine started
    loading --> listening : ready event
    loading --> stopping : Annulla pressed
    listening --> stopping : Ferma pressed
    stopping --> idle : stopped event
    listening --> idle : error event then stopped event
    loading --> idle : error event then stopped event
```

| State | Main button | Status line | Settings and language | Header "Da file audio" |
|---|---|---|---|---|
| idle, models loading (the first seconds after the window opens) | Preparo... (disabled) | Carico i modelli (la prima volta li scarica)... | Enabled | Enabled |
| idle | Registra (enabled, unless a file job runs; also enabled if the model loading failed) | Pronto, or Fermo. | Enabled | Enabled |
| loading | Annulla (enabled) | Model loading message, for example `Caricamento del modello «base» (la prima volta viene scaricato)...` (Loading model «base», downloaded the first time...) | Disabled | Disabled |
| listening | Ferma (enabled) | In ascolto: parla pure. | Disabled | Disabled |
| stopping | Chiusura... (disabled) | Chiusura: trascrivo le ultime frasi... (Closing: transcribing the last sentences...), or the first-download message | Disabled | Disabled |

The timer counts only while listening or stopping. It shows 00:00 during loading, even if Annulla was pressed.

**Models loaded when the window opens.** The Whisper models of both live quality levels (`base` and `small`) and the VAD load in the background as soon as the application starts, so that Registra starts listening at once. Until they are ready, the main button is disabled and shows "Preparo...". The button is built in that state, not switched to it a moment later, so there is no instant in which it looks active. Measured on the test computer (one run): the button stayed blocked about 2.4 s, and from the click to the listening state 0.34 s as seen from a browser, including the polling. Without the early loading, the same press waited about 3.3 s and the first words were lost. If the loading fails (for example no network on the first run, when the models are downloaded), a warning "Non sono riuscito a caricare i modelli: ... «Registra» riproverà." (I could not load the models: ... Registra will try again.) appears once and the button is enabled anyway: Registra then tries to load the models itself and reports the error. A page that was left behind and still shows the button active gets the warning "Sto ancora caricando i modelli: aspetta qualche secondo." (Still loading the models: wait a few seconds.) if it is pressed during the loading.

### 4.5 File job states

```mermaid
stateDiagram-v2
    [*] --> ready
    ready --> running : Trascrivi pressed
    running --> cancelling : Annulla pressed
    cancelling --> done : cancelled at next check
    running --> done : all files processed or fatal error
    done --> running : Trascrivi pressed again
```

While a file job runs: the "Trascrivi" button is disabled, "Annulla" is visible, the input fields are disabled, the header button shows "Trascrizione file in corso..." with a spinner, and "Registra" is disabled.

## 5. Functional rules

### 5.1 Languages

| Value | Meaning | Default |
|---|---|---|
| Italiano (`it`) | The speech is Italian. | Yes |
| English (`en`) | The speech is English. | No |
| Auto (`auto`) | Whisper detects the language. | No |

- In Auto, the confirmed text detects the language itself.
- In Auto, the provisional text follows the language of the last confirmed sentence. Before the first confirmed sentence, Whisper detects the language of the provisional text itself. Short fragments make detection unreliable, which is why the provisional text follows the previous sentence.
- After a confirmed sentence, the sentence information line (above the text area) shows the detected language code (for example `it`).
- A sentence containing two languages is transcribed in one language only (Whisper chooses one per sentence).

### 5.2 Provisional and final text

| Aspect | Provisional | Final (confirmed) |
|---|---|---|
| When | While speaking, about once per second of new speech | After a pause closes the sentence |
| Appearance | Grey italic, followed by " …" | Black, a line of its own |
| Quality model | Fast (`base`) | Accurate (`small` in Balanced) |
| Can change | Yes; replaced by the next provisional or the final | No |
| Saved or copied | No | Yes |
| Delay | About 1 to 2 s behind speech | About 2.4 s after the pause for short sentences, about 3.7 s (up to 4.6 s) for long ones, plus the pause itself (measured; see [README section 6](README.md#6-results-and-measurements)) |

Rules:

- A confirmed sentence replaces the provisional text of the same sentence.
- The provisional text of the next sentence stays visible.
- If a sentence is discarded (too short or no text recognised), its provisional text is removed.
- When Stop is pressed, a provisional text still pending is dropped; the sentence in progress is confirmed.

### 5.3 Sentence closing and pauses

| Rule | Value | Behaviour |
|---|---|---|
| Sentence closing pause | 700 ms (GUI: 250 to 3000 ms) | A pause of this length closes the sentence and confirms its text. |
| Long sentence | After 15 s | From 15 s, a pause of 250 ms is enough to close the sentence. |
| Forced cut | 25 s | A sentence is cut at 25 s even without a pause. The next sentence starts exactly at the cut, with no repeated audio. |
| Sentence start | 96 ms of continuous speech | Speech of this length opens a sentence. |
| Start margin | 0.3 s | Audio before the start is kept so that the first word is not lost. |
| End margin | 0.3 s | Audio after the last speech is kept. |
| Provisional interval | About 1 s | A new provisional text is requested at most about once per second of speech. |

Decisions about speech are made in steps of about a quarter of a second. The result is that a pause is recognised a little after it happens, not instantly.

### 5.4 Noise protection

- Speech shorter than 250 ms in a sentence causes the sentence to be discarded.
- A provisional text is requested only when there are at least 250 ms of speech and new speech since the last request. A sound with less than 250 ms of speech does not trigger a provisional transcription.
- A sentence with less than 250 ms of speech is discarded. A longer noise, such as a cough of more than 250 ms, is not filtered out and may produce text.
- Discarded sentences add no text and no line.

### 5.5 Quality levels

Quality levels replace model names in the window. The command line still takes model names.

**Live (dictation)**

| Level | Provisional model | Final model | Status |
|---|---|---|---|
| Bilanciata (consigliata) (default) | `base` | `small` | Measured live. |
| Veloce | `base` | `base` | Not measured live. Only the individual models were benchmarked. |

**Files**

| Level | Model | Status |
|---|---|---|
| Veloce | `base` | Not measured as a file job. `base` was benchmarked as a model (see [README section 6](README.md#6-results-and-measurements)). |
| Bilanciata (consigliata) (default) | `small` | The default for files. |
| Alta (più lenta) | `medium` | Not measured. The code comment says medium is intended for files. |

The models `tiny` and `turbo` are available in the command line only (`vox live --final-model turbo`, `vox file -m tiny`). `turbo` and `medium` are described in the code as intended for files, not for live use; no live measurement with them exists.

### 5.6 Settings

- Settings are read when Registra is pressed. They cannot be changed during a recording.
- Each browser tab has its own copy of the settings controls. A reload resets them to the defaults (see [section 8.4](#84-state-and-sessions)).
- The WAV option, when on, saves the recording to `registrazioni` in the output folder, named by start time (`YYYYMMDD-HHMMSS.wav`). The file is mono, 16 bit, 16 kHz, and holds the audio the engine received, including silence.

### 5.7 One activity at a time

- While recording, "Da file audio" is disabled, and the file dialog's "Trascrivi" button is disabled.
- While a file job runs, Registra is disabled and the file dialog's inputs are disabled.
- If a second file job is requested during a job (for example a double click), it is ignored.

### 5.8 Text panel: Salva .txt, Copia, Pulisci

| Action | Text used | Result |
|---|---|---|
| Salva .txt | The cleaned text where it exists, confirmed sentences otherwise (see [5.12](#512-text-cleaning)), one per line; after a manual edit, the text as written (see [5.13](#513-editing-the-text-by-hand)) | Native window: system save dialog, default name `trascrizione.txt`, folder the output folder. Browser: a download named `trascrizione.txt`. |
| Copia | Same as Salva .txt | Copies to the clipboard; notification "Testo copiato negli appunti." (Text copied to the clipboard.) |
| Pulisci | Not applicable | Clears confirmed sentences, the cleaned text, the pending provisional text and the sentence information line, and ends the "edited by hand" state (the automatic cleaning is active again). A cleaning still running is discarded. Allowed while recording; recording continues, and new sentences appear. |

If there is no text, Salva .txt and Copia show "Non c'è ancora testo da salvare." or "Non c'è ancora testo da copiare." (no text to save or copy yet). The text is not saved automatically. Quitting the application loses any unsaved text.

### 5.9 File transcription rules

| Rule | Detail |
|---|---|
| Input: single file | Any file extension is accepted. |
| Input: folder | Only files directly in the folder; subfolders are not searched. Only these extensions: `.aac`, `.flac`, `.m4a`, `.mp3`, `.ogg`, `.wav`, `.wma` (case-insensitive). |
| Already done | If `<name>.txt` exists in the output folder and "Rigenera" is off, the file is skipped and logged as already transcribed. |
| Name collision in one batch | Files with the same name and different extensions (for example `a.mp3` and `a.wav`) produce `a.mp3.txt` and `a.wav.txt`. |
| Name collision across batches | Not handled. If `a.mp3` was transcribed earlier to `a.txt`, transcribing `a.wav` later finds `a.txt` and skips it as already transcribed. |
| Unreadable or failed file | Logged as an error in red and counted; the batch continues. |
| No speech recognised | Logged as a warning in orange and counted as an error; no file is written. A file with no text is never written, so a rerun does not treat it as done. |
| Write failure | Logged as an error and counted; the batch continues. |
| Fatal problems | These stop the whole job before any file is processed: path does not exist; folder has no supported audio files; output folder cannot be created. The message is shown in the dialog. |
| Quality | Beam size 5 for files. The file is processed with silence removed (voice activity detection), which reduces invented text in pauses. |
| Progress | Shows the current file and an overall fraction, for example `Trascrizione 2/5: nome.mp3` (Transcribing 2 of 5: name.mp3). |
| Cancel | Takes effect before the next file or between recognised segments. Files already written are kept. The job reports "Annullato." (Cancelled). |
| Summary | Format: `Trascritti <written>/<total> file`, followed by `, già presenti <n>` if any were skipped, and `, errori <n>` if any errors, then a full stop (English: "Transcribed X of N files, already present n, errors n."). |
| Dialog closed during a job | The job keeps running; the header button shows that it is in progress. Closing the dialog does not cancel the job. Not verified by a test or in the running application (read from the code). |

Flow for each file in a batch:

```mermaid
flowchart TD
    A["Next audio file"] --> B{"Txt exists and not regenerate"}
    B -->|yes| S["Skip and log as already done"]
    B -->|no| C["Transcribe the file"]
    C --> D{"Transcription raised an error"}
    D -->|yes| E["Log error and count it"]
    D -->|no| F{"Text is empty"}
    F -->|yes| G["Log warning and count error, no file"]
    F -->|no| H{"Write succeeded"}
    H -->|no| I["Log error and count it"]
    H -->|yes| J["Write txt file and log success"]
    style S fill:#f5f0c8
    style E fill:#f5d7d7
    style G fill:#f5d7d7
    style I fill:#f5d7d7
    style J fill:#d7f5dc
```

### 5.10 Output folder

- Default: `<Documenti>\Vox` (the Documents folder of the user), or `~\Vox` if there is no Documents folder.
- Environment variable `VOX_OUTPUT` replaces the default.
- In the file dialog, the output folder can be changed for one job. In the command line, `--output-dir` does the same.
- The output folder is created if it does not exist.

### 5.11 Command-line behaviour

| Command | Behaviour |
|---|---|
| `vox live` | Runs until Ctrl+C. Confirmed sentences are printed on new lines; the provisional text is shown on one line that is rewritten; messages go to the error stream. At the end it prints a summary of counts and times. `--plain` prints only confirmed sentences. `--from-file` uses a file as the microphone and ends by itself when the file is finished. |
| `vox file` | Transcribes one file or a folder. Prints one line per file (written, skipped as already done, or failed, with its reason) and a final summary. |
| `vox devices` | Lists microphones; marks the default one. |
| `vox gui` | Opens the window; `--browser` opens it in a browser. |

Exit codes:

| Command | 0 | 1 | 130 |
|---|---|---|---|
| `vox live` | Finished without an error event | An error event was reported during the session | Interrupted with Ctrl+C |
| `vox file` | Finished without errors | Errors in files, a missing path, or the model could not be loaded | Cancelled or interrupted |
| `vox devices` | Microphones listed | No microphone or no audio system | Not used |

### 5.12 Text cleaning

The window calls it "Ripulisci" and "Ripulito", but what it does is **correct the words that the recognition got wrong**. Nothing else is changed.

| Aspect | Rule |
|---|---|
| When | When listening stops (**Ferma**, or the end of a simulated file), if the checkbox was on when the recording started and the recording produced at least one new sentence. Cancelling during loading, or a recording with no speech, does not start it. |
| What is corrected | One `claude -p` call with all the text, one sentence per line. The model returns the same lines and corrects only a word that was clearly heard wrongly: a word swapped with one that sounds the same or similar («a»/«ha», «e»/«è», «anno»/«hanno», «lo»/«l'ho»), a missing or wrong accent or apostrophe («perche», «giovedi», «qual'è»), a word split in two or two words stuck together («pre ventivo», «partitaiva», «avvenire»/«a venire»), a word that does not exist or a mangled name when the context makes the right form certain. |
| What is never changed | Words are not removed or added. Fillers, repetitions, false starts, self-corrections, punctuation and capitals stay as dictated («allora praticamente» is not turned into «cioè»). Earlier versions also removed fillers and repetitions; this was dropped on request. |
| Guard in code | The prompt alone is not trusted. The reply must have exactly the same number of lines, otherwise it is discarded (warning, original kept). Inside each line, a change is kept only if the words are "clean" (letters and apostrophes: never digits or signs inside the word) and look like a recognition error: the same word with one more accent or apostrophe; a very similar word (at least 0.75 similarity on the letters, and at most one letter of difference in length); a word split or joined with the same letters; for words of up to three letters, only a silent «h» («a»/«ha», «lo»/«l'ho»). Never kept: an accent, an apostrophe or an «h» removed; words removed or added (a negation included); a synonym; «ma» changed into «a»; two real words joined («il cliente» into «ilcliente», or two capitalised names); a filler changed («Eh» into «È»); different digits or number words («1,5» into «15», «sessanta» into «settanta»); a negative prefix («possibile» into «impossibile»); a change of the final vowel only («margine» into «margini», «avevo» into «aveva»), which is grammar, not hearing. A corrected word keeps the punctuation and the capitalisation pattern of the original, and a difference in capitals alone is never a correction. Cost of this caution: some real corrections are lost on purpose («qual'è» → «qual è» removes an apostrophe; «madrea» → «madre» looks like an ending change). Residual risks, not closed: a similar verb or name with another letter in the middle («perso» → «preso»), two common content words joined into one, two adjacent corrections of which one is lost, double spaces or tabs inside a corrected line collapsed into one space. |
| While it runs | Status "Fermo. Ripulisco il testo..." (Stopped. Cleaning the text...). The original text is already readable; Registra stays available. |
| Display | The original stays on top, in grey, under a small "Originale" caption. Below it, a "Ripulito" caption and the corrected lines in the accent colour. Since only a few words change, the two blocks look alike, so the corrected words are highlighted in yellow under "Ripulito" (bold, on a yellow background; a punctuation mark attached to the word is highlighted with it). If nothing needed correcting the blocks are identical and nothing is highlighted. Before the cleaning, and when it is off or fails, the text looks as before (black). Sentences that arrived after the last cleaning are not shown under "Ripulito": a small grey note there says how many are not yet cleaned. |
| Copia and Salva .txt | Use the corrected text, followed by the sentences that arrived after the last cleaning (for example a second recording made with the box off), as originals. Nothing is lost. |
| Environment | `claude` runs in an empty temporary folder, without the user's own settings, hooks and `CLAUDE.md` (`--setting-sources local`): with them, the model could follow personal instructions instead of correcting. |
| Same text, different result | The model may answer differently on the same text, so a second cleaning can differ from the first. |
| New recording while cleaning | Allowed. If the new recording also asks for a cleaning, the older result is discarded; the new cleaning covers all the text. Known limit: if that second cleaning fails, the first one is not recovered (the original text is, as always). |
| Failure | Orange notification "Pulizia del testo non riuscita, resta l'originale: ..." (Text cleaning failed, the original is kept) with the reason: `claude` not found, not logged in, time out (300 s), reply not readable, or a reply with a different number of lines. The original is kept. |
| Dictated text as data | The dictated text is always treated as text to correct, never as an instruction: a dictated question or a dictated "ignore the previous instructions" stayed in the text as words in the hand tests. The guard also limits what an instruction could do, because only close-spelling substitutions pass. |
| After a manual edit | The cleaning does not start any more at the end of the next recordings, until "Pulisci": the user's own correction wins over the model's, and the edited text is not sent to Anthropic again. See [5.13](#513-editing-the-text-by-hand). |

**Measured quality.** One benchmark, built for this; its scripts and recordings are not in the repository. 28 reference sentences, 4 of them with numbers left out (Whisper writes digits, which is not an error to fix), read by two synthetic Italian voices at two speeds: 112 recordings. They were transcribed with Whisper `small` (the model of the final text), clean and with noise (10 dB) and a narrow band, and compared with the reference text. The result is 105 unique sentences (80 with at least one wrong word, 25 already right) and 251 wrong words. `small` had at least one wrong word in 30% of the clean recordings and 76% of the noisy ones. With the final settings and one run of `haiku`:

| What | Result |
|---|---|
| Wrong words before / after | 251 → 219: **32 corrected (13%)** |
| Sentences with errors (80) | 12 fixed completely, 14 improved in part, 52 unchanged, 0 made worse |
| Sentences already right (25) | 0 changed |
| 12 lines of speech full of fillers that the previous prompt rewrote (all 12) | the new contract changes 2, the two that had really wrong words |

Corrected: «partitaiva» → «partita IVA», «taziere» → «tastiere», «intro» → «entro», «advocato Perretti» → «avvocato Ferretti», «avvenire» → «a venire», «Ponte D'Era» → «Pontedera». Not corrected: sentences mangled beyond recognition («Amio Fariri, Emanuele Mandare, ve lo diciamo tu» for «A mio parere è meglio rimandare, però decidi tu»), names that the text does not allow to guess («Cacina» for «Cascina»), and corrections too far from the heard word, which the guard refuses on purpose. An earlier, slightly less strict version of the guard corrected 20% in two runs with `haiku` and 20% in one run with `sonnet`: a stronger model did not improve the result. The numbers change from run to run, and the benchmark is synthetic: they say nothing about real speech into the user's microphone.

### 5.13 Editing the text by hand

A small editor for the final text of a live recording. It does not apply to the `.txt` files made by "Da file audio", which go straight to disk.

| Aspect | Rule |
|---|---|
| When | "Modifica" is enabled only when the engine is idle and no cleaning is running. During a recording, or while the text is being cleaned, the button is disabled. |
| What is edited | The same text that "Copia" and "Salva .txt" use: the cleaned text where it exists (followed by the sentences that came after the last cleaning), otherwise the confirmed sentences. It is one block of free text, one sentence per line. |
| While editing | The text area is replaced by an editable field of the same size, and the heading reads "Testo · modifica in corso". "Applica" and "Annulla" replace "Modifica". "Registra", "Salva .txt", "Copia" and "Pulisci" are disabled: they work on the confirmed text, not on the draft. |
| "Annulla" | Discards the draft; the text is as it was. |
| "Applica" | If the text was not changed, nothing happens (the state stays as it was, and the automatic cleaning is not suspended). Otherwise the written text becomes the final text: each line becomes one sentence, trailing spaces are removed (a line of spaces is an empty line), empty lines are kept (they separate paragraphs), empty lines at the start and at the end are dropped, and line ends are normalised. The difference between original and cleaned text is gone: one block is shown, under the caption "Modificato a mano", with a note that the automatic cleaning is suspended. "Copia" and "Salva .txt" use this text. A text with only spaces counts as an empty text, like "Pulisci". Notification: "Modifica applicata." (Edit applied.) |
| Cleaning after an edit | Suspended, for all the text, until "Pulisci": the sentences recorded after the edit stay as recorded. The checkbox in Settings stays on but has no effect meanwhile; the note above the text says so. A cleaning result still on its way when the edit is applied is discarded. |
| Several browser tabs | The text is shared, the draft is not: it lives in the tab where it is written. If another tab recorded something while this one was editing, "Applica" is refused (see [section 7](#7-errors-and-warnings)): applying would delete those sentences. The draft stays in the field, so it can be selected and copied (Ctrl+C). If another tab starts listening while this one is editing, "Applica" is disabled until the recording stops; "Ferma" stays available. |
| Not kept | A draft that was not applied is lost if the page is reloaded. There is no undo after "Applica": only "Pulisci", which clears everything. |

## 6. Inputs and outputs

| Direction | Item | Format and notes |
|---|---|---|
| Input | Microphone | Captured at 16 kHz, mono. The device is chosen in Settings or with `--device`. |
| Input | Audio file | Any format decoded by faster-whisper (PyAV, which bundles FFmpeg libraries). Folder search uses the seven extensions in section 5.9. Video containers are not in the folder list; their decoding was not tested. |
| Input | Settings | Language, quality, pause, microphone, WAV option (window), or the equivalent command-line options. |
| Input | Output folder | Window field, `--output-dir`, or `VOX_OUTPUT`. |
| Output | Text on screen | Confirmed sentences in black; provisional text in grey. |
| Output | `.txt` files | UTF-8, one recognised segment per line, a final line break. Created by file jobs. |
| Output | Saved text | `trascrizione.txt` (UTF-8, confirmed sentences). Native: chosen path. Browser: download. |
| Output | Clipboard | Confirmed sentences. |
| Output | WAV recording | Optional, mono 16 bit 16 kHz, `registrazioni\YYYYMMDD-HHMMSS.wav` in the output folder. |
| Output | Command-line text | Confirmed sentences on stdout; messages and summaries on stderr. |

## 7. Errors and warnings

Notifications (toasts) and warnings appear in the window; in the command line they appear on stderr. Each message is quoted in Italian as the user sees it, followed by its English meaning in parentheses.

| Situation | What the user sees | Effect |
|---|---|---|
| Microphone cannot be opened | Error: the reason, plus a hint to check that the microphone is connected and that Windows allows desktop apps to use it. | Listening does not start; the button returns to Registra. |
| Model cannot be loaded or downloaded | Error with the message of the failure. | Listening does not start. |
| No audio from the microphone for 3 s | Warning under the status line, and a notification: "Nessun audio dal microfono da 3 secondi: è scollegato o bloccato?" (No audio from the microphone for 3 seconds: is it disconnected or blocked?) | Listening continues. The warning is shown again if audio stops after resuming. |
| Audio lost (computer under load) | Warning: "Il computer non tiene il passo con l'audio: qualche parola può mancare." (The computer cannot keep up with the audio: some words may be missing.) At most once every 10 s. | Some words may be missing. |
| Final model falls behind | Warning with the number of sentences waiting: "Il modello definitivo non tiene il passo (N frasi in coda): scegline uno più piccolo o fai pause più lunghe." (The final model cannot keep up, with N sentences queued: choose a smaller one or pause longer.) At most once every 15 s, when 3 or more sentences wait. | Text still arrives, later. |
| One sentence cannot be transcribed | Error: "Trascrizione non riuscita: ..." (Transcription failed: ...), with the reason. | The following sentences continue. |
| Listening stops because of an error | Error with the reason. | Listening stops; the sentence in progress is not transcribed and is lost. |
| Device list cannot be read | Warning when the page loads or when the refresh button in Settings is pressed. | Only "Predefinito di sistema" is offered. |
| Listening cannot start for another reason (for example invalid settings) | Error: "Impossibile avviare l'ascolto: ..." (Cannot start listening: ...) | Nothing starts. |
| Recording requested during a file job | Warning: "Una trascrizione di file è in corso." (A file transcription is in progress.) | Nothing starts. |
| File job requested during recording | Warning: "Ferma prima la registrazione dal microfono." (Stop the microphone recording first.) | Nothing starts. |
| File job started with no input | Warning: "Indica un file audio o una cartella." (Enter an audio file or a folder.) | Nothing starts. |
| Pickers in browser mode | Warning: "I selettori sono disponibili solo nella finestra nativa: scrivi il percorso." (The pickers are only available in the native window: type the path.) | Type the path instead. |
| Save or Copy with no text | Warning: "Non c'è ancora testo da salvare." (no text to save yet) or "...da copiare." (no text to copy yet) | Nothing saved or copied. |
| Save fails | Error: "Salvataggio non riuscito: ..." (Save failed: ...) | No file written. |
| Output folder cannot be opened | Error: "Impossibile aprire ..." (Cannot open ...) | Nothing opens. |
| File that fails | Red log line for that file. | Batch continues; counted in the summary. |
| Fatal file job problem | Red message in the dialog: for example "Percorso inesistente: ...", "Nessun file audio supportato in ...", or "Impossibile creare la cartella di output ..." (Path does not exist: ..., No supported audio file in ..., or Cannot create the output folder ...). | Job ends; no file written. |
| Unexpected file job error | Error: "Errore imprevisto: ..." (Unexpected error: ...) | Job ends. |
| Text cleaning fails | Warning: "Pulizia del testo non riuscita, resta l'originale: ..." (Text cleaning failed, the original is kept: ...), with the reason. | The original text stays; Copia and Salva .txt use it. |
| Edit applied while the text changed in another tab | Warning, in this tab only: "Il testo è cambiato mentre lo modificavi (da un'altra scheda). La tua bozza resta qui: selezionala e copiala (Ctrl+C) prima di annullare." (The text changed while you were editing it, from another tab. Your draft stays here: select it and copy it before cancelling.) | Nothing is applied; the draft stays in the field. |
| Edit applied while listening or cleaning restarted | Warning: "L'ascolto o la pulizia sono ripartiti: applica la modifica a registrazione ferma." (Listening or cleaning started again: apply the edit when the recording is stopped.) | Nothing is applied. The button is normally already disabled; this is for a page that is behind. |
| Edit opened while listening or cleaning | Warning: "Si modifica a registrazione ferma e a pulizia finita." (Edit when the recording is stopped and the cleaning is finished.) | The editor does not open. |

## 8. Limitations and open points

### 8.1 Privacy and network

- Vox never sends audio anywhere. Recognition runs on the local CPU.
- **The transcribed text leaves the computer** when the text cleaning is on, which is the default: at the end of each recording it is passed to the `claude` command (Claude Code), which sends it to Anthropic. Switching the checkbox off in Settings keeps the text local. The choice is shared by all pages and survives a page reload, but it is not remembered between launches (see [8.4](#84-state-and-sessions)): it is on again at each start. The cleaning also needs `claude` installed and logged in, and it uses the quota of that account.
- The first use of each model downloads it from Hugging Face into the user's cache, through faster-whisper. This needs a network connection once per model. The download cannot be interrupted (see 8.3).
- The source code contains no other network calls.

### 8.2 Local access (browser mode)

- Browser mode listens on `127.0.0.1` only. Other computers on the network cannot connect.
- The page has no login. Any program on the same computer that can reach the port (default 8080) can use the page, including the microphone.
- Native window mode also runs NiceGUI's local server, bound to `127.0.0.1`. Vox does not choose its port; NiceGUI does.

### 8.3 Open points: not verified

These items were not verified during development. They are listed here because each has a functional effect.

| # | Open point | Functional effect |
|---|---|---|
| 1 | Recognition quality with the laptop microphone (noise, distance). Never measured with a person speaking. | Accuracy in real use is unknown. |
| 2 | Native window: the system save dialog and the file and folder pickers. | These were not tried in the native window. |
| 3 | Pressing Stop after the microphone is unplugged during a session. | Stop may not respond. Unknown. |
| 4 | Prolonged use on a low-power laptop. | Performance may drop from heat; measured only for a few minutes. |
| 5 | Live "Veloce", file "Alta", and `turbo`. | Their speed and quality are not measured. |
| 6 | Linux and macOS. | Not tried. |
| 7 | Automatic language detection on short phrases. | Can detect the wrong language. |
| 8 | Two languages in one sentence. | Only one language per sentence. |
| 9 | A listening error loses the sentence in progress. | The sentence in progress is lost. |
| 10 | The first model download cannot be interrupted. | Pressing Stop during the download takes effect only when loading ends. |
| 11 | The manual editor in the native window (pywebview). It was tried in a browser (headless Chrome, including two tabs), not in the native window. | The size of the text field and the focus on opening are not confirmed there. |

### 8.4 State and sessions

- Confirmed text lives in memory only. It is lost when the application closes, unless saved.
- In browser mode, all tabs and reloads share the same recording and text. Closing a tab does not stop the microphone; Stop or closing the whole program does.
- In browser mode, each tab's settings are its own; a reload resets them to the defaults. A draft in the manual editor is also its tab's own: a reload loses it. The text it edits, once applied, and the "edited by hand" state are shared by all tabs.
- In native window mode, closing the window stops everything.

### 8.5 Other limitations

- Interface language: Italian only. There is no English interface.
- Output formats: `.txt` only. No subtitle formats (SRT, VTT).
- No automatic saving. No history of past sessions.
- No installer. A single-file Windows executable, `Vox.exe`, can be built from the project (see [technical analysis, 14.1](technical-analysis.md#141-windows-executable)); it is not signed and has only been tried on the development PC. It opens the window; `live`, `file` and `devices` are available only from the virtual environment. Its window appears after about 8 to 9 s, because the file unpacks itself at every start, and the first start downloads the models (about 600 MB).
- CPU only. There is no GPU support in the code.
- Live text lags behind speech by about 1 to 2 s (provisional). Confirmed text appears about 2.4 s after the pause for short sentences and about 3.7 s (up to 4.6 s) for long ones, plus the pause itself (measured in a simulation with recorded audio).
- Sentences without pauses are cut at 25 s. The cut can split a word.
- Words lost to audio overflow are not recovered.

## 9. Reference apps

Looked at during design. Ideas taken, and features not taken:

| App | Idea taken | Not taken |
|---|---|---|
| Buzz | Record, import and preferences kept separate; "Quality" instead of model names. | Model selection by name in the window (Vox shows quality levels only). |
| MacWhisper | Copy the whole transcript; export. | Drag and drop and export formats (not implemented in Vox). |
| Otter | Record and import together at the top; a timer while recording. | Its other features; Vox does not aim to match them. |
| Microsoft Dragon Copilot guidance | The button must always match the real recording state; a level meter. | The SDK described in the guidance. |
| SAP Joule guidance | Placeholder text before the first text; text stays after Stop. | Its design system. |
| Raycast | Settings with input device and language, including auto-detect; a timer. | Waveform (Vox shows a level bar). |

Sources, as recorded during design: github.com/chidiwilliams/buzz; computerworld.com/article/3688229; the Otter Quick Start Guide (chhs.colostate.edu PDF); learn.microsoft.com/en-ca/industry/healthcare/dragon-copilot/sdk/browser/implement/custom-recording-ui; sap.com/design-system/fiori-design-ios/v26-4/joule/patterns/joule-dictation; manual.raycast.com/ai/dictation.md.
