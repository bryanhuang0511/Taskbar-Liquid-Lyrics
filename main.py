"""
============================================================================
🧊 Taskbar Liquid Lyrics - Standalone Executable Host (Robust Route A Edition)
============================================================================
Refined with expert Win32 / WebView2 architecture:
1. os.environ["WEBVIEW2_DEFAULT_BACKGROUND_COLOR"] = "00000000" before webview import
2. Per-monitor DPI awareness (SetProcessDpiAwareness(2))
3. Full diagnostic logging to tll.log (Zero silent exceptions)
4. Safe Single-Instance Mutex (bypasses when --settings is present)
5. DPI-aware Win32 capsule region clipping via GetWindowRect actual physical pixels
6. All WinForms / NotifyIcon operations dispatched strictly onto UI thread via form.Invoke(Action(on_ui))
7. Solid Route A obsidian base: crisp per-pixel capsule geometry, zero color-key fringing
============================================================================
"""

import os
import sys
import json
import time
import re
import ctypes
from ctypes import wintypes
import logging
import warnings
import threading
import subprocess
import shutil
import numpy as np

# 1. 讓 WebView2 預設背景為純透明（必須在 import webview 前設定）
os.environ["WEBVIEW2_DEFAULT_BACKGROUND_COLOR"] = "00000000"
# Keep WebView2 rendering active when Windows temporarily occludes the top-level window.
# These switches are defensive hints; they do not replace the transparency reapply path.
_existing_wv_args = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
_tll_wv_args = "--disable-backgrounding-occluded-windows --disable-renderer-backgrounding"
os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
    (_existing_wv_args + " " + _tll_wv_args).strip()
)

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI Aware
except Exception:
    pass

# 2. 確定執行目錄與日誌設定
if getattr(sys, "frozen", False):
    BUNDLE_DIR = sys._MEIPASS
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BUNDLE_DIR = os.path.dirname(os.path.abspath(__file__))
    BASE_DIR = BUNDLE_DIR

LOG_FILE = os.path.join(BASE_DIR, "tll.log")
# v2: 原本 root logger 為 DEBUG，websockets 套件會把「每一筆」音訊封包都寫進 tll.log
# (約 86 行/秒、數百 MB/天)。改成 INFO + 輪替檔案，並把 websockets/asyncio 壓到 WARNING。
from logging.handlers import RotatingFileHandler
_log_handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
_log_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[_log_handler])
for _noisy in ("websockets", "websockets.server", "websockets.client", "asyncio"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
sys.excepthook = lambda t, v, tb: logging.critical("UNCAUGHT FATAL EXCEPTION", exc_info=(t, v, tb))

logging.info("TaskbarLiquidLyrics starting up...")


def _preflight_clr():
    """打包版專用：在 pywebview 載入 pythonnet 之前，先明確預載 ClrLoader.dll。
    - 把 DLL 所在資料夾加進 DLL 搜尋路徑，並用 ctypes.WinDLL 預載 (會搜尋 DLL 自己的資料夾找相依檔)。
    - 失敗時把真正的 Windows 錯誤碼寫進 tll.log (126=缺相依 DLL, 193=位元數不符, 5=被拒絕/被防毒攔截)。
    - 預載成功後，clr_loader 之後用 cffi 載入同一路徑時會直接取得已載入的模組。"""
    if not getattr(sys, "frozen", False):
        return
    try:
        arch = "amd64" if sys.maxsize > 2 ** 32 else "x86"
        dll_dir = os.path.join(sys._MEIPASS, "clr_loader", "ffi", "dlls", arch)
        dll = os.path.join(dll_dir, "ClrLoader.dll")
        exists = os.path.isfile(dll)
        logging.info(f"[clr preflight] MEIPASS={sys._MEIPASS}")
        logging.info(f"[clr preflight] ClrLoader exists={exists} path={dll}")
        if os.path.isdir(dll_dir):
            logging.info(f"[clr preflight] files in dll dir: {os.listdir(dll_dir)}")
        for d in (dll_dir, sys._MEIPASS):
            if os.path.isdir(d):
                try:
                    os.add_dll_directory(d)
                except Exception:
                    pass
        os.environ["PATH"] = os.pathsep.join([dll_dir, sys._MEIPASS, os.environ.get("PATH", "")])
        if exists:
            ctypes.WinDLL(dll)
            logging.info("[clr preflight] ClrLoader.dll preloaded OK")
    except OSError as e:
        logging.error(f"[clr preflight] preload FAILED winerror={getattr(e, 'winerror', None)}: {e}")
    except Exception:
        logging.exception("[clr preflight] unexpected error")


_preflight_clr()


def _fatal_box(msg):
    """windowed (console=False) 的 exe 啟動失敗時不會有任何畫面；跳出一個對話框指向 log。"""
    try:
        ctypes.windll.user32.MessageBoxW(0, f"{msg}\n\n詳細錯誤請看：\n{LOG_FILE}", "TaskbarLiquidLyrics", 0x10)
    except Exception:
        pass


import webview

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

# UI HTML 路徑
if os.path.isfile(os.path.join(BASE_DIR, "ui", "index.html")):
    UI_DIR = os.path.join(BASE_DIR, "ui")
else:
    UI_DIR = os.path.join(BUNDLE_DIR, "ui")

local_html = os.path.join(UI_DIR, "index.html")
UI_URL = "file:///" + local_html.replace("\\", "/")
settings_html = os.path.join(UI_DIR, "settings.html")
SETTINGS_URL = "file:///" + settings_html.replace("\\", "/")

APP_VERSION = "1.2.2"
APP_NAME = "TaskbarLiquidLyrics"
APP_DISPLAY_NAME = "工作列液態玻璃歌詞器"


def _find_asset(*parts):
    """先找 exe 旁邊 (可自行替換)，再找打包內建的 assets。"""
    for root in (BASE_DIR, BUNDLE_DIR):
        p = os.path.join(root, *parts)
        if os.path.isfile(p):
            return p
    return None


ICON_PATH = _find_asset("assets", "app.ico")

# 使用「私有」的 DLL 實例。ctypes.windll.xxx 是全行程共用的單例，在上面設定 argtypes 會污染
# pywebview / pythonnet 內部的 Win32 呼叫 (曾導致設定視窗啟動時 LP_MARGINS 型別衝突而崩潰)。
user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")
gdi32 = ctypes.WinDLL("gdi32")

_main_hwnd = None
_main_form = None
_active_cfg = None
_standby_os_hidden = False
_webview_loaded = False
_last_applied_dpi = 0
_latest_lyrics_status = {}
_tray_icon = None
_translator_tray_icon = None
_translator_tray_menu = None
_translator_tray_state = {"visible": False, "tooltip": "", "icon_path": ""}
_app_mutex = None
_settings_proc = None
_settings_mutex = None
_settings_lock = threading.Lock()
_wheel_sink_hwnd = None
SETTINGS_WINDOW_TITLE = "工作列液態玻璃歌詞器・外觀控制中心"

user32.SetWindowRgn.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
gdi32.CreateRectRgn.restype = ctypes.c_void_p
gdi32.GetRgnBox.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
user32.GetWindowRgn.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL

_EnumChildProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

def apply_capsule_region(hwnd):
    """對主視窗以及它底下所有子 HWND (含 WebView2 的 Chrome_WidgetWin_*) 套用膠囊 Region。
    子視窗的 Region 以自己的左上角為原點，所以用各自的實際大小建立。"""
    try:
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pw = rect.right - rect.left
        ph = rect.bottom - rect.top
        if pw <= 0 or ph <= 0:
            return

        def _apply(h, w, hgt):
            hrgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, hgt + 1, ph, ph)  # 半徑一律用主視窗高度 = 膠囊
            user32.SetWindowRgn(h, hrgn, True)  # 成功後 Region 歸系統所有，不可再 DeleteObject

        _apply(hwnd, pw, ph)

        count = [0]
        def _child(h, lparam):
            r = wintypes.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            cw, chh = r.right - r.left, r.bottom - r.top
            if cw > 0 and chh > 0:
                _apply(h, cw, chh)
                count[0] += 1
            return True
        user32.EnumChildWindows(hwnd, _EnumChildProc(_child), 0)
        logging.debug(f"Applied capsule region: main {pw}x{ph}, children={count[0]}")
    except Exception:
        logging.exception("apply_capsule_region failed")

# ---------------------------------------------------------------------------
# 真・每像素 Alpha 去背 (Tauri / wry / winit 在 Windows 上使用的同一套做法)
#   1. 視窗不使用 TransparencyKey 色鍵，也不使用 Region
#   2. Form.BackColor = 黑 (配合 DWM，黑色視為 alpha 0)
#   3. WebView2 DefaultBackgroundColor = Transparent (alpha 0)
#   4. DwmEnableBlurBehindWindow(ENABLE | BLURREGION, 空區域) 讓 DWM 依 alpha 合成，但不做模糊
#   5. 不可關閉 NC rendering (DWMNCRP_DISABLED 會讓上述失效)
# ALPHA_MODE = "dwm"(預設) 走上述路線；"region" 回到舊的 SetWindowRgn 路線
# ---------------------------------------------------------------------------
ALPHA_MODE = "dwm"

CAPSULE_H = 44   # 膠囊高度 (CSS px)
PAD = 4          # 視窗四周透明邊 (CSS px)，必須與 style.css 的 body padding 相同

class MARGINS(ctypes.Structure):
    _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]

class DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [("dwFlags", wintypes.DWORD), ("fEnable", wintypes.BOOL),
                ("hRgnBlur", ctypes.c_void_p), ("fTransitionOnMaximized", wintypes.BOOL)]

dwmapi.DwmEnableBlurBehindWindow.argtypes = [wintypes.HWND, ctypes.POINTER(DWM_BLURBEHIND)]
dwmapi.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(MARGINS)]
dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmIsCompositionEnabled.argtypes = [ctypes.POINTER(wintypes.BOOL)]
dwmapi.DwmIsCompositionEnabled.restype = ctypes.c_long
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def _get_d3d_child_size(hwnd):
    """回傳 WebView2 底下 Intermediate D3D Window 的實體像素寬高 (w, h)，找不到則回傳 None。"""
    found = [None]
    try:
        def _child(h, lparam):
            buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, buf, 128)
            if buf.value == "Intermediate D3D Window":
                r = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(r))
                found[0] = (r.right - r.left, r.bottom - r.top)
                return False
            return True
        user32.EnumChildWindows(hwnd, _EnumChildProc(_child), 0)
    except Exception:
        logging.debug("_get_d3d_child_size failed", exc_info=True)
    return found[0]


def _d3d_size_mismatched(d3d_size, expected_w, expected_h, tol=2):
    """檢查 Intermediate D3D Window 是否偏離預期視窗大小（容許 ±tol px）。"""
    if d3d_size is None:
        return False
    return (
        abs(int(d3d_size[0]) - int(expected_w)) > tol
        or abs(int(d3d_size[1]) - int(expected_h)) > tol
    )


def _is_color_transparent(color):
    """判斷 .NET Color 是否為完全透明（Alpha == 0，相容 Transparent 與 FromArgb(0,0,0,0)）。"""
    return bool(getattr(color, "A", 255) == 0)


def make_per_pixel_alpha(form, hwnd, tag="", extend_frame=True, quiet=False):
    """必須在 UI 執行緒呼叫 (放進 form.Invoke)。"""
    try:
        import System.Drawing as D
        if form.TransparencyKey != D.Color.Empty:
            form.TransparencyKey = D.Color.Empty          # 拿掉色鍵 (pywebview transparent=True 會設)
        if form.BackColor.ToArgb() != D.Color.Black.ToArgb():
            form.BackColor = D.Color.Black                # 黑 = alpha 0
        transparent_black = D.Color.FromArgb(0, 0, 0, 0)
        ctrls = []
        for c in form.Controls:
            ctrls.append(c.GetType().Name)
            if hasattr(c, "DefaultBackgroundColor") and not _is_color_transparent(c.DefaultBackgroundColor):
                c.DefaultBackgroundColor = transparent_black
            try:
                for sub in c.Controls:
                    if hasattr(sub, "DefaultBackgroundColor") and not _is_color_transparent(sub.DefaultBackgroundColor):
                        sub.DefaultBackgroundColor = transparent_black
            except Exception:
                pass
        hr = {}
        rgn = gdi32.CreateRectRgn(0, 0, -1, -1)       # winit 的做法：空模糊區域，只為啟用 alpha 合成
        bb = DWM_BLURBEHIND(0x1 | 0x2, True, rgn, False)   # DWM_BB_ENABLE | DWM_BB_BLURREGION
        hr["blur"] = dwmapi.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(bb))
        gdi32.DeleteObject(rgn)
        if extend_frame:
            m = MARGINS(-1, -1, -1, -1)
            hr["extend"] = dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(m))
        else:
            # winit / Tauri 的做法：不延伸框架。若邊緣暗暈來自 DWM 陰影，關掉這個即可
            hr["extend"] = "skipped"
        hr["border_none"] = dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_uint(0xFFFFFFFE)), 4)  # DWMWA_BORDER_COLOR = NONE
        hr["backdrop_none"] = dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(ctypes.c_int(1)), 4)  # DWMSBT_NONE
        hr["corner_donotround"] = dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(1)), 4)
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED
        ex = user32.GetWindowLongW(hwnd, -20)
        log_fn = logging.debug if quiet else logging.info
        log_fn(f"[alpha {tag}] HRESULT={hr} controls={ctrls} "
               f"TransparencyKey={form.TransparencyKey} BackColor={form.BackColor} "
               f"exstyle={ex:#x} layered={bool(ex & 0x80000)}")
    except Exception:
        logging.exception("make_per_pixel_alpha failed")


def reapply_transparency(hwnd=None, form=None, tag="watchdog", extend_frame=True, allow_click_through=None):
    """Reassert DWM + WebView2 transparent backgrounds on the WinForms UI thread."""
    hwnd = hwnd or _main_hwnd
    form = form or _main_form
    if not hwnd or form is None:
        return False
    try:
        import System.Drawing as D
        cfg = _active_cfg if _active_cfg is not None else load_config()
        allow_ct = _webview_loaded if allow_click_through is None else bool(allow_click_through)
        transparent_black = D.Color.FromArgb(0, 0, 0, 0)

        drifted = (
            (form.TransparencyKey != D.Color.Empty)
            or (form.BackColor.ToArgb() != D.Color.Black.ToArgb())
        )
        if form.TransparencyKey != D.Color.Empty:
            form.TransparencyKey = D.Color.Empty
        if form.BackColor.ToArgb() != D.Color.Black.ToArgb():
            form.BackColor = D.Color.Black

        controls = []
        for child in form.Controls:
            controls.append(child)
            if hasattr(child, "DefaultBackgroundColor") and not _is_color_transparent(child.DefaultBackgroundColor):
                drifted = True
                child.DefaultBackgroundColor = transparent_black
        # Reapply to nested WebView2 controls as well.
        for parent in controls:
            try:
                for child in parent.Controls:
                    if hasattr(child, "DefaultBackgroundColor") and not _is_color_transparent(child.DefaultBackgroundColor):
                        drifted = True
                        child.DefaultBackgroundColor = transparent_black
            except Exception:
                pass

        # Detect DWMWA_SYSTEMBACKDROP_TYPE drift (e.g. Windows/pywebview theme change resetting Mica).
        backdrop = ctypes.c_int(0)
        if dwmapi.DwmGetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), 4) == 0 and backdrop.value != 1:
            drifted = True

        # Detect taskbar style drift (WS_EX_APPWINDOW present or WS_EX_TOOLWINDOW missing).
        exstyle = user32.GetWindowLongW(hwnd, -20)
        if (exstyle & 0x40000) or not (exstyle & 0x80):
            drifted = True

        # Detect WebView2 Intermediate D3D Window size mismatch.
        s = dpi_scale(hwnd)
        expected_w = int(round((int(cfg.get("width", 640)) + 2 * PAD) * s))
        expected_h = int(round((CAPSULE_H + 2 * PAD) * s))
        d3d_size = _get_d3d_child_size(hwnd)
        d3d_mismatch = _d3d_size_mismatched(d3d_size, expected_w, expected_h)
        if d3d_mismatch:
            drifted = True
            logging.warning(f"[alpha {tag}] Intermediate D3D Window size mismatch: got={d3d_size} expected={(expected_w, expected_h)}")

        make_per_pixel_alpha(form, hwnd, tag, extend_frame, quiet=(tag == "periodic-watchdog" and not drifted))
        try:
            apply_behavior(hwnd, cfg, allow_click_through=allow_ct)
        except Exception:
            pass
        if d3d_mismatch:
            apply_window_size(hwnd, cfg, form=form, force_nudge=True)
            place_window(hwnd, cfg)
        return True
    except Exception:
        logging.exception("reapply_transparency failed (%s)", tag)
        return False


def dump_window_state(hwnd, tag=""):
    """診斷：把視窗矩形 / Region 狀態 / 擴充樣式 / 子視窗類別寫進 tll.log"""
    try:
        rc = wintypes.RECT(); user32.GetWindowRect(hwnd, ctypes.byref(rc))
        tmp = gdi32.CreateRectRgn(0, 0, 0, 0)
        rtype = user32.GetWindowRgn(hwnd, tmp)  # 0=ERROR(沒有 Region) 1=NULL 2=SIMPLE 3=COMPLEX
        box = wintypes.RECT(); gdi32.GetRgnBox(tmp, ctypes.byref(box))
        gdi32.DeleteObject(tmp)
        ex = user32.GetWindowLongW(hwnd, -20)
        logging.info(f"[{tag}] hwnd={hwnd} IsWindow={user32.IsWindow(hwnd)} "
                     f"rect=({rc.left},{rc.top},{rc.right},{rc.bottom}) size={rc.right-rc.left}x{rc.bottom-rc.top} "
                     f"rgn_type={rtype} rgn_box=({box.left},{box.top},{box.right},{box.bottom}) "
                     f"exstyle={ex:#x} layered={bool(ex & 0x80000)}")
        def _child(h, lparam):
            buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, buf, 128)
            r = wintypes.RECT(); user32.GetWindowRect(h, ctypes.byref(r))
            t = gdi32.CreateRectRgn(0, 0, 0, 0)
            ct = user32.GetWindowRgn(h, t); gdi32.DeleteObject(t)
            logging.info(f"[{tag}]   child {h} class={buf.value} size={r.right-r.left}x{r.bottom-r.top} rgn_type={ct}")
            return True
        user32.EnumChildWindows(hwnd, _EnumChildProc(_child), 0)
    except Exception:
        logging.exception("dump_window_state failed")

class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD)
    ]

def list_monitors():
    mons = []
    Proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)
    def cb(hmon, hdc, lprc, lparam):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi))
        r, w = mi.rcMonitor, mi.rcWork
        mons.append({
            "primary": bool(mi.dwFlags & 1),
            "mon": (r.left, r.top, r.right, r.bottom),
            "work": (w.left, w.top, w.right, w.bottom)
        })
        return 1
    cb_func = Proc(cb)
    user32.EnumDisplayMonitors(None, None, cb_func, 0)
    mons.sort(key=lambda m: not m["primary"])  # 主螢幕排第 1 個 (@1)
    return mons

_placing = False
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetDpiForWindow.restype = wintypes.UINT
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL

def dpi_scale(hwnd):
    try:
        d = user32.GetDpiForWindow(hwnd)
        return d / 96.0 if d else 1.0
    except Exception:
        return 1.0

