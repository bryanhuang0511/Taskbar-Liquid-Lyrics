"""
============================================================================
⚡ Taskbar Liquid Lyrics - Local Whisper Streaming Sidecar (RTX 4060 CUDA)
============================================================================
On-demand external worker spawned by main.py when caption_engine == "whisper".
Captures WASAPI loopback audio, runs sliding-window incremental transcription
with Silero VAD + language hysteresis, and optionally translates to zh-TW.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import OrderedDict, deque
import json
import logging
import os
import queue
import re
import site
import sys
import threading
import time
import urllib.parse
import urllib.request
import warnings

import numpy as np


LANG_LABELS = {
    "ko": "韓文",
    "ja": "日文",
    "en": "英文",
    "zh": "中文",
    "yue": "粵語",
    "es": "西文",
    "fr": "法文",
    "de": "德文",
    "th": "泰文",
    "vi": "越文",
}

_RAW_HALLUCINATIONS = (
    "謝謝觀看",
    "感謝觀看",
    "感谢观看",
    "請不吝點讚",
    "字幕由",
    "字幕組",
    "thanks for watching",
    "thank you for watching",
    "subtitles by",
    "amara.org",
    "mbc 뉴스",
    "시청해주셔서 감사합니다",
    "ご視聴ありがとうございました",
    "お疲れ様でした",
)


def _norm_hallucination(text: str) -> str:
    return re.sub(r"[\s\.\,\!\?\。\,\，\！\？\~\～\♪\♫\♩\♬\-_\"'\(\)\[\]]+", "", text.lower())


HALLUCINATION_PHRASES = {_norm_hallucination(p) for p in _RAW_HALLUCINATIONS}


def register_nvidia_dll_dirs() -> list[str]:
    """Register nvidia/*/bin directories on Windows before importing ctranslate2/faster_whisper."""
    registered: list[str] = []
    seen: set[str] = set()
    candidates: list[str] = []

    try:
        candidates.extend(site.getsitepackages())
    except Exception:
        pass
    try:
        user_site = site.getusersitepackages()
        if user_site:
            candidates.append(user_site)
    except Exception:
        pass
    candidates.extend(sys.path)

    for base in candidates:
        if not base or not isinstance(base, str):
            continue
        nv_root = os.path.join(base, "nvidia")
        if not os.path.isdir(nv_root):
            continue
        try:
            for entry in os.listdir(nv_root):
                bin_dir = os.path.join(nv_root, entry, "bin")
                if os.path.isdir(bin_dir):
                    norm_dir = os.path.normpath(bin_dir)
                    if norm_dir in seen:
                        continue
                    seen.add(norm_dir)
                    if hasattr(os, "add_dll_directory"):
                        try:
                            os.add_dll_directory(norm_dir)
                        except Exception:
                            pass
                    cur_path = os.environ.get("PATH", "")
                    if norm_dir not in cur_path.split(os.pathsep):
                        os.environ["PATH"] = norm_dir + os.pathsep + cur_path
                    registered.append(norm_dir)
        except Exception:
            continue
    return registered


def _seg_attr(seg, name: str, default):
    if isinstance(seg, dict):
        return seg.get(name, default)
    return getattr(seg, name, default)


def filter_whisper_segments(segments) -> str:
    """Filter low-confidence/hallucinated Whisper segments and return cleaned text."""
    parts: list[str] = []
    for seg in segments or ():
        no_speech = float(_seg_attr(seg, "no_speech_prob", 0.0) or 0.0)
        avg_logprob = float(_seg_attr(seg, "avg_logprob", 0.0) or 0.0)
        compression = float(_seg_attr(seg, "compression_ratio", 1.0) or 1.0)
        if no_speech > 0.60 or avg_logprob < -1.15 or compression > 2.4:
            continue
        txt = str(_seg_attr(seg, "text", "") or "")
        txt = re.sub(r"[\u200b-\u200f\ufeff♪♫♩♬]", "", txt).strip()
        if txt:
            parts.append(txt)

    if not parts:
        return ""
    joined = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if not joined or not re.search(r"\w", joined):
        return ""

    norm = _norm_hallucination(joined)
    if not norm or norm in HALLUCINATION_PHRASES:
        return ""
    for prefix in ("subtitlesby", "字幕由"):
        if norm.startswith(prefix):
            return ""
    return joined


class LanguageHysteresis:
    """Smooths detected language codes so brief interjections don't flip the active language."""

    def __init__(self):
        self.locked_lang = ""
        self.candidate_lang = ""
        self.candidate_streak = 0

    def update(self, lang: str, prob: float) -> str:
        code = str(lang or "").strip().lower()
        p = float(prob or 0.0)
        if not code or p < 0.55:
            return self.locked_lang

        if not self.locked_lang:
            self.locked_lang = code
            self.candidate_lang = ""
            self.candidate_streak = 0
            return self.locked_lang

        if code == self.locked_lang:
            self.candidate_lang = ""
            self.candidate_streak = 0
            return self.locked_lang

        if p >= 0.85:
            self.locked_lang = code
            self.candidate_lang = ""
            self.candidate_streak = 0
            return self.locked_lang

        if code == self.candidate_lang:
            self.candidate_streak += 1
        else:
            self.candidate_lang = code
            self.candidate_streak = 1

        if self.candidate_streak >= 2:
            self.locked_lang = code
            self.candidate_lang = ""
            self.candidate_streak = 0
        return self.locked_lang


def parse_google_translate_response(payload_bytes: bytes | str) -> str:
    """Parse Google Translate free gtx JSON payload into a single zh-TW string."""
    raw = payload_bytes.decode("utf-8", errors="replace") if isinstance(payload_bytes, (bytes, bytearray)) else str(payload_bytes)
    data = json.loads(raw)
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        return ""
    chunks: list[str] = []
    for item in data[0]:
        if isinstance(item, list) and item and isinstance(item[0], str):
            chunks.append(item[0])
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


_TRANSLATE_CACHE: OrderedDict[str, str] = OrderedDict()
_TRANSLATE_CACHE_MAX = 128


def translate_to_zh_tw(text: str, timeout: float = 2.5) -> str:
    """Translate text to Traditional Chinese via Google gtx endpoint with LRU cache."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return ""
    if clean in _TRANSLATE_CACHE:
        _TRANSLATE_CACHE.move_to_end(clean)
        return _TRANSLATE_CACHE[clean]

    url = (
        "https://translate.googleapis.com/translate_a/single"
        "?client=gtx&sl=auto&tl=zh-TW&dt=t&q=" + urllib.parse.quote(clean)
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        translated = parse_google_translate_response(resp.read())
    if translated:
        _TRANSLATE_CACHE[clean] = translated
        while len(_TRANSLATE_CACHE) > _TRANSLATE_CACHE_MAX:
            _TRANSLATE_CACHE.popitem(last=False)
    return translated


def load_whisper_model(model_size: str, device_pref: str = "auto"):
    """Load faster-whisper WhisperModel preferring CUDA float16 on RTX GPUs."""
    register_nvidia_dll_dirs()
    from faster_whisper import WhisperModel

    attempts: list[tuple[str, str, bool]] = []
    if device_pref in ("auto", "cuda"):
        attempts.extend([
            ("cuda", "float16", True),
            ("cuda", "float16", False),
        ])
    if device_pref in ("auto", "cpu"):
        attempts.extend([
            ("cpu", "int8", True),
            ("cpu", "int8", False),
        ])

    last_err = None
    for dev, ctype, local_only in attempts:
        try:
            model = WhisperModel(model_size, device=dev, compute_type=ctype, local_files_only=local_only)
            return model, dev, ctype
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to load WhisperModel({model_size}): {last_err}")


class WhisperSidecar:
    def __init__(self, ws_url: str, mode: str, model_size: str, device_pref: str):
        self.ws_url = ws_url
        self.mode = mode if mode in ("original", "translation") else "original"
        self.model_size = model_size if model_size in ("small", "medium") else "small"
        self.device_pref = device_pref
        self.running = True
        self.audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=100)
        self.hysteresis = LanguageHysteresis()
        self.actual_device = "cuda" if device_pref != "cpu" else "cpu"
        self.model = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ws = None

    def send_threadsafe(self, payload: dict):
        if self.loop is None or self.ws is None:
            return
        msg = json.dumps(payload, ensure_ascii=False)

        async def _send():
            if self.ws is not None:
                try:
                    await self.ws.send(msg)
                except Exception:
                    pass

        try:
            self.loop.call_soon_threadsafe(lambda: self.loop.create_task(_send()))
        except Exception:
            pass

    def audio_capture_loop(self):
        import soundcard as sc
        warnings.filterwarnings("ignore", category=sc.SoundcardRuntimeWarning)

        while self.running:
            try:
                def_spk = sc.default_speaker()
                try:
                    mic = sc.get_microphone(id=def_spk.id, include_loopback=True)
                except Exception:
                    try:
                        mic = sc.get_microphone(id=def_spk.name, include_loopback=True)
                    except Exception:
                        lbs = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
                        mic = lbs[0] if lbs else None

                if not mic:
                    time.sleep(0.5)
                    continue

                sr = 16000
                block = 1600
                need_downsample = False
                try:
                    rec_cm = mic.recorder(samplerate=16000, blocksize=1600)
                    rec_cm.__enter__()
                except Exception:
                    sr = 48000
                    block = 4800
                    need_downsample = True
                    rec_cm = mic.recorder(samplerate=48000, blocksize=4800)
                    rec_cm.__enter__()

                try:
                    while self.running:
                        data = rec_cm.record(numframes=block)
                        if data is None or len(data) == 0:
                            continue
                        mono = data.mean(axis=1) if data.ndim > 1 else data
                        mono = mono.astype(np.float32, copy=False)
                        if need_downsample:
                            usable = (len(mono) // 3) * 3
                            if usable <= 0:
                                continue
                            mono = mono[:usable].reshape(-1, 3).mean(axis=1)
                        if self.audio_queue.full():
                            try:
                                self.audio_queue.get_nowait()
                            except queue.Empty:
                                pass
                        self.audio_queue.put_nowait(mono.copy())
                finally:
                    try:
                        rec_cm.__exit__(None, None, None)
                    except Exception:
                        pass
            except Exception as exc:
                logging.warning(f"Whisper audio capture retry: {exc}")
                time.sleep(0.5)

    def transcribe_loop(self):
        TARGET_SR = 16000
        MIN_WINDOW_SAMPLES = int(0.9 * TARGET_SR)
        MAX_BUF_SAMPLES = int(6.5 * TARGET_SR)
        OVERLAP_SAMPLES = int(0.6 * TARGET_SR)
        RMS_ACTIVE = 0.004
        RMS_SILENT = 0.003
        INFER_INTERVAL_SEC = 0.55
        FINALIZE_SILENCE_SEC = 0.45

        pre_roll: deque[np.ndarray] = deque(maxlen=3)
        speech_chunks: list[np.ndarray] = []
        speech_samples = 0
        in_speech = False
        silence_sec = 0.0
        last_infer_at = 0.0
        last_orig_emitted = ""
        last_trans_emitted = ""
        last_src_translated = ""
        last_translate_at = 0.0
        last_lang = ""
        last_mode = self.mode

        def emit_status(loading: bool, connected: bool = True):
            lang_label = LANG_LABELS.get(last_lang, last_lang.upper() if last_lang else "")
            self.send_threadsafe({
                "cmd": "whisper_status",
                "connected": connected,
                "loading": loading,
                "model": self.model_size,
                "device": self.actual_device,
                "lang": last_lang,
                "lang_label": lang_label,
            })

        def run_pass(buf: np.ndarray, is_final: bool):
            nonlocal last_lang, last_orig_emitted, last_trans_emitted, last_src_translated, last_translate_at
            segments, info = self.model.transcribe(
                buf,
                language=None,
                beam_size=1,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 450, "threshold": 0.45},
                condition_on_previous_text=False,
                no_speech_threshold=0.60,
                temperature=0.0,
            )
            seg_list = list(segments)
            det_lang = self.hysteresis.update(getattr(info, "language", ""), getattr(info, "language_probability", 0.0))
            if det_lang and det_lang != last_lang:
                last_lang = det_lang
                emit_status(False, True)

            text = filter_whisper_segments(seg_list)
            if not text:
                return

            cur_mode = self.mode
            lang_label = LANG_LABELS.get(last_lang, last_lang.upper() if last_lang else "")
            if cur_mode == "original":
                if text != last_orig_emitted:
                    last_orig_emitted = text
                    self.send_threadsafe({
                        "cmd": "whisper_caption",
                        "mode": "original",
                        "text": text,
                        "lang": last_lang,
                        "lang_label": lang_label,
                    })
                return

            now_m = time.monotonic()
            should_translate = (
                is_final
                or not last_src_translated
                or (now_m - last_translate_at >= 0.80 and abs(len(text) - len(last_src_translated)) >= 3)
            )
            if not should_translate:
                return
            try:
                translated = translate_to_zh_tw(text)
            except Exception as exc:
                logging.debug(f"translate_to_zh_tw error: {exc}")
                return
            last_src_translated = text
            last_translate_at = now_m
            if translated and translated != last_trans_emitted and self.mode == "translation":
                last_trans_emitted = translated
                self.send_threadsafe({
                    "cmd": "whisper_caption",
                    "mode": "translation",
                    "text": translated,
                    "lang": last_lang,
                    "lang_label": lang_label,
                })

        while self.running and self.model is None:
            time.sleep(0.05)

        while self.running:
            if self.mode != last_mode:
                last_mode = self.mode
                last_orig_emitted = ""
                last_trans_emitted = ""
                last_src_translated = ""

            try:
                chunk = self.audio_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            rms = float(np.sqrt(np.mean(chunk * chunk)))
            chunk_sec = len(chunk) / TARGET_SR

            if not in_speech:
                pre_roll.append(chunk)
                if rms >= RMS_ACTIVE:
                    in_speech = True
                    silence_sec = 0.0
                    speech_chunks = list(pre_roll)
                    speech_samples = sum(len(c) for c in speech_chunks)
                    last_infer_at = time.monotonic() - INFER_INTERVAL_SEC
                continue

            speech_chunks.append(chunk)
            speech_samples += len(chunk)
            if rms < RMS_SILENT:
                silence_sec += chunk_sec
            else:
                silence_sec = 0.0

            now = time.monotonic()
            reached_max = speech_samples >= MAX_BUF_SAMPLES
            reached_silence = silence_sec >= FINALIZE_SILENCE_SEC

            if reached_silence or reached_max:
                if speech_samples >= MIN_WINDOW_SAMPLES // 2:
                    buf = np.concatenate(speech_chunks)
                    try:
                        run_pass(buf, is_final=True)
                    except Exception as exc:
                        logging.warning(f"Whisper final transcribe error: {exc}")
                if reached_max:
                    tail = np.concatenate(speech_chunks)[-OVERLAP_SAMPLES:]
                    speech_chunks = [tail]
                    speech_samples = len(tail)
                    silence_sec = 0.0
                    last_infer_at = time.monotonic()
                else:
                    speech_chunks = []
                    speech_samples = 0
                    in_speech = False
                    silence_sec = 0.0
                    pre_roll.clear()
                    last_orig_emitted = ""
                    last_src_translated = ""
                continue

            if speech_samples >= MIN_WINDOW_SAMPLES and (now - last_infer_at) >= INFER_INTERVAL_SEC:
                last_infer_at = now
                buf = np.concatenate(speech_chunks)
                try:
                    run_pass(buf, is_final=False)
                except Exception as exc:
                    logging.warning(f"Whisper streaming transcribe error: {exc}")

    async def run(self):
        import websockets

        self.loop = asyncio.get_running_loop()
        while self.running:
            try:
                async with websockets.connect(self.ws_url) as ws:
                    self.ws = ws
                    await ws.send(json.dumps({"cmd": "hello", "role": "whisper"}))
                    await ws.send(json.dumps({
                        "cmd": "whisper_status",
                        "connected": True,
                        "loading": self.model is None,
                        "model": self.model_size,
                        "device": self.actual_device,
                        "lang": self.hysteresis.locked_lang,
                        "lang_label": LANG_LABELS.get(self.hysteresis.locked_lang, ""),
                    }, ensure_ascii=False))

                    if self.model is None:
                        model, dev, _ = await self.loop.run_in_executor(
                            None, load_whisper_model, self.model_size, self.device_pref
                        )
                        self.model = model
                        self.actual_device = dev
                        await ws.send(json.dumps({
                            "cmd": "whisper_status",
                            "connected": True,
                            "loading": False,
                            "model": self.model_size,
                            "device": self.actual_device,
                            "lang": self.hysteresis.locked_lang,
                            "lang_label": LANG_LABELS.get(self.hysteresis.locked_lang, ""),
                        }, ensure_ascii=False))

                        threading.Thread(target=self.audio_capture_loop, daemon=True).start()
                        threading.Thread(target=self.transcribe_loop, daemon=True).start()

                    async for raw in ws:
                        if not isinstance(raw, str) or not raw.startswith("{"):
                            continue
                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        cmd = msg.get("cmd")
                        if cmd == "whisper_control":
                            new_mode = str(msg.get("mode") or "").strip().lower()
                            if new_mode in ("original", "translation"):
                                self.mode = new_mode
                        elif cmd == "whisper_stop":
                            self.running = False
                            break
                    break
            except Exception as exc:
                self.ws = None
                if not self.running:
                    break
                logging.warning(f"Whisper WS reconnecting: {exc}")
                await asyncio.sleep(0.8)
        self.running = False


def main():
    parser = argparse.ArgumentParser(description="Taskbar Liquid Lyrics Whisper Sidecar")
    parser.add_argument("--ws", default="ws://127.0.0.1:8974")
    parser.add_argument("--mode", default="original", choices=["original", "translation"])
    parser.add_argument("--model", default="small", choices=["small", "medium"])
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [whisper] %(levelname)s %(message)s")
    worker = WhisperSidecar(args.ws, args.mode, args.model, args.device)
    try:
        asyncio.run(worker.run())
    except KeyboardInterrupt:
        worker.running = False


if __name__ == "__main__":
    main()
