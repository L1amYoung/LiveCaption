"""Gemini Live Translate engine (Google AI Studio key).

Streams 16 kHz PCM over the Live API WebSocket to `gemini-3.5-live-translate-preview`, which
returns the English transcript and the Vietnamese translation as phrase-sized fragments
(~0.5 s apart). Protocol learnt from the "Live Caption Translator" extension (see ANALYSIS.md).

Measured (Dec 2026, TTS sample): setup 0.9 s; first words ~2 s after speech starts;
translation trails the source by ~0.5 s.
"""
import asyncio
import base64
import json
import queue
import threading
import time

import numpy as np
import websockets

from .audio import AutoGain

HOST = "wss://generativelanguage.googleapis.com"
WS_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
SILENCE_100MS = np.zeros(1600, np.int16)
# The server sends no turnComplete in practice, so we break lines on pauses ourselves.
LINE_BREAK_GAP_S = 1.2
# During silence the model sometimes emits a lone "Good." / "Right." that nobody said.
FILLER_GAP_S = 2.0
FILLERS = {"good", "right", "okay", "ok", "yeah", "mm", "mhm", "mmhmm", "hmm", "uh", "um",
           "tốt", "đúng", "được", "được rồi", "ừ", "vâng", "ừm", "ờ"}


def _norm(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum() or c == " ").strip()


LANG_NAMES = {"vi": "Vietnamese", "en": "English", "zh": "Chinese", "ms": "Malay", "ja": "Japanese", "ko": "Korean"}


class GeminiLiveEngine:
    def __init__(self, cfg, audio_q: queue.Queue, emit, translator=None):
        self.cfg = cfg
        self.audio_q = audio_q
        self.emit = emit
        self.model = cfg.get("gemini_model", "gemini-3.5-live-translate-preview")
        self.target = cfg.get("target_language", "vi")
        self._stop = threading.Event()
        self.en_final = ""
        self.vi_final = ""
        self._last: dict[str, float] = {}

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._run_forever()), daemon=True).start()

    def stop(self):
        self._stop.set()

    def _setup(self):
        hint = (f"The speakers are in a business meeting, often with a Singapore English accent. "
                f"Translate their speech into {LANG_NAMES.get(self.target, self.target)}. "
                f"Keep names, product names and IT terms (API, staging, production, sprint, deploy) as they are.")
        if self.cfg.get("vocabulary"):
            hint += f" Names and terms you may hear: {self.cfg['vocabulary']}."
        return {"setup": {
            "model": f"models/{self.model}",
            "systemInstruction": {"parts": [{"text": hint}]},
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            "generationConfig": {
                # TEXT (default): first words ~0.7 s after speech, fuller translation.
                # AUDIO: the model also speaks (we only show its transcript), ~2.5 s, drops phrases.
                "responseModalities": [self.cfg.get("gemini_modality", "TEXT")],
                "translationConfig": {"targetLanguageCode": self.target, "echoTargetLanguage": False},
            },
        }}

    async def _run_forever(self):
        backoff = 1
        while not self._stop.is_set():
            try:
                await self._session()
                backoff = 1  # normal end (goAway / session limit): reconnect at once
            except Exception as e:
                self.emit("error", f"Gemini: {str(e)[:160]} · reconnecting in {backoff}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def _session(self):
        url = f"{HOST}{WS_PATH}?key={self.cfg['gemini_api_key']}"
        async with websockets.connect(url, max_size=None, open_timeout=15) as ws:
            await ws.send(json.dumps(self._setup()))
            first = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if "setupComplete" not in first:
                raise RuntimeError(f"setup rejected: {str(first)[:160]}")
            self.emit("status", "● Sẵn sàng · đang nghe (Gemini)")
            sender = asyncio.create_task(self._send_audio(ws))
            try:
                await self._receive(ws)
            finally:
                sender.cancel()

    def _get_audio(self):
        try:
            return self.audio_q.get(timeout=0.1)
        except queue.Empty:
            return None

    async def _send_audio(self, ws):
        # Windows loopback delivers nothing while the call is silent. Gemini needs to *hear*
        # the silence to close a sentence, so we fill gaps with real-time zeros.
        agc = AutoGain() if self.cfg.get("auto_gain", True) else (lambda x: x)
        while not self._stop.is_set():
            pcm = await asyncio.to_thread(self._get_audio)
            chunk = agc(pcm) if pcm is not None else SILENCE_100MS
            await ws.send(json.dumps({"realtimeInput": {"audio": {
                "data": base64.b64encode(chunk.tobytes()).decode(),
                "mimeType": "audio/pcm;rate=16000"}}}))
        await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))

    def _add(self, kind: str, text: str):
        """Append a fragment: new line after a pause, drop lone filler words."""
        now = time.time()
        gap = now - self._last.get(kind, 0)
        self._last[kind] = now
        if gap >= FILLER_GAP_S and _norm(text) in FILLERS:
            return
        attr = kind  # "en_final" / "vi_final" are also the attribute names
        cur = getattr(self, attr)
        if cur and gap >= LINE_BREAK_GAP_S and not cur.endswith("\n"):
            text = "\n" + text.lstrip()
        setattr(self, attr, cur + text)
        self.emit(kind, text)

    async def _receive(self, ws):
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("error"):
                raise RuntimeError(msg["error"])
            if "goAway" in msg:  # server will close soon (session length limit)
                self.emit("status", "Gemini · renewing session…")
                return
            sc = msg.get("serverContent") or {}
            src = (sc.get("inputTranscription") or msg.get("inputTranscription") or {}).get("text")
            dst = (sc.get("outputTranscription") or msg.get("outputTranscription") or {}).get("text")
            if src:
                self._add("en_final", src)
            if dst:
                self._add("vi_final", dst)
            if sc.get("turnComplete"):
                for kind, attr in (("en_final", "en_final"), ("vi_final", "vi_final")):
                    if getattr(self, attr) and not getattr(self, attr).endswith("\n"):
                        setattr(self, attr, getattr(self, attr) + "\n")
                        self.emit(kind, "\n")
