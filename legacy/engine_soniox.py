"""Paid but cheap engine: Soniox real-time WebSocket with built-in EN->VI translation.

Words appear while the person is still talking (partial text), the translation follows
within ~1 s. About US$0.12-0.18 per hour of audio (Dec 2026, check soniox.com/pricing).
"""
import asyncio
import json
import queue
import threading
import time

import websockets

SONIOX_URL = "wss://stt-rt.soniox.com/transcribe-websocket"


class SonioxEngine:
    def __init__(self, cfg, audio_q: queue.Queue, emit, translator=None):
        self.cfg = cfg
        self.audio_q = audio_q
        self.emit = emit
        self._stop = threading.Event()
        self.en_final = ""
        self.vi_final = ""
        self.last_speaker = None

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._run_forever()), daemon=True).start()

    def stop(self):
        self._stop.set()

    def _config(self):
        cfg = {
            "api_key": self.cfg["soniox_api_key"],
            "model": self.cfg.get("soniox_model", "stt-rt-v6"),
            "audio_format": "pcm_s16le",
            "sample_rate": 16000,
            "num_channels": 1,
            "language_hints": self.cfg.get("language_hints", ["en"]),
            "enable_endpoint_detection": True,
            # Same options the "Interpreter" extension uses: who is speaking + code-switching
            # (Singaporeans may mix in Mandarin/Malay).
            "enable_speaker_diarization": bool(self.cfg.get("speaker_labels", True)),
            "enable_language_identification": True,
            "translation": {"type": "one_way", "target_language": self.cfg.get("target_language", "vi")},
        }
        if self.cfg.get("vocabulary"):
            cfg["context"] = {"terms": [t.strip() for t in self.cfg["vocabulary"].split(",") if t.strip()]}
        cfg.update(self.cfg.get("soniox_extra", {}))  # escape hatch for new API options
        return cfg

    async def _run_forever(self):
        backoff = 1
        while not self._stop.is_set():
            try:
                await self._session()
                backoff = 1
            except Exception as e:
                self.emit("error", f"Soniox: {e} · reconnecting in {backoff}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def _session(self):
        async with websockets.connect(SONIOX_URL, max_size=None) as ws:
            await ws.send(json.dumps(self._config()))
            self.emit("status", f"Soniox {self.cfg.get('soniox_model', 'stt-rt-v6')} · connected")
            sender = asyncio.create_task(self._send_audio(ws))
            try:
                await self._receive(ws)
            finally:
                sender.cancel()

    async def _send_audio(self, ws):
        last_sent = time.time()
        while not self._stop.is_set():
            pcm = await asyncio.to_thread(self._get_audio)
            if pcm is not None:
                await ws.send(pcm.tobytes())
                last_sent = time.time()
            elif time.time() - last_sent > 10:
                # Loopback gives no data during silence; keep the session open.
                await ws.send(json.dumps({"type": "keepalive"}))
                last_sent = time.time()
        await ws.send("")  # end of audio

    def _get_audio(self):
        try:
            return self.audio_q.get(timeout=0.5)
        except queue.Empty:
            return None

    async def _receive(self, ws):
        # Translation of utterance N can arrive after its <end>; start a new VI line only
        # once utterance N+1 has started (a final original token after <end>).
        saw_end = new_utterance = False
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("error_code"):
                raise RuntimeError(f"{msg.get('error_code')} {msg.get('error_message')}")
            en_partial, vi_partial = "", ""
            for t in msg.get("tokens", []):
                text = t.get("text", "")
                is_tr = t.get("translation_status") == "translation"
                if text == "<end>":
                    if self.en_final and not self.en_final.endswith("\n"):
                        self.en_final += "\n"
                        self.emit("en_final", "\n")
                    saw_end = True
                    continue
                if not t.get("is_final"):
                    if is_tr:
                        vi_partial += text
                    else:
                        en_partial += text
                    continue
                if is_tr:
                    if new_utterance and self.vi_final and not self.vi_final.endswith("\n"):
                        text = "\n" + text.lstrip()
                        new_utterance = False
                    self.vi_final += text
                    self.emit("vi_final", text)
                else:
                    if saw_end:
                        new_utterance, saw_end = True, False
                    spk = t.get("speaker")
                    if spk and spk != self.last_speaker:
                        sep = "\n" if self.en_final and not self.en_final.endswith("\n") else ""
                        text = f"{sep}[S{spk}] {text.lstrip()}"
                        self.last_speaker = spk
                    self.en_final += text
                    self.emit("en_final", text)
            self.emit("en_partial", en_partial)
            self.emit("vi_partial", vi_partial)
            if msg.get("finished"):
                return
