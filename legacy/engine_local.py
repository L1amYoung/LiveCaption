"""Offline engine: Whisper running on this PC (faster-whisper, CPU int8). No API key, no cost,
audio never leaves the machine. Translation still uses the configured translator (Google free
by default), which sends the *text* only.

Speed on an i5-3330 (no GPU): tiny.en x5 real time, base.en x3.4 (default), small.en x0.9 (too slow).
"""
import os
from pathlib import Path

import numpy as np

from .engine_groq import HALLUCINATIONS, GroqEngine

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


class LocalWhisperEngine(GroqEngine):
    """Reuses the VAD segmenter + worker of GroqEngine; only transcription differs."""

    def __init__(self, cfg, audio_q, emit, translator):
        super().__init__(cfg, audio_q, emit, translator)
        self.model = cfg.get("local_model", "base.en")
        self._whisper = None

    def start(self):
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        self.emit("status", f"Loading local Whisper {self.model} (first run downloads it)…")
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
        # Download into ./models (plain files; Windows blocks the HF cache symlinks).
        path = download_model(self.model, output_dir=str(MODELS_DIR / self.model))
        threads = int(self.cfg.get("cpu_threads", os.cpu_count() or 4))
        self._whisper = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=threads)
        super().start()
        self.emit("status", f"Local Whisper {self.model} · ready, waiting for speech")

    def _wait_rate_limit(self):
        pass  # no API limits offline

    def _transcribe(self, pcm: np.ndarray) -> str:
        audio = pcm.astype(np.float32) / 32768.0
        prompt = self.cfg.get("vocabulary", "")
        if self.history:
            prompt = (prompt + " " + " ".join(self.history[-2:])).strip()
        segments, _ = self._whisper.transcribe(
            audio, language="en" if self.model.endswith(".en") else self.cfg.get("source_language", "en"),
            beam_size=1, initial_prompt=prompt[-600:] or None, condition_on_previous_text=False,
        )
        texts = [s.text.strip() for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.7)]
        text = " ".join(t for t in texts if t).strip()
        return "" if text.lower() in HALLUCINATIONS else text
