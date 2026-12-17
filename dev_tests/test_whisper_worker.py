"""本機 Whisper 側車輔助函式與 RTX 4060 CUDA 實機載入測試。
用法: python dev_tests/test_whisper_worker.py"""
import json
import os
import sys
import time
import types
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import whisper_worker as ww

# 0. _resample_to_16k & _drain_loopback_packets
sig_48 = np.ones(4800, dtype=np.float32) * 0.25
assert len(ww._resample_to_16k(sig_48, 48000)) == 1600
assert np.allclose(ww._resample_to_16k(sig_48, 48000), 0.25, atol=1e-6)
sig_44 = np.ones(4410, dtype=np.float32) * 0.5
out_44 = ww._resample_to_16k(sig_44, 44100)
assert len(out_44) == 1600 and np.allclose(out_44, 0.5, atol=1e-5)
sig_16 = np.arange(10, dtype=np.float32)
assert np.array_equal(ww._resample_to_16k(sig_16, 16000), sig_16)

class _FakeFFI:
    NULL = object()
    def buffer(self, ptr, nbytes):
        return memoryview(ptr)[:nbytes]

class _FakeRecorder:
    def __init__(self, packets):
        self.packets = list(packets)
        self.channelmap = [0, 1]
        self.released = []
    def _capture_available_frames(self):
        return self.packets[0][1] if self.packets else 0
    def _capture_buffer(self):
        return self.packets.pop(0)
    def _capture_release(self, nframes):
        self.released.append(nframes)

fake_mf = types.SimpleNamespace(_ffi=_FakeFFI())
assert ww._drain_loopback_packets(_FakeRecorder([]), 2, fake_mf) is None
pcm = np.array([[0.2, 0.4], [0.6, 0.8]], dtype=np.float32)
r_norm = _FakeRecorder([(pcm.tobytes(), 2, 0)])
assert np.allclose(ww._drain_loopback_packets(r_norm, 2, fake_mf), [0.3, 0.7], atol=1e-6)
assert r_norm.released == [2]
r_sil = _FakeRecorder([(pcm.tobytes(), 2, 0x2)])
assert np.allclose(ww._drain_loopback_packets(r_sil, 2, fake_mf), [0.0, 0.0], atol=1e-6)
assert r_sil.released == [2]
print("PASS _resample_to_16k & _drain_loopback_packets checks")

# 1. filter_whisper_segments 幻覺過濾 / 信心門檻 / 符號清洗
segs = [
    {"text": " ♪ Thank you for watching! ", "no_speech_prob": 0.1, "avg_logprob": -0.3, "compression_ratio": 1.1},
    {"text": " 謝謝觀看 ", "no_speech_prob": 0.2, "avg_logprob": -0.4, "compression_ratio": 1.0},
    {"text": " 真實但低信心 ", "no_speech_prob": 0.75, "avg_logprob": -0.4, "compression_ratio": 1.0},
    {"text": " 高壓縮重複 ", "no_speech_prob": 0.1, "avg_logprob": -0.4, "compression_ratio": 2.9},
]
assert ww.filter_whisper_segments(segs[:1]) == ""
assert ww.filter_whisper_segments(segs[1:2]) == ""
assert ww.filter_whisper_segments(segs[2:3]) == ""
assert ww.filter_whisper_segments(segs[3:4]) == ""

valid_segs = [
    {"text": " ♪ 안녕하세요 ", "no_speech_prob": 0.1, "avg_logprob": -0.2, "compression_ratio": 1.1},
    {"text": " 오늘 방송 시작할게요! ", "no_speech_prob": 0.05, "avg_logprob": -0.2, "compression_ratio": 1.1},
]
assert ww.filter_whisper_segments(valid_segs) == "안녕하세요 오늘 방송 시작할게요!"
print("PASS filter_whisper_segments hallucination & confidence checks")

# 2. LanguageHysteresis 語種鎖定與切換平滑
lh = ww.LanguageHysteresis()
assert lh.update("en", 0.40) == ""
assert lh.update("ko", 0.72) == "ko"
assert lh.update("ja", 0.65) == "ko", "single medium-prob blip should not flip"
assert lh.update("ko", 0.70) == "ko"
assert lh.update("ja", 0.68) == "ko", "first candidate frame should not flip"
assert lh.update("ja", 0.71) == "ja", "two consecutive candidate frames should switch"
assert lh.update("en", 0.90) == "en", "high-confidence >= 0.85 switches immediately"
print("PASS LanguageHysteresis checks")

# 3. Google gtx 多段譯文 JSON 解析
sample_gtx = json.dumps([[["大家好，", "Hello everyone, ", None, None, 1], ["歡迎來到直播。", "welcome to the stream.", None, None, 1]], None, "en"]).encode("utf-8")
assert ww.parse_google_translate_response(sample_gtx) == "大家好，歡迎來到直播。"
print("PASS parse_google_translate_response check")

# 4. CUDA DLL 登錄 + RTX 4060 載入 small float16 實機推論煙霧測試
registered = ww.register_nvidia_dll_dirs()
print("Registered NVIDIA bin dirs:", registered)
t0 = time.perf_counter()
model, dev, ctype = ww.load_whisper_model("small", device_pref="cuda")
load_ms = (time.perf_counter() - t0) * 1000
assert dev == "cuda", f"expected CUDA device, got {dev} ({ctype})"

audio = np.zeros(int(1.5 * 16000), dtype=np.float32)
t1 = time.perf_counter()
segments, info = model.transcribe(audio, language=None, beam_size=1, vad_filter=False, condition_on_previous_text=False)
_ = list(segments)
infer_ms = (time.perf_counter() - t1) * 1000
print(f"PASS CUDA RTX smoke test: device={dev} compute={ctype} load={load_ms:.0f}ms infer_1.5s={infer_ms:.0f}ms")
print("ALL PASS")
