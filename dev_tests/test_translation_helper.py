"""即時翻譯文字正規化、設定預設值與背景執行緒 .NET UIA 載入測試。
用法: python dev_tests/test_translation_helper.py main.py"""
import json
import os
import re
import sys
import tempfile
import threading

main_path = sys.argv[1]
src = open(main_path, encoding="utf-8").read()

start = src.index("def extract_translated_caption_text")
end = src.index("def live_translation_worker")
ns = {"re": re}
exec(src[start:end], ns)
extract = ns["extract_translated_caption_text"]

f_start = src.index("def _find_livecaptions_translator_exe")
f_end = src.index("def _hide_window_to_background")
fns = {"os": os, "BASE_DIR": os.path.dirname(os.path.abspath(main_path))}
exec(src[f_start:f_end], fns)
find_translator = fns["_find_livecaptions_translator_exe"]

p_start = src.index("class TranslatorPauseTracker:")
p_end = src.index("def extract_translated_caption_text")
pns = {}
exec(src[p_start:p_end], pns)
TranslatorPauseTracker = pns["TranslatorPauseTracker"]

assert extract(None) == ("", False)
assert extract("   ") == ("", False)
assert extract("\u200b[Paused]\ufeff") == ("", True)
assert extract("[Translating]") == ("", True)
assert extract(" [Translating]   你好\u200b世界 \r\n ") == ("你好世界", False)
assert extract("上一句翻譯內容\n[Translating] 這是最新的譯文", is_overlay=True) == ("這是最新的譯文", False)
assert extract("第一行\r\n第二行\r\n  ", is_overlay=True) == ("第二行", False)
print("PASS extract_translated_caption_text cases")

with tempfile.TemporaryDirectory() as td:
    sub = os.path.join(td, "LiveCaptionTranslator")
    os.makedirs(sub, exist_ok=True)
    mock_exe = os.path.join(sub, "LiveCaptionsTranslator-win-x64-withruntime.exe")
    with open(mock_exe, "wb") as fh:
        fh.write(b"MZ")
    assert find_translator({"livecaptions_translator_path": mock_exe}, search_roots=[]) == mock_exe
    assert find_translator({"livecaptions_translator_path": ""}, search_roots=[td]) == mock_exe
    assert find_translator({"livecaptions_translator_path": ""}, search_roots=[os.path.join(td, "missing")]) is None
print("PASS _find_livecaptions_translator_exe cases")

tracker = TranslatorPauseTracker(cooldown_sec=0.8)
assert tracker.needs_toggle(100, "", True, 10.0) is True, "fresh translator should toggle pause when entering original mode"
tracker.mark_toggled(100, True, 10.0)
assert tracker.needs_toggle(100, "[Paused]", True, 11.0) is False, "already paused should not toggle again"
assert tracker.needs_toggle(100, "[Paused]", False, 11.5) is True, "switching to translation mode should resume"
tracker.mark_toggled(100, False, 11.5)
assert tracker.needs_toggle(100, "[Paused]", False, 13.0) is False, "awaiting_resume must prevent infinite toggle loop while silent"
assert tracker.needs_toggle(100, "[Paused]", False, 20.0) is False, "must stay stable until real translation text arrives"
assert tracker.needs_toggle(100, "你好世界", False, 21.0) is False
assert tracker.needs_toggle(100, "你好世界", True, 22.0) is True, "real text cleared awaiting_resume, so switching back to original pauses cleanly"
print("PASS TranslatorPauseTracker loop-free pause/resume cases")

tt_start = src.index("def _build_translator_tray_tooltip")
tt_end = src.index("def _sync_translator_tray")
tt_ns = {}
exec(src[tt_start:tt_end], tt_ns)
build_tip = tt_ns["_build_translator_tray_tooltip"]
tip_trans = build_tip("translation", paused=False)
tip_orig = build_tip("original", paused=False)
tip_lyrics = build_tip("lyrics", paused=True)
assert "翻譯中" in tip_trans and len(tip_trans) <= 63
assert "暫停" in tip_orig and len(tip_orig) <= 63
assert "暫停" in tip_lyrics and len(tip_lyrics) <= 63
assert len(build_tip("translation", paused=True)) <= 63 and "暫停" in build_tip("translation", paused=True)
print("PASS _build_translator_tray_tooltip cases")

