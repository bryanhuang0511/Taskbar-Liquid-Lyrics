"""WASAPI 取樣率對齊、頻帶計算與節流封包讀取測試 (不需實際音訊硬體)。
用法: python dev_tests/test_audio_pacing.py main.py"""
import logging
import sys
import types
import numpy as np

main_path = sys.argv[1]
src = open(main_path, encoding="utf-8").read()

start = src.index("_SR = 44100")
end = src.index("def audio_capture_worker(")

ns = {"np": np, "logging": logging}
exec(src[start:end], ns)

make_bins = ns["_make_band_bins"]
analyze_block = ns["analyze_block"]
drain = ns["_drain_loopback_packets"]
FFT_N = ns["_FFT_N"]

# 1. 頻帶 bin 邊界檢查 (48kHz / 44.1kHz)
for sr in (48000, 44100, 96000):
    bass_b, mid_b, high_b = make_bins(sr)
    assert 1 <= bass_b[0] < bass_b[1] < mid_b[0] < mid_b[1] and mid_b[0] < high_b[0] <= mid_b[1] and high_b[0] < high_b[1] <= (FFT_N // 2 + 1), (
        f"Invalid bins at {sr}Hz: {(bass_b, mid_b, high_b)}"
    )
print("PASS _make_band_bins cases")

# 2. analyze_block 於 48kHz 下之頻帶反應 + 靜音歸零
bins_48k = make_bins(48000)
t48 = np.arange(FFT_N, dtype=np.float32) / 48000.0
assert analyze_block(np.zeros(FFT_N, dtype=np.float32), bins_48k) == (0.0, 0.0, 0.0, 0.0)

sig_bass = (0.5 * np.sin(2 * np.pi * 60.0 * t48)).astype(np.float32)
b, e, m, h = analyze_block(sig_bass, bins_48k)
assert b > 0.5 and e > 0.5 and m < 0.05 and h < 0.05, f"60Hz unexpected: {(b, e, m, h)}"

sig_mid = (0.5 * np.sin(2 * np.pi * 1000.0 * t48)).astype(np.float32)
b, e, m, h = analyze_block(sig_mid, bins_48k)
assert m > 0.5 and b < 0.05 and h < 0.05, f"1kHz unexpected: {(b, e, m, h)}"

sig_high = (0.5 * np.sin(2 * np.pi * 4000.0 * t48)).astype(np.float32)
b, e, m, h = analyze_block(sig_high, bins_48k)
assert h > 0.5 and b < 0.05 and m < 0.05, f"4kHz unexpected: {(b, e, m, h)}"
print("PASS analyze_block 48kHz band isolation cases")

# 3. _drain_loopback_packets 模擬測試 (含 ReleaseBuffer 必呼叫檢查)
class FakeFFI:
    NULL = object()
    def buffer(self, ptr, nbytes):
        return memoryview(ptr)[:nbytes]

fake_mf = types.SimpleNamespace(_ffi=FakeFFI())

class FakeRecorder:
    def __init__(self, packets, channelmap=(0, 1)):
        self.packets = list(packets)
        self.channelmap = list(channelmap)
        self.released = []

    def _capture_available_frames(self):
        return self.packets[0][1] if self.packets else 0

    def _capture_buffer(self):
        return self.packets.pop(0)

    def _capture_release(self, nframes):
        self.released.append(nframes)

# 3a. avail == 0 -> None
r_empty = FakeRecorder([])
assert drain(r_empty, 2, fake_mf) is None
assert r_empty.released == []

# 3b. 正常立體聲封包 -> 單聲道平均 + 正確釋放
pcm = np.array([[0.2, 0.4], [0.6, 0.8], [-0.4, 0.0]], dtype=np.float32)
r_normal = FakeRecorder([(pcm.tobytes(), 3, 0)])
out = drain(r_normal, 2, fake_mf)
assert out is not None and len(out) == 3
assert np.allclose(out, np.array([0.3, 0.7, -0.2], dtype=np.float32), atol=1e-6)
assert r_normal.released == [3]

# 3c. AUDCLNT_BUFFERFLAGS_SILENT (0x2) -> 全 0 + 正確釋放
noisy = np.array([[0.9, 0.9], [0.8, 0.8]], dtype=np.float32)
r_silent = FakeRecorder([(noisy.tobytes(), 2, 0x2)])
out_silent = drain(r_silent, 2, fake_mf)
assert out_silent is not None and np.all(out_silent == 0.0) and len(out_silent) == 2
assert r_silent.released == [2]

print("PASS _drain_loopback_packets cases")
print("ALL PASS")