def apply_window_size(hwnd, cfg, form=None, force_nudge=False):
    """用「整數實體像素」直接設定視窗大小 (CSS 尺寸 x DPI 縮放)，並同步 WinForms/WebView2 佈局。
    視窗 = 膠囊 + 四周各 PAD 的透明邊，膠囊邊緣的抗鋸齒像素就不會被視窗邊界裁掉。"""
    global _placing, _last_applied_dpi
    try:
        dpi_val = user32.GetDpiForWindow(hwnd)
        s = dpi_val / 96.0 if dpi_val else 1.0
        cw = int(cfg.get("width", 640)) + 2 * PAD
        ch = CAPSULE_H + 2 * PAD
        pw, ph = int(round(cw * s)), int(round(ch * s))
        _placing = True
        if form is not None and not getattr(form, "InvokeRequired", False):
            try:
                import System.Drawing as D
                if force_nudge:
                    form.Size = D.Size(pw + 1, ph)
                    user32.SetWindowPos(hwnd, 0, 0, 0, pw + 1, ph, 0x0002 | 0x0004 | 0x0010)
                if form.Size.Width != pw or form.Size.Height != ph:
                    form.Size = D.Size(pw, ph)
                for c in form.Controls:
                    try:
                        if c.Width != pw or c.Height != ph:
                            c.Bounds = D.Rectangle(0, 0, pw, ph)
                    except Exception:
                        pass
                form.PerformLayout()
            except Exception:
                logging.debug("apply_window_size form layout sync failed", exc_info=True)
        elif force_nudge:
            user32.SetWindowPos(hwnd, 0, 0, 0, pw + 1, ph, 0x0002 | 0x0004 | 0x0010)
        user32.SetWindowPos(hwnd, 0, 0, 0, pw, ph, 0x0002 | 0x0004 | 0x0010 | 0x0020)  # NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED
        _last_applied_dpi = int(dpi_val or 0)
        _placing = False
        logging.info(f"apply_window_size: css={cw}x{ch} dpi_scale={s:.3f} -> phys={pw}x{ph}" + (" (nudge)" if force_nudge else ""))
    except Exception:
        _placing = False
        logging.exception("apply_window_size failed")

def place_window(hwnd, cfg):
    global _placing
    try:
        mons = list_monitors()
        if not mons:
            return
        mon_idx = min(int(cfg.get("monitor", 0)), len(mons) - 1)
        m = mons[mon_idx]
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        pw = rc.right - rc.left
        ph = rc.bottom - rc.top
        ml, mt, mr, mb = m["mon"]
        wl, wt, wr, wb = m["work"]
        scale = dpi_scale(hwnd)
        pad = int(round(PAD * scale))   # 透明邊：讓「膠囊」而不是「視窗」對齊錨點
        a = cfg.get("anchor", "center")
        if not cfg.get("position_saved", False) and a not in ("center", "top_center", "above_taskbar", "custom"):
            a = "center"
        if a == "above_taskbar":
            x = wl + (wr - wl - pw) // 2
            y = wb - ph - int(12 * scale) + pad
        elif a == "center":
            x = ml + (mr - ml - pw) // 2
            y = mt + (mb - mt - ph) // 2
        elif a == "custom" and cfg.get("x") is not None and cfg.get("y") is not None:
            x, y = int(cfg["x"]), int(cfg["y"])
        else:
            x = ml + (mr - ml - pw) // 2
            y = mt + int(16 * scale) - pad
        if cfg.get("snap", True):
            x = max(ml - pad, min(x, mr - pw + pad))
            y = max(mt - pad, min(y, mb - ph + pad))
        cfg["x"], cfg["y"] = int(x), int(y)
        _placing = True
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        _placing = False
        logging.debug(f"place_window: anchor={a}, mon={mon_idx}, pos=({x}, {y})")
    except Exception:
        _placing = False
        logging.exception("place_window failed")

def apply_behavior(hwnd, cfg, allow_click_through=True):
    try:
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x80
        WS_EX_APPWINDOW = 0x40000
        WS_EX_TRANSPARENT = 0x20
        WS_EX_LAYERED = 0x80000

        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        taskbar_drifted = bool((ex & WS_EX_APPWINDOW) or not (ex & WS_EX_TOOLWINDOW))
        was_visible = bool(user32.IsWindowVisible(hwnd))

        new_ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if allow_click_through and cfg.get("click_through"):
            new_ex |= (WS_EX_TRANSPARENT | WS_EX_LAYERED)
        else:
            new_ex &= ~WS_EX_TRANSPARENT
            if not allow_click_through:
                new_ex &= ~WS_EX_LAYERED

        # Windows Shell ignores GWL_EXSTYLE taskbar changes on already-visible windows.
        if taskbar_drifted and was_visible:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE

        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
        # 只有「啟用點擊穿透」且 WebView2 已就緒時才需要 LAYERED + alpha=255。
        if allow_click_through and cfg.get("click_through"):
            user32.SetLayeredWindowAttributes(hwnd, 0, 255, 2)  # LWA_ALPHA

        HWND_TOPMOST = ctypes.c_void_p(-1)
        HWND_NOTOPMOST = ctypes.c_void_p(-2)
        z_order = HWND_TOPMOST if cfg.get("topmost", True) else HWND_NOTOPMOST
        # Do NOT pass SWP_SHOWWINDOW (0x0040) so hidden/initializing windows stay hidden.
        user32.SetWindowPos(hwnd, z_order, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010 | 0x0020)

        if taskbar_drifted and was_visible and not _standby_os_hidden:
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE

        logging.debug(f"apply_behavior: topmost={cfg.get('topmost')}, click_through={cfg.get('click_through')}, allow_ct={allow_click_through}")
    except Exception:
        logging.exception("apply_behavior failed")


def _apply_standby_os_on_ui(want_hidden, cfg, tag="standby"):
    """於 WinForms UI 執行緒切換主視窗顯示/隱藏（絕不改動 Opacity，避免 WinForms 重設工作列樣式）。"""
    global _standby_os_hidden
    hwnd = _main_hwnd
    form = _main_form
    if not hwnd or form is None:
        return
    try:
        want_hidden = bool(want_hidden)
        _standby_os_hidden = want_hidden
        if want_hidden:
            ex = user32.GetWindowLongW(hwnd, -20)
            new_ex = (ex | 0x80) & ~0x40000
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
            if new_ex != ex:
                user32.SetWindowLongW(hwnd, -20, new_ex)
                user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        else:
            reapply_transparency(hwnd, form, tag, cfg.get("extend_frame", True), allow_click_through=_webview_loaded)
            apply_window_size(hwnd, cfg, form=form)
            place_window(hwnd, cfg)
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            apply_behavior(hwnd, cfg, allow_click_through=_webview_loaded)

            def _check_d3d():
                try:
                    if _standby_os_hidden or not _main_hwnd or _main_form is None:
                        return
                    from System import Action
                    def _on_ui_check():
                        if _standby_os_hidden or not _main_hwnd:
                            return
                        s = dpi_scale(_main_hwnd)
                        ew = int(round((int(cfg.get("width", 640)) + 2 * PAD) * s))
                        eh = int(round((CAPSULE_H + 2 * PAD) * s))
                        if _d3d_size_mismatched(_get_d3d_child_size(_main_hwnd), ew, eh):
                            apply_window_size(_main_hwnd, cfg, form=_main_form, force_nudge=True)
                            place_window(_main_hwnd, cfg)
                    _main_form.BeginInvoke(Action(_on_ui_check))
                except Exception:
                    pass
            t = threading.Timer(0.25, _check_d3d)
            t.daemon = True
            t.start()
    except Exception:
        logging.exception("_apply_standby_os_on_ui failed (%s)", tag)

# ---------------------------------------------------------------------------
# v1.1.1 系統整合：開機自動啟動 (HKCU\...\Run) 與桌面捷徑 (.lnk)
#   - 開機自啟只寫「目前使用者」登錄檔，不需要系統管理員權限
#   - 同時尊重工作管理員「啟動」分頁的停用狀態 (StartupApproved)
#   - 桌面捷徑以 WScript.Shell 建立；桌面路徑向 Windows 查詢 (支援 OneDrive 重新導向的桌面)
# ---------------------------------------------------------------------------
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_CREATE_NO_WINDOW = 0x08000000


def _launch_parts():
    """回傳 (執行檔, 引數字串列表, 工作目錄)。打包版 = exe 本身；原始碼版 = pythonw + main.py。"""
    if getattr(sys, "frozen", False):
        return sys.executable, [], BASE_DIR
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pyw):
        exe = pyw
    return exe, [os.path.abspath(__file__)], BASE_DIR


def _autostart_command():
    exe, args, _ = _launch_parts()
    parts = [f'"{exe}"'] + [f'"{a}"' for a in args] + ["--autostart"]
    return " ".join(parts)


def is_autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, APP_NAME)
        # 使用者若在「工作管理員 → 啟動」停用，StartupApproved 第 1 byte 為奇數 (03/07...)
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED_KEY, 0, winreg.KEY_READ) as k:
                data, _t = winreg.QueryValueEx(k, APP_NAME)
                if data and (data[0] & 1):
                    return False
        except OSError:
            pass
        return True
    except OSError:
        return False
    except Exception:
        logging.exception("is_autostart_enabled failed")
        return False


def set_autostart(enable):
    try:
        import winreg
        if enable:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _autostart_command())
            # 清除先前在工作管理員被停用的標記，否則登錄檔有值也不會啟動
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass
        logging.info(f"autostart -> {enable}: {_autostart_command() if enable else '(removed)'}")
        return True
    except Exception:
        logging.exception("set_autostart failed")
        return False


