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
    CLN["cleaner.py  clean_lines"]
    CLAUDE["claude -p  Claude Code (external)"]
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
    GUI --> CLN
    GUI --> NG
    CLN --> CLAUDE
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
    CFG -.-> CLN
    style CLN fill:#f5f0c8
    style CLAUDE fill:#f5d7d7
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
- `cleaner.py` depends only on `config`. It starts the external `claude` command through `subprocess`, and takes `run` as a parameter so tests inject a fake and never call it. Only `ui/app.py` uses it.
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
| `cleaner.py` | Optional correction of the dictated text with `claude -p`: one call, JSON reply, and a per-line guard that keeps only the changes that look like a recognition error. | `clean_lines()`, `is_misrecognition()`, `diff_words()`, `CleanError`, `is_available()`, `claude_path()`, `kill_running()`, `SYSTEM_PROMPT` | `config` |
| `cli.py` | Command-line interface: `live`, `file`, `devices`, `gui`. Prints events. | `main()`, `build_parser()` | everything above |
| `ui/app.py` | Single-screen GUI. Module-level state, one global timer, per-page widgets. | `run()`, `main()` | everything above, NiceGUI |
| `__main__.py` | `python -m vox` entry; calls `cli.main`. | none | `cli` |
| `scripts/bench_models.py` | Stand-alone benchmark of models on CPU (not part of the package). | `main()` | faster-whisper |
| `vox_exe.py` | Entry point of `Vox.exe` only (not part of the package): log file when there is no console, `freeze_support()`, then the window or the CLI. See [14.1](#141-windows-executable). | `main()`, `attach_log_if_no_console()`, `log_path()` | `vox.ui.app`, `vox.cli` |
| `vox.spec` | PyInstaller spec for `dist\Vox.exe`. | none | PyInstaller |
| `scripts/generate_icon.py` | Draws `app_icon.ico` with Pillow (not part of the package). | `build_master()`, `main()` | Pillow |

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
| `_live` | `_Live` | `engine`, event queue, `state` (idle, loading, listening, stopping), `status`, `level`, `started_at`, confirmed `lines`, `provisional`, `provisional_seq`, `info`, `warning`; for the cleaning: `clean_enabled`, `cleaned`, `cleaned_count`, `cleaning`, `clean_gen`, `clean_on_stop`, `clean_requested`, `lines_at_start`, and the clean event queue `clean_events`; for the manual editing: `edited` (see [8.9](#89-manual-editing)). |
| `_file` | `_FileJob` | Thread, cancel event, event queue, `running`, `progress`, `log_lines`, `log_epoch`, `last_dir`. |
| `_notes` | list of `_Note` | The last 20 notifications, with increasing ids. |
| `_transcriber` | `Transcriber` or `None` | One shared model cache, created on first use, under `_transcriber_lock`. |
| `_warm` | `_Warmup` | `state` (loading, ready, error) and `error` message of the model warm-up that starts with the application (see [8.8](#88-model-warm-up)). |

### 8.2 Per-page widgets

`_Widgets` holds the widgets of one page load: buttons, labels, the transcript HTML, dialogs, inputs and the last notification id the page has shown (`seen_note`). Each browser page builds its own `_Widgets` in `_build_page`, which also starts `ui.timer(0.1, _page_tick)`. Settings controls (microphone, quality, pause, WAV) and the language toggle belong to the page, so their values are per page. The cleaning checkbox is the exception: its value is `_live.clean_enabled`, shared by all pages, because a reload or a second tab must not switch on, unseen, a feature that sends the text out. The checkbox calls `_set_clean_enabled` on change, and `_refresh` aligns each page's box to the state. The manual editor is page state too: `editing`, `edit_base` (the exported text when the edit started), and the widgets `edit_btn`, `apply_btn`, `cancel_edit_btn`, `editor`; so a draft never leaves the page where it is written.

### 8.3 Timers and event flow

```mermaid
flowchart LR
    E["Engine threads"] --> Q1["Live event queue"]
    FT["File job thread"] --> Q2["File event queue"]
    CT["Cleaner thread"] --> Q3["Clean event queue"]
    Q1 --> AP["app.timer 0.1 s  apply pending"]
    Q2 --> AP
    Q3 --> AP
    AP --> ST["Module state _live and _file"]
    AP --> N["Notes list"]
    ST --> PT["Page timer 0.1 s  refresh"]
    N --> PT
    PT --> WG["Page widgets"]
    PT --> NT["ui.notify once per page"]
    style E fill:#d7f5dc
    style FT fill:#f5f0c8
    style CT fill:#f5f0c8
    style ST fill:#d7e6f5
    style WG fill:#d7e6f5
```

- `_apply_pending` (global timer) drains the three queues and calls `_apply_live_event`, `_apply_clean_event` and `_apply_file_event`. After the live events it starts the cleaning if `clean_requested` is set. It runs with or without open pages.
- `_page_tick` (per page) shows each note whose id is greater than `seen_note`, then calls `_refresh(w)`. Each page therefore shows each notification once.
- `_refresh` sets every widget from the state. It updates the transcript only when the rendered HTML changes, and scrolls to the end when it does. It never writes the editor's value (only `_begin_edit` and `_end_edit` do): at 0.1 s it would overwrite what the user is typing. It only switches the visibility and the enabled flags of the text panel.
- Transcript text is HTML-escaped before rendering (`test_il_testo_trascritto_e_protetto_dall_html`).

### 8.4 State transitions

| Event or action | Effect on `_live.state` |
|---|---|
| "Registra" (Record) button | `_start_live` builds the engine and starts it; on success the state is `loading`, status "Avvio..." (Starting...). The engine's events are applied later by the timer. |
| `loading` event | `loading`, with the model message as status. Ignored when `stopping`. |
| `ready` event | `listening`; `started_at` is set; status "In ascolto: parla pure." (Listening: go ahead and speak.). Ignored when `stopping`. |
| "Annulla" (Cancel) or "Ferma" (Stop) | `_stop_live`: state becomes `stopping`; the engine's stop is requested. Status depends on whether loading or listening was active. |
| `stopped` event | `idle`; level, provisional text and engine reference cleared. If `clean_on_stop` is set, the text was not edited by hand (`not edited`) and the recording added sentences (`len(lines) > lines_at_start`), `clean_requested` is set; the global timer then starts the cleaning (see [8.7](#87-text-cleaning)). |
| `error` event | Notification only; the state is changed by the `stopped` event that follows. |
| `warning` event | Stored in `warning` and shown as notification. |

The timer shows elapsed time only in `listening` and `stopping`, from `started_at`. `started_at` is zero until `ready`, so cancelling during loading shows 00:00 (`test_timer_zero_se_l_ascolto_non_e_mai_partito`).

### 8.5 Activity rule in the GUI

Recording and file jobs are mutually exclusive, enforced in four places: the header button is disabled while the engine is not idle; the record button is disabled while a file job runs; `_start_live` refuses to start during a file job; `_start_file_job` refuses to start while the engine is active. A double click is blocked by an immediate `running` check in `_start_file_job`.

### 8.6 Shutdown

`app.on_shutdown` calls `_on_shutdown`: it stops the engine with `wait=True` and a 10 s timeout, and sets the file job's cancel event. The file job thread is a daemon and is not joined.

### 8.7 Text cleaning

Functional rules are in [functional-analysis.md, section 5.12](functional-analysis.md#512-text-cleaning). Implementation:

| Step | Where | What happens |
|---|---|---|
| Snapshot | `_start_live` | After the engine starts, `clean_on_stop = clean_enabled and claude available` and `lines_at_start = len(lines)`. The checkbox is disabled during a recording, so the value holds until the stop. |
| Request | `_apply_live_event`, `stopped` | Sets `clean_requested` only if `clean_on_stop` and the recording added sentences. The status stays "Fermo. Ripulisco il testo..." if an earlier cleaning is still running (Registra then Annulla). The function stays free of side effects, so it can be tested. |
| Start | `_start_cleaning` (called by `_apply_pending`) | Increments `clean_gen`, copies `lines`, sets `cleaning` and the status, starts the daemon thread `vox-cleaner`. |
| Call | `cleaner.clean_lines` | Writes the system prompt to a UTF-8 file in a new temporary folder, which is also the working directory (so no project `CLAUDE.md` is read). Runs `claude -p --model haiku --system-prompt-file ... --tools "" --no-session-persistence --setting-sources local --strict-mcp-config --disable-slash-commands --output-format json` through `_run_process`. The text goes to standard input as UTF-8 bytes; nothing non-ASCII is passed as an argument. |
| Process | `cleaner._run_process` | `Popen` with standard input, output and error on three files in the temporary folder (no pipes), `process.wait(timeout)` and `CREATE_NO_WINDOW` (Windows). On a timeout it calls `_kill_tree` (`taskkill /F /T` on Windows, then `process.kill()`), waits at most 5 s for the process to end, and re-raises `TimeoutExpired`, which `clean_lines` turns into a `CleanError`. The running processes are kept in `_running`. |
| Shutdown | `_on_shutdown` | Calls `cleaner.kill_running()`, which closes the processes in `_running`, so closing the window during a cleaning does not leave `cmd` and `node` alive. |
| Reply | `cleaner._parse_reply` | A non-zero exit code is an error (the message, for example "Not logged in", is on stdout). Otherwise the JSON is read: `is_error` or a subtype other than `success` is an error; `result` is split into lines. |
| Contract and guard | `cleaner.clean_lines`, `_merge_line`, `_merge_block`, `is_misrecognition` | The reply must have as many lines as were sent, or `clean_lines` raises a `CleanError`. For each line, `_merge_line` compares the original and the proposed words with `difflib.SequenceMatcher`; for each differing block it keeps the proposed words only if `is_misrecognition` allows it (rules below), otherwise the original words stay. Removed or added words are never applied. Lines that come out unchanged are returned exactly as sent, spaces included. |
| Result | `clean_events` | The thread puts `(generation, "done", (lines, count))` or `(generation, "error", message)`. |
| Apply | `_apply_clean_event` | Ignores a result whose generation is not `clean_gen`. Otherwise clears `cleaning`, restores the status "Fermo." if idle, and stores `cleaned` and `cleaned_count`, or returns a warning. |
| Reset | `_clear_transcript` | Clears `cleaned`, resets the counts and increments `clean_gen`, so a result still on its way is discarded. |
| Export | `_export_lines` | `cleaned` + `lines[cleaned_count:]`: the cleaned text, then any sentence added later. Used by Copia and Salva .txt. |
| Render | `_render_transcript` | With a cleaning applied: the "Originale" block (all `lines`, grey, plus the provisional text), then the "Ripulito" block with only `cleaned`, each line drawn word by word through `cleaner.diff_words(original, corrected)` and the corrected words wrapped in `<mark class="vox-fix">` (the text is HTML-escaped first), then a note with the number of sentences not yet cleaned (`len(lines) - cleaned_count`). The block never shows a sentence that was not cleaned. |

Decisions and limits:

- **`--output-format json`**: an error and a reply cannot be confused. With plain text output, "Not logged in" would be a reply. The exit code is also checked.
- **`--bare` is not used**: it skips `CLAUDE.md` discovery but, in the tested version (2.1.329), it does not use the login ("Not logged in"). The neutral working folder removes the project `CLAUDE.md` files.
- **`--setting-sources local`**: checked in 2.1.329 by asking the model which instruction files it had received. With the other flags only, it listed the user-level `CLAUDE.md`; with `local` it answered "NESSUNO", and the call was still authenticated. The user's hooks and plugins come from the same settings, so they are skipped too. It also made the calls faster (the same two hand runs: 6.2 s and 5.3 s before, 3.0 s and 3.0 s after). The meaning of the value may change in other versions of Claude Code.
- **The guard rules (`is_misrecognition`).** Everything is decided on "clean" words: the core of each word (without leading and trailing punctuation, `_split_token`) must match `_WORD`, letters with apostrophes only, so a digit, a quote or any other sign inside a word refuses the block («1,5» cannot become «15»). `_plain` is a word reduced to lower-case letters without accents; `_accented` keeps the accents. Refused in every case: an interjection (`_INTERJECTIONS`: eh, ah, uhm, ehm...), a number word (`_NUMBER_WORDS`, an exact list of the long ones: «sessanta», «quattordici»... the short ones are protected by the short-word rule), a negative prefix (`_is_negation_pair`), an «h» removed (`_drops_h`), an apostrophe removed, an accent removed unless an apostrophe is added («pò» → «po'»). One word for one word: plain forms equal and accents or apostrophes added; or words of up to three letters (`_SHORT_WORD`) only through `_differ_by_silent_h` («a»/«ha», «lo»/«l'ho»), because «ma»/«a», «cioè»/«io» and «i»/«il» look alike and are different words; or longer words with a `SequenceMatcher` ratio of at least 0.75 (`_MIN_SIMILARITY`), at most one letter of difference in length (`_MAX_LENGTH_DIFF`) and that do not differ only by the final vowel (`_is_inflection`: «avevo»/«aveva», «margine»/«margini»). A different number of words goes to `_is_split_or_join`: no punctuation between the pieces, no one-letter fragment except «a», never two function words (`_FUNCTION_WORDS`) or capitalised words joined, and plain forms equal or a ratio of at least 0.9 (`_MIN_JOIN_SIMILARITY`) with every word having at least half of its letters aligned (`_letters_aligned`). `_graft` puts the corrected letters inside the original word: leading and trailing punctuation come from the original, and the capitalisation pattern of the original is kept (`_case_like`). `_merge_line` compares the words without regard to capitals, so a difference in capitals alone never opens a block. A block that is longer on the model's side is kept as the original (a fragment would be worse). A block that is shorter on the model's side keeps every original word and replaces only the pairs whose plain form is equal (accent corrections), so that no word is duplicated.
- **Why these rules.** Each one comes from a failure found by testing or by an independent review, not from a guess. With a threshold of 0.6 the pair «tutti»/«utile» passed by chance; a first fallback turned «avvenire» into «venire» and dropped the «a»; a similarity rule for short words let «Cioè,» become «Io» and «ma» become «a»; a join threshold of 0.8 accepted «progetto, no?» → «progetto.». The first review showed whole words removed or added in the join branch («Non contemporaneamente, dico» → «Contemporaneamente dico»), the model's punctuation and capitals carried into the text, «lo ho fatto» becoming «l'ho ho fatto», «Eh» passing as a silent «h», digits and negative prefixes passing by similarity. The second review showed digits with separators changing value («1,5» → «15»), the number branch skipping later rules, accents and «h» being removable, joins through punctuation and one-letter fragments, and changes of person, gender and number («avevo» → «aveva»). A third, scoped check found one more case: when a join and a split are close together, the block has the same number of words on both sides but shifted boundaries, so pairing by position let «ventivo» become «preventivo» and produced `"ilcliente pre preventivo"`; the length rule above closes it. After the second round the design was cut down to a few structural rules instead of more word lists, and the remaining findings were accepted as documented risk. The final rule on endings was measured on the benchmark replies: with and without it the same 31 words were corrected, with it one correct sentence («margine» → «margini») stopped being changed and one real correction («madrea» → «madre») was lost.
- **Residual risks (documented, not closed).** A similar verb or name with another letter in the middle («perso» → «preso»); two common content words joined into one («garage preventivo»); two adjacent corrections of which one is lost (the diff puts them in one block, and the fallback keeps only accent corrections); a word wrongly split into two non-words; a number written in letters as a compound («ventitré» → «ventisei»), because only the long exact numbers are listed; «perché» → «perchè» (grave for acute); and double spaces or tabs inside a corrected line collapsed into one space. A fuzz of 20,000 random line pairs gave no exception, and the word count changed only through splits and joins.
- **Benchmark of the real quality.** Scripts and recordings are not in the repository; the method and results are in [functional-analysis.md, section 5.12](functional-analysis.md#512-text-cleaning): 28 reference sentences read by two synthetic voices at two speeds (112 files), transcribed with `tiny`, `base` and `small` (clean and noisy), 105 unique sentences used for `small`. Result with the final guard on one run of `haiku`: 251 wrong words → 219 (13%); with an earlier, slightly looser guard, 20% in two runs of `haiku` and 20% in one of `sonnet`, so a stronger model did not help; 12 lines of speech with fillers, all rewritten by the previous prompt, are changed in 2 lines (the 2 with real errors). Time: about 12 to 16 s per call of 24 lines with `haiku`. The numbers vary between runs.
- **`--strict-mcp-config`**: avoids starting the user's MCP servers. One measurement of a one-sentence call: 6.4 s without, 4.6 s with.
- **`claude` is a shim on Windows**: `shutil.which` returns `claude.CMD` (an npm launcher). Standard input and the temporary file carry the text, so the shim does not alter accents. `subprocess.run` is not used for the call: on a timeout it kills only `cmd.exe`, then waits for the pipes held by the `node` child, so the timeout fired only when the child ended (12.1 s instead of 2 s in a control run with a `.cmd` shim). A first replacement, `Popen` with pipes and `communicate`, still failed in two cases found by a review and reproduced: if the child survives the forced kill, leaving the `with Popen` block waits for the pipes; and writing more than about 4 KB to a child that is not reading blocks before the timeout starts (8 to 12 s instead of 2 s). `_run_process` therefore uses files instead of pipes and `wait(timeout)`: it returned after 2.2 s in both controls. A real blocked `claude` request was not tried.
- **Temporary folder cleanup**: `TemporaryDirectory(..., ignore_cleanup_errors=True)`, because on Windows a surviving child can keep its files locked.
- **No console window**: `vox-gui` has no console; starting `claude.CMD` would open a black `cmd` window at each cleaning. `CREATE_NO_WINDOW` prevents it. Checked in the tests (the argument passed to `Popen`), not on screen.
- **Whole text, once**: the model sees all the sentences, which helps to spell a name always the same way. The wait grows with the text; it was measured only with calls of up to 24 lines.
- **Lines are paired one to one**: the contract needs the same number of lines, so `cleaned[i]` is the corrected `lines[i]`. If the model merges or drops a line, the whole reply is discarded.

### 8.8 Model warm-up

| Item | Detail |
|---|---|
| State | Module-level `_warm` (`_Warmup`): `state` is `loading` (the default), `ready` or `error`, and `error` holds a message for the timer. |
| Start | `run()` registers `app.on_startup(_start_warmup)`, which starts the daemon thread `vox-warmup`. `on_startup` runs only in the server process, not in the child process of the native window. |
| Work | `_warm_up` calls `_get_transcriber().ensure_loaded(name)` for each model in `config.LIVE_QUALITY` (`base`, `small`) and `silero_vad()`. On an exception it sets `error` and then `state = "error"`. |
| Shared cache | `_get_transcriber` takes `_transcriber_lock`: the warm-up and a file job can call it at the same time, and without the lock they could build two `Transcriber` objects and load the models twice (`test_due_chiamate_insieme_creano_un_solo_transcriber`). |
| Button | `_record_button(state, file_job_running, warm_state)` returns text, icon, colour and enabled flag: while idle and `loading` it is `Preparo...`, grey, disabled; with `error` it is enabled. `_refresh` uses it, and `_build_record_bar` uses it too, so that the button is **created** in the right state. Starting from "Registra" enabled and blocking it at the first tick (0.1 s later) left an instant in which a press was accepted by the page and refused by the server (seen in a browser check). |
| Guard | `_start_live` refuses to start while `state == "loading"`, with a warning, for a page that is behind. |
| Error | `_apply_pending` shows `error` once as a warning and clears it. |
| Status | While idle and loading, `_refresh` shows `_STATUS_WARMING` instead of `_live.status`. The text is kept short so that it fits on one line and the layout does not move. |

Measured on the test computer, one run per step: import of `faster_whisper` 0.29 s, model `base` 1.14 s, model `small` 1.78 s, VAD 0.09 s, about 3.3 s in total; with the models in memory, from Registra to the `ready` event 0.01 to 0.12 s depending on the microphone. In a browser (headless Edge) on a freshly started server: button blocked about 2.4 s, then enabled; 0.34 s from the click to "Ferma" and "In ascolto" (including the polling); the whole flow up to the cleaned text worked (see section 8.7).

### 8.9 Manual editing

Functional rules are in [functional-analysis.md, section 5.13](functional-analysis.md#513-editing-the-text-by-hand). Implementation:

| Item | Where | What happens |
|---|---|---|
| Permission | `_can_edit(state, cleaning)` | True only when `state == "idle"` and not `cleaning`. Used by `_refresh` (to enable "Modifica" and "Applica"), by `_begin_edit` (for a page that is behind) and by `_apply_edit`. |
| Open | `_begin_edit(w)` | Takes `edit_base = _transcript_text()`, puts it in the editor, sets `w.editing`, calls `_refresh(w)` so that the field is visible, then `run_method("focus")`. |
| Apply | `_apply_edit(text, base)` | Pure state function, returns `None` or the reason for refusing. Refuses if `_can_edit` is false, or if `_transcript_text() != base` (another tab recorded in the meantime: applying would delete those sentences). Normalises line ends. If the text equals `base` it returns without touching the state (an Applica with no change must not suspend the cleaning or replace the original with the cleaned text). Otherwise: each line is right-trimmed (a line of spaces is an empty line, which the CSS rule `.vox-line:empty` gives a height), empty lines at both ends are dropped, `lines` is replaced, `cleaned` and `cleaned_count` are reset, `provisional` and `info` are cleared, `clean_gen` is incremented, and `edited = bool(lines)`. |
| Page action | `_confirm_edit(w)` | Calls `_apply_edit`; on a refusal it shows `ui.notify` on this page only (not `_add_note`, which reaches every tab) and leaves the draft in the editor. On success it calls `_end_edit(w)` (empties the editor, clears `editing` and `edit_base`). |
| Suspended cleaning | `_apply_live_event`, `stopped` | The condition `not s.edited` keeps `clean_requested` from being set. The checkbox is not touched: it stays as the user left it. |
| End of the state | `_clear_transcript` | Sets `edited = False`: the text starts again from zero and the automatic cleaning is active again. |
| Display | `_render_transcript` | With `edited` and no cleaned block, the caption "Modificato a mano" and a note about the suspended cleaning are inserted at the top. The text is HTML-escaped as usual. |
| Record button | `_record_button(..., editing)` | While idle and `editing`, the button is disabled; in the other states it is not affected, so that "Ferma" stays clickable if another tab started listening. `_toggle_live` also refuses to start while `w.editing` (server-side guard for a page that is behind). |

Decisions:

- **Free text, not a per-sentence editor.** The edit replaces the original/cleaned pairing (`lines`/`cleaned`) with `lines` only. The pairing cannot survive free edits: lines can be merged, split or deleted.
- **The `base` snapshot instead of a revision counter.** Comparing the exported text is enough to detect "someone else changed the text" and needs no new state; the price is that two changes that leave the same text go unnoticed, which is harmless.
- **No cleaning of the new sentences after an edit.** Option chosen with the user: a single rule ("edited by hand: no cleaning until Pulisci") instead of tracking which lines are the user's. The alternative, cleaning only the sentences after the edit, would need `cleaned`, `_export_lines` and the rendering to work on an offset.
- **Not allowed while recording.** The final sentences keep arriving in `lines` and would mix with what the user writes.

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
| `config.py` | `CLEAN_MODEL` | `haiku` | Model alias passed to `claude --model`. |
| `config.py` | `CLEAN_TIMEOUT_S` | 300.0 | Time limit of one `claude -p` call. |
| `cleaner.py` | `_DRAIN_TIMEOUT_S` | 5.0 | Wait for the process to end after the forced kill. |
| `cleaner.py` | `_MIN_SIMILARITY` | 0.75 | Minimum letter similarity of a replaced word. See section 8.7. |
| `cleaner.py` | `_SHORT_WORD` | 3 | Words up to this length are corrected only by accent or silent «h». |
| `cleaner.py` | `_INTERJECTIONS`, `_NEGATION_PREFIXES`, `_NUMBER_WORDS`, `_FUNCTION_WORDS`, `_WORD` | word lists and a pattern | Words that the guard never lets the model change by similarity: fillers, negation prefixes, long numbers; the function words that are never joined into one; and the pattern of a clean word. |
| `cleaner.py` | `_MIN_JOIN_SIMILARITY` | 0.9 | Minimum similarity for a word split or joined. |
| `cleaner.py` | `_MAX_LENGTH_DIFF` | 1 | Largest difference in letters between a word and its replacement. |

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

Build backend: setuptools 68 or later. Package discovery under `src`. The optional extra `build` (`pyinstaller>=6.10,<7`, `pillow>=10`; installed during the build: PyInstaller 6.22.3, pyinstaller-hooks-contrib 2026.11, Pillow 13.0.0) builds the Windows executable, see [14.1](#141-windows-executable). There is no installer.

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

Counts come from reading the test files and match the latest pytest run (282 passed).

| File | Functions | Cases | What is covered |
|---|---|---|---|
| `test_cleaner.py` | 51 | 162 | A fake `run` replaces `claude`: empty text does not call it and blank lines keep their place; wrong words corrected line by line; a line without errors comes back identical, spaces included; blank lines do not shift the others; accents travel as UTF-8 both ways (standard input and prompt file); the prompt asks only for corrections of misrecognized words and for leaving fillers, repetitions and false starts; the command has no tools, no user settings (`--setting-sources local`), runs in a temporary folder, asks for JSON, and the text is not an argument; the model can be chosen; `claude` not found; an error exit code shows its message, from standard error if standard output is empty; timeout; process cannot start; an unreadable or malformed reply (one parametrized test, 6 cases); `is_error` and a non-success subtype are not taken as text; a list of events counts its last item. Contract and guard: a reply with fewer or more lines is discarded; a comment from the model in place of the line does not pass; `is_misrecognition` accepts 14 recognition errors and refuses 19 pairs (synonyms, rewrites, removals, capitals or punctuation only, short words that only look alike); fillers, repetitions and false starts stay; a synonym leaves the original word; added words are ignored; a correction next to a rewrite is kept; a split word is corrected without losing a piece; an addition in a block never leaves a fragment; «Cioè» never becomes «Io» and «ma» never «a». The guard against changes of meaning, from the first review (19 cases: a negation removed or added, a duplicated word, a filler with a silent «h», two real words joined, digits, number words, negative prefixes) and from the second (digits with separators, common words that used to skip the rules, accents, apostrophes and «h» removed, joins through punctuation, one-letter fragments, signs inside words: 36 cases); the correction keeps the punctuation and the capitalisation pattern of the original (7 and 4 cases); an apostrophe added is a correction and an apostrophe removed is not (4 cases); a change of the final vowel only is refused (7 cases) while real hearing errors are accepted (7 cases); `diff_words` marks only the corrected words; shifted word boundaries (a join and a split close together) leave the line unchanged (4 cases) and a word cannot change by more than one letter in length; the corrections lost on purpose are pinned by a test; the spaces at the edges of a corrected line are kept; lines swapped by the model do not produce a change of meaning. `_run_process`: no console window and no pipes (input, output and error are files); a timeout kills the tree and reports the call's timeout; a process that survives the forced kill does not block; a real process carries UTF-8 bytes; a 200 KB input to a child that does not read does not defeat the timeout; `kill_running` closes a call in progress; and, on Windows only, a real `.cmd` shim whose child never ends is closed at the timeout and the child is gone, and a child that survives the kill (simulated by closing only `cmd.exe`) does not block the function. |
| `test_cli.py` | 5 | 9 | Default values of `live`; `file` arguments; invalid arguments are rejected: an unknown language, an unknown model, or no command (one parametrized test with 3 cases); `--silence-ms` rejects 0, a negative number and a non-number with a usage error and exit code 2 (3 cases), and accepts a valid value. |
| `test_config.py` | 4 | 4 | Quality levels point to existing models; default quality matches default models; output folder from `VOX_OUTPUT`; default folder name. |
| `test_files.py` | 12 | 12 | Single file with any extension; folder filter and order; parameters passed to the transcriber; skip unless overwrite; name collisions; one failing file does not stop others; write error does not stop batch; clear error for an uncreatable output folder; empty text creates no file; cancel keeps finished files; progress reaches 1; missing path and empty folder. |
| `test_live.py` | 15 | 15 | Event sequence and models used; a provisional never follows its own final; auto language follows the last sentence; a model error does not stop later sentences; backlog warning; Stop still transcribes the sentence in progress; a source that will not open gives an error and stops; `stopped` arrives even if source shutdown fails; Stop during model loading; no-audio warning; overflow warning; WAV recording; statistics; invalid language rejected; level events. |
| `test_segmenter.py` | 16 | 20 | Silence produces nothing; one sentence gives start, provisionals and final; provisional grows with the sentence; uncertain zone does not cause empty provisionals; short noise discarded; two sentences separated by a long pause; short pause does not split; custom pause threshold; long sentence closes with the shorter pause; forced cut at the hard limit; flush closes an open sentence; result does not depend on block size; reset starts from zero; wrong VAD output length raises; non-mono input rejected; incoherent configuration rejected (one parametrized test with 5 cases). |
| `test_ui_state.py` | 57 | 57 | Timer is zero if listening never started; timer counts only while listening or stopping; clock format; `ready` sets listening; late events after Stop do not re-enable the button; a final replaces its provisional; the next sentence's provisional stays; `stopped` returns to idle; transcript is HTML-escaped; placeholder when empty. Cleaning: `stopped` requests it only with the option on and new sentences; a successful cleaning shows the cleaned block; a failed one keeps the original and warns; an unexpected error is reported, not lost in the thread; an old result is discarded; Pulisci discards a result on its way; Copia and Salva use the cleaned text and keep later sentences; the original is grey above and the cleaned text below, HTML-escaped; the provisional text stays in the original block; the "Ripulito" block never shows a sentence that was not cleaned, and says how many are missing (singular and plural); the corrected words are marked and the others are not, nothing is marked when nothing changed, and the marked text is HTML-escaped; `_apply_pending` links stop, cleaning and result; Registra during a cleaning (the result arrives while listening); a second Ferma discards the first cleaning; Pulisci during a recording does not block the cleaning at the next Ferma; Annulla after a Registra keeps the "cleaning" status; the checkbox choice lives in the state, not in the page; shutting down closes the running cleanings. Model warm-up: Registra is disabled while the models load, enabled when ready, and enabled when the loading failed; the other states of the button do not depend on the warm-up; the warm-up loads `base` and `small` and the VAD and then marks ready; a failed warm-up unblocks the button and warns once; the warm-up starts at application start (`run` registers it); two simultaneous calls to `_get_transcriber` build one `Transcriber`. Manual editing: editing is allowed only when idle and not cleaning; Applica replaces the text (empty lines kept, copy and save use it) and resets the cleaned block and bumps the generation; line ends are normalised and empty lines at the edges dropped; a line of spaces becomes an empty line; Applica with nothing changed leaves the state alone (also an empty text over an empty text); an empty text counts as Pulisci and does not suspend the cleaning; Applica is refused while listening, stopping, loading or cleaning, and when another tab changed the text (the sentence of the other tab is not lost); after an edit `stopped` does not request the cleaning and the later sentences stay as recorded; Pulisci switches the cleaning back on; a late cleaning result does not replace the edited text; the edited text is HTML-escaped and has its caption (and the unedited text has none); an empty line stays a line in the block; Registra is disabled during an edit only when idle, so Ferma and Annulla stay enabled. The `live` fixture replaces `clean_lines` with a function that fails, so no test can start the real `claude`. |
| `test_vad.py` | 3 | 3 | The VAD wrapper does not change its input; one probability per window in [0, 1]; silence is not speech. |
| **Total** | **163** | **282** | |

Test gaps:

- No test uses a real microphone, a real Whisper model, or a real audio file in the suite.
- The GUI is tested only at the state-logic level (`test_ui_state.py`). Widgets, dialogs and layout are not in the suite. The blocked button, the click, the listening state and the two-colour display (original grey on top, cleaned text in blue below) were seen in a real browser: headless Edge driven through DevTools against a freshly started server, with a synthetic voice in place of the microphone, plus screenshots. That script is not in the repository. The settings dialog was not opened in that check, and the native window (pywebview) was not driven: only started and seen open. The manual editor was driven in the same way (headless Chrome through DevTools, against a server with pre-loaded sentences and no models): open, type, apply, apply with no change, refusal when a second tab appended a sentence, and the buttons while another tab was listening. That script is not in the repository either.
- The real `claude -p` call is not in the suite (it needs the network and a login). It was run by hand from Python on Windows with six invented sentences, and in a simulated recording with a synthetic Italian voice and the real Whisper models. Those scripts are not in the repository.
- The browser end-to-end session, the native window launch check and the microphone probe were manual steps. Their scripts are not in the repository; only their results are recorded, in [section 12](#12-performance-measurements) and in the README.
- Concurrency is tested through the live engine with fakes and simulated timing; there is no load test.

## 14. Build and run

Setup (from the README, same commands):

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

The environment is bound to the folder path: `pyvenv.cfg`, the editable-install file and the launchers record it. After a rename or move of the folder, the commands above must be run again (see [README.md, section 8](README.md#8-install-run-and-test)). Without that, `vox.exe` and `vox-gui.exe` exit silently and `import vox` fails; `PYTHONPATH=src` with the environment's `python.exe` is a stopgap.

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

### 14.1 Windows executable

`dist\Vox.exe` is a single file for Windows, built with PyInstaller (the same approach as `Friedrich.exe` of md_viewer). It contains the window; the other commands stay in the virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\.venv\Scripts\python.exe -m PyInstaller vox.spec --noconfirm --clean
```

Result of the build on 2026-12-11: one file of 130,287,527 bytes (124 MiB), GUI subsystem (no console), icon `app_icon.ico`; about 2.5 minutes. `build\` and `dist\` are in `.gitignore`. The build uses the working tree, so it includes changes not yet committed. A running `Vox.exe` locks `dist\`: close it before a rebuild.

| File | Role |
|---|---|
| `vox_exe.py` | Entry point of the executable. |
| `vox.spec` | PyInstaller spec: one file, `console=False`, `upx=False`, `pathex=["src"]`. |
| `app_icon.ico` | Icon, sizes 16 to 256 px. |
| `scripts/generate_icon.py` | Draws the icon with Pillow: a white microphone on a blue disc. `--preview <png>` also writes a preview. |

**Entry point.** `main()` in `vox_exe.py` does three things, and the order matters:

1. `attach_log_if_no_console()`. In a windowed build `sys.stdout` and `sys.stderr` are `None`. uvicorn's log formatter and the Hugging Face download progress bar write to them, so the application could fail at start or at the first download. If either stream is `None`, both are bound to `%LOCALAPPDATA%\Vox\vox.log` (append, UTF-8, line-buffered). At start-up the main process rotates the file to `vox.log.1` if it is above 1,000,000 bytes (never while running, so a long session can grow past that). If another instance of `Vox.exe` holds the file open, Windows refuses the rename and the process keeps appending to the same file: the rotation has its own `try`, because a failure there once sent the whole log to the null device (reproduced with a 1.2 MB log held open: no text written, exit code 0). The child process of the window never rotates it. If the file cannot be opened, the null device is used. Nothing happens when a console exists, so a run from the virtual environment is unchanged.
2. `multiprocessing.freeze_support()`. NiceGUI starts the native window in a spawned child process, which starts as `Vox.exe --multiprocessing-fork ...`. This call must come before argparse sees the arguments.
3. No arguments: `vox.ui.app.run()` (window). Any argument: `vox.cli.main()`, so `Vox.exe gui --browser --no-open --port 8099` works. `devices`, `file` and `live` print to the log, not to a terminal. An invalid argument (a file dragged onto the icon, for example) opens no window: argparse's error is in the log.

**Spec.** The hooks of pyinstaller-hooks-contrib cover nicegui (its data files), pywebview (the WebView2 libraries), clr, av, sounddevice, onnxruntime and uvicorn. The spec adds only what they do not cover: `collect_dynamic_libs("ctranslate2")` (no hook exists) and `collect_data_files("faster_whisper")` (the VAD model `assets/silero_vad_v6.onnx`, which `get_vad_model()` reads as a file). UPX is off: it is known to corrupt DLLs such as those of ctranslate2 and onnxruntime. The Whisper models are not bundled; they are downloaded on first use into the Hugging Face cache, as in the virtual environment. The window icon is taken by pywebview from the executable itself (`ExtractIconW` on `sys.executable`), so the `.ico` is not bundled as data.

PyInstaller reports three hidden imports as not found (`pycparser.lextab`, `pycparser.yacctab`, `tzdata`) and a list of optional modules (IPython, pandas, matplotlib and others). None of them had a visible effect in the tests below.

**No change to the application code was needed.** The checks that settled this: the default output folder is absolute (`<Documents>\Vox`); nothing is written next to `__file__` (in a one-file build that is a temporary folder); `cleaner.py` already starts `claude` with `CREATE_NO_WINDOW` and takes its input from a file.

**Runtime behaviour.**

- A one-file executable unpacks itself into `%TEMP%\_MEI...` at every start. The window appeared after 9.0 s and 7.9 s in two runs on this PC (models already in cache). The folder is removed at a normal exit and left behind if the process is killed (297 MB each, measured on seven folders left by killed test runs).
- Closing the window ended all `Vox.exe` processes after 5.7 s. Closing it in the first moments after it appears, before WebView2 has finished starting, writes a pywebview trace (`WebView2 initialization failed ... E_ABORT`) to the log; no process was left behind.
- One process holds the server and the models (about 650 MB of memory in the run measured); a second one holds the window.

**Verified** (this PC, with Python installed, 2026-12-11; the 282 tests passed before the build):

- Window: opens with the title "Vox" and the icon in the title bar, the whole interface is drawn (screenshot of the window), clean close, empty log.
- `Vox.exe file` on a 16 s Italian clip (Windows voice "Elsa", model `base`): the same three sentences as `vox file` in the virtual environment.
- `Vox.exe devices`: the same microphones as the virtual environment (PortAudio loads).
- First download from an empty Hugging Face cache (`HF_HOME` pointing to an empty folder, `Vox.exe file -m tiny`): 75 MB downloaded, text written, exit code 0; the Hugging Face warnings (symlinks, missing `hf_xet`) went to the log.
- `Vox.exe gui --browser --no-open --port 8099`: HTTP 200 after about 6 s; the server listens on `127.0.0.1` only.
- Without `claude` in `PATH`, the Settings dialog states that the cleaning is not available.
- Live simulation in the native window (`gui --simulate-file`, same clip, "Registra" pressed through UI Automation, text read from the window): five runs, with `claude` removed from the `PATH` of the process so that no text could leave the PC. Two gave all three sentences and ended with "Fermo." after about 20 s. One stopped after the second sentence, which had been cut after "microfono" (2.6 s of audio instead of 6.6 s). Two could not be read by the test script. The truncated run did not happen again and its cause is **not known**. The same clip run through the live engine from the virtual environment (no window, three runs) gave the same three phrases with the same lengths (2.8, 6.6 and 5.6 s). In the third sentence the final model wrote "da file audio" once and "da file ha audio" twice, in the executable too: that wording varies between runs and is not specific to the executable.

**Not verified:**

- Live listening from a real microphone through the executable.
- The system Save dialog and the file and folder pickers in the executable (as in the virtual environment, see [15.1](#151-not-verified)).
- A clean PC: without Python, and without the WebView2 runtime. Windows 11 ships the runtime.
- SmartScreen and Defender on another PC (the file is not signed).
- Start time as a folder (`onedir`); it was not built.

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
