"""Free engine: cut audio into utterances with a simple voice-activity check, send each
one to Groq Whisper (whisper-large-v3-turbo), then translate.

Latency: about 1-3 s after the speaker pauses. Free tier (Dec 2026): 20 requests/min,
7,200 audio-seconds/hour, 28,800/day (= 8 h of meetings a day).
"""
import io
import queue
import threading
import time
import wave

import numpy as np
import requests

from .audio import BLOCK_MS, SAMPLE_RATE, rms

GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# Whisper invents these on noise/silence; drop segments that are only this.
HALLUCINATIONS = {
    "thank you.", "thank you", "thanks for watching.", "thanks for watching!", "you",
    "bye.", "bye", "okay.", "so", "uh", "um", ".", "thank you very much.",
}


def _wav_bytes(pcm: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class GroqEngine:
    def __init__(self, cfg, audio_q: queue.Queue, emit, translator):
        self.cfg = cfg
        self.audio_q = audio_q
        self.emit = emit
        self.translator = translator
        self.api_key = cfg.get("groq_api_key", "")
        self.model = cfg.get("groq_stt_model", "whisper-large-v3-turbo")
        self.threshold = float(cfg.get("vad_threshold", 0.008))
        self.silence_ms = int(cfg.get("vad_silence_ms", 700))
        self.max_seg_ms = int(cfg.get("max_segment_ms", 12000))
        self.segments: queue.Queue = queue.Queue()
        self.history: list[str] = []
        self._stop = threading.Event()
        self._req_times: list[float] = []
        self.session = requests.Session()

    def start(self):
        threading.Thread(target=self._segmenter, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
        if type(self) is GroqEngine:
            self.emit("status", f"Groq {self.model} · ready, waiting for speech")

    def stop(self):
        self._stop.set()

    # --- 1. split the stream into utterances -------------------------------
    def _segmenter(self):
        buf: list[np.ndarray] = []
        preroll: np.ndarray | None = None
        speech_ms = silence_ms = 0

        def flush(keep: bool):
            nonlocal buf, speech_ms, silence_ms
            if keep and buf:
                self.segments.put(np.concatenate(buf))
            buf, speech_ms, silence_ms = [], 0, 0

        while not self._stop.is_set():
            try:
                pcm = self.audio_q.get(timeout=0.3)
            except queue.Empty:
                # Windows sends no loopback data while nothing plays = silence.
                if buf:
                    flush(speech_ms >= 400)
                continue
            loud = rms(pcm) > self.threshold
            if loud:
                if not buf and preroll is not None:
                    buf.append(preroll)
                buf.append(pcm)
                speech_ms += BLOCK_MS
                silence_ms = 0
            elif buf:
                buf.append(pcm)
                silence_ms += BLOCK_MS
            preroll = pcm
            total = len(buf) * BLOCK_MS
            if buf and silence_ms >= self.silence_ms:
                flush(speech_ms >= 400)
            elif total >= self.max_seg_ms:
                flush(True)

    # --- 2. transcribe + translate ------------------------------------------
    def _wait_rate_limit(self):
        limit = int(self.cfg.get("groq_rpm", 20))
        while True:
            now = time.time()
            self._req_times = [t for t in self._req_times if now - t < 60]
            if len(self._req_times) < limit:
                self._req_times.append(now)
                return
            time.sleep(0.5)

    def _worker(self):
        while not self._stop.is_set():
            try:
                seg = self.segments.get(timeout=0.5)
            except queue.Empty:
                continue
            # If we fell behind, merge waiting segments into one request.
            parts = [seg]
            while not self.segments.empty() and sum(len(p) for p in parts) < SAMPLE_RATE * 25:
                parts.append(self.segments.get_nowait())
            pcm = np.concatenate(parts)
            self.emit("en_partial", "…")
            try:
                self._wait_rate_limit()
                text = self._transcribe(pcm)
            except Exception as e:
                self.emit("en_partial", "")
                self.emit("error", f"STT error: {e}")
                continue
            self.emit("en_partial", "")
            if not text:
                continue
            self.emit("en_final", text + "\n")
            try:
                vi = self.translator.translate(text, context=self.history)
                self.emit("vi_final", vi + "\n")
            except Exception as e:
                self.emit("error", f"Translate error: {e}")
            self.history = (self.history + [text])[-5:]
            self.emit("status", f"{'Local Whisper' if type(self) is not GroqEngine else 'Groq'} {self.model} · live")

    def _transcribe(self, pcm: np.ndarray) -> str:
        prompt = self.cfg.get("vocabulary", "")
        if self.history:
            prompt = (prompt + " " + " ".join(self.history[-2:])).strip()
        r = self.session.post(
            GROQ_STT_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            files={"file": ("speech.wav", _wav_bytes(pcm), "audio/wav")},
            data={
                "model": self.model,
                "language": self.cfg.get("source_language", "en"),
                "response_format": "verbose_json",
                "temperature": "0",
                "prompt": prompt[-800:],
            },
            timeout=30,
        )
        if r.status_code == 429:
            raise RuntimeError("Groq rate limit hit (free tier). Waiting…")
        r.raise_for_status()
        data = r.json()
        texts = []
        for s in data.get("segments") or [{"text": data.get("text", "")}]:
            if s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.7:
                continue
            texts.append(s.get("text", "").strip())
        text = " ".join(t for t in texts if t).strip()
        if text.lower() in HALLUCINATIONS:
            return ""
        return text
