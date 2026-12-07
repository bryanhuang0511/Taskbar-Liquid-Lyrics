# Taskbar Liquid Lyrics

[English](README.md) | [中文 (繁體)](README_zh.md)

Windows 11 可攜式工作列液態玻璃懸浮膠囊（`v1.2.2`），於固定 `44 px` 單行高度內整合音樂同步歌詞、即時原文字幕與即時繁中譯文顯示。採用 DWM 每像素 Alpha 透明合成、Canvas 2D 音訊響應波浪引擎、GSMTC 與 WebNowPlaying 雙模態媒體監聽、多來源歌詞查詢（含 OpenCC 簡轉臺灣正體中文）、點擊穿透下之 Win32 RawInput 滾輪微調，以及雙軌字幕引擎（Windows UI Automation 與按需啟動的本機 CUDA `faster-whisper` 串流側車）。

---

## 檔案清單與元件職責

| 路徑 | 角色定位 | 核心職責 |
|---|---|---|
| [`main.py`](main.py) | 核心宿主服務 | 執行 WASAPI 2048 點 Hann FFT、WinRT GSMTC 監聽、DWM 每像素透明視窗、Win32 RawInput 滾輪偵測、.NET UIA 字幕讀取、背景翻譯器自動啟動、Whisper 側車管理、本機 WebSocket 中樞與系統匣管理 |
| [`whisper_worker.py`](whisper_worker.py) | 本機 Whisper 側車 | 按需啟動之獨立行程，負責 WASAPI 音訊迴路擷取、Silero VAD、`faster-whisper` 滑動增量辨識、語種防跳平滑與 Google gtx 翻譯 |
| [`ui/index.html`](ui/index.html) | 膠囊視窗入口 | 工作列懸浮膠囊 HTML 版面配置 |
| [`ui/css/style.css`](ui/css/style.css) | 光學樣式表 | 內建 4 種玻璃風格與相容每像素 Alpha 透明之內陰影規則 |
| [`ui/js/wave_engine.js`](ui/js/wave_engine.js) | 波浪渲染引擎 | 單層低音傳播波浪演算法，支援 30 Hz 閒置節流與休眠省電 |
| [`ui/js/lyrics_engine.js`](ui/js/lyrics_engine.js) | 多來源歌詞引擎 | 查詢 LRCLIB、5 個 LyricsPlus 鏡像與 Better Lyrics TTML，具候選評分、OpenCC 繁化與 LRU 快取 |
| [`ui/js/caption_pacer.js`](ui/js/caption_pacer.js) | 單行字幕斷句引擎 | 依膠囊像素寬度於標點處切段，並於字幕積壓時自動加快切換節奏 |
| [`ui/js/app.js`](ui/js/app.js) | 前端狀態控制器 | 管理 `standby` / `pure_audio` / `playing` / `translation` 狀態機、曲目同步、跑馬燈捲動與字幕模式路由 |
| [`ui/settings.html`](ui/settings.html) | 外觀控制視窗 | 560×820 設定面板，支援風格切換、顯示模式、字幕引擎、波浪增益、座標定位與歌詞手動校時 |
| [`config.example.json`](config.example.json) | 預設設定範本 | 不含個人螢幕座標之中性範本（首次執行會自動產生 `config.json`） |
| [`build.ps1`](build.ps1) / [`verify_build.ps1`](verify_build.ps1) | 建置與驗收腳本 | PyInstaller `onedir` 打包、Portable ZIP 封裝與啟動日誌自動化檢驗 |
| [`dev_tests/`](dev_tests/) | 自動化測試套件 | 後端啟動／登錄檔 Mock 測試、生命週期／歌詞／斷句單元測試、UIA 正規化與 Whisper CUDA 測試 |

---

## 顯示模式與雙字幕引擎

膠囊於三種手動切換模式中皆維持原本寬度與 `44 px` 單行高度（可透過外觀控制中心或系統匣右鍵選單切換）：

| 顯示模式 | 顯示內容 | 媒體／音訊行為 |
|---|---|---|
| `lyrics`（預設） | 同步歌詞或目前曲名跑馬燈 | 以 GSMTC / WebNowPlaying 為優先，純音訊時顯示系統音訊提示 |
| `original` | 即時語音原文字幕 | 隱藏專輯圖與歌名跑馬燈，由所選字幕引擎讀取語音原文 |
| `translation` | 即時繁體中文譯文字幕（僅譯文） | 隱藏專輯圖與歌名跑馬燈，長句依標點自動分段並快速切換 |

