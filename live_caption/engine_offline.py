"""Fully offline engine: nothing leaves this PC, no key, no quota.

- Speech: sherpa-onnx streaming Zipformer (English, int8), ~15% of one i5-3330 core.
  Words appear while the person talks; a sentence closes after a 0.6 s pause.
- Translation: Argos EN->VI (CTranslate2 int8), ~0.2 s per sentence, IT terms kept in English.

Accuracy is lower than Gemini (tested 02/12/2026: 23-33% word errors vs 2-10%, no punctuation,
"GitLab" -> "get lap"). Use it when the meeting must not be sent to any cloud service.
"""
import queue
import threading
import time

import numpy as np

from .audio import AutoGain

from .app import ROOT  # user data folder (repo, or next to LiveCaption.exe)
SHERPA_DIR = "models/sherpa-onnx-streaming-zipformer-en-2023-06-26"
PREFIX = "epoch-99-avg-1-chunk-16-left-128.int8.onnx"


def _tidy(text: str) -> str:
    """The model outputs UPPER CASE without punctuation: make it readable."""
    t = " ".join(text.lower().split())
    if not t:
        return t
    t = " ".join("I" if w == "i" else ("I'" + w[2:] if w.startswith("i'") else w) for w in t.split())
    return t[0].upper() + t[1:]


class OfflineEngine:
    def __init__(self, cfg, audio_q: queue.Queue, emit, translator=None):
        self.cfg, self.audio_q, self.emit = cfg, audio_q, emit
        self._stop = threading.Event()
        self.finals: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._utt = 0
        self._interim = ""
        self._interim_sent = ""
        self.fast = None

    def start(self):
        import sherpa_onnx
        from .translate import ArgosTranslator
        m = ROOT / SHERPA_DIR
        if not (m / "tokens.txt").exists():
            raise RuntimeError(f"Missing speech model in {m} (see README: offline engine)")
        self.emit("status", "Offline · loading models…")
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(m / "tokens.txt"), encoder=str(m / f"encoder-{PREFIX}"),
            decoder=str(m / f"decoder-{PREFIX}"), joiner=str(m / f"joiner-{PREFIX}"),
            num_threads=2, sample_rate=16000, feature_dim=80, decoding_method="greedy_search",
            enable_endpoint_detection=True, rule1_min_trailing_silence=2.4,
            rule2_min_trailing_silence=float(self.cfg.get("offline_pause_s", 0.6)),
            rule3_min_utterance_length=15)
        self.fast = ArgosTranslator(ROOT, self.cfg.get("vocabulary", ""))
        for target in (self._listen, self._translate_finals, self._translate_partials):
            threading.Thread(target=target, daemon=True).start()
        self.emit("status", "Offline · sherpa-onnx + Argos · live (nothing leaves this PC)")

    def stop(self):
        self._stop.set()

    def _listen(self):
        agc = AutoGain() if self.cfg.get("auto_gain", True) else (lambda x: x)
        stream = self.rec.create_stream()
        silence = np.zeros(1600, np.float32)
        shown = ""
        while not self._stop.is_set():
            try:
                pcm = agc(self.audio_q.get(timeout=0.1))
                x = pcm.astype(np.float32) / 32768.0
            except queue.Empty:
                x = silence  # loopback sends nothing while silent; the endpoint needs to hear it
            stream.accept_waveform(16000, x)
            while self.rec.is_ready(stream):
                self.rec.decode_stream(stream)
            text = _tidy(self.rec.get_result(stream))
            if text != shown:
                shown = text
                with self._lock:
                    self._interim = text
                self.emit("en_partial", text)
            if self.rec.is_endpoint(stream):
                self.rec.reset(stream)
                if text:
                    with self._lock:
                        self._utt += 1
                        self._interim = self._interim_sent = ""
                    self.emit("en_partial", "")
                    self.emit("vi_partial", "")
                    self.emit("en_final", text + "\n")
                    self.finals.put(text)
                shown = ""

    def _translate_finals(self):
        while not self._stop.is_set():
            try:
                text = self.finals.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.emit("vi_final", self.fast.translate(text) + "\n")
            except Exception as e:
                self.emit("error", f"Offline translate: {e}")

    def _translate_partials(self):
        last = 0.0
        while not self._stop.is_set():
            time.sleep(0.15)
            with self._lock:
                utt, interim, sent = self._utt, self._interim, self._interim_sent
            if len(interim.split()) < 3 or interim == sent or time.time() - last < 0.6:
                continue
            last = time.time()
            with self._lock:
                self._interim_sent = interim
            try:
                vi = self.fast.translate(interim)
            except Exception:
                continue
            with self._lock:
                if self._utt != utt:
                    continue
            self.emit("vi_partial", vi)
