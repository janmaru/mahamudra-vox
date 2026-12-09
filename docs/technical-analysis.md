# Vox: technical analysis

This document describes how Vox works: architecture, module responsibilities, threading, the live pipeline, the segmentation state machine, the event model, GUI state management, configuration, dependencies, measurements, testing, build and run, known issues and extension points. It is based on the source code in `src\vox`, the tests in `tests`, and `scripts\bench_models.py`. Behaviour as seen by the user is in [functional-analysis.md](functional-analysis.md). Project history and decisions are in [README.md](README.md).

Code identifiers appear in `code` font. Constants are quoted as they are in the code; derived values are stated as such.

## Table of contents

1. [Scope and context](#1-scope-and-context)
2. [Architecture](#2-architecture)
3. [Module responsibilities](#3-module-responsibilities)
4. [Threading model](#4-threading-model)
5. [Live pipeline](#5-live-pipeline)
6. [Segmentation algorithm](#6-segmentation-algorithm)
7. [Event model](#7-event-model)
8. [GUI state management](#8-gui-state-management)
9. [File batch pipeline](#9-file-batch-pipeline)
10. [Configuration and defaults](#10-configuration-and-defaults)
11. [Dependencies and pins](#11-dependencies-and-pins)
12. [Performance measurements](#12-performance-measurements)
13. [Testing strategy](#13-testing-strategy)
14. [Build and run](#14-build-and-run)
15. [Known issues and open points](#15-known-issues-and-open-points)
16. [Extension points](#16-extension-points)

## 1. Scope and context

- Language: Python 3.12 or later (tested on 3.13.7). Package `vox` in `src\vox` (src layout).
- Platform: Windows 11 (verified). Linux and macOS are not tried.
- Compute: CPU only, `int8` quantisation, CTranslate2 through faster-whisper. No GPU code path exists.
- Entry points (from `pyproject.toml`): `vox` runs `vox.cli:main`; `vox-gui` runs `vox.ui.app:main`.
- No torch. Voice activity detection uses the Silero ONNX model shipped inside faster-whisper, run with onnxruntime.

## 2. Architecture

```mermaid
flowchart TB
    subgraph Interfaces
        CLI["cli.py  vox commands"]
        GUI["ui/app.py  NiceGUI window or browser"]
    end
    subgraph Live
        LIVE["live.py  LiveTranscriber"]
        SEG["segmenter.py  Segmenter and silero_vad"]
        AUD["audio.py  MicSource and FileSource"]
    end
    subgraph Batch
        FILES["files.py  transcribe_files"]
    end
    STT["transcriber.py  Transcriber"]
    CFG["config.py  constants and defaults"]
    FW["faster-whisper  WhisperModel and VAD"]
    SD["sounddevice  PortAudio"]
    NG["NiceGUI and pywebview"]
    CLI --> LIVE
    CLI --> FILES
    CLI --> AUD
    GUI --> LIVE
    GUI --> FILES
    GUI --> AUD
    GUI --> NG
    LIVE --> SEG
    LIVE --> AUD
    LIVE --> STT
    FILES --> STT
    SEG --> FW
    STT --> FW
    AUD --> SD
    AUD --> FW
    CFG -.-> LIVE
    CFG -.-> SEG
    CFG -.-> STT
    CFG -.-> FILES
    style CLI fill:#d7e6f5
    style GUI fill:#d7e6f5
    style LIVE fill:#d7f5dc
    style SEG fill:#d7f5dc
    style AUD fill:#d7f5dc
    style FILES fill:#f5f0c8
    style STT fill:#f5f0c8
    style CFG fill:#f5d7d7
```

Dependency rules visible in the code:

- `segmenter.py` has no dependency on `live.py`, `audio.py` or the GUI. It is pure logic that takes arrays and returns events.
- `live.py` depends on an `AudioSource` and a `SpeechToText` through their protocols, so tests inject fakes.
- `files.py` depends on the `FileTranscriber` protocol, not on faster-whisper.
- Only `ui/app.py` imports NiceGUI. Only `audio.py` imports sounddevice.
- faster-whisper is imported in three Vox modules: `segmenter.py` (the VAD, inside `silero_vad()`), `transcriber.py` (models), and `audio.py` (decoding a file, inside `FileSource.from_file`). `scripts\bench_models.py` imports it directly.

## 3. Module responsibilities

| Module | Responsibility | Main public names | Imports from Vox |
|---|---|---|---|
| `config.py` | Constants, language and model lists, quality maps, default folders, thread count. | `SAMPLE_RATE`, `WINDOW_SAMPLES`, `WINDOW_S`, `LANGUAGES`, `MODELS`, `LIVE_QUALITY`, `FILE_QUALITY`, `AUDIO_EXTENSIONS`, `cpu_threads()`, `output_dir()` | none |
| `segmenter.py` | Turns a stream of audio blocks into sentence events using a VAD probability per window. | `Segmenter`, `SegmenterConfig`, `SegmentEvent`, `silero_vad()`, `VadFunc` | `config` |
| `audio.py` | Audio sources: microphone (live) and a file replayed as if it were the microphone. Lists input devices. | `MicSource`, `FileSource`, `AudioSource`, `list_input_devices()`, `InputDevice`, `AudioError` | `config` |
| `transcriber.py` | Loads faster-whisper models on first use (cached), transcribes an array (live) or a file (batch). | `Transcriber`, `Transcription`, `SpeechToText`, `FileTranscriber`, `Cancelled` | `config` |
| `live.py` | The live engine: control thread, one Whisper worker, two job kinds, events, statistics, WAV recording. | `LiveTranscriber`, `LiveSettings`, `LiveEvent`, `LiveStats` | `config`, `audio`, `segmenter`, `transcriber` |
| `files.py` | Batch transcription of a file or folder to `.txt`, with skip, rename rule, error counting and cancel. | `transcribe_files()`, `FileBatchResult`, `collect_audio_files()`, `output_names()` | `config`, `transcriber` |
| `cli.py` | Command-line interface: `live`, `file`, `devices`, `gui`. Prints events. | `main()`, `build_parser()` | everything above |
| `ui/app.py` | Single-screen GUI. Module-level state, one global timer, per-page widgets. | `run()`, `main()` | everything above, NiceGUI |
| `__main__.py` | `python -m vox` entry; calls `cli.main`. | none | `cli` |
| `scripts/bench_models.py` | Stand-alone benchmark of models on CPU (not part of the package). | `main()` | faster-whisper |

## 4. Threading model

| Thread | Name | Created by | Lifetime | Work |
|---|---|---|---|---|
| GUI event loop | NiceGUI main thread | `ui.run` | Whole application | Button handlers, widget updates, `app.timer` (0.1 s, global) and `ui.timer` (0.1 s, one per page). |
| Control thread | `vox-live` | `LiveTranscriber.start()` | One listening session | Loads models, starts the source, reads blocks, runs the segmenter, submits jobs. |
| Whisper worker | `vox-worker` | Control thread, after the source starts | One listening session | Takes jobs from the queue and calls the model. Only one exists. |
| PortAudio callback | Internal to sounddevice | `sd.InputStream` | While the stream is open | Copies each block into a bounded queue; counts overflows. |
| File source pump | `vox-file-source` | `FileSource.start()` | One file simulation | Pushes blocks at real-time pace (or as fast as possible). |
| File job | `vox-file-job` | `_start_file_job` in the GUI | One file job | Loads the model and runs `transcribe_files`. |

All worker threads are daemon threads. Only one listening session and one file job can exist at a time (see [section 8.5](#85-activity-rule-in-the-gui)).

Synchronisation points:

| Object | Protects or carries | Mechanism |
|---|---|---|
| `LiveTranscriber._cond` | Final job deque, the provisional slot, `_last_final_seq`, `_busy`, `_closing`, statistics. | `threading.Condition`. |
| `LiveTranscriber._stop` | Request to stop listening. | `threading.Event`, checked by the control thread between blocks and between models. |
| `Transcriber._lock` | Model cache during loading. Not held during transcription. | `threading.Lock`. |
| `_live.events` | Engine events to the GUI. | `queue.SimpleQueue`; the engine's `on_event` is its `put`. |
| `_file.events` | File job events (log, progress, done) to the GUI. | `queue.SimpleQueue`. |
| `_file.cancel` | Cancel request for a file job. | `threading.Event`, checked between files and between segments. |

The GUI module state is changed only from the GUI event loop. Worker threads communicate only through the queues and the cancel event.

## 5. Live pipeline

### 5.1 Sequence

Each audio block is 512 samples (`WINDOW_SAMPLES`), which is 32 ms at 16 kHz. The VAD runs on groups of 8 new windows (`tick_windows`).

```mermaid
sequenceDiagram
    autonumber
    box rgb(245, 215, 215) Hardware
    actor M as 1 · Microphone
    end
    box rgb(215, 230, 245) Audio source
    participant S as 2 · MicSource
    end
    box rgb(215, 245, 220) Segmenter
    participant G as 3 · Segmenter
    end
    box rgb(245, 240, 200) Control thread
    participant C as 4 · LiveTranscriber
    end
    box rgb(230, 215, 245) Job queue
    participant Q as 5 · Job queue
    end
    box rgb(245, 225, 205) Whisper worker
    participant W as 6 · Whisper worker
    end
    box rgb(215, 240, 240) Model
    participant F as 7 · faster-whisper
    end
    box rgb(235, 235, 235) GUI
    participant U as 8 · GUI timer
    end
    M->>S: audio, one block of 512 samples
    S->>C: read returns the block
    C->>G: feed block
    loop every 8 new windows, about 256 ms
        G->>F: speech probability for each window
        F-->>G: probabilities
    end
    alt sentence has started
        G-->>C: start event
        C-->>U: speech event, not shown
    else provisional text is due
        G-->>C: provisional audio so far
        C->>Q: submit provisional, replaces a pending one
        Q->>W: next job, finals first
        W->>F: transcribe with provisional model, beam 1
        F-->>W: text
        W-->>U: provisional event through queue
    else sentence closed by pause or hard limit
        G-->>C: final audio
        C->>Q: submit final, always kept
        Q->>W: next job, finals first
        W->>F: transcribe with final model, beam 5
        F-->>W: text
        W-->>U: final event through queue
    end
```

Notes on the diagram:

- The GUI timer does not appear as a caller; it drains the queue every 0.1 s and applies the events to the module state (see [section 8](#8-gui-state-management)).
- When the segmenter closes a sentence with too little speech, it emits `discard` and no job is submitted.
- Final jobs are never dropped. Provisional jobs are superseded.

### 5.2 Engine run, step by step

`LiveTranscriber._run` executes these steps in the control thread:

1. Load the models: the provisional model, then the final model; the same name is loaded once. Each load emits `loading`. Loading checks the stop request only before each model.
2. Build the `Segmenter` with the injected VAD, or `silero_vad()` by default.
3. Open the WAV file if `record_wav` is set (mono, 16 bit, 16 kHz).
4. Start the audio source.
5. Start the worker thread.
6. Emit `ready`.
7. Listen loop (`_listen`): read a block (timeout 0.1 s), watch for stalls and overflows, write WAV, compute the level, feed the segmenter, dispatch events.
8. On a normal exit (stop requested, or a finite source ended): call `segmenter.flush()` and dispatch the remaining events.
9. `finally`: `_shutdown` closes the source, closes the WAV, sets `_closing`, clears the provisional slot, joins the worker, and emits `stopped`.

If an exception happens in steps 1 to 8, an `error` event is emitted with the exception text. In that case the segmenter is not flushed, so the sentence in progress is not transcribed. Each shutdown step is guarded so that a failure in one does not prevent `stopped`.

### 5.3 Job queue and priorities

```mermaid
flowchart TD
    A["Worker waits on the condition"] --> B{"Final jobs queued"}
    B -->|yes| C["Take the oldest final job"]
    B -->|no| D{"Provisional slot filled"}
    D -->|yes| E["Take the provisional job and empty the slot"]
    D -->|no| F{"Engine is closing"}
    F -->|yes| G["Worker exits"]
    F -->|no| A
    C --> H["Transcribe with final model, beam 5"]
    E --> I["Transcribe with provisional model, beam 1"]
    H --> A
    I --> A
    style C fill:#d7f5dc
    style E fill:#f5f0c8
    style G fill:#f5d7d7
```

Rules implemented in `_submit_final`, `_submit_provisional` and `_worker_loop`:

| Rule | Code behaviour |
|---|---|
| Finals are never lost | Finals are appended to a deque; the worker drains them in order, including during shutdown. |
| One provisional at a time | A single slot. A new provisional replaces a pending one and increments `provisionals_dropped`. |
| Stale provisionals are ignored | A provisional whose sentence number is not greater than `_last_final_seq` is not submitted; when it is processed late, it is not emitted. |
| Final supersedes pending provisional | When a final is submitted, a pending provisional with the same or an older number is removed. |
| Backlog warning | When the number of waiting finals plus the one being processed reaches `backlog_warning` (default 3), a warning is emitted, at most once every 15 s. |
| Worker error isolation | An exception in one job emits `error` with the sentence number; the worker continues. |
| Stop | `_shutdown` clears the provisional slot first, so pending provisional work is dropped; finals are still drained. |

### 5.4 Language handling

| Mode | Final job | Provisional job |
|---|---|---|
| `it` or `en` | Fixed language. | Fixed language. |
| `auto` | Language `None`, so Whisper detects it. The detected code is stored in `_last_language`. | `_last_language`, which is `None` until the first final sentence; then Whisper detects the language on the provisional audio. |

### 5.5 Timing fields

Each job records `requested_at` (`time.monotonic()`) when the segmenter's event is dispatched. From it:

- `latency_s` is the time from dispatch to the text being ready. It includes queue waiting and decoding. It does not include the silence that closed the sentence, because the segmenter decides to close only after that silence has elapsed. It also does not include the tick delay before the decision (`tick_windows`, which the code comment puts at about 256 ms).
- `decode_s` is the time spent in `transcribe_array` alone.
- `audio_s` is the length of the audio sent to the model.

> **Note**: The simulation column "Pause to final text" (in [section 12](#12-performance-measurements)) is the average of `latency_s`. The CLI summary prints the same value as "dalla pausa al testo" (from the pause to the text). Because `latency_s` starts after the silence limit, the full time from the last spoken word is this value plus that silence limit (700 ms by default), as the README states.

## 6. Segmentation algorithm

### 6.1 Inputs and the VAD

- Input: mono float32 blocks at 16 kHz, of any length; the microphone gives 512-sample blocks.
- The VAD (`silero_vad()`) returns one probability per 512-sample window, between 0 and 1. It is stateless between calls, so the segmenter passes one previous window as context when it has one.
- `silero_vad()` works around a defect in faster-whisper 1.2.1: the model zeroes, in place, the last 64 samples of the last window of the array it receives. The wrapper passes a copy with one extra silent window and discards that window's probability. This guarantees that the caller's array is not changed (`test_vad.py`).
- A sample count that does not fill a whole window is not evaluated until more audio arrives. `flush` evaluates complete windows only.

### 6.2 Buffer and tick

- `_AudioBuffer` keeps audio with absolute sample positions from the start of the stream. It starts with room for 40 s and doubles when needed.
- Each `feed` appends the block and evaluates only when at least `tick_windows` (8) new complete windows are pending. Each `flush` evaluates everything pending.
- `_trim` discards audio that can no longer be needed: while speaking, everything before one window before the utterance start; while idle, everything before the preroll, start and context windows.

### 6.3 State machine

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> listening : start_s of speech, three windows
    listening --> listening : voiced or quiet window, provisional when due, or hard limit restart
    listening --> idle : silence limit reached, final or discard
```

Each window updates a single state machine. The state changes to `listening` when enough consecutive voiced windows arrive. Within `listening`, the sentence closes on silence, on the hard limit, or at the end of the stream.

Transitions, in the order the code checks them (`Segmenter._step`):

| From | Condition | Action | Events |
|---|---|---|---|
| idle | Window probability at least `threshold` (0.5), and the run of consecutive voiced windows reaches `start_windows` (`start_s` rounded up to whole windows). | Increment the sentence number. Start the utterance at the first voiced window of the run, minus `preroll_s` in windows, never below zero. Reset counters. | `start` |
| idle | Any other window. | The voiced run is reset to zero if the window is not voiced. | none |
| listening | Probability at least `threshold` (0.5). | Voiced window count +1; last voiced window = current; silence run = 0. | none |
| listening | Probability below `neg_threshold` (0.35). | Silence run +1. | none |
| listening | Probability between 0.35 and 0.5. | Neither voiced nor silent: no counter changes. | none |
| listening | Silence run in seconds at least the silence limit. The limit is `short_silence_s` (0.25 s) once the utterance length is at least `soft_limit_s` (15 s), otherwise `silence_s` (0.7 s). | Close the sentence. Audio runs from the utterance start to the last voiced window plus `end_pad_s`, never beyond the current window. | `final` if voiced time is at least `min_speech_s` (0.25 s), otherwise `discard` |
| listening | Utterance length at least `hard_limit_s` (25 s) and the silence limit not reached. | Close the sentence as above, then immediately start a new one at the next window, with no preroll and voiced count zero. | `final` or `discard`, then `start` |
| listening | Provisional due: at least `provisional_interval_s` (1.0 s) since the last provisional; voiced time at least `min_speech_s`; voiced count grew since the last provisional. | Record the point; the provisional audio runs from the utterance start to the current window. | `provisional` |

Notes:

- The silence check runs before the hard-limit check, so a sentence that reaches 25 s while silent closes on silence.
- Utterance length is measured in windows from the utterance start to the current window, inclusive.
- `flush` at the end of the stream evaluates what is pending and then closes an open sentence without restarting it.
- The voiced-window counter after a forced cut is zero, so the new sentence needs its own 0.25 s of speech to be kept.

### 6.4 Parameters

| Parameter | Default | Unit | Meaning | Validation |
|---|---|---|---|---|
| `threshold` | 0.5 | probability | At or above: voiced. | `0 < neg_threshold <= threshold < 1` |
| `neg_threshold` | 0.35 | probability | Below: silent. Between: neither. | as above |
| `start_s` | 0.096 | s | Continuous speech needed to open a sentence; three windows. | positive |
| `silence_s` | 0.7 | s | Silence that closes a short sentence. CLI and GUI set it from the pause setting. | positive |
| `short_silence_s` | 0.25 | s | Silence that closes a sentence once it is long. | positive |
| `soft_limit_s` | 15.0 | s | Length after which `short_silence_s` applies. | `0 < soft_limit_s < hard_limit_s` |
| `hard_limit_s` | 25.0 | s | Forced cut. Whisper works on 30 s windows (code comment). | as above |
| `min_speech_s` | 0.25 | s | Voiced time below which a sentence is discarded; also the minimum for a provisional. | positive |
| `preroll_s` | 0.3 | s | Audio kept before the detected start, rounded to whole windows. | non-negative |
| `end_pad_s` | 0.3 | s | Audio kept after the last voiced window, rounded to whole windows. | non-negative |
| `provisional_interval_s` | 1.0 | s | Minimum spacing between provisional requests. | positive |
| `tick_windows` | 8 | windows | The VAD runs once per this many new windows (code comment: about 256 ms). | at least 1 |

The validation rejects an inconsistent configuration with `ValueError` (`test_configurazione_incoerente_rifiutata`).

### 6.5 Output events

`Segmenter.feed` and `flush` return `SegmentEvent` objects with `kind` (`start`, `provisional`, `final`, `discard`), `seq` (sentence number) and `audio` (for `provisional` and `final`). Sentence numbers start at 1 and increase by one for each `start`, including after a forced cut.

## 7. Event model

### 7.1 Engine events (`LiveEvent`)

| Kind | Fields used | Emitted by | When | Consumed by |
|---|---|---|---|---|
| `loading` | `text` | `_load_models` | Before each distinct model is loaded. | GUI status; CLI stderr |
| `ready` | none | `_run` | After models are loaded, the source is started and the worker is running. | GUI state becomes listening; CLI prints "In ascolto..." (Listening...) |
| `level` | `level` (0 to 1) | `_listen` | Every 0.1 s (`_LEVEL_INTERVAL_S`). | GUI level bar; CLI ignores it |
| `speech` | `seq` | `_dispatch` on a `start` event | A sentence has started. | Ignored by GUI and CLI |
| `provisional` | `text`, `seq`, `language`, `audio_s`, `decode_s`, `latency_s` | `_process` (worker) | Provisional result with text, and the sentence is not superseded. | GUI grey text; CLI rewritten line |
| `final` | `text`, `seq`, `language`, `audio_s`, `decode_s`, `latency_s` | `_process` (worker) | Final result with text. | GUI black line and info line; CLI prints the line |
| `discard` | `seq` | `_dispatch` on segmenter discard, or worker on empty text | A sentence contributes no text. | GUI clears the provisional text of that sentence; CLI clears the rewritten line |
| `warning` | `text` | `_listen` (no audio for 3 s; overflow), `_submit_final` (backlog) | Rate limits are in the table below. | GUI warning line and notification; CLI stderr |
| `error` | `text`, optionally `seq` | `_run` (engine failure), `_worker_loop` (one job failure) | An exception. | GUI negative notification; CLI stderr and exit code 1 |
| `stopped` | none | `_shutdown` | Always last. | GUI returns to idle |

Warning rate limits:

| Warning | Condition | Limit |
|---|---|---|
| No audio | No block from the source for `_NO_AUDIO_S` (3.0 s) | Once, until a block arrives. |
| Overflow | Source `overflows` counter grows | At most every `_OVERFLOW_WARNING_INTERVAL_S` (10.0 s). |
| Backlog | Waiting finals plus busy at least `backlog_warning` (3) | At most every `_BACKLOG_WARNING_INTERVAL_S` (15.0 s). |

`LiveEvent` is frozen. The `on_event` callback is called from the control thread and from the worker thread; it must return quickly. Exceptions from the callback are logged and do not stop the engine.

### 7.2 Statistics (`LiveStats`)

Counters: `finals`, `provisionals`, `discards`, `provisionals_dropped`; totals and maxima for final and provisional decode time; total and maximum final latency; `max_backlog`. `summary()` produces the text printed by the CLI at exit. The GUI does not show statistics.

### 7.3 File events

File jobs use a separate queue with three kinds: `log` (message and level: `info`, `ok`, `warn` or `error`), `progress` (fraction and text), and `done` (status `ok`, `cancelled` or `error`, with the result or the message).

## 8. GUI state management

### 8.1 Module-level state

The GUI keeps all shared state at module level, so that it survives page reloads and browser tabs:

| Name | Type | Contents |
|---|---|---|
| `_options` | `_Options` | `native` (bool) and `simulate_file`. Set by `run()`. |
| `_live` | `_Live` | `engine`, event queue, `state` (idle, loading, listening, stopping), `status`, `level`, `started_at`, confirmed `lines`, `provisional`, `provisional_seq`, `info`, `warning`. |
| `_file` | `_FileJob` | Thread, cancel event, event queue, `running`, `progress`, `log_lines`, `log_epoch`, `last_dir`. |
| `_notes` | list of `_Note` | The last 20 notifications, with increasing ids. |
| `_transcriber` | `Transcriber` or `None` | One shared model cache, created on first use. |

### 8.2 Per-page widgets

`_Widgets` holds the widgets of one page load: buttons, labels, the transcript HTML, dialogs, inputs and the last notification id the page has shown (`seen_note`). Each browser page builds its own `_Widgets` in `_build_page`, which also starts `ui.timer(0.1, _page_tick)`. Settings controls (microphone, quality, pause, WAV) and the language toggle belong to the page, so their values are per page.

### 8.3 Timers and event flow

```mermaid
flowchart LR
    E["Engine threads"] --> Q1["Live event queue"]
    FT["File job thread"] --> Q2["File event queue"]
    Q1 --> AP["app.timer 0.1 s  apply pending"]
    Q2 --> AP
    AP --> ST["Module state _live and _file"]
    AP --> N["Notes list"]
    ST --> PT["Page timer 0.1 s  refresh"]
    N --> PT
    PT --> WG["Page widgets"]
    PT --> NT["ui.notify once per page"]
    style E fill:#d7f5dc
    style FT fill:#f5f0c8
    style ST fill:#d7e6f5
    style WG fill:#d7e6f5
```

- `_apply_pending` (global timer) drains both queues and calls `_apply_live_event` and `_apply_file_event`. It runs with or without open pages.
- `_page_tick` (per page) shows each note whose id is greater than `seen_note`, then calls `_refresh(w)`. Each page therefore shows each notification once.
- `_refresh` sets every widget from the state. It updates the transcript only when the rendered HTML changes, and scrolls to the end when it does.
- Transcript text is HTML-escaped before rendering (`test_il_testo_trascritto_e_protetto_dall_html`).

### 8.4 State transitions

| Event or action | Effect on `_live.state` |
|---|---|
| "Registra" (Record) button | `_start_live` builds the engine and starts it; on success the state is `loading`, status "Avvio..." (Starting...). The engine's events are applied later by the timer. |
| `loading` event | `loading`, with the model message as status. Ignored when `stopping`. |
| `ready` event | `listening`; `started_at` is set; status "In ascolto: parla pure." (Listening: go ahead and speak.). Ignored when `stopping`. |
| "Annulla" (Cancel) or "Ferma" (Stop) | `_stop_live`: state becomes `stopping`; the engine's stop is requested. Status depends on whether loading or listening was active. |
| `stopped` event | `idle`; level, provisional text and engine reference cleared. |
| `error` event | Notification only; the state is changed by the `stopped` event that follows. |
| `warning` event | Stored in `warning` and shown as notification. |

The timer shows elapsed time only in `listening` and `stopping`, from `started_at`. `started_at` is zero until `ready`, so cancelling during loading shows 00:00 (`test_timer_zero_se_l_ascolto_non_e_mai_partito`).

### 8.5 Activity rule in the GUI

Recording and file jobs are mutually exclusive, enforced in four places: the header button is disabled while the engine is not idle; the record button is disabled while a file job runs; `_start_live` refuses to start during a file job; `_start_file_job` refuses to start while the engine is active. A double click is blocked by an immediate `running` check in `_start_file_job`.

### 8.6 Shutdown

`app.on_shutdown` calls `_on_shutdown`: it stops the engine with `wait=True` and a 10 s timeout, and sets the file job's cancel event. The file job thread is a daemon and is not joined.

## 9. File batch pipeline

```mermaid
sequenceDiagram
    autonumber
    box rgb(215, 230, 245) Caller
    participant G as 1 · GUI or CLI
    end
    box rgb(215, 245, 220) Batch
    participant B as 2 · transcribe_files
    end
    box rgb(245, 240, 200) Transcriber
    participant T as 3 · Transcriber
    end
    box rgb(245, 215, 215) Model
    participant F as 4 · faster-whisper
    end
    G->>B: source, output folder, model, language, overwrite
    B->>B: check path, list files, create output folder
    loop each file in sorted order
        B->>B: stop if cancel requested
        B->>B: skip if txt exists and not overwrite
        B->>T: transcribe_file with cancel check
        T->>F: transcribe with VAD filter, beam 5
        F-->>T: segments
        T-->>B: text, one line per segment
        B->>B: write UTF-8 txt if text is not empty
    end
    B-->>G: FileBatchResult counts and written files
```

Details:

- Before the loop, the CLI and the GUI load the model with `ensure_loaded`, so a download failure is reported once.
- `collect_audio_files`: a file is accepted with any extension; a folder is searched only at its top level, for the extensions in `config.AUDIO_EXTENSIONS`, compared in lower case.
- `output_names`: `<stem>.txt`, or `<name>.<ext>.txt` when two files in the same batch share a stem case-insensitively.
- Per file: an existing target is skipped (unless `overwrite`); an exception in `transcribe_file` counts as an error and the batch continues; `Cancelled` is re-raised to stop the batch; empty text is counted as an error and no file is written; a write `OSError` counts as an error.
- Progress is `(index + fraction) / total` inside the batch and an extra `1.0` with the text "Completato" (Completed) at the end.
- The GUI's `done` handler shows the summary text as a notification, styled negative if there were errors and positive otherwise.

## 10. Configuration and defaults

### 10.1 Constants in `config.py`

| Name | Value | Used by |
|---|---|---|
| `SAMPLE_RATE` | 16000 | All audio paths. |
| `WINDOW_SAMPLES` | 512 | Segmenter, VAD, mic block size, file source block size. |
| `WINDOW_S` | 512 / 16000 (32 ms) | Segmenter time arithmetic. |
| `LANGUAGES` | `it` Italiano, `en` English, `auto` Auto | CLI validation, GUI toggles, `LiveSettings` validation. |
| `DEFAULT_LANGUAGE` | `it` | CLI and GUI. |
| `MODELS` | tiny, base, small, medium, turbo | `Transcriber._get` (rejects others), CLI validation. |
| `DEFAULT_PROVISIONAL_MODEL` | `base` | `LiveSettings`, CLI. |
| `DEFAULT_FINAL_MODEL` | `small` | `LiveSettings`, CLI. |
| `DEFAULT_FILE_MODEL` | `small` | CLI `file`. |
| `LIVE_QUALITY` | balanced: (base, small); fast: (base, base) | GUI record action. |
| `FILE_QUALITY` | fast: base; balanced: small; high: medium | GUI file job. |
| `DEFAULT_QUALITY` | `balanced` | GUI selectors. |
| `AUDIO_EXTENSIONS` | .aac, .flac, .m4a, .mp3, .ogg, .wav, .wma | Folder search; file picker filter. |

Functions:

- `cpu_threads()` returns `min(8, os.cpu_count() or 4)`. The code comment records that 8 was faster than 4 on the test machine.
- `output_dir()` returns the path in `VOX_OUTPUT` if set; otherwise `<home>\Documents\Vox` if the Documents folder exists, else `<home>\Vox`.

### 10.2 Other constants in code

| Location | Name | Value | Meaning |
|---|---|---|---|
| `live.py` | `_FINAL_BEAM` | 5 | Beam size for final jobs. |
| `live.py` | `_PROVISIONAL_BEAM` | 1 | Beam size for provisional jobs. |
| `live.py` | `_LEVEL_INTERVAL_S` | 0.1 | Level event interval. |
| `live.py` | `_BACKLOG_WARNING_INTERVAL_S` | 15.0 | Backlog warning rate limit. |
| `live.py` | `_NO_AUDIO_S` | 3.0 | Silence before the no-audio warning. |
| `live.py` | `_OVERFLOW_WARNING_INTERVAL_S` | 10.0 | Overflow warning rate limit. |
| `live.py` | `LiveSettings.backlog_warning` | 3 | Waiting finals before the backlog warning. |
| `audio.py` | `_MIC_QUEUE_BLOCKS` | 2000 | Microphone queue capacity in blocks. The code comment says about 60 s of audio. |
| `audio.py` | `FileSource` tail silence | 2.0 s | Silence appended so the last sentence closes. |
| `transcriber.py` | Device and precision | cpu, int8 | `WhisperModel` arguments. |
| `transcriber.py` | Live transcription options | `vad_filter=False`, `condition_on_previous_text=False`, `without_timestamps=True` | Each sentence is independent; the segmenter already did the VAD. |
| `transcriber.py` | File transcription options | beam 5, `vad_filter=True` | Whisper's own VAD skips silence. |
| `ui/app.py` | Window size | 1000 x 780 (native mode only) | `ui.run` `window_size`. |
| `ui/app.py` | Browser host and port | `127.0.0.1`, 8080 by default | `ui.run`; port set by `--port`. |
| `ui/app.py` | Timers | 0.1 s | Global and per-page timers. |
| `ui/app.py` | Notification history | 20 | `_notes` length. |
| `ui/app.py` | Device default key | -1 | "Predefinito di sistema" (System default). |
| `ui/app.py` | Settings ranges | pause 250 to 3000 ms, step 50, default 700 | Settings dialog. |
| `ui/app.py` | File log size | 500 lines | `ui.log(max_lines=500)`. |

### 10.3 Segmenter defaults

See [section 6.4](#64-parameters).

### 10.4 Command-line defaults

| Command and option | Default |
|---|---|
| `live --language` | `it` |
| `live --device` | none (system default) |
| `live --provisional-model` | `base` |
| `live --final-model` | `small` |
| `live --silence-ms` | 700 |
| `live --wav` | not set |
| `live --plain` | off |
| `live --from-file`, `--no-realtime` | not set; realtime on |
| `file --output-dir` | `config.output_dir()` |
| `file --language` | `it` |
| `file --model` | `small` |
| `file --overwrite` | off |
| `gui --browser`, `--port`, `--no-open`, `--simulate-file` | off; 8080; off; not set |

### 10.5 Output paths

| Output | Location |
|---|---|
| Batch `.txt` files | Output folder; `-o` or the dialog overrides it. |
| WAV recordings from the GUI | `<output folder>\registrazioni\YYYYMMDD-HHMMSS.wav` |
| WAV recordings from the CLI | Path given to `--wav`; parent folders are created. |
| Saved transcript (window) | Chosen in the save dialog; default folder is the output folder, default name `trascrizione.txt`. |

## 11. Dependencies and pins

From `pyproject.toml` (requires Python 3.12 or later):

| Package | Constraint | Why | Installed during tests |
|---|---|---|---|
| faster-whisper | `>=1.2.1,<1.3` | The upper bound protects `faster_whisper.vad.get_vad_model()`, which is not a documented API. | 1.2.1 |
| av | `>=11,<19` | faster-whisper 1.2.1 declares `av>=11` without an upper bound, but with av 19 `decode_audio()` fails (`TypeError` on `metadata_errors`). | 18.1.1 |
| numpy | `>=2.0` | Minimum version only. The reason is not recorded in `pyproject.toml`. | 2.5.5 |
| sounddevice | `>=0.5` | Minimum version only; microphone input through PortAudio. No reason recorded for the floor. | 0.5.6 |
| nicegui | `>=4.1` | Minimum set because the GUI uses `app.timer` and `ui.run(root, ...)` (`pyproject.toml` comment). Only 4.1.0 was tested. No upper bound. | 4.1.0 |
| pywebview | `>=6.2` | Minimum version only; native window engine. Only 6.2.1 is recorded as tested. No upper bound. | 6.2.1 |
| pywebview[qt] | `>=6.2`, Linux only | pywebview ships no window engine on Linux. Not tested. | not installed |
| pytest (dev extra) | `>=8` | Test runner. | 9.2.0 |

Transitive packages recorded during tests: ctranslate2 4.9.2, onnxruntime 1.32.0.

Build backend: setuptools 68 or later. Package discovery under `src`. No installer or executable packaging exists.

## 12. Performance measurements

Machine: Windows 11, Intel i5-1335U (12 logical threads), 32 GB RAM, no NVIDIA GPU, Python 3.13.7. Model runs use CPU, `int8`, `cpu_threads=8` unless stated. Each cell is one run on clean recorded speech; values are indicative, not statistics. The benchmark script is `scripts\bench_models.py`; its audio files are not in the repository.

### 12.1 Per-call decode time

| Model and use | Window | Italian | English |
|---|---|---|---|
| tiny, beam 1 | 4 s | 0.36 s | 0.30 s |
| base, beam 1 (provisional) | 4 s | 0.62 s | 0.56 s |
| small, beam 1 | 4 s | 2.02 s | 1.85 s |
| base, beam 5 | 10 s | 0.92 s | 0.61 s |
| small, beam 5 (final) | 10 s | 2.83 s | 2.00 s |

Other observations from the same benchmark:

- With `cpu_threads=4` instead of 8, times were typically 25 to 30 percent slower. Values above 8 were not tried.
- The cost per call barely changes with window length: `base` took 0.56 s on 4 s and 0.61 s on 10 s. Absolute latency, not the real-time factor, is the relevant measure.
- Model load from cache: 0.8 to 1.7 s. First load, including download: tiny 21 s, base 31 s, small 87 s.
- Model sizes in the Hugging Face cache: tiny 75 MB, base 141 MB, small 464 MB.
- Indicative quality, one sample each: `tiny` misheard an Italian passage ("desperienze"); `base` was correct on that passage; `small` misheard "lezioni" as "elezioni" on a 4 s window and was correct on 10 s. This is the reason the final pass corrects the provisional one.
- `medium` and `turbo` were not benchmarked.

### 12.2 Live simulation with real models

Recorded audio fed at real-time pace through `vox live --from-file`. Provisional model `base`, final model `small`, both active; final code.

| Audio | Final sentences | Provisional updates | Final decode, avg (max) | Pause to final text, avg (max) | Provisional decode, avg (max) | Max queue |
|---|---|---|---|---|---|---|
| Italian, 78 s continuous speech | 5 | 65 | 3.47 s (4.15) | 3.70 s (4.59) | 0.74 s (0.95) | 2 |
| English, 128 s with many pauses | 29 | 57 | 2.10 s (2.42) | 2.42 s (3.17) | 0.75 s (2.73) | 2 |

- No sentence lost, no backlog warning, no invented text on pauses. Checked by eye, not automatically.
- The column "Pause to final text" is the recorded metric. For its definition, see the note in [section 5.5](#55-timing-fields).
- The numbers were measured twice, before and after the VAD input fix, and agree.
- File mode (VAD, `small`, beam 5, whole file) gave noticeably better English than the short live fragments on one sample.

### 12.3 Microphone probe

Ten seconds of ambient noise, no speech: ready in 3.3 s; 84 level readings with average 0.22 and maximum 0.32; 0 dropped blocks; no spurious sentences; stop in 0.1 s. This verifies that the stream opens and the level path runs. It does not verify recognition quality.

### 12.4 Docker versus in-process (reasoning, not measured)

Vox runs faster-whisper inside its own process. The tool it came from, `ai_tools` `audio_text`, sent each file to a Docker container with an HTTP POST (see [README.md, section 2](README.md#2-origin)). No measurement compares the two paths in this repository. The table below is technical reasoning about a Linux container on Windows (Docker Desktop with WSL2); it is not a result.

| Aspect | In-process (Vox) | Docker container (expected) |
|---|---|---|
| Model compute | Direct on the host CPU | Close to the same: CPU-bound work in a WSL2 virtual machine is expected to lose little |
| Resources | All logical threads and RAM; `cpu_threads` is `min(8, logical cores)` | CPU and memory available to the container depend on the WSL2 and Docker configuration and need to be set |
| Start | Load the model in the process (0.8 to 1.7 s from cache, see [12.1](#121-per-call-decode-time)) | Container start plus model load, unless the container is kept running |
| Each request | A function call in memory | The audio goes over HTTP: copy and serialisation. Small for one file, relevant for live |
| Files on disk | Read directly | Slower if the files sit in a folder mounted from Windows |
| Live from the microphone | Capture, VAD and both models in one process | No straightforward access to the Windows microphone from a Linux container. A local capture part would still be needed |
| Concurrency | One Whisper worker; final text has priority over provisional | `ai_tools` handled one request at a time and had no live mode |

Why this matters for live text: the provisional update runs about every 1 s and takes about 0.75 s to decode ([12.2](#122-live-simulation-with-real-models)). That margin is already narrow, so an HTTP round trip with the audio for every update would reduce it. This was not tried.

To turn this into a measurement, the same audio file would be run through both paths with the same model (`base` and `small`), recording start time, time per request and CPU use. This needs the image `onerahmet/openai-whisper-asr-webservice` and Docker running; it has not been done. The engine inside that image was not checked, so a comparison at equal model and beam size would also need that verified.

## 13. Testing strategy

The test suite runs without models and without a microphone. The VAD is a fake that decides from amplitude (`tests\conftest.py`), and the speech-to-text component is a fake. `test_vad.py` is the only file that uses the real VAD model, shipped inside faster-whisper, so no download is needed.

Counts come from reading the test files and match the latest pytest run (73 passed).

| File | Functions | Cases | What is covered |
|---|---|---|---|
| `test_cli.py` | 5 | 9 | Default values of `live`; `file` arguments; invalid arguments are rejected: an unknown language, an unknown model, or no command (one parametrized test with 3 cases); `--silence-ms` rejects 0, a negative number and a non-number with a usage error and exit code 2 (3 cases), and accepts a valid value. |
| `test_config.py` | 4 | 4 | Quality levels point to existing models; default quality matches default models; output folder from `VOX_OUTPUT`; default folder name. |
| `test_files.py` | 12 | 12 | Single file with any extension; folder filter and order; parameters passed to the transcriber; skip unless overwrite; name collisions; one failing file does not stop others; write error does not stop batch; clear error for an uncreatable output folder; empty text creates no file; cancel keeps finished files; progress reaches 1; missing path and empty folder. |
| `test_live.py` | 15 | 15 | Event sequence and models used; a provisional never follows its own final; auto language follows the last sentence; a model error does not stop later sentences; backlog warning; Stop still transcribes the sentence in progress; a source that will not open gives an error and stops; `stopped` arrives even if source shutdown fails; Stop during model loading; no-audio warning; overflow warning; WAV recording; statistics; invalid language rejected; level events. |
| `test_segmenter.py` | 16 | 20 | Silence produces nothing; one sentence gives start, provisionals and final; provisional grows with the sentence; uncertain zone does not cause empty provisionals; short noise discarded; two sentences separated by a long pause; short pause does not split; custom pause threshold; long sentence closes with the shorter pause; forced cut at the hard limit; flush closes an open sentence; result does not depend on block size; reset starts from zero; wrong VAD output length raises; non-mono input rejected; incoherent configuration rejected (one parametrized test with 5 cases). |
| `test_ui_state.py` | 10 | 10 | Timer is zero if listening never started; timer counts only while listening or stopping; clock format; `ready` sets listening; late events after Stop do not re-enable the button; a final replaces its provisional; the next sentence's provisional stays; `stopped` returns to idle; transcript is HTML-escaped; placeholder when empty. |
| `test_vad.py` | 3 | 3 | The VAD wrapper does not change its input; one probability per window in [0, 1]; silence is not speech. |
| **Total** | **65** | **73** | |

Test gaps:

- No test uses a real microphone, a real Whisper model, or a real audio file in the suite.
- The GUI is tested only at the state-logic level (`test_ui_state.py`). Widgets, dialogs and layout are not in the suite.
- The browser end-to-end session, the native window launch check and the microphone probe were manual steps. Their scripts are not in the repository; only their results are recorded, in [section 12](#12-performance-measurements) and in the README.
- Concurrency is tested through the live engine with fakes and simulated timing; there is no load test.

## 14. Build and run

Setup (from the README, same commands):

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Run:

| Command | Effect |
|---|---|
| `vox-gui` or `vox gui` | Native window. |
| `vox gui --browser` | Browser mode on `127.0.0.1:8080`; opens a browser unless `--no-open`. |
| `vox devices` | Lists microphones. |
| `vox live -l it` | Live transcription from the microphone until Ctrl+C. |
| `vox live --from-file audio.wav --no-realtime` | Runs on a file as fast as possible; ends by itself. |
| `vox file <path> -l en -m small -o <folder>` | File batch. |
| `python -m vox` | Same as `vox`. |

Benchmark (not part of the package):

```powershell
.\.venv\Scripts\python.exe scripts\bench_models.py --it parlato_it.mp3 --en parlato_en.wav --out risultati.txt
```

Defaults: models `tiny base small`; thread counts 4 and 8; windows 4 s (provisional) and 10 s (final); both languages need at least 15 s of audio. The script prints a table; `--out` also writes it.

Tests: `.\.venv\Scripts\python.exe -m pytest` (`testpaths = ["tests"]`).

There is no packaging step, installer or executable build.

## 15. Known issues and open points

### 15.1 Not verified

| # | Item | Technical note |
|---|---|---|
| 1 | Recognition quality with the laptop microphone | Never measured with a person speaking. |
| 2 | Native window: system save dialog, file and folder pickers | Same pywebview calls as in `ai_tools`; not exercised here. |
| 3 | Stop after the microphone is unplugged during a session | `MicSource.stop` calls `stream.stop()` and `close()` from the control thread; PortAudio may block. Unknown. |
| 4 | Prolonged use on a low-power laptop | Measured for a few minutes only. |
| 5 | Live Fast (`base` + `base`), file High (`medium`), `turbo` | Not measured. |
| 6 | Linux and macOS | Not tried. Linux needs `libportaudio2` and Qt libraries. |
| 7 | Automatic language on short phrases | Provisional text follows the last sentence in Auto, but the first provisional is detected alone. |
| 8 | Two languages in one sentence | One language per sentence. |
| 9 | A listening error loses the sentence in progress | `_run` does not call `flush` after an exception in `_listen`. |
| 10 | First model download cannot be interrupted | `_load_models` calls `ensure_loaded` synchronously; the stop flag is only checked between models. |
| 11 | Performance of Docker versus in-process | Reasoned only, never measured; see [section 12.4](#124-docker-versus-in-process-reasoning-not-measured). |

### 15.2 Code observations

| # | Observation | Impact |
|---|---|---|
| A | `speech` events are emitted but neither the GUI nor the CLI uses them. | None for users. |
| B | `nicegui` and `pywebview` have no upper bound in `pyproject.toml`. Only NiceGUI 4.1.0 and pywebview 6.2.1 were tested. | A future major release could break the GUI. |
| C | Name collisions are checked within one batch only. Running `a.mp3` and then `a.wav` in separate batches leaves the second one skipped as "already transcribed". | Silent skip of a file. |
| D | `Transcriber` has no lock around `transcribe_array` or `transcribe_file`. The GUI shares one instance between live and file work. Safety depends on the one-activity rule in the GUI. | Not safe to call concurrently by design. |
| E | Video containers (for example `.mp4`) are not in the folder filter. Their decoding through PyAV was not tested. | Folder mode skips them; single-file mode accepts any extension. |
| F | `latency_s` starts at dispatch, after the silence limit; see [section 5.5](#55-timing-fields). | Read the full time from the last spoken word as the recorded "pause to final text" value plus the silence limit. |
| G | Browser mode has no authentication. Any local program that can reach the port can use the microphone through the page. | Bound to `127.0.0.1`, which limits access to this computer. |
| H | Sentence numbers are kept by the engine; "Pulisci" (Clear) clears the text but not the numbering, so the information line keeps counting. | Cosmetic. |

## 16. Extension points

| To add | Where | Contract |
|---|---|---|
| Another speech-to-text backend for live | Implement `SpeechToText` (`ensure_loaded`, `transcribe_array`) and pass it to `LiveTranscriber`. | `transcribe_array` gets float32 mono 16 kHz audio and returns `Transcription`. |
| Another backend for files | Implement `FileTranscriber` (`transcribe_file`) and pass it to `transcribe_files`. | Must honour `should_cancel` and call `on_progress`. |
| Another audio source | Implement `AudioSource` (`start`, `stop`, `read`, `finished`, `overflows`). | Blocks of float32 mono 16 kHz; `read` returns `None` on timeout. |
| Another VAD | Pass a `VadFunc` as `vad=` to `LiveTranscriber`. | Returns one probability per window, same length as the input windows. |
| Other segmenter behaviour | Change `SegmenterConfig` defaults or pass a config in `LiveSettings`. | Validation in `__post_init__` must still pass. |
| A new quality level | Add an entry to `LIVE_QUALITY` or `FILE_QUALITY` and to the labels in `ui/app.py`. | The label dictionaries must match the keys. |
| A new language | Add to `LANGUAGES`. | Also needs the CLI and GUI to accept it; the language check reads `LANGUAGES`. Interface strings are inline Italian; there is no translation layer. |
| A new output format | Change the write step in `transcribe_files` and the save path in `ui/app.py`. | Output is plain text today; no subtitle formats exist. |
| A new event consumer | Pass a callable to `LiveTranscriber(on_event=...)`. | Must return quickly; exceptions are logged and do not stop the engine. |

Related: [functional-analysis.md](functional-analysis.md) for behaviour, [README.md](README.md) for history and status.
