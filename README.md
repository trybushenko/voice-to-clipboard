# Voice to Clipboard

Local voice dictation for writing prompts, messages and notes. Press a shortcut,
speak, press it again, and paste the transcript wherever you need it.

- Configurable language profiles; English is the only preset for new users.
- Transcribes during pauses while you continue speaking.
- Keeps Whisper warm between recordings; exits after five idle minutes.
- Optional recording/transcribing overlay.
- Local history, copy-last and append-to-last.
- No LLM rewriting, cloud transcription or automatic message sending.

## Platforms

| Platform | Speech engine | Clipboard | Overlay / shortcuts |
| --- | --- | --- | --- |
| Linux + NVIDIA | faster-whisper / CUDA | xclip (X11), wl-copy (Wayland) | GTK3; GNOME shortcuts or native X11 grabs |
| Linux / Windows without NVIDIA | faster-whisper / CPU INT8 | Native Windows Unicode clipboard on Windows | Tk on Windows; RegisterHotKey |
| Windows + NVIDIA | faster-whisper / CUDA | Native Windows Unicode clipboard | Tk; RegisterHotKey |
| macOS Apple Silicon, including M4 | mlx-whisper / Metal | pbcopy | Tk; selective Quartz tap with permissions |
| macOS Intel | faster-whisper / CPU INT8 | pbcopy | Tk; selective Quartz tap with permissions |

Auto-selection chooses MLX on an ARM64 Mac, CUDA when CTranslate2 detects an
NVIDIA GPU, otherwise CPU. M4 matters: use **native ARM64 Python**, not Rosetta.
MLX uses the GPU via Metal; it does not require CUDA or a separate language model.
MLX uses greedy decoding; the faster-whisper `--beam` and Silero VAD options do not
apply to MLX. Both use the recording speech gate. Accuracy/latency vary with hardware,
microphone, language and background noise.

Windows desktop behavior has been accepted through user testing. CI checks Linux,
Windows and macOS, including native desktop lifecycle checks on Windows/macOS.
Physical Mac M4, permissions and login startup still need device-specific testing.

## Getting started

[Installation instructions](docs/setup/installation.md) cover Linux, Windows and
macOS, including native ARM64 Python for M4 Macs.

New installations start with **Alt+Shift+E → English → clipboard**. Settings opens
until setup is finished. In **Settings → Languages**, use **Add language** or
**Edit**, choose a shortcut and clipboard/paste, then **Save and finish setup**.
Later profile edits use a single **Save**. Errors keep the editor open; **Cancel**
discards its draft. Empty profile modifiers/model inherit the defaults in **Advanced**.
**General** contains overlay and login startup. Settings uses Qt/PySide6 (desktop extra).
The [Settings guide](docs/setup/settings-redesign.md) covers updates and acceptance.
Existing users see setup once after upgrading and keep their profiles during migration;
remove unwanted profiles in Settings. No Ukrainian-specific model is selected for new users.

Press the shortcut again to stop recording. Launch **Voice to Clipboard** from
Start Menu (Windows), `~/Applications` (macOS), or your Linux application menu.
Its tray/menu bar provides recording, settings, diagnostics and **Start at login**;
you do not need to keep a terminal open.

**Source installation requires Python and a one-time terminal setup.** Standalone
Windows CPU, macOS ARM64 and Linux CPU previews are linked below. Follow the [step-by-step installation guide](docs/setup/installation.md)
for prerequisites, setup without Git, your first recording and troubleshooting.
Downloads are required for the first use of each model.
The [E.1 packaging spike](docs/setup/packaging-spike.md) provides experimental
standalone builds and verification commands; these are not release installers.

Application messages are in English; errors from the OS or dependencies may use
the system language. See [profile setup and testing](docs/setup/language-profiles.md).

See [usage and private local storage](docs/usage.md) for CLI options, history,
model settings and platform limitations.

## How a recording reaches the clipboard

```mermaid
flowchart TD
    A["Shortcut or CLI"] --> B["Microphone and speech gate"]
    B -->|"Pause or stop"| C["Transcription queue"]
    C -->|"Local IPC"| D["Persistent worker"]
    D --> E["faster-whisper on CPU or CUDA"]
    D --> F["MLX on Apple Silicon"]
    E --> G["Join transcript segments"]
    F --> G
    G --> H["Local history"]
    G -->|"Complete transcript"| I["Clipboard and optional paste"]
```

The worker keeps the model loaded when the recording client disconnects.
A new recording can reuse it until the idle timeout or a change in model
configuration. The `--one-shot` option loads the model in the recording process.

### Try it without a microphone

From a source checkout with Python 3.10+ in a virtual environment, run the
synthetic speech gate demo and a worker lifecycle test with a fake model.

```sh
python -m pip install -e .
python tests/unit/test_gate.py
python -m unittest discover -s tests/integration -p test_worker_lifecycle.py -v
```

The demo prints pause and stop decisions. The tests exercise local IPC,
model reuse, crash recovery and cleanup without downloading weights or changing
the clipboard. To measure a cached model on your hardware, see the
[worker benchmark](docs/development.md#worker-benchmark).

## Development

Core code is in `src/voice_to_clipboard/`, tests in `tests/`, and developer helpers
in `scripts/`. The root `dictate.py` is a compatibility wrapper for existing Linux
launchers. See [development and verification](docs/development.md).

Changes to `main` go through pull requests and must pass the required CI checks before merging.

[Desktop experience roadmap](docs/plans/desktop-experience-roadmap.md) tracks
remaining work and acceptance criteria.

Model selection: [language compatibility, custom models and acceptance test](docs/setup/model-compatibility.md).

Windows CPU installer preview (E.2): [install/update, limitations and manual test](docs/setup/windows-installer.md).

macOS ARM64 DMG preview (E.3): [install/update, limitations and manual test](docs/setup/macos-dmg.md).

Linux CPU .deb preview (E.4): [install/update, limitations and manual test](docs/setup/linux-deb.md).
