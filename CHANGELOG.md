# 更新紀錄 (Changelog)

本文件記錄 **Taskbar Liquid Lyrics（工作列液態玻璃歌詞器）** 的正式版本發行與架構基準。

## [v1.2.3] - 2026-12-06

### 關閉按鈕改最小化回系統匣與防誤關保護
- **動態關閉按鈕攔截 (`TranslatorCloseInterceptor`)**：僅於 `LiveCaptions Translator` 視窗可見時暫時掛載輕量滑鼠鉤子，點擊右上角 `X` 即攔截關閉事件並轉為最小化隱藏至背景系統匣，收起後立即卸除鉤子以維持零背景負擔。
- **系統匣唯二關閉權限與看門狗防呆**：僅在系統匣圖示右鍵點擊「關閉 LiveCaptions Translator」（或結束主程式）時才真正結束翻譯器行程；若於設定頁面直接按 `X` 收起，下次切回字幕模式時亦會於背景自動切回字幕主頁。

## [v1.2.2] - 2026-12-06

### 翻譯器專屬系統匣圖示與生命週期管理
- **獨立系統匣圖示 (`_translator_tray_icon`)**：只要 `LiveCaptions Translator` 在系統中執行（包含最小化隱身至背景期間），Windows 系統匣溢位區（`^`）即同步顯示專屬圖示與即時狀態提示（`背景翻譯中` / `背景已暫停`），一目了然確認是否仍在背景運作。
- **單鍵呼出設定、同步切模式與安全關閉**：左鍵點擊專屬圖示立即顯示／隱藏翻譯器視窗以切換語種或設定；右鍵選單支援同步切換三種顯示模式，並提供「關閉 LiveCaptions Translator」，於關閉前自動切回歌詞模式避免立即重複自動喚起。
- **最小化自動回收入匣**：於系統檢測到翻譯器被使用者按最小化按鈕時，自動將其摺疊回工作列外並保留系統匣圖示。

## [v1.2.1] - 2026-12-06

### 翻譯器連動與背景託管優化
- **翻譯狀態自動連動暫停 (`TranslatorPauseTracker`)**：於 `原文字幕` 或 `歌詞` 模式下透過 UIA 自動觸發 `LiveCaptions Translator` 的 `LogOnlyButton` 暫停翻譯，避免多餘翻譯 API 呼叫；切回 `譯文字幕` 時自動恢復翻譯，並防止無聲期間出現重複切換迴圈。
- **背景完全隱藏與右鍵快速呼出**：自動啟動的翻譯器視窗改以 `SW_SHOWMINNOACTIVE` 搭配 `WS_EX_TOOLWINDOW` 隱身至背景（不佔用工作列），同時於系統匣右鍵選單與控制中心提供「顯示 / 隱藏翻譯器視窗」按鈕，需調整語言或設定時可一鍵切換，日常使用無需操作兩個軟體。

## [v1.2.0] - 2026-12-06

### 新增功能與架構升級
- **三模式手動切換（歌詞 / 原文字幕 / 譯文字幕）**：於外觀控制中心與系統匣右鍵選單提供純手動三模式切換，啟用字幕模式時自動隱藏專輯圖與歌名跑馬燈，不被瀏覽器媒體搶佔版面。
- **固定 `44 px` 單行智慧斷句與快切 (`CaptionPacer`)**：依膠囊實際像素寬度於標點處分段，串流逐字增長時就地更新不閃爍，字句積壓時自動縮短停留時間並快跳落後段落。
- **Windows UIA 字幕讀取與背景自動調用**：透過 .NET `UIAutomationClient` 讀取 `LiveCaptions Translator`（主視窗與懸浮窗）及 Windows 11 內建即時字幕；新增 `auto_launch_translator` 與背景最小化（`SW_SHOWMINNOACTIVE`）機制，未開翻譯器時可自動於背景喚起並縮到背景，結束或切離時只關閉由本程式啟動的實例。
- **按需本機 Whisper CUDA 側車 (`whisper_worker.py`)**：整合 RTX CUDA 12 `float16` `faster-whisper`（`small` / `medium`）、Silero VAD 與語種防跳平滑，支援跨語種自動辨識與 Google gtx 繁中翻譯節流；切回歌詞模式或 Windows 引擎時立即結束側車並釋放 VRAM。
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
