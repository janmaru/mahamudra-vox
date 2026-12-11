# Vox: project overview and development record

Vox is a local voice-to-text application for Windows. It transcribes speech from the microphone while the user speaks: provisional text appears in grey and is confirmed after each pause. It also transcribes audio files, one file or a whole folder, into `.txt` files. Italian and English are supported. Recognition runs on the local CPU through faster-whisper (CTranslate2); no Docker container and no GPU are used.

This document is the entry point. It describes the project, records what was done and in which order, explains the main decisions and the problems found, and states what is verified and what is not. Behaviour (what the user sees) is described in [functional-analysis.md](functional-analysis.md). Implementation (how it works) is described in [technical-analysis.md](technical-analysis.md).

## Table of contents

1. [What Vox is](#1-what-vox-is)
2. [Origin](#2-origin)
3. [Timeline](#3-timeline)
4. [Key decisions](#4-key-decisions)
5. [Problems found and fixed](#5-problems-found-and-fixed)
6. [Results and measurements](#6-results-and-measurements)
7. [Status](#7-status)
8. [Install, run and test](#8-install-run-and-test)
9. [Documentation set](#9-documentation-set)

## 1. What Vox is

| Area | Content |
|---|---|
| Live dictation | Records from a microphone. Provisional text appears while speaking; final text replaces it after a pause. |
| File transcription | One audio file or a folder; one `.txt` per audio file. |
| Text cleaning | Optional, on by default. At the end of each recording the text is passed to `claude -p`, which corrects only the words the recognition got wrong (homophones, accents, split or joined words); nothing is removed or rewritten, fillers and repetitions stay. The original stays visible above the corrected text. |
| Languages | Italian, English, or automatic detection (`auto`). |
| Interfaces | A single-screen desktop window (NiceGUI, native window or browser mode) and a command-line tool. |
| Processing | Recognition is local. Vox's own code makes no network calls, with one exception: the optional text cleaning sends the transcribed text (never the audio) to Anthropic through the `claude` command. It is on by default and can be switched off in Settings. faster-whisper downloads a model from Hugging Face the first time it is used. |
| Package | Python package `vox`, source in `src\vox`. Commands: `vox` (CLI) and `vox-gui` (window). Python 3.12 or later. |
| Executable | `dist\Vox.exe`, a single Windows file (PyInstaller), window only, designed to need no Python on the PC (not tried on one without it). Built from the project, not committed (see [section 8](#8-install-run-and-test)). |

The UI shows the name "Vox" and the subtitle "Voice to text". The UI text is in Italian only.

The project folder was named `vToTx` and is now `vox`. The rename broke the virtual environment, as had been expected: the editable install and the launchers `vox.exe` and `vox-gui.exe` keep the path they were created in. After moving or renaming the folder, the virtual environment must be recreated (see [section 8](#8-install-run-and-test)).

## 2. Origin

Vox was extracted from the repository `ai_tools`, tool `audio_text`. That tool sends an audio file to a Docker container (`onerahmet/openai-whisper-asr-webservice`) with an HTTP POST to `/asr`, with languages `it` or `en`, model `base`, and `.txt` output.

Investigation of that tool established:

- No microphone capture.
- No streaming or live mode; one request at a time.
- The `base` model made many mistakes on Italian. The archived output contains "Multimi di assuola vi dai benvenuto".

Decision: build a standalone project with no Docker, using faster-whisper in-process, with live transcription from the microphone and a GUI in which text appears while speaking, plus file transcription.

## 3. Timeline

```mermaid
flowchart LR
    T1["1 Investigation of ai_tools"] --> T2["2 Agreed plan"] --> T3["3 Phase 0 benchmark"] --> T4["4 Phase 1 core and tests"] --> T5["5 Live simulation with real models"] --> T6["6 Phase 2 GUI"] --> T7["7 Two code reviews and fixes"] --> T8["8 User feedback on layout"] --> T9["9 Redesign and rename"] --> T10["10 Commit and push to GitHub"] --> T11["11 Documentation set"]
    style T1 fill:#d7e6f5
    style T2 fill:#d7e6f5
    style T3 fill:#f5f0c8
    style T4 fill:#d7f5dc
    style T5 fill:#f5f0c8
    style T6 fill:#d7f5dc
    style T7 fill:#f5d7d7
    style T8 fill:#f5d7d7
    style T9 fill:#d7f5dc
    style T10 fill:#d7f5dc
    style T11 fill:#d7e6f5
```

Colour key: blue = analysis and planning, yellow = measurement, green = built, pink = problems found and fixed.

| Step | What was done |
|---|---|
| 1 | Investigated `ai_tools` (see [Origin](#2-origin)). |
| 2 | Agreed: standalone project, NiceGUI for the GUI, a file tab, and a benchmark before building. |
| 3 | Phase 0: environment and CPU benchmark of `tiny`, `base` and `small`. Found that `faster-whisper 1.2.1` with `av 19.0.2` crashes; fixed by pinning `av<19`. |
| 4 | Phase 1: segmenter (VAD-based sentence segmentation), live engine, audio sources, transcriber, file batch, CLI, and tests. A test found that provisional requests fired on short noise; fixed. |
| 5 | Live engine run with real models on recorded audio at real-time pace. |
| 6 | Phase 2: GUI with NiceGUI 4.1.0, in a native window or in the browser. Checked end to end in Edge with Playwright. |
| 7 | Two independent code reviews by the reviewer-python agent; findings fixed. |
| 8 | User feedback: the Save button was below the visible area in the native window (bottom edge at about 856 px in a window about 740 px tall). The user asked for a rename to Vox, a "voice to text" subtitle only, a reorganised UI based on reference apps, and a visible Save button. |
| 9 | Redesign: single-screen UI, everything renamed to Vox, quality levels instead of model names, and a third review. The third review found a timer bug, fixed with tests. |
| 10 | The code was committed (`8bb306e`) and pushed to GitHub on branch `main`. |
| 11 | This documentation set. |

## 4. Key decisions

| Decision | Reason |
|---|---|
| Standalone project, no Docker | `ai_tools` had no microphone capture and no live mode, and its only path was the Docker service. Performance considerations are in [technical-analysis.md, section 12.4](technical-analysis.md#124-docker-versus-in-process-reasoning-not-measured); they are reasoning, not measurements. |
| faster-whisper (CTranslate2) in-process | Runs locally from Python; no container. |
| Two text levels: provisional and final | Dictation systems show unconfirmed text while speaking and confirm it later (reference apps in [functional-analysis.md](functional-analysis.md#9-reference-apps)). |
| Provisional `base` (beam 1), final `small` (beam 5) | Benchmark (Italian / English): `base` beam 1 on a 4 s window, 0.62 s / 0.56 s; `small` beam 5 on a 10 s window, 2.83 s / 2.00 s. One sample showed `small` misheard a word on a 4 s window and get it right on 10 s, which is why the final pass corrects the provisional one. |
| Silero VAD through faster-whisper (ONNX) | No torch dependency. |
| One Whisper worker for both models | The two models do not compete for the CPU. Final text has priority; only the latest provisional request waits. |
| Quality levels instead of model names in the GUI | Reference app Buzz uses "Quality" instead of model names. The CLI still takes model names. |
| Single-screen UI | The first window placed the Save button below the visible area. |
| UI in Italian only | The user did not request an English UI. |
| Browser mode listens on `127.0.0.1` only | The page controls the microphone and reads disk paths. |
| One global engine state shared by all browser tabs | Several tabs show the same session without losing text on reload. |
| One `.txt` per audio file, existing files skipped | Rerunning a batch does not overwrite work already done. An empty result never writes an empty file, because a rerun would report it as already transcribed. |
| Forced sentence cut at 25 s | Whisper works on 30 s windows. |
| Pinned `av<19` and `faster-whisper<1.3` | Two defects found during development (see [section 5](#5-problems-found-and-fixed)). |

## 5. Problems found and fixed

| # | Problem | Fix |
|---|---|---|
| 1 | `faster-whisper 1.2.1` with `av 19` crashes on `decode_audio` (`TypeError` on `metadata_errors`). | `av>=11,<19` in `pyproject.toml`. |
| 2 | Code uses `faster_whisper.vad.get_vad_model()`, which is not a documented API. | `faster-whisper>=1.2.1,<1.3`. |
| 3 | `SileroVADModel.__call__` zeroes the last 64 samples of the last window of the array it receives, in place. This distorted one window in eight. | The wrapper passes a copy with one silent window appended and discards that window's probability. A test guards the input. |
| 4 | Passing `window_size` to NiceGUI `ui.run` forces native mode even with `native=False`, so `--browser` also opened a window. | `window_size` is passed only in native mode. Found by counting windows. |
| 5 | NiceGUI in browser mode listens on all interfaces by default. | `host="127.0.0.1"` is forced. |
| 6 | Provisional requests fired on short noise. Found by a test. | Noise rule: at least 250 ms of speech, and new speech since the last request. |
| 7 | A double click on the file button, or two browser tabs, could start two file jobs. | Immediate `running` check before the job starts. |
| 8 | The live engine's `finally` stopped at the first error (microphone unplugged, WAV disk full) and never sent `stopped`, which froze the UI. | Shutdown runs step by step; each step is isolated. |
| 9 | Write errors aborted the whole file batch; folder errors produced tracebacks. | Errors are counted per file; folder errors become clear messages. |
| 10 | GUI state was tied to one global set of widgets and broke with several tabs. | State is module-level; one global timer applies events; each page has its own widgets and timer. |
| 11 | Late `loading` or `ready` events after Stop re-enabled the button. | Ignored while the state is `stopping`. |
| 12 | A muted or unplugged microphone, and audio overflow, were silent. | Warnings: 3 s without audio, and dropped blocks. |
| 13 | CLI `file` reloaded the model for each file after a failed download; Ctrl+C during download was not handled. | Model is loaded once before the loop; Ctrl+C handled. |
| 14 | The timer showed OS uptime when Cancel was pressed during model loading. | Elapsed time is zero when listening never started. Covered by tests. |
| 15 | Model download had to work with no console streams (`stdout` and `stderr` are `None`, as with `pythonw`). | Verified with `pythonw` and an empty Hugging Face cache (`tiny`, 75 MB). |
| 16 | `vox live --silence-ms 0` (or a negative value) reached the engine and ended in a traceback. Found by the documentation review. | The option is validated when the command line is parsed: a clear usage error and exit code 2. Covered by tests. |
| 17 | Save in the native window did nothing, silently, if the window object was not available. | A warning is shown: "Impossibile aprire la finestra di salvataggio. Riprova, oppure usa Copia." |
| - | NiceGUI minimum set to 4.1 because the code uses `app.timer`. | Only 4.1.0 was tested. |

## 6. Results and measurements

Machine: Windows 11, Intel i5-1335U (12 logical threads), 32 GB RAM, no NVIDIA GPU, Python 3.13.7. CPU, `int8`, `cpu_threads=8`. Every benchmark cell is a single run on clean recorded speech, so these numbers are indicative, not statistics.

**Per-call decode time (benchmark):**

| Model and use | Window | Italian | English |
|---|---|---|---|
| tiny, beam 1 | 4 s | 0.36 s | 0.30 s |
| base, beam 1 (provisional) | 4 s | 0.62 s | 0.56 s |
| small, beam 1 | 4 s | 2.02 s | 1.85 s |
| base, beam 5 | 10 s | 0.92 s | 0.61 s |
| small, beam 5 (final) | 10 s | 2.83 s | 2.00 s |

**Live simulation** (`vox live --from-file`, recorded audio at real-time pace, VAD Silero, `base` provisional and `small` final, both loaded):

| Audio | Final sentences | Provisional updates | Final decode, avg (max) | Pause to final text, avg (max) | Provisional decode, avg (max) | Max queue |
|---|---|---|---|---|---|---|
| Italian, 78 s continuous speech | 5 | 65 | 3.47 s (4.15) | 3.70 s (4.59) | 0.74 s (0.95) | 2 |
| English, 128 s with many pauses | 29 | 57 | 2.10 s (2.42) | 2.42 s (3.17) | 0.75 s (2.73) | 2 |

- No sentence was lost, no backlog warning appeared, and no text was invented on pauses. These checks were made by eye, not automatically.
- Final text arrives about 2.4 s after the pause for short sentences, and about 3.7 s (up to 4.6 s) for long sentences of 15 to 25 s, plus the 700 ms pause itself. Provisional text appears while speaking, with a lag of about 1 to 2 s.
- The numbers were measured twice, before and after the VAD input fix, and agree.
- A 10 s ambient-noise probe with the real microphone: ready in 3.3 s, 84 level readings (average 0.22, maximum 0.32), no dropped blocks, no spurious sentences, stop in 0.1 s. This probe contains no speech.

Full measurements, cold-load times and model sizes are in [technical-analysis.md](technical-analysis.md#12-performance-measurements).

## 7. Status

Snapshot as of **2026-12-09**.

- Git: branch `main`, remote `origin` = `https://github.com/janmaru/mahamudra-vox`. The code was committed (`8bb306e`, 24 files) and pushed on 2026-12-09. This documentation set was added after that commit.
- Feature set: live dictation, file transcription, CLI, single-screen GUI in native and browser modes, Italian UI.

**Verified** (measured or observed in this project):

- Benchmark of `tiny`, `base` and `small` on CPU (single runs, table above).
- Live engine with real models on two recorded clips at real-time pace.
- Browser mode, end to end in Edge with Playwright: live simulation, Stop, "Salva .txt" (save as .txt) download, settings dialog, file dialog, two tabs sharing state, layout at five window sizes (1000x740, 1000x600, 800x480, 1400x900, 640x420).
- Native window: one window titled "Vox", clean exit.
- Microphone: 10 s ambient-noise probe (stream opens, levels read, no dropped blocks, stop in 0.1 s).
- Two independent code reviews plus a third review, with findings fixed.
- Model download with `pythonw` and an empty cache (`tiny`).
- Windows executable `Vox.exe` (2026-12-11): window opens and closes cleanly, file transcription gives the same text as the virtual environment, microphones are listed, and the first model download from an empty cache works (`tiny`). The details, including a live-simulation run that stopped early and was not explained, are in [technical-analysis.md, 14.1](technical-analysis.md#141-windows-executable).
- Tests: 73 test cases (65 test functions; three are parametrized, with 3, 3 and 5 cases). The last run gave **73 passed**.

**Not verified** (these are stated as open in [functional-analysis.md](functional-analysis.md#8-limitations-and-open-points) and [technical-analysis.md](technical-analysis.md#15-known-issues-and-open-points)):

| # | Item |
|---|---|
| 1 | Recognition quality with the laptop microphone (noise, distance). Never measured with a person speaking. |
| 2 | Native window: the system Save dialog for "Salva .txt", and the file and folder pickers. Not exercised. |
| 3 | Pressing Stop after the microphone is unplugged during a session. PortAudio may block. Unknown. |
| 4 | Prolonged use on a low-power laptop (thermal throttling). Measured only for a few minutes. |
| 5 | Live "Veloce" (Fast: `base` + `base`), file "Alta" (High: `medium`), and `turbo`. Not measured. |
| 6 | Linux and macOS. Not tried. |
| 7 | Automatic language detection on short phrases. Can be wrong. |
| 8 | Two languages in one sentence. Whisper picks one language per sentence. |
| 9 | A listening error loses the sentence in progress. |
| 10 | The first model download cannot be interrupted; Stop takes effect only when loading ends. |
| 11 | `Vox.exe`: live listening from a real microphone; a PC without Python or without the WebView2 runtime; SmartScreen and Defender (the file is not signed). |
| 12 | `Vox.exe`: one live-simulation run stopped after the second sentence (2.6 s of audio instead of 6.6 s). Not reproduced, cause unknown. |

## 8. Install, run and test

Requirements: Python 3.12 or later (tested with 3.13 on Windows 11).

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

The virtual environment is tied to the folder path. If the project folder is renamed or moved, the editable install (`__editable__.vox-0.1.0.pth`) and the launchers in `.venv\Scripts` still point to the old path. Symptoms seen: `vox.exe` and `vox-gui.exe` exit at once with no window and no message, and `python -m vox.cli` fails with `No module named 'vox'`. The fix is to recreate the virtual environment with the two commands above, from the new folder (it needs the network: the packages are downloaded again). Until then, the application can be started from the sources, without touching the environment:

```powershell
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m vox.cli gui
```

No ffmpeg or Docker is needed: faster-whisper decodes audio with PyAV, which bundles FFmpeg libraries. The first use of each model downloads it from Hugging Face into the user cache (`tiny` 75 MB, `base` 141 MB, `small` 464 MB, as measured).

Activate the virtual environment and start the window in one command (PowerShell, from the project folder). The activation lasts for that PowerShell window; after it, `vox` and `vox-gui` need no path:

```powershell
.\.venv\Scripts\Activate.ps1; vox-gui
```

Run, with the full paths (no activation needed):

```powershell
.\.venv\Scripts\vox-gui.exe                  # window; same as: vox gui
.\.venv\Scripts\vox.exe gui --browser        # browser mode, 127.0.0.1 only
.\.venv\Scripts\vox.exe devices              # list microphones
.\.venv\Scripts\vox.exe live -l it           # live from microphone, Ctrl+C to stop
.\.venv\Scripts\vox.exe file "C:\audio" -l en -m small -o "C:\Testi"
```

Test (no models or microphone needed; the VAD is replaced with a fake in most tests):

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Output folder default: `<Documents>\Vox`, or `VOX_OUTPUT` if set.

Build the Windows executable (about 2.5 minutes, about 124 MiB; close any running `Vox.exe` first):

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\.venv\Scripts\python.exe -m PyInstaller vox.spec --noconfirm --clean
```

The result is `dist\Vox.exe`. The models are not inside it: they are downloaded on first use. With no console, its output goes to `%LOCALAPPDATA%\Vox\vox.log`. How it is built and what was verified: [technical-analysis.md, 14.1](technical-analysis.md#141-windows-executable).

> **Note**: Linux is not tried. It needs `libportaudio2` for `sounddevice`, and Qt libraries for the window (`pywebview[qt]`, installed on Linux only by `pyproject.toml`).

## 9. Documentation set

| Document | Content |
|---|---|
| [README.md](README.md) | This file: overview, history, decisions, problems, measurements, status. |
| [functional-analysis.md](functional-analysis.md) | What Vox does: actors, features, screens and states, rules, inputs and outputs, limitations. |
| [technical-analysis.md](technical-analysis.md) | How Vox works: architecture, modules, threads, live pipeline, segmentation state machine, events, configuration, dependencies, testing. |
