# 更新紀錄 (Changelog)

本文件記錄 **Taskbar Liquid Lyrics（工作列液態玻璃歌詞器）** 的正式版本發行與架構基準。

## [v1.2.3] - 2026-12-27

### 效能與音訊引擎最佳化
- **對齊 WASAPI 原生取樣率並節流 Loopback 輪詢**：調整音訊擷取與背景工作執行緒的喚醒步調，降低靜音與待機狀態下的閒置 CPU 佔用。
- **補齊測試覆蓋**：新增 `dev_tests/test_audio_pacing.py` 與 `dev_tests/test_whisper_worker.py` 驗證音訊節流與側車行為。

## [v1.2.2] - 2026-12-07

### 問題修復與穩定性強化
- **根除啟動瞬間跨執行緒 `Handle` 搶跑死鎖**：移除於 `webview.start()` 前啟動的 `setup_thread`（背景輪詢 `window.native.Handle`），改於 WinForms STA 主執行緒的 `window.events.before_show` 同步完成 `setup_liquid_window`（視窗樣式、DWM 每像素透明與系統匣建立）後再啟動背景工作執行緒，避免視窗卡死與本機 WebSocket (`8974`) 無法握手。
- **全面消除同步 `form.Invoke` 阻塞**：將 `reapply` 與設定視窗圖示套用改為非阻塞 `BeginInvoke`，避免背景執行緒與 UI 訊息迴圈互等。

## [v1.2.1] - 2026-12-07

### 問題修復與穩定性強化
- **修正工作列圖示殘留與無法最小化**：透過 `window.events.before_show` 在視窗首次顯示前同步設定 `WS_EX_TOOLWINDOW` 並清除 `WS_EX_APPWINDOW`（避免重建視窗 Handle 造成 WebView2 `E_ABORT`）；於 `apply_behavior` 偵測樣式漂移時以 `SW_HIDE` → 重設樣式與 `SWP_FRAMECHANGED` → `SW_SHOWNOACTIVATE` 讓 Windows Shell 正確移除工作列按鈕；待機隱藏與喚醒改用純 Win32 `ShowWindow`（`_apply_standby_os_on_ui`），不再改動 WinForms `Form.Opacity`。
- **修正開機自動啟動（`--autostart`）偶發不透明黑底**：登入自啟新增桌面工作列與 DWM 合成器就緒等待（`_wait_for_desktop_ready`），解綁 `pywebview` 系統主題變更事件避免重設 Mica 背景，載入完成前暫緩 `WS_EX_LAYERED` 與禁用 `SWP_SHOWWINDOW`；新增 `Intermediate D3D Window` 尺寸比對與 `force_nudge` 自動修復、修正透明色 Alpha 判定（`Alpha == 0`）、以及前端連線後待機狀態同步隱藏。
- **補齊視窗行為自動化測試**：新增 `dev_tests/test_window_behavior.py` 覆蓋工作列樣式修復、點擊穿透延後套用、透明色判定與 D3D 子視窗尺寸偏移檢查。

## [v1.2.0] - 2026-12-06