def refresh_autostart_path():
    """已啟用開機自啟時，每次啟動都把登錄檔指令更新成『目前』的 exe 路徑 (資料夾被搬移後自動修復)。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as k:
            cur, _t = winreg.QueryValueEx(k, APP_NAME)
        if cur != _autostart_command():
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, _autostart_command())
            logging.info("autostart path refreshed")
    except OSError:
        pass
    except Exception:
        logging.exception("refresh_autostart_path failed")


def desktop_dir():
    """向 Windows 查詢真正的桌面資料夾 (CSIDL_DESKTOPDIRECTORY)，OneDrive 重新導向也正確。"""
    try:
        shell32 = ctypes.WinDLL("shell32")
        buf = ctypes.create_unicode_buffer(1024)
        if shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
            return buf.value
    except Exception:
        logging.exception("SHGetFolderPathW failed")
    return os.path.join(os.path.expanduser("~"), "Desktop")


def shortcut_path():
    return os.path.join(desktop_dir(), f"{APP_DISPLAY_NAME}.lnk")


def desktop_shortcut_exists():
    try:
        return os.path.isfile(shortcut_path())
    except Exception:
        return False


_PS_MAKE_LNK = (
    "$ErrorActionPreference='Stop';"
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:TLL_LNK);"
    "$s.TargetPath=$env:TLL_TARGET;"
    "$s.Arguments=$env:TLL_ARGS;"
    "$s.WorkingDirectory=$env:TLL_WD;"
    "$s.IconLocation=$env:TLL_ICON;"
    "$s.Description=$env:TLL_DESC;"
    "$s.Save()"
)


def create_desktop_shortcut():
    try:
        exe, args, wd = _launch_parts()
        icon = ICON_PATH if ICON_PATH else exe
        lnk = shortcut_path()
        icon_loc = icon + ",0" if icon.lower().endswith((".exe", ".ico")) else icon
        desc = f"{APP_DISPLAY_NAME} v{APP_VERSION}"

        # 方法 1：win32com.client (原生支援 Unicode，不走終端編碼)
        try:
            import win32com.client
            shell = win32com.client.Dispatch("WScript.Shell")
            s = shell.CreateShortcut(lnk)
            s.TargetPath = exe
            s.Arguments = " ".join(f'"{a}"' for a in args)
            s.WorkingDirectory = wd
            s.IconLocation = icon_loc
            s.Description = desc
            s.Save()
            if desktop_shortcut_exists():
                logging.info(f"desktop shortcut created via COM: {lnk}")
                return True
        except Exception:
            pass

        # 方法 2：PowerShell + Base64 (徹底防範中文字符串路徑被編碼扭曲)
        import base64
        def _b64(val):
            return base64.b64encode(val.encode("utf-8")).decode("ascii")

        ps_script = (
            "$ErrorActionPreference='Stop';"
            f"$lnk=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(lnk)}'));"
            f"$target=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(exe)}'));"
            f"$args=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(' '.join(f'\"{a}\"' for a in args))}'));"
            f"$wd=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(wd)}'));"
            f"$icon=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(icon_loc)}'));"
            f"$desc=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{_b64(desc)}'));"
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk);"
            "$s.TargetPath=$target;$s.Arguments=$args;$s.WorkingDirectory=$wd;$s.IconLocation=$icon;$s.Description=$desc;$s.Save()"
        )
        env = dict(os.environ)
        env.update({
            "TLL_LNK": lnk,
            "TLL_TARGET": exe,
            "TLL_ARGS": " ".join(f'"{a}"' for a in args),
            "TLL_WD": wd,
            "TLL_ICON": icon_loc,
            "TLL_DESC": desc,
        })
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", ps_script],
            env=env, capture_output=True, timeout=20, creationflags=_CREATE_NO_WINDOW)
        ok = (r.returncode == 0) and desktop_shortcut_exists()
        if ok:
            logging.info(f"desktop shortcut created via PS: {lnk}")
        else:
            logging.error(f"desktop shortcut failed rc={r.returncode} "
                          f"stderr={r.stderr.decode('utf-8', 'replace')[:300]}")
        return ok
    except Exception:
        logging.exception("create_desktop_shortcut failed")
        return False


def remove_desktop_shortcut():
    try:
        p = shortcut_path()
        if os.path.isfile(p):
            os.remove(p)
            logging.info(f"desktop shortcut removed: {p}")
        return True
    except Exception:
        logging.exception("remove_desktop_shortcut failed")
        return False


def system_state():
    return {"cmd": "system", "autostart": is_autostart_enabled(),
            "shortcut": desktop_shortcut_exists(), "version": APP_VERSION}


_save_timer = None
def schedule_save(cfg):
    global _save_timer
    if _save_timer:
        _save_timer.cancel()
    _save_timer = threading.Timer(0.5, lambda: save_config(cfg))
    _save_timer.daemon = True
    _save_timer.start()

def load_config():
    default_cfg = {
        "width": 640,
        "height": 44,
        "x": None,
        "y": None,
        "default_x": None,
        "default_y": None,
        "position_saved": False,
        "style": 2,
        "text_color": "white",
        "audio_gain": 2.2,
        "silence_timeout_seconds": 5.0,
        "audio_active_threshold": 0.25,
        "audio_confirm_ms": 300,
        "monitor": 0,
        "anchor": "center",
        "topmost": True,
        "locked": False,
        "click_through": False,
        "snap": True,
        "edge_test": False,
        "extend_frame": True,
        "shortcut_auto_done": False,   # v1.1.1：首次啟動自動建立桌面捷徑只做一次 (使用者刪除後不會再偷偷生回來)
        "display_mode": "lyrics",
        "caption_engine": "windows",
        "whisper_model": "small",
        "auto_launch_translator": True,
        "livecaptions_translator_path": "",
        "translation_mode": False,
    }
    saved_has_display_mode = False
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict):
                    saved_has_display_mode = saved.get("display_mode") in ("lyrics", "original", "translation")
                    default_cfg.update(saved)
        except Exception:
            logging.exception("Failed to load config.json")
    if saved_has_display_mode:
        mode = str(default_cfg["display_mode"]).strip().lower()
    else:
        mode = "translation" if default_cfg.get("translation_mode") else "lyrics"
    default_cfg["display_mode"] = mode
    default_cfg["translation_mode"] = (mode == "translation")
    if str(default_cfg.get("caption_engine", "")).strip().lower() not in ("windows", "whisper"):
        default_cfg["caption_engine"] = "windows"
    else:
        default_cfg["caption_engine"] = str(default_cfg["caption_engine"]).strip().lower()
    if str(default_cfg.get("whisper_model", "")).strip().lower() not in ("small", "medium"):
        default_cfg["whisper_model"] = "small"
    else:
        default_cfg["whisper_model"] = str(default_cfg["whisper_model"]).strip().lower()
    default_cfg["height"] = 44
    if default_cfg.get("width", 640) < 400 or default_cfg.get("width", 640) > 800:
        default_cfg["width"] = 640
    # 若尚未儲存預設座標：強制預設於畫面正中央，且不鎖定、不穿透，方便使用者直接拖曳與滾輪微調
    if not default_cfg.get("position_saved", False):
        default_cfg["anchor"] = "center"
        default_cfg["locked"] = False
        default_cfg["click_through"] = False
    else:
        if default_cfg.get("default_x") is not None and default_cfg.get("default_y") is not None:
            default_cfg["x"] = int(default_cfg["default_x"])
            default_cfg["y"] = int(default_cfg["default_y"])
            default_cfg["anchor"] = "custom"
    return default_cfg

def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        logging.exception("Failed to save config.json")

audio_state = {"bass": 0.0, "energy": 0.0, "mid": 0.0, "high": 0.0, "running": True}
active_sockets = set()
display_sockets = set()   # 只有膠囊顯示頁 (hello role=display) 會收到音訊串流
_ws_loop = None
_latest_audio_msg = None   # 只保留「最新一筆」；送不出去的舊值直接被覆蓋
_audio_sender_running = False


def broadcast_ws_threadsafe(payload_dict):
    """從任何執行緒 (UI / RawInput / Tray) 非同步廣播 JSON 訊息給所有已連線的 WebSocket 客戶端。"""
    if _ws_loop is None or not active_sockets:
        return
    try:
        msg_str = json.dumps(payload_dict, ensure_ascii=False)
        async def _send_all():
            for ws in list(active_sockets):
                try:
                    await ws.send(msg_str)
                except Exception:
                    active_sockets.discard(ws)
        _ws_loop.call_soon_threadsafe(lambda: _ws_loop.create_task(_send_all()))
    except Exception:
        pass


def stop_raw_input_wheel_worker():
    """喚醒並結束 raw_input_wheel_worker 中的阻塞 GetMessageW 迴圈。"""
    hwnd = _wheel_sink_hwnd
    if hwnd:
        try:
            user32.PostMessageW(hwnd, 0x8001, 0, 0)  # WM_APP + 1 喚醒訊號
        except Exception:
            pass


def raw_input_wheel_worker(cfg):
    """當開啟『點擊穿透 (WS_EX_TRANSPARENT)』時，左鍵點擊完全穿透，但透過 Win32 RawInput
    在零全域 Hook 負擔下偵測滑鼠游標位於膠囊上方時的滾輪滾動 (±0.2s) 與中鍵點擊 (歸零 0.0s)。"""
    global _wheel_sink_hwnd
    sink_hwnd = None
    registered = False
    raw_u32 = None
    try:
        class RAWINPUTDEVICE(ctypes.Structure):
            _fields_ = [
                ("usUsagePage", wintypes.USHORT),
                ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD),
                ("hwndTarget", wintypes.HWND),
            ]

        class RAWINPUTHEADER(ctypes.Structure):
            _fields_ = [
                ("dwType", wintypes.DWORD),
                ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM),
            ]

        class RAWMOUSE(ctypes.Structure):
            _fields_ = [
                ("usFlags", wintypes.USHORT),
                ("_pad", wintypes.USHORT),
                ("usButtonFlags", wintypes.USHORT),
                ("usButtonData", wintypes.USHORT),
                ("ulRawButtons", wintypes.ULONG),
                ("lLastX", wintypes.LONG),
                ("lLastY", wintypes.LONG),
                ("ulExtraInformation", wintypes.ULONG),
            ]

        class RAWINPUT(ctypes.Structure):
            _fields_ = [
                ("header", RAWINPUTHEADER),
                ("mouse", RAWMOUSE),
            ]

        raw_u32 = ctypes.WinDLL("user32", use_last_error=True)
        raw_u32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        raw_u32.CreateWindowExW.restype = wintypes.HWND
        raw_u32.DestroyWindow.argtypes = [wintypes.HWND]
        raw_u32.DestroyWindow.restype = wintypes.BOOL
        raw_u32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
        raw_u32.RegisterRawInputDevices.restype = wintypes.BOOL
        raw_u32.GetRawInputData.argtypes = [
            ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
            ctypes.POINTER(wintypes.UINT), wintypes.UINT,
        ]
        raw_u32.GetRawInputData.restype = wintypes.UINT
        raw_u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        raw_u32.GetMessageW.restype = ctypes.c_int
        raw_u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        raw_u32.GetCursorPos.restype = wintypes.BOOL

        HWND_MESSAGE = wintypes.HWND(-3)
        sink_hwnd = raw_u32.CreateWindowExW(
            0, "Message", "TLLWheelSink", 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None
        )
        if not sink_hwnd:
            logging.warning("raw_input_wheel_worker: CreateWindowExW failed")
            return
        _wheel_sink_hwnd = sink_hwnd

        rid = RAWINPUTDEVICE(0x01, 0x02, 0x00000100, sink_hwnd)  # Generic Desktop / Mouse / RIDEV_INPUTSINK
        if not raw_u32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)):
            logging.warning("raw_input_wheel_worker: RegisterRawInputDevices failed")
            return
        registered = True

        logging.info("raw_input_wheel_worker active for click-through wheel lyrics offset")
        msg = wintypes.MSG()
        raw = RAWINPUT()
        header_sz = ctypes.sizeof(RAWINPUTHEADER)
        raw_sz = ctypes.sizeof(RAWINPUT)
        pt = wintypes.POINT()
        rc = wintypes.RECT()

        while audio_state.get("running", False):
            ret = raw_u32.GetMessageW(ctypes.byref(msg), sink_hwnd, 0, 0)
            if ret <= 0 or msg.message in (0x0010, 0x0012, 0x8001):  # WM_CLOSE / WM_QUIT / wakeup
                break
            if msg.message != 0x00FF:  # WM_INPUT
                continue
            # 僅在點擊穿透開啟、膠囊可見且為歌詞模式時由 RawInput 接手滾輪 (未穿透時由 WebView2 DOM wheel 直接處理)
            if not cfg.get("click_through") or cfg.get("display_mode", "lyrics") != "lyrics" or _standby_os_hidden or not _main_hwnd:
                continue
            sz = wintypes.UINT(raw_sz)
            res = raw_u32.GetRawInputData(
                ctypes.c_void_p(msg.lParam), 0x10000003, ctypes.byref(raw), ctypes.byref(sz), header_sz
            )
            if res == 0xFFFFFFFF or raw.header.dwType != 0:  # RIM_TYPEMOUSE = 0
                continue
            flags = raw.mouse.usButtonFlags
            if not (flags & (0x0400 | 0x0020)):  # RI_MOUSE_WHEEL (0x0400) | RI_MOUSE_MIDDLE_BUTTON_DOWN (0x0020)
                continue
            if not raw_u32.GetCursorPos(ctypes.byref(pt)):
                continue
            if not user32.GetWindowRect(_main_hwnd, ctypes.byref(rc)):
                continue
            if rc.left <= pt.x <= rc.right and rc.top <= pt.y <= rc.bottom:
                if flags & 0x0400:
                    wheel_delta = ctypes.c_short(raw.mouse.usButtonData).value
                    if wheel_delta != 0:
                        step = 0.2 if wheel_delta > 0 else -0.2
                        broadcast_ws_threadsafe({"cmd": "set_lyrics_offset", "delta": step})
                elif flags & 0x0020:
                    broadcast_ws_threadsafe({"cmd": "set_lyrics_offset", "value": 0})
    except Exception:
        logging.exception("raw_input_wheel_worker error")
    finally:
        _wheel_sink_hwnd = None
        if raw_u32 is not None:
            if registered:
                try:
                    rid_remove = RAWINPUTDEVICE(0x01, 0x02, 0x00000001, None)  # RIDEV_REMOVE
                    raw_u32.RegisterRawInputDevices(ctypes.byref(rid_remove), 1, ctypes.sizeof(RAWINPUTDEVICE))
                except Exception:
                    pass
            if sink_hwnd:
                try:
                    raw_u32.DestroyWindow(sink_hwnd)
                except Exception:
                    pass

async def _audio_sender():
    """在 WebSocket 事件圈內運行的單一發送協程：永遠只送最新值，跑完即退出。"""
    import asyncio
    global _latest_audio_msg, _audio_sender_running
    try:
        while True:
            msg = _latest_audio_msg
            if msg is None:
                break
            _latest_audio_msg = None

            async def _one(ws, m=msg):
                try:
                    # 超過 250ms 還送不出去 = 連線卡死，直接移除 (長時間常駐的保險)
                    await asyncio.wait_for(ws.send(m), timeout=0.25)
                except Exception:
                    display_sockets.discard(ws)

            socks = list(display_sockets)
            if len(socks) == 1:
                await _one(socks[0])
            elif socks:
                await asyncio.gather(*(_one(ws) for ws in socks))
    finally:
        _audio_sender_running = False

def push_audio_ws(bass, energy, mid=0.0, high=0.0):
    """經由 WebSocket 把音訊值直接送進渲染行程：完全不經過 WinForms UI 執行緒。
    v2：以「最新值覆蓋 + 單一發送協程」取代每筆建立 Future，慢速客戶端不會累積延遲。
    封包格式：@a,bass,energy,mid,high (前兩欄與 v1 相容)。"""
    global _latest_audio_msg, _audio_sender_running
    if not display_sockets or _ws_loop is None:
        return False
    _latest_audio_msg = f"@a,{bass:.3f},{energy:.3f},{mid:.3f},{high:.3f}"
    if _audio_sender_running:
        return True
    _audio_sender_running = True
    try:
        _ws_loop.call_soon_threadsafe(lambda: _ws_loop.create_task(_audio_sender()))
    except Exception:
        _audio_sender_running = False   # loop 已關閉：下一筆再試
        return False
    return True

def _focus_existing_settings_window():
    """若設定視窗已開啟，將其還原並帶至前景，回傳是否找到視窗。"""
    try:
        hwnd = user32.FindWindowW(None, SETTINGS_WINDOW_TITLE)
        if hwnd and user32.IsWindow(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        logging.debug("_focus_existing_settings_window failed", exc_info=True)
    return False


def _close_existing_settings_window():
    """關閉已開啟的外觀設定視窗（不影響主膠囊與系統匣）。"""
    try:
        hwnd = user32.FindWindowW(None, SETTINGS_WINDOW_TITLE)
        if hwnd and user32.IsWindow(hwnd):
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return True
    except Exception:
        logging.debug("_close_existing_settings_window failed", exc_info=True)
    return False


def open_settings_process():
    """啟動獨立外觀設定視窗（嚴格單一實例：已開啟時直接喚起前景）"""
    global _settings_proc
    if _focus_existing_settings_window():
        logging.info("Focused existing settings window")
        return
    try:
        with _settings_lock:
            if _settings_proc is not None and _settings_proc.poll() is None:
                _focus_existing_settings_window()
                logging.info("Settings process already starting/running, skipped duplicate spawn")
                return
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--settings"]
            else:
                cmd = [sys.executable, os.path.abspath(__file__), "--settings"]
            _settings_proc = subprocess.Popen(cmd)
            logging.info("Spawned settings process")
    except Exception:
        logging.exception("Failed to spawn settings process")

def ensure_single_instance():
    """單一實例鎖：--settings 參數放行，主程式重複執行時喚醒控制中心並安全退出"""
    global _app_mutex
    if "--settings" in sys.argv:
        logging.info("Running in --settings mode, bypassing mutex check")
        return
    k32 = ctypes.windll.kernel32
    _app_mutex = k32.CreateMutexW(None, True, "Local\\TaskbarLiquidLyrics_SingleInstance_Mutex")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        if "--autostart" in sys.argv:
            logging.info("Another instance is already running (autostart launch). Exiting quietly.")
        else:
            logging.info("Another instance is already running. Opening settings and exiting.")
            open_settings_process()
        sys.exit(0)

# 1. WASAPI 音訊採樣
# v2 分析設計：
#  - 2048 取樣滑動視窗 (hop=512) + Hann 窗：頻率解析度 21.5Hz (原 512 點為 86Hz，
#    原本的 "bass = fft[1:6] = 86~430Hz" 其實是低中頻，鼓點與人聲混在一起)。
#  - 三個頻帶：bass 30~150Hz、mid 250~2000Hz、high 2000~8000Hz。
#  - dB 映射 (仿 Rainmeter AudioLevel Sensitivity)：把幅值轉 dBFS 後線性映射到 0~1，
#    不再用 min(1, x*常數) 硬截斷。v1 的 log 顯示 bass/energy 幾乎全程 = 1.0000 (飽和)，
#    前端完全拿不到動態，這是波峰碎裂/無層次的根本原因。
_SR = 44100
_FFT_N = 2048
_HOP = 512
_HANN = np.hanning(_FFT_N).astype(np.float32)
_AMP_NORM = float(_HANN.sum()) / 2.0          # 滿刻度正弦波 → 幅值 1.0 (0 dBFS)
_BIN_HZ = _SR / _FFT_N


def _bins(lo_hz, hi_hz):
    return max(1, int(round(lo_hz / _BIN_HZ))), int(round(hi_hz / _BIN_HZ)) + 1


def _make_band_bins(sr, fft_n=_FFT_N):
    bin_hz = float(sr) / float(fft_n)
    max_bin = (fft_n // 2) + 1

    def _band(lo_hz, hi_hz):
        lo = max(1, min(max_bin - 1, int(round(lo_hz / bin_hz))))
        hi = max(lo + 1, min(max_bin, int(round(hi_hz / bin_hz)) + 1))
        return lo, hi

    return _band(30, 150), _band(250, 2000), _band(2000, 8000)


_BASS_BINS = _bins(30, 150)
_MID_BINS = _bins(250, 2000)
_HIGH_BINS = _bins(2000, 8000)
BAND_RANGE_DB = 42.0      # 對齊 Rainmeter Sensitivity=42：-42dBFS → 0, 0dBFS → 1
ENERGY_RANGE_DB = 60.0    # 整體能量範圍放寬，避免安靜樂段被誤判成暫停


def _db_norm(amp, range_db):
    if amp <= 1e-9:
        return 0.0
    v = (20.0 * np.log10(amp) + range_db) / range_db
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def analyze_block(ring, band_bins=None):
    """ring: 長度 _FFT_N 的 float32 滑動視窗。回傳 (bass, energy, mid, high)，皆 0~1。"""
    rms = float(np.sqrt(np.mean(ring[-_HOP:] ** 2)))
    if rms < 1e-5:
        return 0.0, 0.0, 0.0, 0.0
    bass_bins, mid_bins, high_bins = band_bins or (_BASS_BINS, _MID_BINS, _HIGH_BINS)
    mag = np.abs(np.fft.rfft(ring * _HANN)) / _AMP_NORM
    p = mag * mag
    bass_amp = float(np.sqrt(p[bass_bins[0]:bass_bins[1]].sum()))
    mid_amp = float(np.sqrt(p[mid_bins[0]:mid_bins[1]].sum()))
    high_amp = float(np.sqrt(p[high_bins[0]:high_bins[1]].sum()))
    return (_db_norm(bass_amp, BAND_RANGE_DB),
            _db_norm(rms, ENERGY_RANGE_DB),
            _db_norm(mid_amp, BAND_RANGE_DB),
            _db_norm(high_amp, BAND_RANGE_DB))


def _get_native_samplerate(mic, fallback=_SR):
    ac = None
    pp_mix = None
    mf = None
    try:
        import soundcard.mediafoundation as mf
        ac = mic._audio_client()
        pp_mix = mf._ffi.new("WAVEFORMATEXTENSIBLE**")
        hr = ac[0][0].lpVtbl.GetMixFormat(ac[0], pp_mix)
        mf._com.check_error(hr)
        sr = int(pp_mix[0][0].Format.nSamplesPerSec)
        if 8000 <= sr <= 384000:
            return sr
    except Exception:
        logging.debug("Failed to query native WASAPI MixFormat samplerate", exc_info=True)
    finally:
        if mf is not None:
            try:
                if pp_mix is not None and pp_mix[0] != mf._ffi.NULL:
                    mf._ole32.CoTaskMemFree(pp_mix[0])
            except Exception:
                pass
            try:
                if ac is not None:
                    mf._com.release(ac)
            except Exception:
                pass
    return fallback


def _drain_loopback_packets(rec, nch, mf_module, max_packets=16):
    avail = rec._capture_available_frames()
    if avail <= 0:
        return None
    chunks = []
    ch_stride = max(1, int(nch))
    ch_map = getattr(rec, "channelmap", None)
    use_ch_map = bool(ch_map and len(ch_map) > 0 and max(ch_map) < ch_stride and list(ch_map) != list(range(ch_stride)))
    packets = 0
    while avail > 0 and packets < max_packets:
        packets += 1
        data_ptr, nframes, flags = rec._capture_buffer()
        try:
            if nframes > 0:
                if (flags & 0x2) or data_ptr == mf_module._ffi.NULL:
                    chunks.append(np.zeros(int(nframes), dtype=np.float32))
                else:
                    buf = mf_module._ffi.buffer(data_ptr, int(nframes) * 4 * ch_stride)
                    arr = np.frombuffer(buf, dtype=np.float32).reshape(-1, ch_stride)
                    if use_ch_map:
                        arr = arr[:, ch_map]
                    mono = arr.mean(axis=1) if arr.shape[1] > 1 else arr[:, 0]
                    chunks.append(np.array(mono, dtype=np.float32, copy=True))
        finally:
            if nframes > 0:
                rec._capture_release(nframes)
        avail = rec._capture_available_frames()
    if not chunks:
        return None
    return chunks[0] if len(chunks) == 1 else np.concatenate(chunks)


def audio_capture_worker(window):
    try:
        import soundcard as sc
        warnings.filterwarnings("ignore", category=sc.SoundcardRuntimeWarning)
    except Exception:
        logging.exception("soundcard import failed in worker")
        return

    try:
        import soundcard.mediafoundation as mf
    except Exception:
        mf = None

    def _push_levels(now, last_push, bass, energy, mid, high, silent_since, ws_standby_silenced):
        is_active = (energy > 0.0 or bass > 0.0)
        if not is_active and _standby_os_hidden and silent_since is not None and (now - silent_since) >= 1.5:
            if not ws_standby_silenced:
                if display_sockets and _ws_loop is not None:
                    push_audio_ws(0.0, 0.0, 0.0, 0.0)
                return now, True
            return last_push, True
        min_gap = 0.014 if is_active else 0.10
        if display_sockets and _ws_loop is not None:
            if now - last_push >= min_gap:
                last_push = now
                push_audio_ws(bass, energy, mid, high)
        elif now - last_push >= max(0.033, min_gap):
            last_push = now
            try:
                window.evaluate_js(f"if (window.updateAudioLevels) window.updateAudioLevels({bass:.3f}, {energy:.3f}, {mid:.3f}, {high:.3f});")
            except Exception:
                pass
        return last_push, False

    while audio_state["running"]:
        try:
            def_spk = sc.default_speaker()
            try:
                mic = sc.get_microphone(id=def_spk.id, include_loopback=True)
            except Exception:
                try:
                    mic = sc.get_microphone(id=def_spk.name, include_loopback=True)
                except Exception:
                    loopbacks = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
                    mic = loopbacks[0] if loopbacks else None

            if not mic:
                time.sleep(1.0)
                continue

            sr = _get_native_samplerate(mic, fallback=_SR)
            band_bins = _make_band_bins(sr, _FFT_N)
            buf_frames = max(_FFT_N, int(round(sr * 0.045)))

            last_push = 0.0
            silent_since = None
            ring_is_zero = True
            ws_standby_silenced = False
            ring = np.zeros(_FFT_N, dtype=np.float32)

            with mic.recorder(samplerate=sr, blocksize=buf_frames) as rec:
                use_paced = bool(
                    mf is not None
                    and hasattr(rec, "_capture_available_frames")
                    and hasattr(rec, "_capture_buffer")
                    and hasattr(rec, "_capture_release")
                )
                logging.info(f"WASAPI loopback bound: device={mic.name!r} sr={sr}Hz buf={buf_frames} paced={use_paced}")
                if use_paced:
                    nch = max(1, len(set(rec.channelmap)))
                    while audio_state["running"]:
                        mono = _drain_loopback_packets(rec, nch, mf)
                        now = time.perf_counter()
                        if mono is not None and len(mono) > 0:
                            if len(mono) >= _FFT_N:
                                ring[:] = mono[-_FFT_N:]
                            else:
                                n = len(mono)
                                ring[:-n] = ring[n:]
                                ring[-n:] = mono
                            ring_is_zero = False
                            bass, energy, mid, high = analyze_block(ring, band_bins)
                            if energy > 0.0 or bass > 0.0:
                                silent_since = None
                                ws_standby_silenced = False
                            elif silent_since is None:
                                silent_since = now
                        else:
                            if silent_since is None:
                                silent_since = now
                            if (now - silent_since) >= 0.04:
                                if not ring_is_zero:
                                    ring.fill(0.0)
                                    ring_is_zero = True
                                bass = energy = mid = high = 0.0
                            else:
                                bass = audio_state["bass"]
                                energy = audio_state["energy"]
                                mid = audio_state["mid"]
                                high = audio_state["high"]

                        audio_state["bass"] = bass
                        audio_state["energy"] = energy
                        audio_state["mid"] = mid
                        audio_state["high"] = high

                        last_push, ws_standby_silenced = _push_levels(
                            now, last_push, bass, energy, mid, high, silent_since, ws_standby_silenced
                        )

                        if silent_since is not None and (now - silent_since) >= 1.5:
                            time.sleep(0.080 if _standby_os_hidden else 0.040)
                        else:
                            time.sleep(0.015)
                else:
                    while audio_state["running"]:
                        data = rec.record(numframes=_HOP)
                        if data is None or len(data) == 0:
                            continue

                        mono = data.mean(axis=1) if data.ndim > 1 else data
                        n = min(len(mono), _HOP)
                        ring[:-n] = ring[n:]
                        ring[-n:] = mono[-n:]

                        bass, energy, mid, high = analyze_block(ring, band_bins)

                        audio_state["bass"] = bass
                        audio_state["energy"] = energy
                        audio_state["mid"] = mid
                        audio_state["high"] = high

                        now = time.perf_counter()
                        if energy > 0.0 or bass > 0.0:
                            silent_since = None
                            ws_standby_silenced = False
                        elif silent_since is None:
                            silent_since = now
                        last_push, ws_standby_silenced = _push_levels(
                            now, last_push, bass, energy, mid, high, silent_since, ws_standby_silenced
                        )
        except RuntimeError as e:
            if "0x88890004" in str(e):
                logging.warning("Audio output device invalidated (0x88890004), rebinding WASAPI loopback in 1s")
            else:
                logging.exception("audio loop RuntimeError, retrying in 1s")
            time.sleep(1.0)
        except Exception:
            logging.exception("audio loop error, retrying in 1s")
            time.sleep(1.0)

# 2. Windows GSMTC 媒體播放狀態監聽
def media_worker(window):
    import asyncio
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as SMTCManager
    except Exception:
        logging.exception("Failed to import winrt SMTCManager")
        return

    async def run_media():
        # v1.1.1：開機自動啟動時，媒體服務可能還沒就緒；失敗就每 2 秒重試 (最多約 2 分鐘)，不再直接放棄
        manager = None
        for attempt in range(60):
            try:
                manager = await SMTCManager.request_async()
                if attempt:
                    logging.info(f"SMTCManager ready after {attempt} retries")
                break
            except Exception:
                if attempt in (0, 59):
                    logging.exception(f"Failed to request SMTCManager (attempt {attempt + 1})")
                await asyncio.sleep(2.0)
        if manager is None:
            return

        active_key = None
        active_title = ""
        active_artist = ""
        active_playing = None
        last_pos = 0.0
        session_state = {}
        startup_current_key = None

        while audio_state["running"]:
            try:
                if audio_state.get("force_media_resync"):
                    audio_state["force_media_resync"] = False
                    active_key = None
                    active_playing = None
                sessions = list(manager.get_sessions() or [])
                current_session = manager.get_current_session()
                current_source_id = (
                    str(getattr(current_session, "source_app_user_model_id", "") or "")
                    if current_session else ""
                )
                now = time.monotonic()
                observed = []
                current_session_meta = None
                for idx, session in enumerate(sessions):
                    try:
                        source_id = str(getattr(session, "source_app_user_model_id", "") or "unknown")
                        playback = session.get_playback_info()
                        status_val = playback.playback_status.value if playback else 0
                        is_playing = (status_val == 4)
                        is_current_session = bool(current_source_id and source_id == current_source_id)

                        info = await session.try_get_media_properties_async() if (is_playing or is_current_session) else None
                        title = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.title or '')).strip() if info else ''
                        artist = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.artist or '')).strip() if info else ''
                        album = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.album_title or '')).strip() if info else ''
                        if is_current_session and current_session_meta is None:
                            current_session_meta = (title, artist, album)

                        # Use title in the key when present so different tabs/tracks in the same browser
                        # (e.g. YouTube vs YouTube Music) never collide or overwrite each other's state.
                        key = f"{source_id}::{title}" if title else f"{source_id}#{idx}"

                        previous = session_state.get(key, {})
                        was_playing = bool(previous.get("playing", False))
                        if is_playing and not was_playing:
                            previous["last_started"] = now
                        if key not in session_state and is_playing:
                            previous["last_started"] = now + (0.001 if is_current_session else 0.0)

                        if is_playing and title and title != previous.get("title", ""):
                            previous["last_started"] = now

                        previous.update({"playing": is_playing, "title": title, "artist": artist, "album": album,
                                         "source_id": source_id, "session": session, "last_seen": now})
                        session_state[key] = previous

                        if is_playing and (title or artist):
                            observed.append((float(previous.get("last_started", 0)), key, session, title, artist, album, playback))
                    except Exception:
                        logging.debug("Skipping unreadable GSMTC session", exc_info=True)

                # Remove stale session records so closed browser tabs do not retain priority.
                for key in list(session_state):
                    if now - session_state[key].get("last_seen", now) > 8.0:
                        session_state.pop(key, None)

                chosen = max(observed, key=lambda item: item[0]) if observed else None
                if chosen:
                    _, key, session, clean_title, clean_artist, clean_album, playback = chosen
                    timeline = session.get_timeline_properties()
                    is_playing = True
                    dur = max(0.0, timeline.end_time.total_seconds()) if timeline else 0.0
                    current_pos = timeline.position.total_seconds() if (timeline and dur > 1.0) else None
                    is_new = (key != active_key or clean_title != active_title or clean_artist != active_artist)
                    seek_detected = current_pos is not None and (is_new or abs(current_pos - last_pos) > 1.8)
                    if is_new:
                        logging.info(f"[GSMTC active track] source={key} title={clean_title!r} artist={clean_artist!r}")
                    if is_new or active_playing is not True or seek_detected:
                        track_data = {"title": clean_title, "artist": clean_artist, "album": clean_album,
                                      "isPlaying": True, "duration": dur,
                                      "seek": current_pos if seek_detected else None,
                                      "source": key}
                        payload = json.dumps(track_data, ensure_ascii=False)
                        try:
                            window.evaluate_js(f"if (window.updateTrackInfo) window.updateTrackInfo({payload});")
                        except Exception:
                            pass
                    if current_pos is not None:
                        last_pos = current_pos
                    active_key, active_title, active_artist, active_playing = key, clean_title, clean_artist, True
                else:
                    # Keep paused metadata from the OS current session, but never let a paused
                    # session outrank a session that is actively playing.
                    paused = current_session
                    if current_session_meta is not None:
                        title, artist, album = current_session_meta
                    elif paused:
                        try:
                            info = await paused.try_get_media_properties_async()
                            title = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.title or '')).strip() if info else ''
                            artist = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.artist or '')).strip() if info else ''
                            album = re.sub(r'[\u200b-\u200f\ufeff]', '', (info.album_title or '')).strip() if info else ''
                        except Exception:
                            title = artist = album = ''
                    else:
                        title = artist = album = ''
                    if active_playing is not False or title != active_title or artist != active_artist:
                        track_data = {"title": title, "artist": artist, "album": album,
                                      "isPlaying": False, "duration": 0.0, "seek": None}
                        payload = json.dumps(track_data, ensure_ascii=False)
                        try:
                            window.evaluate_js(f"if (window.updateTrackInfo) window.updateTrackInfo({payload});")
                        except Exception:
                            pass
                    active_key, active_title, active_artist, active_playing = None, title, artist, False
                    last_pos = 0.0
            except Exception:
                logging.debug("media_worker poll error", exc_info=True)
            await asyncio.sleep(0.25 if active_playing else 0.75)

    try:
        asyncio.run(run_media())
    except Exception:
        logging.exception("media_worker asyncio.run failed")


# 2.5 即時字幕 / 翻譯讀取 (Windows UIA 或 本機 Whisper Sidecar)
_translation_state = {
    "mode": "lyrics",
    "engine": "windows",
    "model": "small",
    "enabled": False,
    "connected": False,
    "loading": False,
    "device": "",
    "lang": "",
    "lang_label": "",
    "source": "",
    "text": "",
    "paused": False,
}
_translation_wake = threading.Event()
_webview_ready = threading.Event()
whisper_sockets = set()
_whisper_proc = None
_whisper_proc_model = None
_whisper_lock = threading.Lock()
_launched_translator_proc = None
_launched_translator_pid = None
_translator_last_launch_at = 0.0
_translator_minimized_hwnds = set()
_translator_main_hwnd = 0
_translator_hidden_in_bg = False
_translator_auto_hide_until = 0.0
_translator_restore_grace_until = 0.0
_translator_keep_alive = False
_translator_respawn_times = []
_translator_lock = threading.Lock()


def _normalize_display_mode(mode):
    m = str(mode or "lyrics").strip().lower()
    return m if m in ("lyrics", "original", "translation") else "lyrics"


def _normalize_caption_engine(engine):
    e = str(engine or "windows").strip().lower()
    return e if e in ("windows", "whisper") else "windows"


def _normalize_whisper_model(model):
    """固定使用本機 small 模型。"""
    return "small"


def _translation_status_payload(cfg):
    mode = _normalize_display_mode(cfg.get("display_mode"))
    engine = _normalize_caption_engine(cfg.get("caption_engine"))
    model = _normalize_whisper_model(cfg.get("whisper_model"))
    return {
        "cmd": "translation_status",
        "mode": mode,
        "engine": engine,
        "model": model,
        "enabled": mode != "lyrics",
        "connected": bool(_translation_state.get("connected", False)),
        "loading": bool(_translation_state.get("loading", False)),
        "device": str(_translation_state.get("device", "")),
        "lang": str(_translation_state.get("lang", "")),
        "lang_label": str(_translation_state.get("lang_label", "")),
        "source": str(_translation_state.get("source", "")),
        "text": str(_translation_state.get("text", "")),
    }


def _display_mode_payload(cfg):
    st = _translation_status_payload(cfg)
    st["cmd"] = "set_display_mode"
    return st


def _apply_display_mode(cfg, mode, save=True):
    norm_mode = _normalize_display_mode(mode)
    prev_mode = _normalize_display_mode(cfg.get("display_mode"))
    cfg["display_mode"] = norm_mode
    cfg["translation_mode"] = (norm_mode == "translation")
    _translation_state["mode"] = norm_mode
    _translation_state["enabled"] = (norm_mode != "lyrics")
    if norm_mode != prev_mode:
        _translation_state["text"] = ""
        _translation_state["paused"] = False
    if save:
        save_config(cfg)
    _translation_wake.set()
    return norm_mode


def _send_to_whisper_sockets(payload_dict):
    if _ws_loop is None or not whisper_sockets:
        return
    try:
        msg_str = json.dumps(payload_dict, ensure_ascii=False)
        async def _send():
            for ws in list(whisper_sockets):
                try:
                    await ws.send(msg_str)
                except Exception:
                    whisper_sockets.discard(ws)
        _ws_loop.call_soon_threadsafe(lambda: _ws_loop.create_task(_send()))
    except Exception:
        pass


def _find_whisper_python():
    candidates = []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidates.append(os.path.join(local_app, "Programs", "Python", "Python312", "python.exe"))
    which_py = shutil.which("python")
    if which_py:
        candidates.append(which_py)
    if not getattr(sys, "frozen", False):
        candidates.append(sys.executable)
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _find_whisper_worker():
    for root in (BASE_DIR, BUNDLE_DIR):
        p = os.path.join(root, "whisper_worker.py")
        if os.path.isfile(p):
            return p
    return None


def _stop_whisper_worker():
    global _whisper_proc, _whisper_proc_model
    _send_to_whisper_sockets({"cmd": "whisper_stop"})
    with _whisper_lock:
        proc = _whisper_proc
        _whisper_proc = None
        _whisper_proc_model = None
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    proc.kill()
        except Exception:
            logging.debug("_stop_whisper_worker cleanup error", exc_info=True)
    _translation_state["loading"] = False


def _sync_whisper_worker(cfg):
    global _whisper_proc, _whisper_proc_model
    mode = _normalize_display_mode(cfg.get("display_mode"))
    engine = _normalize_caption_engine(cfg.get("caption_engine"))
    model = _normalize_whisper_model(cfg.get("whisper_model"))
    _translation_state["engine"] = engine
    _translation_state["model"] = model

    if mode == "lyrics" or engine != "whisper":
        _stop_whisper_worker()
        if engine != "whisper":
            _translation_state["device"] = ""
            _translation_state["lang"] = ""
            _translation_state["lang_label"] = ""
        return

    with _whisper_lock:
        running_same = (_whisper_proc is not None and _whisper_proc.poll() is None and _whisper_proc_model == model)
    if running_same:
        _send_to_whisper_sockets({"cmd": "whisper_control", "mode": mode})
        return

    _stop_whisper_worker()
    py = _find_whisper_python()
    script = _find_whisper_worker()
    if not py or not script:
        logging.warning(f"Cannot launch Whisper sidecar: python={py!r} script={script!r}")
        _translation_state["loading"] = False
        _translation_state["connected"] = False
        _translation_state["source"] = "未找到 Python 3.12 或 whisper_worker.py"
        broadcast_ws_threadsafe(_translation_status_payload(cfg))
        return

    _translation_state["loading"] = True
    _translation_state["connected"] = False
    _translation_state["device"] = ""
    _translation_state["lang"] = ""
    _translation_state["lang_label"] = ""
    _translation_state["source"] = f"本機 Whisper ({model})"
    broadcast_ws_threadsafe(_translation_status_payload(cfg))

    try:
        proc = subprocess.Popen(
            [py, script, "--ws", "ws://127.0.0.1:8974", "--mode", mode, "--model", model],
            cwd=BASE_DIR,
            creationflags=0x08000000,
        )
        with _whisper_lock:
            _whisper_proc = proc
            _whisper_proc_model = model
        logging.info(f"Spawned whisper_worker sidecar pid={proc.pid} mode={mode} model={model}")
    except Exception:
        logging.exception("Failed to spawn whisper_worker sidecar")
        _translation_state["loading"] = False
        _translation_state["connected"] = False
        _translation_state["source"] = "Whisper 側車啟動失敗"
        broadcast_ws_threadsafe(_translation_status_payload(cfg))


def _find_livecaptions_translator_exe(cfg, search_roots=None):
    """尋找 LiveCaptionsTranslator 執行檔（先看設定檔自訂路徑，否則動態掃描常見使用者資料夾）。"""
    custom = str((cfg or {}).get("livecaptions_translator_path") or "").strip().strip('"')
    if custom and os.path.isfile(custom):
        return custom
    if search_roots is None:
        home = os.path.expanduser("~")
        search_roots = [
            BASE_DIR,
            os.path.join(home, "Videos"),
            os.path.join(home, "Downloads"),
            os.path.join(home, "Desktop"),
            os.path.join(home, "Documents"),
        ]
    for root in search_roots:
        if not root or not os.path.isdir(root):
            continue
        root_depth = root.rstrip("\\/").count(os.sep)
        for cur_dir, dirs, files in os.walk(root):
            depth = cur_dir.rstrip("\\/").count(os.sep) - root_depth
            if depth >= 2:
                dirs[:] = []
            for fn in files:
                low = fn.lower()
                if low.endswith(".exe") and "livecaptionstranslator" in low:
                    return os.path.join(cur_dir, fn)
    return None


def _hide_window_to_background(hwnd):
    """將視窗最小化並加上 WS_EX_TOOLWINDOW 隱藏出工作列，保留背景 UIA 運作。"""
    global _translator_hidden_in_bg
    try:
        h = int(hwnd or 0)
        if not h or not user32.IsWindow(h):
            return False
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
        user32.SetWindowLongW(h, GWL_EXSTYLE, (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        user32.ShowWindow(wintypes.HWND(h), 7)  # SW_SHOWMINNOACTIVE
        _translator_hidden_in_bg = True
        _close_interceptor.deactivate()
        return True
    except Exception:
        logging.debug("_hide_window_to_background failed", exc_info=True)
    return False


def _restore_window_from_background(hwnd):
    """從背景最小化還原翻譯器視窗至前景，並清掉自動隱藏計時避免跟使用者搶焦點。"""
    global _translator_hidden_in_bg, _translator_auto_hide_until, _translator_restore_grace_until
    try:
        h = int(hwnd or 0)
        if not h or not user32.IsWindow(h):
            return False
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
        user32.SetWindowLongW(h, GWL_EXSTYLE, (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW)
        user32.ShowWindow(wintypes.HWND(h), 9)  # SW_RESTORE
        user32.SetForegroundWindow(wintypes.HWND(h))
        _translator_hidden_in_bg = False
        _translator_auto_hide_until = 0.0
        _translator_restore_grace_until = time.monotonic() + 2.0
        _close_interceptor.activate(h)
        return True
    except Exception:
        logging.debug("_restore_window_from_background failed", exc_info=True)
    return False


def _inspect_running_translator_processes():
    """檢查目前執行中的 LiveCaptionsTranslator 行程，回傳 (pids, main_hwnd, exe_path)。"""
    pids = []
    main_hwnd = 0
    exe_path = ""
    if not _webview_ready.is_set():
        return pids, main_hwnd, exe_path
    try:
        from System.Diagnostics import Process as DiagProcess
        procs = DiagProcess.GetProcesses()
        for p in procs:
            try:
                pname = str(p.ProcessName or "").lower()
                if pname.startswith("livecaptionstranslator"):
                    pids.append(int(p.Id))
                    if not main_hwnd:
                        try:
                            mh = int(p.MainWindowHandle.ToInt64())
                            if mh and user32.IsWindow(mh):
                                main_hwnd = mh
                        except Exception:
                            pass
                    if not exe_path:
                        try:
                            ep = str(p.MainModule.FileName or "")
                            if ep and os.path.isfile(ep):
                                exe_path = ep
                        except Exception:
                            pass
            except Exception:
                pass
            finally:
                try:
                    p.Dispose()
                except Exception:
                    pass
    except Exception:
        logging.debug("_inspect_running_translator_processes failed", exc_info=True)
    return pids, main_hwnd, exe_path


def _toggle_translator_window_visibility(cfg):
    """於系統匣或控制中心切換顯示 / 隱藏 LiveCaptions Translator 視窗。"""
    global _translator_main_hwnd, _translator_hidden_in_bg, _translator_auto_hide_until, _translator_keep_alive
    global _launched_translator_proc, _launched_translator_pid, _translator_last_launch_at
    h = int(_translator_main_hwnd or 0)
    if not (h and user32.IsWindow(h)):
        _, found_hwnd, _ = _inspect_running_translator_processes()
        if found_hwnd:
            _translator_main_hwnd = found_hwnd
            h = found_hwnd
    if h and user32.IsWindow(h):
        if _translator_hidden_in_bg or user32.IsIconic(wintypes.HWND(h)):
            return _restore_window_from_background(h)
        _translator_auto_hide_until = 0.0
        return _hide_window_to_background(h)
    exe_path = _find_livecaptions_translator_exe(cfg)
    if exe_path:
        try:
            proc = subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))
            with _translator_lock:
                _launched_translator_proc = proc
                _launched_translator_pid = int(proc.pid)
                _translator_last_launch_at = time.monotonic()
            _translator_auto_hide_until = 0.0
            _translator_hidden_in_bg = False
            _translator_keep_alive = True
            mode = _normalize_display_mode(cfg.get("display_mode"))
            _sync_translator_tray(visible=True, mode=mode, paused=(mode != "translation"), exe_path=exe_path)
            _translation_wake.set()
            logging.info(f"[UIA] Launched LiveCaptionsTranslator visibly for user pid={proc.pid}")
            return True
        except Exception:
            logging.exception("Failed to launch LiveCaptionsTranslator visibly")
    return False


def _fast_hide_spawned_translator(pid, timeout_sec=4.0):
    """背景啟動翻譯器後高速輪詢其主視窗 HWND 並立即最小化隱身出工作列。"""
    global _translator_main_hwnd
    deadline = time.monotonic() + float(timeout_sec)
    while time.monotonic() < deadline and time.monotonic() < _translator_auto_hide_until and not _translator_hidden_in_bg:
        if not audio_state.get("running", False):
            return
        try:
            h = 0
            if _webview_ready.is_set():
                try:
                    from System.Diagnostics import Process as DiagProcess
                    p = DiagProcess.GetProcessById(int(pid))
                    try:
                        mh = int(p.MainWindowHandle.ToInt64())
                        if mh and user32.IsWindow(mh):
                            h = mh
                    finally:
                        p.Dispose()
                except Exception:
                    h = 0
            if not h:
                found_pids, found_hwnd, _ = _inspect_running_translator_processes()
                if int(pid) in found_pids and found_hwnd and user32.IsWindow(found_hwnd):
                    h = found_hwnd
            if h and user32.IsWindow(h):
                _translator_main_hwnd = h
                if _hide_window_to_background(h):
                    _translator_minimized_hwnds.add(h)
                    logging.info(f"[UIA] Fast-hidden LiveCaptions Translator hwnd={h}")
                return
        except Exception:
            pass
        time.sleep(0.06)


def _ensure_livecaptions_translator_running(cfg, bypass_cooldown=False):
    """若使用者未手動開啟 LiveCaptionsTranslator，依設定自動於背景啟動。"""
    global _launched_translator_proc, _launched_translator_pid, _translator_last_launch_at
    global _translator_auto_hide_until, _translator_hidden_in_bg, _translator_keep_alive
    if not bool(cfg.get("auto_launch_translator", True)):
        return False
    with _translator_lock:
        if _launched_translator_proc is not None and _launched_translator_proc.poll() is None:
            return False
        now = time.monotonic()
        if bypass_cooldown:
            _translator_respawn_times[:] = [t for t in _translator_respawn_times if (now - t) < 30.0]
            if len(_translator_respawn_times) >= 3 or (now - _translator_last_launch_at) < 2.0:
                return False
            _translator_respawn_times.append(now)
        else:
            if (now - _translator_last_launch_at) < 15.0:
                return False
        exe_path = _find_livecaptions_translator_exe(cfg)
        if not exe_path:
            return False
        _translator_last_launch_at = now
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags = 0x00000001  # STARTF_USESHOWWINDOW
            si.wShowWindow = 7       # SW_SHOWMINNOACTIVE
            proc = subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path), startupinfo=si)
            _launched_translator_proc = proc
            _launched_translator_pid = int(proc.pid)
            _translator_minimized_hwnds.clear()
            _translator_hidden_in_bg = False
            _translator_auto_hide_until = now + 4.0
            _translator_keep_alive = True
            logging.info(f"[UIA] Auto-launched LiveCaptionsTranslator pid={proc.pid} path={exe_path} bypass={bypass_cooldown}")
        except Exception:
            logging.exception("Failed to auto-launch LiveCaptionsTranslator")
            return False
    threading.Thread(target=_fast_hide_spawned_translator, args=(proc.pid, 4.0), daemon=True).start()
    mode = _normalize_display_mode(cfg.get("display_mode"))
    _sync_translator_tray(visible=True, mode=mode, paused=(mode != "translation"), exe_path=exe_path)
    if mode != "lyrics":
        _translation_state["source"] = "正在背景啟動 LiveCaptions Translator..."
        broadcast_ws_threadsafe(_translation_status_payload(cfg))
    return True


def _stop_auto_launched_translator():
    """僅關閉由本程式自動背景啟動的 LiveCaptionsTranslator（不影響使用者自己開啟的實例）。"""
    global _launched_translator_proc, _launched_translator_pid, _translator_main_hwnd
    global _translator_hidden_in_bg, _translator_auto_hide_until, _translator_keep_alive
    _translator_keep_alive = False
    _close_interceptor.deactivate()
    with _translator_lock:
        proc = _launched_translator_proc
        hwnds = list(_translator_minimized_hwnds)
        main_h = int(_translator_main_hwnd or 0)
        _launched_translator_proc = None
        _launched_translator_pid = None
        _translator_minimized_hwnds.clear()
        _translator_auto_hide_until = 0.0
    if proc is None:
        return
    if main_h and main_h not in hwnds:
        hwnds.append(main_h)
    try:
        if proc.poll() is None:
            for hwnd in hwnds:
                try:
                    user32.PostMessageW(wintypes.HWND(int(hwnd)), 0x0010, 0, 0)  # WM_CLOSE
                except Exception:
                    pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except Exception:
                        proc.kill()
            logging.info("[UIA] Stopped auto-launched LiveCaptionsTranslator")
    except Exception:
        logging.debug("_stop_auto_launched_translator cleanup error", exc_info=True)
    finally:
        _translator_main_hwnd = 0
        _translator_hidden_in_bg = False
        _pause_tracker.clear()
        rem_pids, _, _ = _inspect_running_translator_processes()
        if not rem_pids:
            _sync_translator_tray(visible=False)


def _close_all_livecaptions_translator(cfg):
    """由專屬系統匣圖示明確關閉 LiveCaptions Translator，並切回歌詞模式避免立即自動重開。"""
    global _launched_translator_proc, _launched_translator_pid, _translator_main_hwnd
    global _translator_hidden_in_bg, _translator_auto_hide_until, _translator_restore_grace_until, _translator_keep_alive

    _translator_keep_alive = False
    _close_interceptor.deactivate()

    if cfg is not None and _normalize_caption_engine(cfg.get("caption_engine")) == "windows" and _normalize_display_mode(cfg.get("display_mode")) != "lyrics":
        _apply_display_mode(cfg, "lyrics")
        _sync_whisper_worker(cfg)
        _translation_state["connected"] = False
        _translation_state["source"] = ""
        _translation_state["text"] = ""
        _translation_state["paused"] = False
        broadcast_ws_threadsafe(_display_mode_payload(cfg))

    with _translator_lock:
        hwnds = list(_translator_minimized_hwnds)
        main_h = int(_translator_main_hwnd or 0)
        _launched_translator_proc = None
        _launched_translator_pid = None
        _translator_minimized_hwnds.clear()
        _translator_auto_hide_until = 0.0
        _translator_restore_grace_until = 0.0
    if main_h and main_h not in hwnds:
        hwnds.append(main_h)

    for hwnd in hwnds:
        try:
            if hwnd and user32.IsWindow(int(hwnd)):
                user32.PostMessageW(wintypes.HWND(int(hwnd)), 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            pass

    if _webview_ready.is_set():
        try:
            from System.Diagnostics import Process as DiagProcess
            targets = []
            for p in DiagProcess.GetProcesses():
                try:
                    pname = str(p.ProcessName or "").lower()
                    if pname.startswith("livecaptionstranslator"):
                        try:
                            p.CloseMainWindow()
                        except Exception:
                            pass
                        targets.append(p)
                    else:
                        p.Dispose()
                except Exception:
                    try:
                        p.Dispose()
                    except Exception:
                        pass
            deadline = time.monotonic() + 1.8
            while time.monotonic() < deadline:
                if all(t.HasExited for t in targets):
                    break
                time.sleep(0.1)
            for t in targets:
                try:
                    if not t.HasExited:
                        t.Kill()
                except Exception:
                    pass
                finally:
                    try:
                        t.Dispose()
                    except Exception:
                        pass
            if targets:
                logging.info(f"[UIA] Closed {len(targets)} LiveCaptionsTranslator instance(s) from tray")
        except Exception:
            logging.debug("_close_all_livecaptions_translator process cleanup error", exc_info=True)

    _translator_main_hwnd = 0
    _translator_hidden_in_bg = False
    _pause_tracker.clear()
    _sync_translator_tray(visible=False)
    _translation_wake.set()


def _is_point_in_close_button(x, y, rect, dpi_scale=1.0, measured_size=None):
    """判斷螢幕座標 (x, y) 是否落在翻譯器視窗右上角關閉 (X) 按鈕範圍內。"""
    left, top, right, bottom = [int(v) for v in rect]
    if right <= left or bottom <= top:
        return False
    scale = max(0.75, float(dpi_scale or 1.0))
    bw = int(round(46.0 * scale))
    bh = int(round(38.0 * scale))
    if isinstance(measured_size, (tuple, list)) and len(measured_size) == 2:
        try:
            mw, mh = int(measured_size[0]), int(measured_size[1])
            if mw > 0 and mh > 0:
                bw = max(int(round(32.0 * scale)), min(int(round(64.0 * scale)), mw))
                bh = max(int(round(24.0 * scale)), min(int(round(48.0 * scale)), mh))
        except Exception:
            pass
    return (right - bw) <= x <= right and top <= y <= (top + bh)


class TranslatorCloseInterceptor:
    """僅於翻譯器視窗可見時掛載 WH_MOUSE_LL，攔截右上角 X 並轉為最小化回背景系統匣。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._wake_evt = threading.Event()
        self._shutdown_evt = threading.Event()
        self._target_hwnd = 0
        self._measured_size = None
        self._swallow_up_until = 0.0
        self._tid = 0
        self._thread = None
        self._proc = None

    def set_measured_close_size(self, w, h):
        try:
            wi, hi = int(w), int(h)
            if wi > 0 and hi > 0:
                self._measured_size = (wi, hi)
        except Exception:
            pass

    def _ensure_thread(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._hook_loop, daemon=True)
        self._thread.start()

    def activate(self, hwnd):
        h = int(hwnd or 0)
        if not h:
            return
        with self._lock:
            if self._shutdown_evt.is_set():
                return
            self._ensure_thread()
            if self._target_hwnd == h and self._tid:
                return
            self._target_hwnd = h
            self._wake_evt.set()

    def deactivate(self):
        with self._lock:
            self._target_hwnd = 0
            tid = self._tid
        if tid:
            try:
                hook_u32 = ctypes.WinDLL("user32", use_last_error=True)
                hook_u32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                hook_u32.PostThreadMessageW.restype = wintypes.BOOL
                hook_u32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass

    def shutdown(self):
        self._shutdown_evt.set()
        self.deactivate()
        self._wake_evt.set()

    def _hook_loop(self):
        try:
            hook_u32 = ctypes.WinDLL("user32", use_last_error=True)
            hook_dwm = ctypes.WinDLL("dwmapi")
            hook_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

            class MSLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [
                    ("pt", wintypes.POINT),
                    ("mouseData", wintypes.DWORD),
                    ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t),
                ]

            HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
            hook_u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
            hook_u32.SetWindowsHookExW.restype = ctypes.c_void_p
            hook_u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
            hook_u32.UnhookWindowsHookEx.restype = wintypes.BOOL
            hook_u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            hook_u32.CallNextHookEx.restype = ctypes.c_ssize_t
            hook_u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            hook_u32.GetMessageW.restype = ctypes.c_int
            hook_u32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
            hook_u32.PeekMessageW.restype = wintypes.BOOL
            hook_u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            hook_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            hook_u32.GetForegroundWindow.restype = wintypes.HWND
            hook_u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            hook_u32.GetWindowRect.restype = wintypes.BOOL
            hook_u32.GetDpiForWindow.argtypes = [wintypes.HWND]
            hook_u32.GetDpiForWindow.restype = wintypes.UINT
            hook_dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            hook_dwm.DwmGetWindowAttribute.restype = ctypes.c_long
            hook_k32.GetCurrentThreadId.restype = wintypes.DWORD
            hook_k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            hook_k32.GetModuleHandleW.restype = ctypes.c_void_p

            hhook_holder = [None]

            def _mouse_proc(nCode, wParam, lParam):
                try:
                    if nCode >= 0:
                        msg_id = int(wParam)
                        if msg_id == 0x0202:  # WM_LBUTTONUP
                            if time.monotonic() < self._swallow_up_until:
                                self._swallow_up_until = 0.0
                                return 1
                        elif msg_id == 0x0201:  # WM_LBUTTONDOWN
                            target = self._target_hwnd
                            if target and not _translator_hidden_in_bg:
                                fg = hook_u32.GetForegroundWindow()
                                if fg and int(fg) == target:
                                    info = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                                    rc = wintypes.RECT()
                                    hr = hook_dwm.DwmGetWindowAttribute(
                                        wintypes.HWND(target), 9, ctypes.byref(rc), ctypes.sizeof(rc)
                                    )
                                    if hr != 0:
                                        hook_u32.GetWindowRect(wintypes.HWND(target), ctypes.byref(rc))
                                    dpi = hook_u32.GetDpiForWindow(wintypes.HWND(target)) or 96
                                    if _is_point_in_close_button(
                                        info.pt.x,
                                        info.pt.y,
                                        (rc.left, rc.top, rc.right, rc.bottom),
                                        dpi / 96.0,
                                        self._measured_size,
                                    ):
                                        self._swallow_up_until = time.monotonic() + 0.5
                                        logging.info(f"[UIA] Intercepted LiveCaptions Translator close button hwnd={target} -> minimizing to tray")
                                        threading.Thread(
                                            target=_hide_window_to_background, args=(target,), daemon=True
                                        ).start()
                                        return 1
                except Exception:
                    pass
                return hook_u32.CallNextHookEx(hhook_holder[0], nCode, wParam, lParam)

            self._proc = HOOKPROC(_mouse_proc)
            hmod = hook_k32.GetModuleHandleW(None)
            msg = wintypes.MSG()

            while not self._shutdown_evt.is_set():
                self._wake_evt.wait()
                self._wake_evt.clear()
                if self._shutdown_evt.is_set() or not self._target_hwnd:
                    continue

                while hook_u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    pass
                tid = int(hook_k32.GetCurrentThreadId())
                with self._lock:
                    if not self._target_hwnd or self._shutdown_evt.is_set():
                        continue
                    self._tid = tid
                hhook = hook_u32.SetWindowsHookExW(14, self._proc, hmod, 0)  # WH_MOUSE_LL = 14
                if not hhook:
                    logging.warning(f"[UIA] SetWindowsHookExW(WH_MOUSE_LL) failed err={ctypes.get_last_error()}")
                    with self._lock:
                        self._tid = 0
                    continue
                hhook_holder[0] = hhook
                try:
                    if self._target_hwnd and not self._shutdown_evt.is_set():
                        while not self._shutdown_evt.is_set() and self._target_hwnd:
                            ret = hook_u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                            if ret <= 0 or msg.message == 0x0012:
                                break
                            hook_u32.TranslateMessage(ctypes.byref(msg))
                            hook_u32.DispatchMessageW(ctypes.byref(msg))
                finally:
                    with self._lock:
                        self._tid = 0
                    hhook_holder[0] = None
                    hook_u32.UnhookWindowsHookEx(hhook)
        except Exception:
            logging.exception("TranslatorCloseInterceptor hook loop error")


