# Taskbar Liquid Lyrics

[English](README.md) | [中文 (繁體)](README_zh.md)

A portable Windows 11 floating taskbar lyrics capsule (`v1.0.0`). Uses DWM per-pixel alpha compositing, a Canvas 2D audio-reactive wave renderer, dual-mode GSMTC and WebNowPlaying media tracking, multi-source synced lyrics retrieval with OpenCC Taiwan Traditional Chinese conversion, and Win32 RawInput wheel timeline adjustment while click-through is active.

---

## File List and Component Roles

| Path | Role | Core Responsibility |
|---|---|---|
| [`main.py`](main.py) | Host Service | Runs WASAPI 2048-point Hann FFT, WinRT GSMTC listener, DWM per-pixel alpha window, Win32 RawInput wheel hook, local WebSocket server, and system tray |
| [`ui/index.html`](ui/index.html) | Capsule Entry | Floating taskbar lyrics capsule layout |
| [`ui/css/style.css`](ui/css/style.css) | Optical Stylesheet | Four glass presets and inner-shadow rules compatible with per-pixel alpha transparency |
| [`ui/js/wave_engine.js`](ui/js/wave_engine.js) | Wave Renderer | Single-layer bass-reactive wave propagation with 30Hz idle throttling and sleep mode |
| [`ui/js/lyrics_engine.js`](ui/js/lyrics_engine.js) | Lyrics Engine | Queries LRCLIB, 5 LyricsPlus mirrors, and Better Lyrics TTML with candidate scoring, OpenCC conversion, and LRU cache |
| [`ui/js/app.js`](ui/js/app.js) | Frontend State Controller | Manages `standby` / `pure_audio` / `playing` states, dual-mode track syncing, and marquee scrolling |
| [`ui/settings.html`](ui/settings.html) | Settings Window | 560x820 control panel for appearance, wave gain, position calibration, and lyric offset |
| [`config.example.json`](config.example.json) | Default Config Template | Neutral template without personal monitor coordinates (`config.json` is generated on first run) |
| [`build.ps1`](build.ps1) / [`verify_build.ps1`](verify_build.ps1) | Build & Verification | PyInstaller `onedir` packaging, Portable ZIP creation, and startup log verification |
| [`dev_tests/`](dev_tests/) | Automated Tests | Backend startup/registry mocks, lifecycle and lyrics unit tests, and FFT/wave simulation tests |

---

## Configuration (`config.example.json`)

Runtime configuration is saved to `config.json` alongside the executable:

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
  "shortcut_auto_done": false
}
```

* `style`: Visual preset (`1` Crystal, `2` Obsidian Island [default], `3` Aurora Neon, `4` Frosted Snow).
* `position_saved`: When `false`, centers on the primary monitor and allows dragging; when saved, locks to `default_x` / `default_y` and enables click-through.
* `audio_gain`: Wave sensitivity (`1.0` to `4.0`, default `2.2`).
* `silence_timeout_seconds`: Seconds of silence before fading into standby mode (default `5.0`).

---

## Installation and Usage

### Portable Release

1. Download **`TaskbarLiquidLyrics_v1.0.0_Portable.zip`** from [GitHub Releases](https://github.com/bryanhuang0511/Taskbar-Liquid-Lyrics/releases/tag/v1.0.0).
2. Extract to a local folder and launch **`TaskbarLiquidLyrics.exe`** (or **`Launch_TaskbarLiquidLyrics.bat`**).
3. Drag the capsule to the desired position, then open the Settings window via right-click or the system tray icon to save the default position and enable click-through.
4. While hovering over the capsule in click-through mode, scroll the mouse wheel to adjust lyric timing (`±0.2s`), or middle-click to reset (`0.0s`).

### Build and Test from Source

Requirements: Windows 10/11 64-bit, Python 3.12 64-bit (`pywebview`, `pythonnet`, `clr_loader`, `soundcard`, `websockets`, `numpy`, `winrt-Windows.Media.Control`), Node.js, and Microsoft Visual C++ 2015–2022 Redistributable (x64).

```powershell
python -m py_compile .\main.py
python .\dev_tests\test_system.py .\main.py
python -I .\dev_tests\ws_test.py .\main.py
node .\dev_tests\test_lifecycle.js
node .\dev_tests\test_lyrics.js

.\build.ps1 -PackageZip
.\verify_build.ps1
```

---

## License

Released under the [MIT License](LICENSE). See [CHANGELOG.md](CHANGELOG.md) for version history.