### 新增功能與架構升級
- **三模式手動切換（歌詞 / 原文字幕 / 譯文字幕）**：於外觀控制中心與系統匣右鍵選單提供純手動三模式切換，啟用字幕模式時自動隱藏專輯圖與歌名跑馬燈，不被瀏覽器媒體搶佔版面。
- **固定 `44 px` 單行智慧斷句與快切 (`CaptionPacer`)**：依膠囊實際像素寬度於標點處分段，串流逐字增長時就地更新不閃爍，字句積壓時自動縮短停留時間並快跳落後段落。
- **Windows UIA 字幕讀取、背景自動調用與狀態連動暫停 (`TranslatorPauseTracker`)**：透過 .NET `UIAutomationClient` 讀取 `LiveCaptions Translator` 及 Windows 11 內建即時字幕；未開啟時可自動以 `SW_SHOWMINNOACTIVE` 搭配 `WS_EX_TOOLWINDOW` 隱身背景啟動，於 `lyrics` / `original` 模式自動觸發 `LogOnlyButton` 暫停翻譯、切回 `translation` 自動恢復，並防無聲期重複切換迴圈。
- **翻譯器專屬系統匣圖示 (`_translator_tray_icon`) 與防誤關保護 (`TranslatorCloseInterceptor`)**：只要 `LiveCaptions Translator` 在執行中，工作列系統匣溢位區即顯示專屬圖示與即時狀態；點擊視窗右上角 `X` 時動態攔截關閉並轉為最小化回背景系統匣（搭配看門狗保護與背景 `Caption` 主頁自動切回），僅從專屬系統匣右鍵或結束主程式時才會真正關閉。
- **按需本機 Whisper CUDA 側車 (`whisper_worker.py`)**：整合 RTX CUDA 12 `float16` `faster-whisper`（`small`）、Silero VAD 與語種防跳平滑，支援跨語種自動辨識與 Google gtx 繁中翻譯節流；切回歌詞模式或 Windows 引擎時立即結束側車並釋放 VRAM。
- **外觀控制中心單一實例保護與原生關閉**：加入系統 Mutex 與 `FindWindowW` 前景還原避免重複開啟第二個設定視窗，並以 `pywebview` 原生關閉橋接與後端 `WM_CLOSE` 修正「完成並關閉」按鍵行為。
- **雙語技術文件對齊**：補齊英文原版 `README.md` 與繁體中文 `README_zh.md`。

## [v1.0.0] - 2026-11-18

### 核心功能與架構里程碑
- **DWM 每像素 Alpha 透明合成**：採用 `DwmEnableBlurBehindWindow` + `DwmExtendFrameIntoClientArea` + WebView2 透明畫布，並配備低頻 WinForms UI 執行緒透明度守護與待機喚醒自動重套，告別鋸齒色鍵與休眠黑底問題。
- **144Hz 滿幀流體波浪引擎 (`WaveEngine`)**：後端 2048 點 Hann 窗滑動 FFT 分析（30–150Hz 重低音、250–2000Hz 中頻、2000–8000Hz 高頻）與 dBFS 線性映射；前端預配置 TypedArray 零 GC 配置、孤立重低音衝擊波與旋律基線融合；休眠時徹底停止動畫迴圈與畫布繪製。
- **雙模態多媒體偵測與防衝突仲裁**：整合 Windows 原生 GSMTC 與 WebSocket WebNowPlaying 協議，強制以正在播放（`PLAYING`）之工作階段優先覆蓋、過濾無效短音軌與官方頻道雜訊，確保 YouTube / YouTube Music / Spotify 切換流暢。
- **多來源歌詞引擎與智慧校時 (`LyricsEngine`)**：平行查詢 LRCLIB、5 個 LyricsPlus 鏡像與 Better Lyrics TTML，支援每請求獨立逾時熔斷、漸進式候補渲染、雙語括號標題解耦、韓文原文評分防禦、簡轉臺灣正體中文，以及具備 250 首上限 LRU 防護之本機快取。
- **點擊穿透模式下原生滾輪校時**：透過 Win32 `RawInput`（`RIDEV_INPUTSINK`）於完全點擊穿透（`WS_EX_TRANSPARENT`）狀態下，精準捕捉懸停於膠囊上方時的滾輪微調（`±0.2s`）與中鍵歸零（`0.0s`），並於程式結束時安全反註冊與釋放訊息視窗資源。
- **多螢幕定位保護與獨立控制中心**：未儲存預設座標時自動置中且不鎖定不穿透，方便跨螢幕環境使用者拖曳調校；個人 `config.json` 嚴格隔離於本機執行目錄，不污染原始碼庫與公開發行封包；支援使用者層級開機自啟與桌面捷徑維護。
- **模組化開發與純淨發布管線**：完善 `.gitignore`、`config.example.json`、`LICENSE`、`build.ps1 -PackageZip`（防個人設定與快取洩漏驗證）與全套自動化單元／通訊／系統整合測試。