_close_interceptor = TranslatorCloseInterceptor()


class TranslatorPauseTracker:
    """追蹤 LiveCaptions Translator 的 LogOnlyFlag 暫停狀態，避免無聲期重複切換。"""

    def __init__(self, cooldown_sec=0.8):
        self.cooldown_sec = float(cooldown_sec)
        self._state = {}

    def needs_toggle(self, pid, observed_translated_text, want_paused, now_mono):
        text = str(observed_translated_text or "").strip()
        obs_paused = (text == "[Paused]")
        st = self._state.get(pid)
        if st is None:
            st = {"paused": obs_paused, "awaiting_resume": False, "last_toggle": 0.0}
            self._state[pid] = st
        else:
            if text and not obs_paused:
                st["paused"] = False
                st["awaiting_resume"] = False
            elif obs_paused and not st["awaiting_resume"]:
                st["paused"] = True

        if st["paused"] == bool(want_paused):
            return False
        if (now_mono - st["last_toggle"]) < self.cooldown_sec:
            return False
        return True

    def mark_toggled(self, pid, target_paused, now_mono):
        st = self._state.setdefault(pid, {"paused": False, "awaiting_resume": False, "last_toggle": 0.0})
        st["paused"] = bool(target_paused)
        st["awaiting_resume"] = (not bool(target_paused))
        st["last_toggle"] = now_mono

    def clear(self, pid=None):
        if pid is None:
            self._state.clear()
        else:
            self._state.pop(pid, None)