啟用 `original` 或 `translation` 模式時，可手動切換兩種字幕引擎：

| 字幕引擎 | 來源與語言處理 | 資源特性 |
|---|---|---|
| `windows` | 透過 .NET UIA 讀取 `LiveCaptions Translator`（`TranslatedCaption` / `OriginalCaption`）或 Windows 11 內建即時字幕（`CaptionsTextBlock`）；未開啟時可自動於背景啟動並隱身至工作列外，執行期間於系統匣溢位區顯示專屬圖示，點擊視窗右上角 `X` 會自動轉為最小化回背景系統匣（僅從系統匣右鍵選單可真正關閉），並於 `lyrics` / `original` 模式自動暫停翻譯（`LogOnlyButton`） | 算力與 VRAM 佔用極低；語種依 Windows 即時字幕單一設定為準 |
| `whisper` | 按需喚起 [`whisper_worker.py`](whisper_worker.py)，透過本機 Python 3.12（`faster-whisper` `small` CUDA `float16` 或 CPU `int8`）、Silero VAD 與語種平滑防跳自動辨識多國語言 | 僅於開啟此引擎時載入模型；切回 `lyrics` 或 `windows` 立即結束行程並釋放 VRAM |

---

## 設定檔說明 (`config.example.json`)

程式會在執行檔同目錄下讀寫 `config.json`：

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

- `style`：膠囊風格 — `1` 純淨超透水晶、`2` 深曜靈動島、`3` 極光流體霓虹、`4` 冰霜雪晶霧面。
- `position_saved`：為 `false` 時啟動自動置中並保持可拖曳；儲存預設座標後鎖定位置並開啟點擊穿透。
- `display_mode`：顯示模式 — `"lyrics"`、`"original"` 或 `"translation"`。
- `caption_engine`：字幕引擎 — `"windows"` 或 `"whisper"`。
- `whisper_model`：本機 Whisper 模型名稱（固定 `"small"`）。
- `auto_launch_translator`：為 `true` 且引擎為 `"windows"` 時，若未偵測到翻譯器視窗則自動於背景啟動並最小化 `LiveCaptionsTranslator`。
- `livecaptions_translator_path`：可選填 `LiveCaptionsTranslator*.exe` 的自訂路徑；留空則自動掃描常見使用者資料夾（`~/Videos`、`~/Downloads`、`~/Desktop`、`~/Documents`）。

---

## 安裝與使用

### Portable 免安裝版
1. 前往 [GitHub Releases](https://github.com/bryanhuang0511/Taskbar-Liquid-Lyrics/releases) 下載 `TaskbarLiquidLyrics_v1.2.2_Portable.zip` 並解壓縮至固定資料夾。
2. 執行 `TaskbarLiquidLyrics.exe`（或 `Launch_TaskbarLiquidLyrics.bat`）。
3. 拖曳膠囊至理想位置後，於右鍵選單或系統匣開啟控制中心，按下「儲存預設座標」即可鎖定並開啟點擊穿透。
4. 可於控制中心或系統匣選單手動切換 `lyrics`、`original`、`translation` 三種模式及 `windows` / `whisper` 字幕引擎。

### 選配：啟用本機 Whisper CUDA 加速
為維持主執行檔輕量，[`whisper_worker.py`](whisper_worker.py) 採用按需呼叫本機 Python 3.12 環境的方式執行：

```powershell
pip install faster-whisper soundcard websockets numpy
# 若需 NVIDIA RTX CUDA 12 加速：
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

---

## 開發與自動化測試

### 環境需求
- Windows 10 / 11 64-bit
- Python 3.12 64-bit（`pywebview`、`pythonnet`、`clr_loader`、`soundcard`、`websockets`、`numpy`、`winrt-Windows.Media.Control`）
- Node.js（供執行前端單元測試）
- Microsoft Visual C++ 2015–2022 Redistributable (x64)

### 執行測試與打包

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

# 編譯 onedir dist\ 並於 releases\ 產出潔淨 Portable ZIP
.\build.ps1 -PackageZip -Version 1.2.2
.\verify_build.ps1
```

---

## 授權條款

本專案採用 [MIT License](LICENSE) 授權條款開源釋出。