cb_start = src.index("def _is_point_in_close_button")
cb_end = src.index("class TranslatorCloseInterceptor:")
cb_ns = {}
exec(src[cb_start:cb_end], cb_ns)
in_close = cb_ns["_is_point_in_close_button"]
rect_100 = (100, 50, 900, 450)
assert in_close(875, 65, rect_100, dpi_scale=1.0) is True, "top-right X click should hit at 100% DPI"
assert in_close(810, 65, rect_100, dpi_scale=1.0) is False, "minimize button to the left of X must not hit"
assert in_close(875, 110, rect_100, dpi_scale=1.0) is False, "click below titlebar must not hit"
assert in_close(905, 65, rect_100, dpi_scale=1.0) is False, "click outside right window edge must not hit"
assert in_close(875, 45, rect_100, dpi_scale=1.0) is False, "click above top edge must not hit"
rect_150 = (200, 100, 1400, 700)
assert in_close(1355, 130, rect_150, dpi_scale=1.5) is True, "top-right X click should hit at 150% DPI"
assert in_close(1310, 130, rect_150, dpi_scale=1.5) is False, "left of X at 150% DPI must not hit"
assert in_close(1365, 120, rect_150, dpi_scale=1.5, measured_size=(200, 200)) is True
assert in_close(1295, 120, rect_150, dpi_scale=1.5, measured_size=(200, 200)) is False, "measured close width must stay clamped (96px max at 150% DPI)"
print("PASS _is_point_in_close_button DPI & bounds cases")

wm_start = src.index("def _normalize_whisper_model")
wm_end = src.index("def _translation_status_payload")
wm_ns = {}
exec(src[wm_start:wm_end], wm_ns)
assert wm_ns["_normalize_whisper_model"]("small") == "small"
assert wm_ns["_normalize_whisper_model"]("medium") == "small"
print("PASS _normalize_whisper_model small-only case")

cfg_example_path = os.path.join(os.path.dirname(os.path.abspath(main_path)), "config.example.json")
with open(cfg_example_path, encoding="utf-8") as f:
    cfg = json.load(f)
assert cfg.get("display_mode") == "lyrics", f"expected display_mode='lyrics', got {cfg.get('display_mode')!r}"
assert cfg.get("caption_engine") == "windows", f"expected caption_engine='windows', got {cfg.get('caption_engine')!r}"
assert cfg.get("whisper_model") == "small", f"expected whisper_model='small', got {cfg.get('whisper_model')!r}"
assert cfg.get("auto_launch_translator") is True, f"expected auto_launch_translator=True, got {cfg.get('auto_launch_translator')!r}"
assert cfg.get("livecaptions_translator_path") == "", f"expected empty livecaptions_translator_path, got {cfg.get('livecaptions_translator_path')!r}"
assert cfg.get("translation_mode") is False, f"expected translation_mode=False, got {cfg.get('translation_mode')!r}"
print("PASS config.example.json v1.2.0 defaults")

# 驗證 .NET UIAutomationClient 在背景執行緒 (MTA) 可正常載入並建立 Int32 ProcessId PropertyCondition
result = {"ok": False, "err": None}

def _bg_uia():
    try:
        import clr
        clr.AddReference("UIAutomationClient, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
        clr.AddReference("UIAutomationTypes, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
        from System import Int32
        from System.Windows.Automation import AutomationElement, TreeScope, PropertyCondition
        _ = AutomationElement.RootElement
        _ = TreeScope.Children
        _ = PropertyCondition(AutomationElement.ProcessIdProperty, Int32(1234))
        result["ok"] = True
    except Exception as exc:
        result["err"] = repr(exc)

t = threading.Thread(target=_bg_uia, daemon=True)
t.start()
t.join(timeout=10)
assert result["ok"], f"background thread UIA failed: {result['err']}"
print("PASS background thread .NET UIAutomationClient load")
print("ALL PASS")