_pause_tracker = TranslatorPauseTracker()


def extract_translated_caption_text(raw_text, is_overlay=False):
    """正規化 LiveCaptionsTranslator / Windows 即時字幕的文字。回傳 (clean_text, is_paused)。"""
    if raw_text is None:
        return "", False
    text = re.sub(r"[\u200b-\u200f\ufeff]", "", str(raw_text))
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "", False
    if re.fullmatch(r"\[[^\]]{1,32}\]", text):
        return "", True
    if is_overlay:
        cleaned_lines = []
        for ln in text.split("\n"):
            ln = re.sub(r"^(?:\[[^\]]{1,32}\]\s*)+", "", ln.strip()).strip()
            if ln:
                cleaned_lines.append(ln)
        text = cleaned_lines[-1] if cleaned_lines else ""
    else:
        text = re.sub(r"^(?:\[[^\]]{1,32}\]\s*)+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text, False


def live_translation_worker(cfg):
    """透過 .NET UIAutomationClient 讀取 LiveCaptionsTranslator / Windows 即時字幕並推播給膠囊。"""
    global _translator_main_hwnd, _translator_hidden_in_bg
    uia_ready = False
    AutomationElement = None
    TreeScope = None
    PropertyCondition = None
    InvokePattern = None
    SelectionItemPattern = None
    ControlType = None
    Process = None
    NetInt32 = None
    NetIntPtr = None

    cached_elem = None
    cached_pid = None
    cached_source = ""
    cached_is_overlay = False
    cached_main_win = None
    cached_main_pid = 0
    active_mode = _normalize_display_mode(cfg.get("display_mode"))
    last_sent_text = ""
    last_err_log_at = 0.0
    last_tray_check_at = 0.0
    last_nav_recover_at = 0.0
    last_idle_proc_scan = 0.0
    measured_hwnd = 0
    pending_lyrics_pause = False

    def check_idle_translator(cur_mode, paused_flag):
        nonlocal last_idle_proc_scan
        h_known = int(_translator_main_hwnd or 0)
        if h_known and user32.IsWindow(h_known):
            sync_tray_and_fold(True, h_known, cur_mode, paused_flag)
            return True, 2.0
        if not _translator_keep_alive and not _translator_tray_state.get("visible"):
            now_m = time.monotonic()
            if (now_m - last_idle_proc_scan) >= 10.0:
                last_idle_proc_scan = now_m
                t_pids, found_hwnd, found_exe = _inspect_running_translator_processes()
                sync_tray_and_fold(bool(t_pids), found_hwnd or _translator_main_hwnd, cur_mode, paused_flag, found_exe)
                return bool(t_pids), 5.0
            return False, 5.0
        t_pids, found_hwnd, found_exe = _inspect_running_translator_processes()
        sync_tray_and_fold(bool(t_pids), found_hwnd or _translator_main_hwnd, cur_mode, paused_flag, found_exe)
        return bool(t_pids), 1.0

    def sync_tray_and_fold(has_translator, main_hwnd, cur_mode, paused_flag, exe_path=""):
        global _translator_main_hwnd, _translator_hidden_in_bg, _translator_keep_alive
        if has_translator:
            _translator_keep_alive = True
        h = int(main_hwnd or _translator_main_hwnd or 0)
        if has_translator and h and user32.IsWindow(h):
            _translator_main_hwnd = h
            if not _translator_hidden_in_bg and user32.IsIconic(wintypes.HWND(h)) and time.monotonic() >= _translator_restore_grace_until:
                if _hide_window_to_background(h):
                    _translator_minimized_hwnds.add(h)
                    logging.info(f"[UIA] Auto-folded minimized LiveCaptions Translator hwnd={h} to tray")
            if _translator_hidden_in_bg or user32.IsIconic(wintypes.HWND(h)):
                _close_interceptor.deactivate()
            else:
                _close_interceptor.activate(h)
        else:
            _close_interceptor.deactivate()
            if not has_translator:
                _translator_main_hwnd = 0
                _translator_hidden_in_bg = False
        _sync_translator_tray(
            visible=bool(has_translator),
            mode=cur_mode,
            paused=bool(paused_flag),
            exe_path=exe_path,
        )

    def measure_close_button(main_win, hwnd):
        nonlocal measured_hwnd
        if main_win is None or not hwnd or hwnd == measured_hwnd or _translator_hidden_in_bg:
            return
        if user32.IsIconic(wintypes.HWND(int(hwnd))):
            return
        try:
            btns = main_win.FindAll(TreeScope.Descendants, PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button))
            if not btns:
                return
            for i in range(btns.Count):
                b = btns[i]
                try:
                    nm = str(b.Current.Name or "").strip().lower()
                    aid = str(b.Current.AutomationId or "").strip().lower()
                    if nm in ("close", "關閉") or "close" in aid:
                        br = b.Current.BoundingRectangle
                        bw = int(round(float(br.Width)))
                        bh = int(round(float(br.Height)))
                        if 20 <= bw <= 80 and 18 <= bh <= 64:
                            _close_interceptor.set_measured_close_size(bw, bh)
                            measured_hwnd = int(hwnd)
                            logging.info(f"[UIA] Measured translator close button size={bw}x{bh} hwnd={hwnd}")
                            return
                except Exception:
                    continue
        except Exception:
            pass

    def ensure_caption_page_active(main_win):
        nonlocal last_nav_recover_at
        if main_win is None or not _translator_hidden_in_bg:
            return
        now = time.monotonic()
        if (now - last_nav_recover_at) < 2.0:
            return
        last_nav_recover_at = now
        try:
            items = main_win.FindAll(TreeScope.Descendants, PropertyCondition(AutomationElement.ClassNameProperty, "NavigationViewItem"))
            if not items or items.Count == 0:
                return
            target_item = items[0]
            for i in range(items.Count):
                it = items[i]
                try:
                    nm = str(it.Current.Name or "").strip().lower()
                    aid = str(it.Current.AutomationId or "").strip().lower()
                    if nm in ("caption", "captions", "home", "字幕", "首頁") or aid in ("captionpage", "homeitem", "captionitem"):
                        target_item = it
                        break
                except Exception:
                    continue
            try:
                sip = target_item.GetCurrentPattern(SelectionItemPattern.Pattern)
                if sip is not None:
                    sip.Select()
                    logging.info("[UIA] Switched hidden LiveCaptions Translator back to Caption page (Select)")
                    return
            except Exception:
                pass
            try:
                ip = target_item.GetCurrentPattern(InvokePattern.Pattern)
                if ip is not None:
                    ip.Invoke()
                    logging.info("[UIA] Switched hidden LiveCaptions Translator back to Caption page (Invoke)")
            except Exception:
                pass
        except Exception as exc:
            log_uia_warning("ensure_caption_page_active failed", exc)

    def log_uia_warning(msg, exc=None):
        nonlocal last_err_log_at
        now = time.monotonic()
        if now - last_err_log_at >= 10.0:
            last_err_log_at = now
            if exc is not None:
                logging.warning(f"[UIA] {msg}: {exc}")
            else:
                logging.warning(f"[UIA] {msg}")

    def ensure_uia():
        nonlocal uia_ready, AutomationElement, TreeScope, PropertyCondition, InvokePattern, SelectionItemPattern, ControlType, Process, NetInt32, NetIntPtr
        if uia_ready:
            return True
        try:
            import clr
            clr.AddReference("UIAutomationClient, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
            clr.AddReference("UIAutomationTypes, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
            from System import Int32 as SysInt32, IntPtr as SysIntPtr
            from System.Windows.Automation import (
                AutomationElement as AE,
                TreeScope as TS,
                PropertyCondition as PC,
                InvokePattern as IP,
                SelectionItemPattern as SIP,
                ControlType as CT,
            )
            from System.Diagnostics import Process as DiagProcess
            AutomationElement = AE
            TreeScope = TS
            PropertyCondition = PC
            InvokePattern = IP
            SelectionItemPattern = SIP
            ControlType = CT
            Process = DiagProcess
            NetInt32 = SysInt32
            NetIntPtr = SysIntPtr
            uia_ready = True
            logging.info("UIAutomationClient loaded for live_translation_worker")
            return True
        except Exception:
            logging.exception("Failed to initialize .NET UIAutomationClient")
            return False

    def list_caption_pids():
        translator_pids = []
        livecaptions_pids = []
        procs = Process.GetProcesses()
        for p in procs:
            try:
                pname = str(p.ProcessName or "").lower()
                if pname.startswith("livecaptionstranslator"):
                    translator_pids.append(int(p.Id))
                elif pname == "livecaptions":
                    livecaptions_pids.append(int(p.Id))
            except Exception:
                pass
            finally:
                try:
                    p.Dispose()
                except Exception:
                    pass
        return translator_pids, livecaptions_pids

    def find_translator_main_window(translator_pids):
        global _translator_main_hwnd
        if not translator_pids:
            _translator_main_hwnd = 0
            return None, 0, 0
        h_known = int(_translator_main_hwnd or 0)
        if h_known and user32.IsWindow(h_known):
            try:
                win = AutomationElement.FromHandle(NetIntPtr(h_known))
                if win is not None:
                    wpid = int(win.Current.ProcessId)
                    if wpid in translator_pids:
                        return win, wpid, h_known
            except Exception:
                pass

        root = AutomationElement.RootElement
        for pid in translator_pids:
            try:
                pid_cond = PropertyCondition(AutomationElement.ProcessIdProperty, NetInt32(int(pid)))
                windows = root.FindAll(TreeScope.Children, pid_cond)
                if not windows:
                    continue
                for i in range(windows.Count):
                    win = windows[i]
                    try:
                        win_name = str(win.Current.Name or "")
                    except Exception:
                        win_name = ""
                    try:
                        win_hwnd = int(win.Current.NativeWindowHandle or 0)
                    except Exception:
                        win_hwnd = 0
                    if "LiveCaptions Translator" in win_name or win.FindFirst(TreeScope.Descendants, PropertyCondition(AutomationElement.AutomationIdProperty, "LogOnlyButton")) is not None:
                        if win_hwnd:
                            _translator_main_hwnd = win_hwnd
                        return win, pid, win_hwnd
            except Exception:
                continue
        return None, 0, 0

    def sync_translator_pause(main_win, pid, want_paused):
        if main_win is None or not pid:
            return
        try:
            t_elem = main_win.FindFirst(TreeScope.Descendants, PropertyCondition(AutomationElement.AutomationIdProperty, "TranslatedCaption"))
            obs_text = str(t_elem.Current.Name or "") if t_elem is not None else ""
            now_m = time.monotonic()
            if not _pause_tracker.needs_toggle(pid, obs_text, want_paused, now_m):
                return
            btn = main_win.FindFirst(TreeScope.Descendants, PropertyCondition(AutomationElement.AutomationIdProperty, "LogOnlyButton"))
            if btn is None:
                return
            pat = btn.GetCurrentPattern(InvokePattern.Pattern)
            if pat is not None:
                pat.Invoke()
                _pause_tracker.mark_toggled(pid, want_paused, now_m)
                logging.info(f"[UIA] Synced LiveCaptions Translator pause -> want_paused={want_paused}")
        except Exception as exc:
            log_uia_warning("sync_translator_pause failed", exc)

    def search_pids_for_aid(pids, aid, prefer_name="", prefer_class="", fallback_label="Overlay Window", is_live_captions=False):
        if not pids:
            return None, None, "", False, 0, None
        root = AutomationElement.RootElement
        aid_cond = PropertyCondition(AutomationElement.AutomationIdProperty, aid)
        fallback = None

        if not is_live_captions and _translator_main_hwnd and user32.IsWindow(int(_translator_main_hwnd)):
            try:
                win = AutomationElement.FromHandle(NetIntPtr(int(_translator_main_hwnd)))
                if win is not None and int(win.Current.ProcessId) in pids:
                    elem = win.FindFirst(TreeScope.Descendants, aid_cond)
                    if elem is not None:
                        return elem, int(win.Current.ProcessId), prefer_name or "LiveCaptions Translator", False, int(_translator_main_hwnd), win
            except Exception:
                pass

        for pid in pids:
            try:
                pid_cond = PropertyCondition(AutomationElement.ProcessIdProperty, NetInt32(int(pid)))
                windows = root.FindAll(TreeScope.Children, pid_cond)
                if not windows:
                    continue
                for i in range(windows.Count):
                    win = windows[i]
                    try:
                        win_name = str(win.Current.Name or "")
                    except Exception:
                        win_name = ""
                    try:
                        win_cls = str(win.Current.ClassName or "")
                    except Exception:
                        win_cls = ""
                    try:
                        win_hwnd = int(win.Current.NativeWindowHandle or 0)
                    except Exception:
                        win_hwnd = 0
                    elem = win.FindFirst(TreeScope.Descendants, aid_cond)
                    if elem is None:
                        continue
                    if is_live_captions:
                        if prefer_class and win_cls == prefer_class:
                            return elem, pid, "Windows 即時字幕", True, win_hwnd, win
                        if fallback is None:
                            fallback = (elem, pid, "Windows 即時字幕", True, win_hwnd, win)
                    else:
                        if prefer_name and prefer_name in win_name:
                            return elem, pid, prefer_name, False, win_hwnd, win
                        if fallback is None:
                            fallback = (elem, pid, win_name or fallback_label, True, win_hwnd, win)
            except Exception as exc:
                log_uia_warning(f"search_pids_for_aid({aid}) failed", exc)
                continue

        if fallback is not None:
            return fallback
        return None, None, "", False, 0, None

    def find_target_element(target_mode):
        translator_pids, livecaptions_pids = list_caption_pids()
        has_translator = bool(translator_pids)
        has_livecaptions = bool(livecaptions_pids)
        main_win, main_pid, main_hwnd = find_translator_main_window(translator_pids)

        if target_mode == "translation":
            elem, pid, src, is_ov, hwnd, win_obj = search_pids_for_aid(
                translator_pids,
                "TranslatedCaption",
                prefer_name="LiveCaptions Translator",
                fallback_label="Overlay Window",
            )
            return elem, pid, src, is_ov, hwnd, win_obj, main_win, main_pid, main_hwnd, has_translator, has_livecaptions

        if target_mode == "original":
            found = search_pids_for_aid(
                translator_pids,
                "OriginalCaption",
                prefer_name="LiveCaptions Translator",
                fallback_label="Overlay Window",
            )
            if found[0] is not None:
                return (*found, main_win, main_pid, main_hwnd, has_translator, has_livecaptions)
            found_lc = search_pids_for_aid(
                livecaptions_pids,
                "CaptionsTextBlock",
                prefer_class="LiveCaptionsDesktopWindow",
                is_live_captions=True,
            )
            return (*found_lc, main_win, main_pid, main_hwnd, has_translator, has_livecaptions)

        return None, None, "", False, 0, None, main_win, main_pid, main_hwnd, has_translator, has_livecaptions

    def publish_status(connected, source=""):
        changed = (_translation_state.get("connected") != connected or _translation_state.get("source") != source)
        _translation_state["connected"] = connected
        _translation_state["source"] = source
        if not connected:
            _translation_state["text"] = ""
            _translation_state["paused"] = False
        if changed:
            broadcast_ws_threadsafe(_translation_status_payload(cfg))

    while audio_state.get("running", False):
        mode = _normalize_display_mode(cfg.get("display_mode"))
        engine = _normalize_caption_engine(cfg.get("caption_engine"))
        _translation_state["mode"] = mode
        _translation_state["engine"] = engine
        _translation_state["enabled"] = (mode != "lyrics")

        if mode != active_mode:
            cached_elem = None
            cached_pid = None
            cached_source = ""
            cached_is_overlay = False
            cached_main_win = None
            cached_main_pid = 0
            last_sent_text = ""
            pending_lyrics_pause = (mode == "lyrics" and engine == "windows")
            active_mode = mode
            if engine == "windows":
                publish_status(False, "")

        if engine != "windows":
            cached_elem = None
            cached_pid = None
            cached_source = ""
            cached_is_overlay = False
            cached_main_win = None
            cached_main_pid = 0
            last_sent_text = ""
            pending_lyrics_pause = False
            _stop_auto_launched_translator()
            _, wait_sec = check_idle_translator(mode, True)
            _translation_wake.wait(timeout=wait_sec)
            _translation_wake.clear()
            continue

        if mode == "lyrics":
            cached_elem = None
            cached_pid = None
            cached_source = ""
            cached_is_overlay = False
            last_sent_text = ""
            if pending_lyrics_pause and (_webview_ready.is_set() and (uia_ready or ensure_uia())):
                try:
                    t_pids, _ = list_caption_pids()
                    mw, mp, mh = find_translator_main_window(t_pids)
                    if mw is not None:
                        sync_translator_pause(mw, mp, want_paused=True)
                        pending_lyrics_pause = False
                except Exception:
                    pass
            has_tr, wait_sec = check_idle_translator("lyrics", True)
            if not has_tr and _translator_keep_alive and bool(cfg.get("auto_launch_translator", True)):
                if _ensure_livecaptions_translator_running(cfg, bypass_cooldown=True):
                    pending_lyrics_pause = True
                    sync_tray_and_fold(True, _translator_main_hwnd, "lyrics", True, "")
                else:
                    sync_tray_and_fold(False, 0, "lyrics", True, "")
            if _translation_state.get("connected") or _translation_state.get("source"):
                publish_status(False, "")
            _translation_wake.wait(timeout=wait_sec)
            _translation_wake.clear()
            continue

        if not uia_ready and not _webview_ready.is_set():
            _webview_ready.wait(timeout=0.5)
            continue

        if not ensure_uia():
            publish_status(False, "")
            _translation_wake.wait(timeout=2.0)
            _translation_wake.clear()
            continue

        if cached_elem is None:
            cached_win_hwnd = 0
            has_translator = False
            has_livecaptions = False
            main_hwnd = 0
            try:
                (
                    cached_elem, cached_pid, cached_source, cached_is_overlay, cached_win_hwnd,
                    _, cached_main_win, cached_main_pid, main_hwnd, has_translator, has_livecaptions,
                ) = find_target_element(mode)
            except Exception as exc:
                log_uia_warning("find_target_element error", exc)
                cached_elem = None

            if main_hwnd:
                _translator_main_hwnd = main_hwnd

            sync_tray_and_fold(has_translator, main_hwnd or _translator_main_hwnd, mode, (mode == "original"))
            if cached_main_win is not None and (main_hwnd or _translator_main_hwnd):
                measure_close_button(cached_main_win, main_hwnd or _translator_main_hwnd)

            if cached_elem is None:
                if has_translator and cached_main_win is not None and _translator_hidden_in_bg:
                    ensure_caption_page_active(cached_main_win)
                if not has_translator and (_translator_keep_alive or mode == "translation" or not has_livecaptions):
                    if _ensure_livecaptions_translator_running(cfg, bypass_cooldown=_translator_keep_alive):
                        _translation_wake.wait(timeout=1.0)
                        _translation_wake.clear()
                        continue
                if not (_launched_translator_proc is not None and _launched_translator_proc.poll() is None):
                    publish_status(False, "")
                _translation_wake.wait(timeout=1.0)
                _translation_wake.clear()
                continue

            if main_hwnd and cached_main_pid == _launched_translator_pid and not _translator_hidden_in_bg and time.monotonic() < _translator_auto_hide_until:
                if _hide_window_to_background(main_hwnd):
                    _translator_minimized_hwnds.add(main_hwnd)
                    logging.info(f"[UIA] Hidden auto-launched LiveCaptions Translator hwnd={main_hwnd}")

            if cached_main_win is not None and cached_main_pid:
                sync_translator_pause(cached_main_win, cached_main_pid, want_paused=(mode == "original"))

            last_sent_text = ""
            logging.info(f"[UIA] Connected ({mode}) -> source={cached_source!r} pid={cached_pid}")
            publish_status(True, cached_source)

        if _translator_main_hwnd and cached_main_pid == _launched_translator_pid and not _translator_hidden_in_bg and time.monotonic() < _translator_auto_hide_until:
            _hide_window_to_background(_translator_main_hwnd)

        if cached_main_win is not None and cached_main_pid:
            sync_translator_pause(cached_main_win, cached_main_pid, want_paused=(mode == "original"))

        try:
            raw_name = cached_elem.Current.Name
            clean_text, is_paused = extract_translated_caption_text(raw_name, cached_is_overlay)
            _translation_state["paused"] = is_paused
            now_poll = time.monotonic()
            if (now_poll - last_tray_check_at) >= 0.8 or bool(_translator_tray_state.get("visible")) != bool(cached_main_pid or _translator_main_hwnd):
                last_tray_check_at = now_poll
                h_cur = int(_translator_main_hwnd or 0)
                if h_cur and user32.IsWindow(h_cur):
                    sync_tray_and_fold(True, h_cur, mode, (mode == "original") or bool(is_paused))
                    if cached_main_win is not None:
                        measure_close_button(cached_main_win, h_cur)
                else:
                    t_pids, found_hwnd, found_exe = _inspect_running_translator_processes()
                    sync_tray_and_fold(bool(t_pids), found_hwnd, mode, (mode == "original") or bool(is_paused), found_exe)
            if clean_text and clean_text != last_sent_text:
                last_sent_text = clean_text
                _translation_state["text"] = clean_text
                broadcast_ws_threadsafe({
                    "cmd": "live_translation",
                    "mode": mode,
                    "text": clean_text,
                    "connected": True,
                    "source": cached_source,
                })
            time.sleep(0.10)
        except Exception as exc:
            log_uia_warning("UIA poll lost target element", exc)
            cached_elem = None
            cached_pid = None
            cached_source = ""
            cached_is_overlay = False
            cached_main_win = None
            cached_main_pid = 0
            last_sent_text = ""
            t_pids, found_hwnd, found_exe = _inspect_running_translator_processes()
            sync_tray_and_fold(bool(t_pids), found_hwnd, mode, (mode == "original"), found_exe)
            publish_status(False, "")
            _translation_wake.wait(timeout=0.5)
            _translation_wake.clear()


# 3. WebSockets 通訊中樞 (8974)
_perf_state = {"n": 0}


def wnp_server_worker(window, cfg):
    import asyncio
    try:
        import websockets
    except Exception:
        logging.exception("websockets import failed")
        return

    async def broadcast(msg_str):
        for ws in list(active_sockets):
            try:
                await ws.send(msg_str)
            except Exception:
                active_sockets.discard(ws)

    async def handler(websocket):
        global _latest_lyrics_status
        active_sockets.add(websocket)
        try:
            async for msg in websocket:
                if isinstance(msg, str) and msg.startswith('{'):
                    try:
                        data = json.loads(msg)
                        cmd = data.get("cmd")
                        if cmd == "hello":
                            role = data.get("role")
                            if role == "display":
                                display_sockets.add(websocket)
                                audio_state["force_media_resync"] = True
                                logging.info("display page registered for audio stream")
                            elif role == "whisper":
                                whisper_sockets.add(websocket)
                                await websocket.send(json.dumps({
                                    "cmd": "whisper_control",
                                    "mode": _normalize_display_mode(cfg.get("display_mode")),
                                }))
                                logging.info("whisper sidecar registered")
                        elif cmd == "set_standby_os":
                            # Hide/show via Win32 ShowWindow on UI thread; never mutate Form.Opacity
                            # (WinForms UpdateStyles resets WS_EX_TOOLWINDOW and recreates the taskbar icon).
                            want_hidden = bool(data.get("standby"))
                            if _main_form is not None and want_hidden != _standby_os_hidden:
                                from System import Action
                                _main_form.BeginInvoke(Action(lambda w=want_hidden: _apply_standby_os_on_ui(w, cfg, "standby-wake" if not w else "standby-hide")))
                        elif cmd == "lyrics_status":
                            # Keep the latest status so a settings window opened mid-song
                            # can render the current source/offset without waiting for another track event.
                            _latest_lyrics_status = data.get("status", {}) if isinstance(data.get("status", {}), dict) else {}
                            payload = json.dumps({"cmd": "lyrics_status", "status": _latest_lyrics_status}, ensure_ascii=False)
                            await broadcast(payload)
                        elif cmd == "adjust_lyrics_offset":
                            payload = json.dumps({"cmd": "set_lyrics_offset", "delta": float(data.get("delta", 0.0)),
                                                  "value": data.get("value")}, ensure_ascii=False)
                            await broadcast(payload)
                        elif cmd == "select_lyrics_candidate":
                            payload = json.dumps({"cmd": "select_lyrics_candidate", "index": int(data.get("index", -1))})
                            await broadcast(payload)
                        elif cmd == "search_lyrics":
                            payload = json.dumps({"cmd": "search_lyrics", "title": str(data.get("title", ""))[:200],
                                                  "artist": str(data.get("artist", ""))[:200]})
                            await broadcast(payload)
                        elif cmd == "perf":
                            # 每 2s 一筆太吵：有慢幀時立即記錄，否則每 30s 記一筆
                            _perf_state["n"] += 1
                            if data.get("slow34", 0) > 0 or _perf_state["n"] % 15 == 1:
                                logging.info(f"[perf] {data}")
                        elif cmd == "open_settings_window":
                            open_settings_process()
                        elif cmd == "get_config":
                            await websocket.send(json.dumps({"cmd": "config", "config": cfg}))
                            await websocket.send(json.dumps(system_state()))
                            await websocket.send(json.dumps(_translation_status_payload(cfg), ensure_ascii=False))
                            if _latest_lyrics_status:
                                await websocket.send(json.dumps({"cmd": "lyrics_status", "status": _latest_lyrics_status}, ensure_ascii=False))
                            if websocket not in display_sockets:
                                if _main_form is not None:
                                    from System import Action
                                    _main_form.BeginInvoke(Action(lambda: _apply_standby_os_on_ui(False, cfg, "settings-wake")))
                                await broadcast(json.dumps({"cmd": "wake_capsule"}))
                        elif cmd == "get_translation_status":
                            await websocket.send(json.dumps(_translation_status_payload(cfg), ensure_ascii=False))
                        elif cmd == "set_display_mode":
                            _apply_display_mode(cfg, data.get("mode"))
                            _sync_whisper_worker(cfg)
                            await broadcast(json.dumps(_display_mode_payload(cfg), ensure_ascii=False))
                        elif cmd == "set_translation_mode":
                            _apply_display_mode(cfg, "translation" if data.get("enabled") else "lyrics")
                            _sync_whisper_worker(cfg)
                            await broadcast(json.dumps(_display_mode_payload(cfg), ensure_ascii=False))
                        elif cmd == "set_caption_engine":
                            new_engine = _normalize_caption_engine(data.get("engine"))
                            if new_engine != _normalize_caption_engine(cfg.get("caption_engine")):
                                cfg["caption_engine"] = new_engine
                                _translation_state["engine"] = new_engine
                                _translation_state["connected"] = False
                                _translation_state["loading"] = False
                                _translation_state["device"] = ""
                                _translation_state["lang"] = ""
                                _translation_state["lang_label"] = ""
                                _translation_state["source"] = ""
                                _translation_state["text"] = ""
                                save_config(cfg)
                                _translation_wake.set()
                            _sync_whisper_worker(cfg)
                            await broadcast(json.dumps(_display_mode_payload(cfg), ensure_ascii=False))
                            await broadcast(json.dumps(_translation_status_payload(cfg), ensure_ascii=False))
                        elif cmd == "set_whisper_model":
                            new_model = _normalize_whisper_model(data.get("model"))
                            cfg["whisper_model"] = new_model
                            _translation_state["model"] = new_model
                            save_config(cfg)
                            _sync_whisper_worker(cfg)
                            await broadcast(json.dumps(_translation_status_payload(cfg), ensure_ascii=False))
                        elif cmd == "set_translator_auto":
                            if "auto_launch_translator" in data:
                                cfg["auto_launch_translator"] = bool(data.get("auto_launch_translator"))
                            if "livecaptions_translator_path" in data:
                                cfg["livecaptions_translator_path"] = str(data.get("livecaptions_translator_path") or "").strip()
                            save_config(cfg)
                            _translation_wake.set()
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}, ensure_ascii=False))
                        elif cmd == "toggle_translator_window":
                            threading.Thread(target=_toggle_translator_window_visibility, args=(cfg,), daemon=True).start()
                        elif cmd == "whisper_status":
                            if _normalize_caption_engine(cfg.get("caption_engine")) == "whisper":
                                dev = str(data.get("device") or "")
                                mdl = _normalize_whisper_model(data.get("model") or cfg.get("whisper_model"))
                                _translation_state["connected"] = bool(data.get("connected", False))
                                _translation_state["loading"] = bool(data.get("loading", False))
                                _translation_state["device"] = dev
                                _translation_state["lang"] = str(data.get("lang") or "")
                                _translation_state["lang_label"] = str(data.get("lang_label") or "")
                                _translation_state["source"] = f"本機 Whisper ({mdl}" + (f"・{dev.upper()}" if dev else "") + ")"
                                await broadcast(json.dumps(_translation_status_payload(cfg), ensure_ascii=False))
                        elif cmd == "whisper_caption":
                            cur_mode = _normalize_display_mode(cfg.get("display_mode"))
                            if _normalize_caption_engine(cfg.get("caption_engine")) == "whisper" and data.get("mode") == cur_mode:
                                txt = str(data.get("text") or "").strip()
                                if txt:
                                    _translation_state["connected"] = True
                                    _translation_state["loading"] = False
                                    _translation_state["text"] = txt
                                    if data.get("lang"):
                                        _translation_state["lang"] = str(data.get("lang"))
                                    if data.get("lang_label"):
                                        _translation_state["lang_label"] = str(data.get("lang_label"))
                                    await broadcast(json.dumps({
                                        "cmd": "live_translation",
                                        "mode": cur_mode,
                                        "engine": "whisper",
                                        "text": txt,
                                        "connected": True,
                                        "source": str(_translation_state.get("source", "")),
                                        "lang": str(_translation_state.get("lang", "")),
                                        "lang_label": str(_translation_state.get("lang_label", "")),
                                    }, ensure_ascii=False))
                        elif cmd == "get_system":
                            await websocket.send(json.dumps(system_state()))
                        elif cmd == "set_autostart":
                            loop = asyncio.get_running_loop()
                            await loop.run_in_executor(None, set_autostart, bool(data.get("value")))
                            await websocket.send(json.dumps(system_state()))
                        elif cmd == "set_shortcut":
                            loop = asyncio.get_running_loop()
                            fn = create_desktop_shortcut if data.get("value") else remove_desktop_shortcut
                            await loop.run_in_executor(None, fn)
                            cfg["shortcut_auto_done"] = True   # 使用者自己動過，就不再自動建立
                            save_config(cfg)
                            await websocket.send(json.dumps(system_state()))
                        elif cmd == "set_style":
                            cfg["style"] = data.get("style", 2)
                            save_config(cfg)
                            await broadcast(json.dumps({"cmd": "set_style", "style": cfg["style"]}))
                        elif cmd == "set_text_color":
                            cfg["text_color"] = data.get("color", "white")
                            save_config(cfg)
                            await broadcast(json.dumps({"cmd": "set_text_color", "color": cfg["text_color"]}))
                        elif cmd == "set_gain":
                            cfg["audio_gain"] = data.get("gain", 2.2)
                            save_config(cfg)
                            await broadcast(json.dumps({"cmd": "set_gain", "gain": cfg["audio_gain"]}))
                        elif cmd == "set_width":
                            new_w = max(400, min(800, int(data.get("width", 640))))
                            cfg["width"] = new_w
                            save_config(cfg)
                            try:
                                if _main_hwnd:
                                    apply_window_size(_main_hwnd, cfg)
                                    place_window(_main_hwnd, cfg)
                            except Exception:
                                logging.exception("Failed to resize window on set_width")
                        elif cmd == "get_monitors":
                            mons = list_monitors()
                            m_list = [
                                {
                                    "index": i,
                                    "label": f"@{i+1} {'主顯示器' if m['primary'] else '副顯示器'} ({m['mon'][2]-m['mon'][0]}×{m['mon'][3]-m['mon'][1]})"
                                }
                                for i, m in enumerate(mons)
                            ]
                            await websocket.send(json.dumps({"cmd": "monitors", "monitors": m_list}))
                        elif cmd == "set_place":
                            for k in ("anchor", "monitor", "x", "y"):
                                if k in data:
                                    cfg[k] = data[k]
                            if "x" in data or "y" in data:
                                cfg["anchor"] = "custom"
                            if _main_hwnd:
                                place_window(_main_hwnd, cfg)
                            if cfg.get("position_saved", False):
                                save_config(cfg)
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}))
                        elif cmd == "read_current_position":
                            if _main_hwnd:
                                rc = wintypes.RECT()
                                if user32.GetWindowRect(_main_hwnd, ctypes.byref(rc)):
                                    cfg["x"], cfg["y"] = int(rc.left), int(rc.top)
                            await websocket.send(json.dumps({
                                "cmd": "position_updated",
                                "x": cfg.get("x"),
                                "y": cfg.get("y"),
                                "anchor": cfg.get("anchor", "custom"),
                                "position_saved": bool(cfg.get("position_saved", False)),
                                "default_x": cfg.get("default_x"),
                                "default_y": cfg.get("default_y"),
                                "locked": bool(cfg.get("locked", False)),
                                "click_through": bool(cfg.get("click_through", False)),
                            }))
                        elif cmd == "save_default_position":
                            x_val = data.get("x")
                            y_val = data.get("y")
                            if (x_val is None or y_val is None) and _main_hwnd:
                                rc = wintypes.RECT()
                                if user32.GetWindowRect(_main_hwnd, ctypes.byref(rc)):
                                    x_val, y_val = int(rc.left), int(rc.top)
                            if x_val is not None and y_val is not None:
                                cfg["x"] = int(x_val)
                                cfg["y"] = int(y_val)
                                cfg["default_x"] = int(x_val)
                                cfg["default_y"] = int(y_val)
                            cfg["anchor"] = "custom"
                            cfg["position_saved"] = True
                            cfg["locked"] = True
                            cfg["click_through"] = True
                            save_config(cfg)
                            if _main_hwnd:
                                place_window(_main_hwnd, cfg)
                                apply_behavior(_main_hwnd, cfg)
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}))
                        elif cmd == "unlock_position":
                            cfg["locked"] = False
                            cfg["click_through"] = False
                            if _main_hwnd:
                                apply_behavior(_main_hwnd, cfg)
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}))
                        elif cmd == "set_flag":
                            k = data.get("key")
                            if k in ("topmost", "locked", "click_through", "snap"):
                                cfg[k] = bool(data.get("value"))
                                save_config(cfg)
                                if _main_hwnd:
                                    apply_behavior(_main_hwnd, cfg)
                                    place_window(_main_hwnd, cfg)
                                await broadcast(json.dumps({"cmd": "config", "config": cfg}))
                        elif cmd == "reset_position":
                            cfg["position_saved"] = False
                            cfg["anchor"] = "center"
                            cfg["locked"] = False
                            cfg["click_through"] = False
                            if _main_hwnd:
                                apply_behavior(_main_hwnd, cfg, allow_click_through=_webview_loaded)
                                place_window(_main_hwnd, cfg)
                            if _standby_os_hidden and _main_form is not None:
                                from System import Action
                                _main_form.BeginInvoke(Action(lambda: _apply_standby_os_on_ui(False, cfg, "reset-wake")))
                                await broadcast(json.dumps({"cmd": "wake_capsule"}))
                            save_config(cfg)
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}))
                        elif cmd == "save_settings":
                            incoming = data.get("settings", {})
                            if isinstance(incoming, dict):
                                cfg.update(incoming)
                                if cfg.get("position_saved", False):
                                    if cfg.get("x") is not None and cfg.get("y") is not None:
                                        cfg["default_x"] = int(cfg["x"])
                                        cfg["default_y"] = int(cfg["y"])
                            _apply_display_mode(cfg, cfg.get("display_mode") or ("translation" if cfg.get("translation_mode") else "lyrics"), save=False)
                            cfg["caption_engine"] = _normalize_caption_engine(cfg.get("caption_engine"))
                            cfg["whisper_model"] = _normalize_whisper_model(cfg.get("whisper_model"))
                            save_config(cfg)
                            _sync_whisper_worker(cfg)
                            if _main_hwnd:
                                apply_behavior(_main_hwnd, cfg)
                                place_window(_main_hwnd, cfg)
                            await broadcast(json.dumps({"cmd": "config", "config": cfg}, ensure_ascii=False))
                            await broadcast(json.dumps(_display_mode_payload(cfg), ensure_ascii=False))
                            if data.get("close_after"):
                                threading.Timer(0.15, _close_existing_settings_window).start()
                        elif cmd == "close_settings_window":
                            _close_existing_settings_window()
                        elif cmd == "exit_app":
                            audio_state["running"] = False
                            _stop_whisper_worker()
                            _close_interceptor.shutdown()
                            _stop_auto_launched_translator()
                            _translation_wake.set()
                            stop_raw_input_wheel_worker()
                            _dispose_tray_icons()
                            try:
                                window.destroy()
                            except Exception:
                                pass
                            os._exit(0)
                    except Exception:
                        logging.exception("ws message handle error")
                else:
                    # WebNowPlaying uses the legacy KEY:VALUE text protocol.
                    # Forward raw metadata only to registered display clients.
                    for display_ws in list(display_sockets):
                        try:
                            await display_ws.send(msg)
                        except Exception:
                            display_sockets.discard(display_ws)
        except Exception:
            pass
        finally:
            active_sockets.discard(websocket)
            display_sockets.discard(websocket)
            whisper_sockets.discard(websocket)

    async def run_server():
        global _ws_loop
        _ws_loop = asyncio.get_running_loop()
        while audio_state["running"]:
            try:
                async with websockets.serve(handler, '127.0.0.1', 8974):
                    logging.info("WebSocket server active on ws://127.0.0.1:8974")
                    while audio_state["running"]:
                        await asyncio.sleep(1.0)
            except OSError as e:
                logging.warning(f"websockets.serve waiting for port 8974 to free: {e}")
                await asyncio.sleep(1.0)
            except Exception:
                logging.exception("websockets.serve error")
                await asyncio.sleep(1.0)

    try:
        asyncio.run(run_server())
    except Exception:
        logging.exception("wnp_server_worker asyncio.run failed")

