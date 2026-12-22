# Development

Install the package before running tools (Python 3.10+):

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python tests/unit/test_gate.py
```

`tests/unit/` covers recording, speech gating, history, backend adapters and desktop
dispatch. `tests/integration/` covers IPC, persistent worker reuse and installed
entry points. Tests use synthetic audio and fake models: no microphone, GPU,
model downloads or clipboard mutation. The gate script prints diagnostic scenarios.

To run from another working directory, use the installed environment's Python and
absolute paths to `tests/` or the diagnostic script. CI installs a regular package
on Linux, Windows and macOS with Python 3.11/3.12.

## Source map

- `cli.py`: arguments and session orchestration; `__main__.py`: module entry point.
- `core/`: recording, speech gate, transcription queue, history and stop listener.
- `backends/`: faster-whisper and MLX adapters with backend selection.
- `worker/`: service, client, message framing, transport and runtime configuration.
- `platform/`: storage paths, desktop operations, locks and Windows clipboard.
- `ui/`: overlay, terminal meter and global hotkey host.

Platform operations still dispatch through `platform/desktop.py`. Additional OS
modules, tray UI, setup helpers and installers will be added with their actual
implementation in later roadmap stages.

## Compatibility and subprocesses

`dictate`, `voice-to-clipboard` and `voice-hotkeys` remain installed console commands.
`python -m voice_to_clipboard` is the package entry point. Workers launch with
`python -m voice_to_clipboard.worker.service` using the same environment as the
client. Install after updating source so subprocesses also use the new package.

The root `dictate.py` intentionally stays as a small source-tree bootstrap for
existing Linux launchers referencing its absolute path. It imports `src/` when
available, otherwise the installed package. It contains no application logic.
Existing data/cache paths and `DICTATE_HISTORY`/`DICTATE_RUNTIME` are unchanged.

## Optional desktop and model checks

From the repository root:

```sh
/usr/bin/python3 scripts/check_overlay.py
python scripts/check_paste.py
```

The Linux X11 overlay check shows a six-second demo, checks focus and cleanup,
and saves `/tmp/dictate-overlay.png`. It needs GTK3, xdotool and xprop.
It locates this checkout's `src/` itself because the system GTK Python may differ
from the application's virtualenv. The overlay subprocess intentionally launches
its own absolute Python file with no package imports, preserving system GTK access.

`scripts/configure-dictation.py` updates the existing development GNOME bindings;
its backups remain in the ignored repository `backups/` folder.

## Worker benchmark

Use a source installation with the [speech backend](setup/installation.md) for
your device. Cache the selected weights first by running dictation with the same
backend and model. The script sets `HF_HUB_OFFLINE=1` for its private worker. It
does not open a microphone or write history or clipboard data. If loading fails,
check the backend and model cache in the same Python environment.

With no audio file, the default is one second of synthetic silence, the
`large-v3-turbo` model and three warm runs. This checks readiness. Voice activity
detection can skip silent input entirely, so the script omits the real-time factor
for this case.

```sh
python scripts/benchmark_worker.py
```

For speech, use a local, non-sensitive 16 kHz mono 16-bit PCM WAV up to ten
minutes long. If needed, convert a recording with FFmpeg. The following example
uses a cached `tiny` model with CPU inference.

```sh
ffmpeg -i speech.m4a -ac 1 -ar 16000 -c:a pcm_s16le sample.wav
python scripts/benchmark_worker.py --audio sample.wav --lang en --beam 5 --model tiny --backend faster-whisper --inference-device cpu --compute int8 --warm-runs 5
```

Each invocation prints JSON with one cold sample, individual warm samples and
warm medians. The same audio and dictation decoder options are used throughout.
MLX ignores beam size and faster-whisper VAD options. The report excludes audio,
the clip path and transcript text. Check the model field for local paths before
sharing a report.

| Field | What is measured |
| --- | --- |
| `ready_s` | Cold starts immediately before process launch and includes connection, model loading and backend warm-up. Warm starts before a new client connects to the same worker with unchanged settings. |
| `transcribe_s` | Time from submitting the clip until the client receives all segments, including local transport. Recording, file reading and clipboard delivery are excluded. |
| `real_time_factor` | Transcription time divided by WAV duration. Below 1 means faster than playback. Check `segments` for empty results. |
| `rss_mib` | Resident memory of the worker process. Install optional `psutil` in the same environment to enable this reading. |
| `nvidia_vram_mib` | NVIDIA compute memory summed across devices for the worker PID when `nvidia-smi` reports it. |

Memory readings are snapshots after each request, outside the timers. A missing
reading is `null`. These values do not measure peak allocation or separate Metal
memory on Apple Silicon. The worker exits before its temporary directory is
removed, leaving the normal dictation worker alone.

For comparisons, keep the same clip, language, beam, model, backend, device and
compute settings. Record hardware, OS and backend versions alongside the JSON.
Use explicit settings when possible because `auto` records a request. Repeat
the whole command to collect independent process starts. OS disk caches may
remain warm between runs.

## Release packaging check

```sh
python -m pip wheel --no-deps . -w dist
```

Install the wheel in a fresh virtualenv, change to another directory, and run all
three commands with `--help` plus the tests using an absolute discovery path.
This detects imports accidentally resolved from the checkout or old flat modules.

`check_paste.py` opens an isolated test field and verifies exact Unicode insertion
using the platform clipboard/input APIs; it puts synthetic text in the clipboard.
Use `--auto` for an unattended GUI check on an interactive desktop.


## Qt Settings checks

Install `.[desktop]` for PySide6. The ordinary unittest suite runs isolated Qt
interactions offscreen; without the desktop extra this one test is explicitly
skipped. Native interactive smoke and scaling checks:

```sh
python scripts/check_settings_panel.py
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python scripts/check_settings_panel.py
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=2 python scripts/check_settings_panel.py
python scripts/check_desktop.py
```

`--screenshots /tmp/vtc-settings-render` captures light/dark screenshots without
personal data. The Settings client in `ui/settings_window.py` submits partial
updates through existing host IPC; only the host performs settings writes and
registration rollback. Qt widgets/callbacks stay on the GUI thread; a bounded
queue of executor futures handles blocking operations. The main thread releases
callbacks after worker shutdown. `desktop_panel.py` retains the singleton lock
and show/quit endpoint. The core suite covers persistence/rollback; the UI smoke
uses a simulated host and does not prove real speech or native registration.
