"""視窗工作列隱藏 (WS_EX_TOOLWINDOW)、透明度色值檢查與 D3D 子視窗尺寸偵測測試（不需開啟 GUI 視窗）。
用法: python dev_tests/test_window_behavior.py main.py"""
import ctypes
import logging
import sys
import types

main_path = sys.argv[1]
src = open(main_path, encoding="utf-8").read()

d3d_start = src.index("def _d3d_size_mismatched(")
d3d_end = src.index("def make_per_pixel_alpha(")
beh_start = src.index("def apply_behavior(")
beh_end = src.index("def _apply_standby_os_on_ui(")


class FakeUser32:
    def __init__(self, initial_ex=0x50000, visible=True):
        self.exstyle = initial_ex
        self.visible = visible
        self.calls = []

    def GetWindowLongW(self, hwnd, idx):
        self.calls.append(("GetWindowLongW", hwnd, idx))
        return self.exstyle

    def SetWindowLongW(self, hwnd, idx, val):
        self.calls.append(("SetWindowLongW", hwnd, idx, val))
        self.exstyle = val
        return 1

    def IsWindowVisible(self, hwnd):
        self.calls.append(("IsWindowVisible", hwnd))
        return 1 if self.visible else 0

    def ShowWindow(self, hwnd, cmd):
        self.calls.append(("ShowWindow", hwnd, cmd))
        self.visible = (cmd != 0)
        return 1

    def SetLayeredWindowAttributes(self, hwnd, crKey, bAlpha, dwFlags):
        self.calls.append(("SetLayeredWindowAttributes", hwnd, crKey, bAlpha, dwFlags))
        return 1

    def SetWindowPos(self, hwnd, z_order, x, y, cx, cy, flags):
        self.calls.append(("SetWindowPos", hwnd, getattr(z_order, "value", z_order), x, y, cx, cy, flags))
        return 1


fake_u32 = FakeUser32()
ns = {
    "ctypes": ctypes,
    "logging": logging,
    "user32": fake_u32,
    "_standby_os_hidden": False,
}
exec(src[d3d_start:d3d_end], ns)
exec(src[beh_start:beh_end], ns)

# 1. _is_color_transparent
assert ns["_is_color_transparent"](types.SimpleNamespace(A=0, R=0, G=0, B=0)) is True
assert ns["_is_color_transparent"](types.SimpleNamespace(A=0, R=255, G=255, B=255)) is True
assert ns["_is_color_transparent"](types.SimpleNamespace(A=255, R=0, G=0, B=0)) is False
print("PASS _is_color_transparent cases")

# 2. _d3d_size_mismatched
assert ns["_d3d_size_mismatched"]((1290, 1368), 972, 78) is True
assert ns["_d3d_size_mismatched"]((972, 78), 972, 78) is False
assert ns["_d3d_size_mismatched"]((972, 79), 972, 78) is False
assert ns["_d3d_size_mismatched"](None, 972, 78) is False
print("PASS _d3d_size_mismatched cases")

# 3. apply_behavior: drifted visible window with WS_EX_APPWINDOW must hide -> restyle -> SWP(no SWP_SHOWWINDOW) -> SW_SHOWNOACTIVATE
fake_u32 = FakeUser32(initial_ex=0x50008, visible=True)
ns["user32"] = fake_u32
ns["_standby_os_hidden"] = False
ns["apply_behavior"](1234, {"topmost": True, "click_through": True}, allow_click_through=True)

show_cmds = [c for c in fake_u32.calls if c[0] == "ShowWindow"]
assert show_cmds == [("ShowWindow", 1234, 0), ("ShowWindow", 1234, 4)], f"unexpected ShowWindow sequence: {show_cmds}"
swl_vals = [c[3] for c in fake_u32.calls if c[0] == "SetWindowLongW"]
assert len(swl_vals) == 1
assert (swl_vals[0] & 0x80) == 0x80, "WS_EX_TOOLWINDOW must be set"
assert (swl_vals[0] & 0x40000) == 0, "WS_EX_APPWINDOW must be cleared"
assert (swl_vals[0] & (0x20 | 0x80000)) == (0x20 | 0x80000), "click_through should set TRANSPARENT | LAYERED"
swp_flags = [c[7] for c in fake_u32.calls if c[0] == "SetWindowPos"]
assert swp_flags and all((f & 0x0040) == 0 for f in swp_flags), "SetWindowPos must never pass SWP_SHOWWINDOW"
assert any(c[0] == "SetLayeredWindowAttributes" and c[3] == 255 and c[4] == 2 for c in fake_u32.calls)
print("PASS apply_behavior drifted visible window restyle")

# 4. apply_behavior: standby hidden window must NOT be shown after restyle
fake_u32 = FakeUser32(initial_ex=0x40000, visible=True)
ns["user32"] = fake_u32
ns["_standby_os_hidden"] = True
ns["apply_behavior"](1234, {"topmost": True, "click_through": True}, allow_click_through=True)
show_cmds = [c for c in fake_u32.calls if c[0] == "ShowWindow"]
assert show_cmds == [("ShowWindow", 1234, 0)], f"standby window must remain hidden: {show_cmds}"
print("PASS apply_behavior standby hidden guard")

# 5. apply_behavior: allow_click_through=False must defer WS_EX_LAYERED & SetLayeredWindowAttributes
fake_u32 = FakeUser32(initial_ex=0x80, visible=False)
ns["user32"] = fake_u32
ns["_standby_os_hidden"] = False
ns["apply_behavior"](1234, {"topmost": True, "click_through": True}, allow_click_through=False)
assert (fake_u32.exstyle & 0x80000) == 0, "WS_EX_LAYERED must be deferred when allow_click_through=False"
assert (fake_u32.exstyle & 0x20) == 0, "WS_EX_TRANSPARENT must be deferred when allow_click_through=False"
assert not any(c[0] == "SetLayeredWindowAttributes" for c in fake_u32.calls)
assert not any(c[0] == "ShowWindow" for c in fake_u32.calls)
print("PASS apply_behavior allow_click_through=False deferral")

print("ALL PASS")