# 4. 註冊 Windows 原生系統匣常駐圖示 (必須在 WinForms UI 執行緒執行)
def _build_translator_tray_tooltip(mode, paused=False):
    """組合翻譯器系統匣圖示的提示文字（WinForms 上限 63 字元）。"""
    m = str(mode or "lyrics").strip().lower()
    if bool(paused) or m in ("lyrics", "original"):
        tip = "LiveCaptions Translator（背景已暫停）"
    elif m == "translation":
        tip = "LiveCaptions Translator（背景翻譯中）"
    else:
        tip = "LiveCaptions Translator（執行中）"
    return tip[:63]


def _sync_translator_tray(visible, mode="lyrics", paused=False, exe_path=""):
    """依翻譯器真實存活與暫停狀態同步更新獨立系統匣圖示（安全派送至 WinForms UI 執行緒）。"""
    vis = bool(visible)
    tip = _build_translator_tray_tooltip(mode, paused)
    ep = str(exe_path or "").strip()

    form = _main_form
    tray = _translator_tray_icon
    if form is None or tray is None:
        return

    need_icon = bool(vis and ep and ep != _translator_tray_state.get("icon_path") and os.path.isfile(ep))
    if (
        _translator_tray_state.get("visible") == vis
        and _translator_tray_state.get("tooltip") == tip
        and not need_icon
    ):
        return

    try:
        from System import Action

        def _apply_tray():
            global _translator_tray_icon
            t = _translator_tray_icon
            if t is None:
                return
            try:
                if need_icon:
                    import System.Drawing as Drawing
                    t.Icon = Drawing.Icon.ExtractAssociatedIcon(ep)
                    _translator_tray_state["icon_path"] = ep
            except Exception:
                logging.debug("translator tray ExtractAssociatedIcon update failed", exc_info=True)
            try:
                t.Text = tip
                t.Visible = vis
                _translator_tray_state["visible"] = vis
                _translator_tray_state["tooltip"] = tip
            except Exception:
                logging.debug("_sync_translator_tray UI update failed", exc_info=True)

        form.BeginInvoke(Action(_apply_tray))
    except Exception:
        logging.debug("_sync_translator_tray BeginInvoke failed", exc_info=True)


