# Taskbar Liquid Lyrics

[English](README.md) | [中文 (繁體)](README_zh.md)

A portable Windows 11 floating taskbar capsule (`v1.2.1`) supporting synced music lyrics, real-time original speech captions, and live translated captions within a fixed 44 px single-line layout. Uses DWM per-pixel alpha compositing, a Canvas 2D audio-reactive wave renderer, dual-mode GSMTC and WebNowPlaying media tracking, multi-source lyrics retrieval with OpenCC Taiwan Traditional Chinese conversion, Win32 RawInput wheel timeline adjustment while click-through is enabled, and dual caption engines (Windows UI Automation and an on-demand local CUDA `faster-whisper` streaming sidecar).

---

## File List and Component Roles

| Path | Role | Core Responsibility |
|---|---|---|
| [`main.py`](main.py) | Host Service | Runs WASAPI 2048-point Hann FFT, WinRT GSMTC listener, DWM per-pixel alpha window, Win32 RawInput wheel hook, .NET UIA caption reader, background translator launcher, Whisper sidecar lifecycle, WebSocket hub, and system tray |
| [`whisper_worker.py`](whisper_worker.py) | Local Whisper Sidecar | Optional on-demand process using WASAPI loopback, Silero VAD, `faster-whisper` sliding-window transcription, language hysteresis, and Google gtx translation |
| [`ui/index.html`](ui/index.html) | Capsule Entry | Floating taskbar capsule HTML container |
| [`ui/css/style.css`](ui/css/style.css) | Optical Stylesheet | Four glass presets and inner-shadow rules compatible with per-pixel alpha transparency |
| [`ui/js/wave_engine.js`](ui/js/wave_engine.js) | Wave Renderer | Single-layer bass-reactive wave propagation with 30 Hz idle throttling and sleep mode |
| [`ui/js/lyrics_engine.js`](ui/js/lyrics_engine.js) | Lyrics Engine | Queries LRCLIB, 5 LyricsPlus mirrors, and Better Lyrics TTML with candidate scoring, OpenCC conversion, and LRU cache |
| [`ui/js/caption_pacer.js`](ui/js/caption_pacer.js) | Caption Pacer | Splits long captions along punctuation boundaries within capsule pixel width and accelerates switching under backlog |
| [`ui/js/app.js`](ui/js/app.js) | Frontend State Controller | Manages `standby` / `pure_audio` / `playing` / `translation` states, track syncing, marquee scrolling, and caption mode routing |
| [`ui/settings.html`](ui/settings.html) | Settings Window | 560x820 control panel for appearance, display mode, caption engine, wave gain, position calibration, and lyric offset |
| [`config.example.json`](config.example.json) | Default Config Template | Neutral template without personal monitor coordinates (`config.json` is generated on first run) |
| [`build.ps1`](build.ps1) / [`verify_build.ps1`](verify_build.ps1) | Build & Verification | PyInstaller `onedir` packaging, Portable ZIP creation, and startup log verification |
| [`dev_tests/`](dev_tests/) | Automated Tests | Backend startup/registry mocks, lifecycle/lyrics/pacer unit tests, UIA normalization checks, and Whisper CUDA smoke tests |

---

## Display Modes and Dual Caption Engines

The capsule preserves its configured width and `44 px` height across all three manually switched modes (accessible from the Settings window and the system tray menu):

| Display Mode | Behavior | Audio / Media Handling |
|---|---|---|
| `lyrics` (Default) | Displays synced song lyrics or track title marquee | GSMTC / WebNowPlaying priority; falls back to generic system audio label |
| `original` | Displays live original-language speech captions | Suppresses track marquee and album art; reads speech source from selected engine |
| `translation` | Displays live Traditional Chinese translated captions only | Suppresses track marquee and album art; splits long sentences into single-line clauses |

When `display_mode` is `original` or `translation`, two caption engines are available:

| Caption Engine | Source & Language Handling | Resource Profile |
|---|---|---|
| `windows` | Reads `LiveCaptions Translator` (`TranslatedCaption` / `OriginalCaption`) or Windows 11 Live Captions (`CaptionsTextBlock`) via .NET UIA; optionally auto-launches and hides `LiveCaptionsTranslator` in the background (`WS_EX_TOOLWINDOW` + `SW_SHOWMINNOACTIVE`), displays a dedicated Windows system tray icon while running, intercepts the translator window's close (`X`) button to minimize back to tray instead of quitting (only exits from the tray menu), and automatically pauses translation (`LogOnlyButton`) in `lyrics` / `original` modes | Minimal CPU/VRAM; single language configured in Windows Live Captions |
| `whisper` | Spawns [`whisper_worker.py`](whisper_worker.py) on demand using local Python 3.12 (`faster-whisper` `small` on CUDA `float16` or CPU `int8`), Silero VAD, and language-switching hysteresis | Loads GPU model only while active; terminates immediately on switch back to `lyrics` or `windows` |

