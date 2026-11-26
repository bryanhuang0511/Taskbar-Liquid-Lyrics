# Taskbar Liquid Lyrics

[English](README.md) | [中文 (繁體)](README_zh.md)

Windows 11 可攜式工作列液態玻璃懸浮歌詞膠囊（`v1.0.0`）。整合 DWM 每像素 Alpha 透明合成、Canvas 2D 音訊響應波浪引擎、GSMTC 與 WebNowPlaying 雙模態媒體監聽、多來源同步歌詞查詢（含 OpenCC 簡轉臺灣正體中文），以及穿透狀態下的 Win32 RawInput 滾輪時間軸微調。

---

## 檔案清單與元件職責

| 路徑 | 角色定位 | 核心職責 |
|---|---|---|
| [`main.py`](main.py) | 核心宿主服務 | 執行 WASAPI 2048 點 Hann FFT、WinRT GSMTC 監聽、DWM 每像素透明視窗、Win32 RawInput 滾輪偵測、本機 WebSocket 伺服器與系統匣管理 |
| [`ui/index.html`](ui/index.html) | 膠囊視窗入口 | 工作列懸浮歌詞膠囊版面配置 |
| [`ui/css/style.css`](ui/css/style.css) | 光學樣式表 | 內建 4 種玻璃風格與相容每像素 Alpha 透明之內陰影規則 |
| [`ui/js/wave_engine.js`](ui/js/wave_engine.js) | 波浪渲染引擎 | 單層低音傳播波浪演算法，支援 30Hz 閒置節流與休眠省電 |
| [`ui/js/lyrics_engine.js`](ui/js/lyrics_engine.js) | 多來源歌詞引擎 | 查詢 LRCLIB、5 個 LyricsPlus 鏡像與 Better Lyrics TTML，具候選評分、OpenCC 繁化與 LRU 快取 |
| [`ui/js/app.js`](ui/js/app.js) | 前端狀態控制器 | 管理 `standby` / `pure_audio` / `playing` 狀態機、雙模態曲目同步與跑馬燈捲動 |
| [`ui/settings.html`](ui/settings.html) | 外觀控制視窗 | 560×820 設定面板，支援風格切換、波浪增益、座標定位與歌詞手動校時 |
| [`config.example.json`](config.example.json) | 預設設定範本 | 不含個人螢幕座標之中性範本（首次執行會自動產生 `config.json`） |
| [`build.ps1`](build.ps1) / [`verify_build.ps1`](verify_build.ps1) | 建置與驗收腳本 | PyInstaller `onedir` 打包、Portable ZIP 封裝與啟動日誌驗證 |
| [`dev_tests/`](dev_tests/) | 自動化測試套件 | 後端啟動／登錄檔 Mock 測試、生命週期與歌詞單元測試，以及 FFT／波浪模擬測試 |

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
  "shortcut_auto_done": false
}
```

* `style`：外觀風格（`1` 純淨水晶、`2` 深曜靈動島〔預設〕、`3` 極光霓虹、`4` 冰霜霧面）。
* `position_saved`：為 `false` 時自動置中於主螢幕並允許拖曳；儲存後依 `default_x` / `default_y` 固定定位並開啟點擊穿透。
* `audio_gain`：波浪律動靈敏度（範圍 `1.0 ~ 4.0`，預設 `2.2`）。
* `silence_timeout_seconds`：靜音或無媒體播放超過設定秒數（預設 `5.0` 秒）後淡出進入待機休眠。

---

## 安裝與使用

### 可攜免安裝版

1. 自 [GitHub Releases](https://github.com/bryanhuang0511/Taskbar-Liquid-Lyrics/releases/tag/v1.0.0) 下載 **`TaskbarLiquidLyrics_v1.0.0_Portable.zip`**。
2. 解壓縮至任意固定目錄並執行 **`TaskbarLiquidLyrics.exe`**（或 **`Launch_TaskbarLiquidLyrics.bat`**）。
3. 拖曳膠囊至合適位置後，於右鍵選單或系統匣圖示開啟設定視窗儲存預設座標並啟用點擊穿透。
4. 在點擊穿透模式下將游標移至膠囊上方滾動滾輪即可調整歌詞時間軸（`±0.2s`），按滑鼠中鍵立即歸零（`0.0s`）。

### 原始碼測試與打包

環境需求：Windows 10/11 64-bit、Python 3.12 64-bit（含 `pywebview`、`pythonnet`、`clr_loader`、`soundcard`、`websockets`、`numpy`、`winrt-Windows.Media.Control`）、Node.js 與 Microsoft Visual C++ 2015–2022 Redistributable (x64)。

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

## 授權條款

本專案採用 [MIT License](LICENSE) 授權條款釋出。版本異動請參閱 [CHANGELOG.md](CHANGELOG.md)。