def _dispose_tray_icons():
    """程式結束時安全隱藏並釋放所有系統匣 NotifyIcon 資源。"""
    for icon in (_tray_icon, _translator_tray_icon):
        try:
            if icon:
                icon.Visible = False
                icon.Dispose()
        except Exception:
            pass


def setup_system_tray(window, cfg, hwnd):
    global _tray_icon, _translator_tray_icon, _translator_tray_menu
    try:
        import System.Windows.Forms as WinForms
        import System.Drawing as Drawing

        tray = WinForms.NotifyIcon()
        icon_set = False
        if ICON_PATH:
            try:
                # 依系統小圖示尺寸 (150% DPI = 24px) 從多尺寸 .ico 取最合適的一張，邊緣才不會糊
                tray.Icon = Drawing.Icon(ICON_PATH, WinForms.SystemInformation.SmallIconSize)
                icon_set = True
            except Exception:
                logging.exception("tray icon from app.ico failed")
        if not icon_set:
            try:
                tray.Icon = Drawing.Icon.ExtractAssociatedIcon(sys.executable)
            except Exception:
                tray.Icon = Drawing.SystemIcons.Application

        tray.Text = f"{APP_DISPLAY_NAME} v{APP_VERSION}"
        tray.Visible = True

        menu = WinForms.ContextMenuStrip()

        item_settings = menu.Items.Add("⚙️ 開啟外觀控制中心")
        item_settings.Click += lambda s, e: open_settings_process()

        item_mode_lyrics = WinForms.ToolStripMenuItem("🎵 歌詞模式（聽歌・暫停翻譯）")
        item_mode_orig = WinForms.ToolStripMenuItem("📝 原文字幕模式（即時原文・暫停翻譯）")
        item_mode_trans = WinForms.ToolStripMenuItem("🌐 譯文字幕模式（僅譯文・自動翻譯）")
        for itm in (item_mode_lyrics, item_mode_orig, item_mode_trans):
            itm.CheckOnClick = False
            menu.Items.Add(itm)

        def _set_mode_from_tray(target_mode):
            norm_mode = _apply_display_mode(cfg, target_mode)
            _sync_whisper_worker(cfg)
            broadcast_ws_threadsafe(_display_mode_payload(cfg))
            logging.info(f"display_mode switched from tray -> {norm_mode}")

        item_mode_lyrics.Click += lambda s, e: _set_mode_from_tray("lyrics")
        item_mode_orig.Click += lambda s, e: _set_mode_from_tray("original")
        item_mode_trans.Click += lambda s, e: _set_mode_from_tray("translation")

        item_engine_whisper = WinForms.ToolStripMenuItem("⚡ 使用本機 Whisper（自動語言）")
        item_engine_whisper.CheckOnClick = False
        def _toggle_whisper_from_tray(s, e):
            cur_eng = _normalize_caption_engine(cfg.get("caption_engine"))
            new_eng = "windows" if cur_eng == "whisper" else "whisper"
            cfg["caption_engine"] = new_eng
            _translation_state["engine"] = new_eng
            _translation_state["connected"] = False
            _translation_state["loading"] = False
            _translation_state["device"] = ""
            _translation_state["lang"] = ""
            _translation_state["lang_label"] = ""
            _translation_state["source"] = ""
            _translation_state["text"] = ""
            save_config(cfg)
            _translation_wake.set()
            _sync_whisper_worker(cfg)
            broadcast_ws_threadsafe(_display_mode_payload(cfg))
            broadcast_ws_threadsafe(_translation_status_payload(cfg))
            logging.info(f"caption_engine toggled from tray -> {new_eng}")
        item_engine_whisper.Click += _toggle_whisper_from_tray
        menu.Items.Add(item_engine_whisper)

        item_translator_vis = WinForms.ToolStripMenuItem("🪟 顯示 / 隱藏翻譯器視窗")
        item_translator_vis.Click += lambda s, e: threading.Thread(target=_toggle_translator_window_visibility, args=(cfg,), daemon=True).start()
        menu.Items.Add(item_translator_vis)

        item_reset = menu.Items.Add("🎯 解鎖並移至畫面中央")
        def on_reset_click(s, e):
            cfg["position_saved"] = False
            cfg["anchor"] = "center"
            cfg["locked"] = False
            cfg["click_through"] = False
            if _main_hwnd:
                apply_behavior(_main_hwnd, cfg, allow_click_through=_webview_loaded)
                place_window(_main_hwnd, cfg)
            if _standby_os_hidden and _main_form is not None:
                from System import Action
                _main_form.BeginInvoke(Action(lambda: _apply_standby_os_on_ui(False, cfg, "reset-wake")))
                broadcast_ws_threadsafe({"cmd": "wake_capsule"})
            save_config(cfg)
            broadcast_ws_threadsafe({"cmd": "config", "config": cfg})
        item_reset.Click += on_reset_click

        item_ct = menu.Items.Add("🖱️ 切換點擊穿透")
        def on_ct_click(s, e):
            cfg["click_through"] = not cfg.get("click_through", False)
            save_config(cfg)
            if _main_hwnd:
                apply_behavior(_main_hwnd, cfg)
            broadcast_ws_threadsafe({"cmd": "config", "config": cfg})
            logging.info(f"click_through toggled from tray -> {cfg['click_through']}")
        item_ct.Click += on_ct_click

        menu.Items.Add(WinForms.ToolStripSeparator())

        # v1.1.1：開機自動啟動 (可勾選) 與桌面捷徑
        item_auto = WinForms.ToolStripMenuItem("🚀 開機自動啟動")
        item_auto.CheckOnClick = False
        def on_auto_click(s, e):
            threading.Thread(target=lambda: set_autostart(not is_autostart_enabled()), daemon=True).start()
        item_auto.Click += on_auto_click
        menu.Items.Add(item_auto)

        item_lnk = WinForms.ToolStripMenuItem("🖥️ 建立桌面捷徑")
        def on_lnk_click(s, e):
            threading.Thread(target=create_desktop_shortcut, daemon=True).start()
        item_lnk.Click += on_lnk_click
        menu.Items.Add(item_lnk)

        def on_menu_opening(s, e):
            try:
                cur_mode = _normalize_display_mode(cfg.get("display_mode"))
                item_mode_lyrics.Checked = (cur_mode == "lyrics")
                item_mode_orig.Checked = (cur_mode == "original")
                item_mode_trans.Checked = (cur_mode == "translation")
                item_engine_whisper.Checked = (_normalize_caption_engine(cfg.get("caption_engine")) == "whisper")
                h_tr = int(_translator_main_hwnd or 0)
                if h_tr and user32.IsWindow(h_tr):
                    is_bg = _translator_hidden_in_bg or bool(user32.IsIconic(wintypes.HWND(h_tr)))
                    item_translator_vis.Text = "🪟 顯示翻譯器視窗（換語言／設定）" if is_bg else "🙈 最小化隱藏翻譯器到背景"
                else:
                    item_translator_vis.Text = "🪟 開啟翻譯器視窗（換語言／設定）"
                item_auto.Checked = is_autostart_enabled()
                item_lnk.Text = "🖥️ 重新建立桌面捷徑" if desktop_shortcut_exists() else "🖥️ 建立桌面捷徑"
            except Exception:
                pass
        menu.Opening += on_menu_opening

        menu.Items.Add(WinForms.ToolStripSeparator())

        item_exit = menu.Items.Add("❌ 結束程式")
        def on_exit_click(s, e):
            audio_state["running"] = False
            _stop_whisper_worker()
            _close_interceptor.shutdown()
            _stop_auto_launched_translator()
            _translation_wake.set()
            stop_raw_input_wheel_worker()
            _dispose_tray_icons()
            try:
                window.destroy()
            except Exception:
                pass
            os._exit(0)
        item_exit.Click += on_exit_click

        tray.ContextMenuStrip = menu
        tray.MouseClick += lambda s, e: open_settings_process() if e.Button == WinForms.MouseButtons.Left else None

        _tray_icon = tray

        # 專屬 LiveCaptions Translator 系統匣圖示（僅在翻譯器背景執行時顯示）
        tr_tray = WinForms.NotifyIcon()
        tr_icon_set = False
        tr_exe = _find_livecaptions_translator_exe(cfg)
        if tr_exe:
            try:
                tr_tray.Icon = Drawing.Icon.ExtractAssociatedIcon(tr_exe)
                _translator_tray_state["icon_path"] = tr_exe
                tr_icon_set = True
            except Exception:
                logging.debug("translator tray ExtractAssociatedIcon failed", exc_info=True)
        if not tr_icon_set:
            try:
                tr_tray.Icon = Drawing.SystemIcons.Information
            except Exception:
                tr_tray.Icon = tray.Icon
        tr_tray.Text = _build_translator_tray_tooltip("lyrics", paused=True)
        tr_tray.Visible = False

        tr_menu = WinForms.ContextMenuStrip()
        item_tr_vis = WinForms.ToolStripMenuItem("🪟 顯示視窗（設定／換語言）")
        item_tr_vis.Click += lambda s, e: threading.Thread(target=_toggle_translator_window_visibility, args=(cfg,), daemon=True).start()
        tr_menu.Items.Add(item_tr_vis)

        tr_menu.Items.Add(WinForms.ToolStripSeparator())

        item_tr_lyrics = WinForms.ToolStripMenuItem("🎵 歌詞模式（暫停翻譯）")
        item_tr_orig = WinForms.ToolStripMenuItem("📝 原文字幕（暫停翻譯）")
        item_tr_trans = WinForms.ToolStripMenuItem("🌐 譯文字幕（恢復翻譯）")
        for itm in (item_tr_lyrics, item_tr_orig, item_tr_trans):
            itm.CheckOnClick = False
            tr_menu.Items.Add(itm)
        item_tr_lyrics.Click += lambda s, e: _set_mode_from_tray("lyrics")
        item_tr_orig.Click += lambda s, e: _set_mode_from_tray("original")
        item_tr_trans.Click += lambda s, e: _set_mode_from_tray("translation")

        tr_menu.Items.Add(WinForms.ToolStripSeparator())

        item_tr_close = WinForms.ToolStripMenuItem("❌ 關閉 LiveCaptions Translator")
        item_tr_close.Click += lambda s, e: threading.Thread(target=_close_all_livecaptions_translator, args=(cfg,), daemon=True).start()
        tr_menu.Items.Add(item_tr_close)

        def on_tr_menu_opening(s, e):
            try:
                cur_mode = _normalize_display_mode(cfg.get("display_mode"))
                item_tr_lyrics.Checked = (cur_mode == "lyrics")
                item_tr_orig.Checked = (cur_mode == "original")
                item_tr_trans.Checked = (cur_mode == "translation")
                h_tr = int(_translator_main_hwnd or 0)
                if h_tr and user32.IsWindow(h_tr):
                    is_bg = _translator_hidden_in_bg or bool(user32.IsIconic(wintypes.HWND(h_tr)))
                    item_tr_vis.Text = "🪟 顯示視窗（設定／換語言）" if is_bg else "🙈 最小化隱藏至背景"
                else:
                    item_tr_vis.Text = "🪟 顯示視窗（設定／換語言）"
            except Exception:
                pass
        tr_menu.Opening += on_tr_menu_opening

        tr_tray.ContextMenuStrip = tr_menu
        tr_tray.MouseClick += lambda s, e: threading.Thread(target=_toggle_translator_window_visibility, args=(cfg,), daemon=True).start() if e.Button == WinForms.MouseButtons.Left else None

        _translator_tray_icon = tr_tray
        _translator_tray_menu = tr_menu
        logging.info("System tray NotifyIcons registered successfully on UI thread")
    except Exception:
        logging.exception("setup_system_tray failed")