---

## Configuration (`config.example.json`)

Runtime configuration is read from and saved to `config.json` alongside the executable:

```json
{
  "width": 640,
  "height": 44,
  "x": null,
  "y": null,
  "default_x": null,
  "default_y": null,
  "position_saved": false,
  "style": 2,
  "text_color": "white",
  "audio_gain": 2.2,
  "silence_timeout_seconds": 5.0,
  "audio_active_threshold": 0.25,
  "audio_confirm_ms": 300,
  "monitor": 0,
  "anchor": "center",
  "topmost": true,
  "locked": false,
  "click_through": false,
  "snap": true,
  "edge_test": false,
  "extend_frame": true,
  "shortcut_auto_done": false,
  "display_mode": "lyrics",
  "caption_engine": "windows",
  "whisper_model": "small",
  "auto_launch_translator": true,
  "livecaptions_translator_path": "",
  "translation_mode": false
}
```

- `style`: Capsule preset (`1` Clear Crystal, `2` Obsidian Island, `3` Aurora Neon, `4` Frost Matte).
- `position_saved`: When `false`, the capsule centers on launch and stays draggable/non-click-through; saving default coordinates locks and enables click-through.
- `display_mode`: Active capsule mode (`"lyrics"`, `"original"`, or `"translation"`).
- `caption_engine`: Caption source engine (`"windows"` or `"whisper"`).
- `whisper_model`: Local Whisper model identifier (`"small"`).
- `auto_launch_translator`: When `true` and `caption_engine` is `"windows"`, automatically launches and minimizes `LiveCaptionsTranslator` if no caption source is open.
- `livecaptions_translator_path`: Optional explicit path to a `LiveCaptionsTranslator*.exe` binary; leave empty to auto-scan standard user folders (`~/Videos`, `~/Downloads`, `~/Desktop`, `~/Documents`).

---

## Installation and Usage

### Portable Release
1. Download `TaskbarLiquidLyrics_v1.2.1_Portable.zip` from [GitHub Releases](https://github.com/bryanhuang0511/Taskbar-Liquid-Lyrics/releases) and extract to a fixed folder.
2. Run `TaskbarLiquidLyrics.exe` (or `Launch_TaskbarLiquidLyrics.bat`).
3. Drag the capsule to the desired taskbar/screen position, open Settings (right-click capsule or click the tray icon), and save default coordinates to enable lock and click-through.
4. Use the Settings panel or tray menu to switch between `lyrics`, `original`, and `translation` modes and select `windows` or `whisper` as the caption engine.

### Optional Local Whisper CUDA Setup
The Portable build keeps `TaskbarLiquidLyrics.exe` lightweight by running [`whisper_worker.py`](whisper_worker.py) via the system Python 3.12 runtime on demand:

```powershell
pip install faster-whisper soundcard websockets numpy
# For NVIDIA GPU acceleration (CUDA 12):
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

---

## Development and Automated Testing

### Prerequisites
- Windows 10 / 11 64-bit
- Python 3.12 64-bit (`pywebview`, `pythonnet`, `clr_loader`, `soundcard`, `websockets`, `numpy`, `winrt-Windows.Media.Control`)
- Node.js (for frontend unit tests)
- Microsoft Visual C++ 2015-2022 Redistributable (x64)

### Run Tests and Build

```powershell
python -m py_compile .\main.py .\whisper_worker.py
python .\dev_tests\test_system.py .\main.py
python -I .\dev_tests\ws_test.py .\main.py
python .\dev_tests\test_translation_helper.py .\main.py
python .\dev_tests\test_window_behavior.py .\main.py
python .\dev_tests\test_whisper_worker.py
node .\dev_tests\test_lifecycle.js
node .\dev_tests\test_lyrics.js
node .\dev_tests\test_caption_pacer.js

# Build onedir dist\ and privacy-clean Portable ZIP in releases\
.\build.ps1 -PackageZip -Version 1.2.1
.\verify_build.ps1
```

---

## License

Released under the [MIT License](LICENSE).