# 5. 視窗特性注入（必須在 WinForms STA 執行緒的 before_show 同步執行，嚴禁於背景執行緒搶先存取 Handle）
def setup_liquid_window(window, cfg):
    global _main_hwnd, _main_form
    try:
        form = window.native
        if form is None:
            logging.error("Failed to acquire window native form")
            _webview_ready.set()
            return
        hwnd = form.Handle.ToInt64()
        _main_hwnd = hwnd
        _main_form = form

        try:
            from Microsoft.Win32 import SystemEvents
            SystemEvents.UserPreferenceChanged -= form.on_system_theme_changed
        except Exception:
            pass

        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, (ex | 0x80) & ~0x40000)

        # 1+2. 去背：預設走「每像素 Alpha」；舊 Region 路線只在 ALPHA_MODE == "region" 時使用
        if ALPHA_MODE == "dwm":
            make_per_pixel_alpha(form, hwnd, "on_ui", cfg.get("extend_frame", True))
        else:
            dwmapi.DwmSetWindowAttribute(hwnd, 2, ctypes.byref(ctypes.c_int(1)), 4)   # NCRENDERING DISABLED
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(1)), 4)  # DONOTROUND
            apply_capsule_region(hwnd)

        # 3. 套用視窗行為 (ToolWindow / Topmost / Click-through，載入完成前暫緩 WS_EX_LAYERED) 與螢幕定位
        apply_window_size(hwnd, cfg, form=form)
        apply_behavior(hwnd, cfg, allow_click_through=False)
        place_window(hwnd, cfg)

        # 4. 建立系統匣 NotifyIcon（已位於 WinForms STA UI 執行緒）
        setup_system_tray(window, cfg, hwnd)
        logging.info(f"[before_show] hwnd={hwnd} exstyle={user32.GetWindowLongW(hwnd, -20):#x}")
        logging.info("UI thread actions executed successfully")
    except Exception:
        logging.exception("setup_liquid_window execution failed")
    finally:
        _webview_ready.set()

def run_settings_ui():
    """外觀設定控制中心獨立視窗（單一實例保護＋提供 pywebview 關閉橋接）"""
    global _settings_mutex
    k32 = ctypes.windll.kernel32
    _settings_mutex = k32.CreateMutexW(None, True, "Local\\TaskbarLiquidLyrics_Settings_Mutex")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        _focus_existing_settings_window()
        logging.info("Another settings window instance is already open; focused and exiting.")
        sys.exit(0)

    logging.info("Running Settings UI Window")
    holder = {"win": None}

    class _SettingsWindowApi:
        def close_window(self):
            win = holder.get("win")
            if win is None:
                return False

            def _do_close():
                try:
                    win.destroy()
                except Exception:
                    try:
                        from System import Action
                        if getattr(win, "native", None) is not None:
                            win.native.BeginInvoke(Action(win.native.Close))
                    except Exception:
                        pass

            t = threading.Timer(0.04, _do_close)
            t.daemon = True
            t.start()
            return True

    s_win = webview.create_window(
        title=SETTINGS_WINDOW_TITLE,
        url=SETTINGS_URL,
        width=560,
        height=820,
        resizable=False,
        on_top=True,
        js_api=_SettingsWindowApi(),
    )
    holder["win"] = s_win

    def _set_settings_icon():
        # 讓設定視窗標題列 / 工作列也顯示新圖示 (失敗無妨，維持預設)
        try:
            if not ICON_PATH:
                return
            import System.Drawing as Drawing
            from System import Action
            form = s_win.native
            def _do():
                try:
                    form.Icon = Drawing.Icon(ICON_PATH, 32, 32)
                except Exception:
                    logging.exception("settings window icon failed")
            form.BeginInvoke(Action(_do))
        except Exception:
            logging.exception("set settings icon failed")

    s_win.events.shown += _set_settings_icon
    webview.start(gui="edgechromium")

def _first_run_tasks(cfg):
    """首次啟動 (打包版) 自動在桌面建立捷徑；只做一次，使用者之後刪除也不會再被偷偷生回來。"""
    try:
        if getattr(sys, "frozen", False) and not cfg.get("shortcut_auto_done"):
            ok = create_desktop_shortcut()
            cfg["shortcut_auto_done"] = True
            save_config(cfg)
            logging.info(f"first-run desktop shortcut: {'created' if ok else 'FAILED (see log above)'}")
        if getattr(sys, "frozen", False):
            refresh_autostart_path()
    except Exception:
        logging.exception("first-run tasks failed")


def _wait_for_desktop_ready(min_wait=3.0, max_wait=12.0):
    """開機自啟時等待 Windows 桌面工作列與 DWM 合成器就緒，避免搶在 Shell 前建立透明視窗。"""
    t0 = time.monotonic()
    time.sleep(min_wait)
    shell_ready = False
    dwm_ready = False
    while (time.monotonic() - t0) < max_wait:
        try:
            shell_hwnd = user32.FindWindowW("Shell_TrayWnd", None)
            shell_ready = bool(shell_hwnd and user32.IsWindow(shell_hwnd))
        except Exception:
            shell_ready = False
        try:
            comp_enabled = wintypes.BOOL(0)
            hr = dwmapi.DwmIsCompositionEnabled(ctypes.byref(comp_enabled))
            dwm_ready = (hr == 0 and bool(comp_enabled.value))
        except Exception:
            dwm_ready = True
        if shell_ready and dwm_ready:
            break
        time.sleep(0.5)
    elapsed = time.monotonic() - t0
    logging.info(f"[autostart] desktop readiness wait={elapsed:.2f}s shell_ready={shell_ready} dwm_ready={dwm_ready}")


def main():
    global _active_cfg
    ensure_single_instance()

    if "--autostart" in sys.argv:
        # 登入當下 Explorer / DWM / 音訊服務可能還在起來；等待 Shell_TrayWnd 與 DWM 就緒
        logging.info("Started by Windows logon (--autostart), waiting for shell/DWM/audio services")
        _wait_for_desktop_ready(min_wait=3.0, max_wait=12.0)

    cfg = load_config()
    _active_cfg = cfg
    _translation_state["mode"] = _normalize_display_mode(cfg.get("display_mode"))
    _translation_state["engine"] = _normalize_caption_engine(cfg.get("caption_engine"))
    _translation_state["model"] = _normalize_whisper_model(cfg.get("whisper_model"))
    _translation_state["enabled"] = (_translation_state["mode"] != "lyrics")
    threading.Thread(target=_first_run_tasks, args=(cfg,), daemon=True).start()
    width = cfg.get("width", 640)
    height = 44

    logging.info(f"Creating main capsule window: width={width}, height={height}")

    # 啟用透明通道，搭配 CSS 純內部陰影 (0 外擴陰影) 與 DWM 關閉投影，實現完美去背
    window = webview.create_window(
        title="Taskbar Liquid Lyrics",
        url=UI_URL,
        width=width + 2 * PAD,
        height=height + 2 * PAD,
        min_size=(200, 40),
        frameless=True,
        transparent=(ALPHA_MODE == "dwm"),   # 只為了讓 WebView2 一開始就是透明；色鍵會在 make_per_pixel_alpha 拿掉
        background_color="#000000",
        on_top=cfg.get("topmost", True),
        resizable=False,
        easy_drag=True
    )

    _workers_started = [False]

    def _start_background_workers():
        if _workers_started[0]:
            return
        _workers_started[0] = True
        threading.Thread(target=audio_capture_worker, args=(window,), daemon=True).start()
        threading.Thread(target=media_worker, args=(window,), daemon=True).start()
        threading.Thread(target=wnp_server_worker, args=(window, cfg), daemon=True).start()
        threading.Thread(target=raw_input_wheel_worker, args=(cfg,), daemon=True).start()
        threading.Thread(target=live_translation_worker, args=(cfg,), daemon=True).start()
        if _translation_state["mode"] != "lyrics" and _translation_state["engine"] == "whisper":
            threading.Timer(0.6, lambda: _sync_whisper_worker(cfg)).start()

    def on_before_show():
        """在 pywebview 首次 browser.Show() 之前於 WinForms STA 執行緒完成所有視窗與系統匣初始化。"""
        setup_liquid_window(window, cfg)
        _start_background_workers()

    window.events.before_show += on_before_show

    _last_dpi = [0]

    def on_moved(x, y):
        if _placing or not _main_hwnd:
            return
        d = user32.GetDpiForWindow(_main_hwnd)
        if d and d != _last_dpi[0]:
            if _last_dpi[0]:
                apply_window_size(_main_hwnd, cfg, form=_main_form)   # 換到不同縮放的螢幕
            _last_dpi[0] = d
        if cfg.get("locked"):
            place_window(_main_hwnd, cfg)  # 鎖定狀態：被拖動就彈回原位
            return
        rc = wintypes.RECT()
        user32.GetWindowRect(_main_hwnd, ctypes.byref(rc))
        cfg["x"], cfg["y"] = int(rc.left), int(rc.top)
        cfg["anchor"] = "custom"
        broadcast_ws_threadsafe({
            "cmd": "position_updated",
            "x": cfg["x"],
            "y": cfg["y"],
            "anchor": "custom",
            "position_saved": bool(cfg.get("position_saved", False)),
            "default_x": cfg.get("default_x"),
            "default_y": cfg.get("default_y"),
            "locked": bool(cfg.get("locked", False)),
            "click_through": bool(cfg.get("click_through", False)),
        })
        if cfg.get("position_saved", False):
            schedule_save(cfg)

    window.events.moved += on_moved

    def on_resized(w, h):
        if _main_hwnd:
            if ALPHA_MODE != "dwm":
                apply_capsule_region(_main_hwnd)
            place_window(_main_hwnd, cfg)

    window.events.resized += on_resized

    def on_loaded():
        global _webview_loaded
        _webview_loaded = True
        _start_background_workers()
        try:
            cfg_json = json.dumps(cfg)
            window.evaluate_js(f"if (window.initConfig) window.initConfig({cfg_json});")
            logging.info("Injected initial config to DOM")
            if "--autostart" not in sys.argv:
                window.evaluate_js("if (window.wakeCapsule) window.wakeCapsule();")
            else:
                window.evaluate_js("requestAnimationFrame(() => {});")
        except Exception:
            logging.exception("on_loaded evaluate_js error")
        if cfg.get("edge_test"):
            try:
                window.evaluate_js("document.documentElement.classList.add('edge-test')")
                logging.warning("edge_test is ON: capsule shows as a plain white test shape")
            except Exception:
                logging.exception("edge_test inject failed")
        if cfg.get("click_through"):
            logging.warning("click_through is ON: the capsule ignores mouse clicks. Use the tray icon menu to toggle it.")

        # WebView2 的子視窗是非同步建立的：頁面載入後在 UI 執行緒多次檢查透明度與 D3D 子視窗尺寸
        def reapply(tag):
            try:
                form = window.native
                if form is None:
                    return
                from System import Action

                def _on_ui_reapply():
                    global _main_hwnd, _main_form
                    hwnd = form.Handle.ToInt64()
                    if hwnd != _main_hwnd:
                        logging.warning(f"HWND changed! old={_main_hwnd} new={hwnd} (視窗 handle 被重建)")
                        _main_hwnd = hwnd
                        _main_form = form
                        apply_behavior(hwnd, cfg, allow_click_through=True)
                    if _standby_os_hidden:
                        ex = user32.GetWindowLongW(hwnd, -20)
                        if (ex & 0x40000) or not (ex & 0x80):
                            user32.SetWindowLongW(hwnd, -20, (ex | 0x80) & ~0x40000)
                        return
                    if ALPHA_MODE == "dwm":
                        reapply_transparency(hwnd, form, tag, cfg.get("extend_frame", True), allow_click_through=True)
                    else:
                        apply_capsule_region(hwnd)
                    s = dpi_scale(hwnd)
                    ew = int(round((int(cfg.get("width", 640)) + 2 * PAD) * s))
                    eh = int(round((CAPSULE_H + 2 * PAD) * s))
                    rc = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rc))
                    cur_w, cur_h = rc.right - rc.left, rc.bottom - rc.top
                    d3d_sz = _get_d3d_child_size(hwnd)
                    if _d3d_size_mismatched(d3d_sz, ew, eh):
                        apply_window_size(hwnd, cfg, form=form, force_nudge=True)
                        place_window(hwnd, cfg)
                    elif cur_w != ew or cur_h != eh:
                        apply_window_size(hwnd, cfg, form=form)
                        place_window(hwnd, cfg)
                    dump_window_state(hwnd, tag)

                form.BeginInvoke(Action(_on_ui_reapply))
            except Exception:
                logging.exception("reapply region failed")
        for delay in (0.2, 0.8, 2.0, 4.0):
            t = threading.Timer(delay, reapply, args=(f"loaded+{delay}s",))
            t.daemon = True
            t.start()

        # Low-frequency recovery for WebView2/DWM surface recreation and DPI monitor changes.
        def transparency_watchdog():
            if not audio_state.get("running", False):
                return
            try:
                if not _standby_os_hidden and _main_hwnd and user32.IsWindow(_main_hwnd):
                    from System import Action
                    def _on_ui_watchdog():
                        if _standby_os_hidden or not _main_hwnd or not user32.IsWindow(_main_hwnd):
                            return
                        cur_dpi = int(user32.GetDpiForWindow(_main_hwnd) or 0)
                        if cur_dpi and _last_applied_dpi and cur_dpi != _last_applied_dpi:
                            logging.info(f"[watchdog] DPI changed {_last_applied_dpi} -> {cur_dpi}, resizing")
                            apply_window_size(_main_hwnd, cfg, form=window.native, force_nudge=True)
                            place_window(_main_hwnd, cfg)
                        reapply_transparency(
                            _main_hwnd, window.native, "periodic-watchdog", cfg.get("extend_frame", True), allow_click_through=True
                        )
                    window.native.BeginInvoke(Action(_on_ui_watchdog))
            except Exception:
                logging.exception("transparency watchdog dispatch failed")
            if audio_state.get("running", False):
                wt = threading.Timer(15.0, transparency_watchdog)
                wt.daemon = True
                wt.start()
        wt0 = threading.Timer(15.0, transparency_watchdog)
        wt0.daemon = True
        wt0.start()

    window.events.loaded += on_loaded

    try:
        logging.info("Starting webview message loop...")
        webview.start(gui="edgechromium", debug=False)
    finally:
        audio_state["running"] = False
        _stop_whisper_worker()
        _close_interceptor.shutdown()
        _stop_auto_launched_translator()
        _webview_ready.set()
        _translation_wake.set()
        stop_raw_input_wheel_worker()
        _dispose_tray_icons()
        logging.info("Application loop terminated cleanly")

if __name__ == "__main__":
    try:
        if "--settings" in sys.argv:
            run_settings_ui()
        else:
            main()
    except Exception:
        logging.exception("Fatal error in __main__")
        _fatal_box("程式啟動失敗。")
