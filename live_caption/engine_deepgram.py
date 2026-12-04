"""Deepgram live engine: speech recognition by Deepgram nova-3 streaming instead of Gemini.

Everything after the English text is shared with the Gemini stable engine (offline + Gemini
translation, caption window, second listening pass, accurate transcript), so the two can be
compared on the same tests. Deepgram sends word-level interim results and closes a sentence at
a pause (`speech_final`, or `UtteranceEnd` as a backup).
"""
import asyncio
import json
import time
from urllib.parse import urlencode

import websockets

from .audio import AutoGain
from .engine_gemini import SILENCE_100MS
from .engine_gemini_stable import GeminiStableEngine

DG_WS = "wss://api.deepgram.com/v1/listen"


class DeepgramEngine(GeminiStableEngine):
    LABEL = "Deepgram"
    def __init__(self, cfg, audio_q, emit, translator=None):
        super().__init__(cfg, audio_q, emit, translator)
        self.model = cfg.get("deepgram_live_model", "nova-3")
        self._segs: list = []      # finalised pieces of the sentence being spoken
        self._seg_spk = None       # speaker of that sentence (diarize)
        self._cur_speaker = None   # speaker of the sentence being committed (read by _queue_line)
        self._last_spk = None      # Deepgram speaker number of the last committed sentence
        self._spk_words: dict = {}  # Deepgram speaker number -> words said so far
        self._spk_map: dict = {}    # established Deepgram number -> display number (Người 1, 2…)
        self._utt_pcm: list = []   # its audio (for the second listening pass)

    @property
    def client_vad(self) -> bool:
        return True  # sentences are cut by Deepgram; this keeps the second pass enabled

    def _url(self) -> str:
        terms = [t.strip() for t in self.cfg.get("vocabulary", "").split(",") if t.strip()]
        if self.cfg.get("profile", "meeting") == "meeting":
            from .translate import DEFAULT_TOPIC, topic_keyterms
            terms += [t for t in topic_keyterms(self.cfg.get("topic", DEFAULT_TOPIC))
                      if t.lower() not in {x.lower() for x in terms}]
            terms += ["lah", "jialat"]
        params = [("model", self.model), ("language", "en"), ("encoding", "linear16"), ("sample_rate", "16000"),
                  ("channels", "1"), ("interim_results", "true"), ("smart_format", "true"), ("punctuate", "true"),
                  ("endpointing", str(self.cfg.get("deepgram_endpointing_ms", 300))),
                  ("utterance_end_ms", "1000"), ("vad_events", "true")]
        if self.cfg.get("speaker_labels", False):  # off and hidden since 04/12/2026: too often wrong live
            params.append(("diarize", "true"))  # each word gets a speaker number: "Người 1 / 2" on screen
        params += [("keyterm", t) for t in terms[:50]]
        return DG_WS + "?" + urlencode(params)

    async def _session(self):
        headers = {"Authorization": f"Token {self.cfg['deepgram_api_key']}"}
        async with websockets.connect(self._url(), additional_headers=headers, max_size=None, open_timeout=15) as ws:
            self.emit("status", "● Sẵn sàng · đang nghe (Deepgram)")
            sender = asyncio.create_task(self._dg_send(ws))
            try:
                await self._dg_receive(ws)
            finally:
                sender.cancel()

    async def _dg_send(self, ws):
        agc = AutoGain() if self.cfg.get("auto_gain", True) else (lambda x: x)
        last_audio = time.time()
        while not self._stop.is_set():
            pcm = await asyncio.to_thread(self._get_audio)
            # Loopback sends nothing during silence; Deepgram needs to hear it to close sentences.
            chunk = agc(pcm) if pcm is not None else SILENCE_100MS
            data = chunk.tobytes()
            self._utt_pcm.append(data)
            if self._rec is not None:
                try:
                    self._rec.write(data)
                except ValueError:
                    pass
            await ws.send(data)
            if time.time() - last_audio > 8:
                await ws.send(json.dumps({"type": "KeepAlive"}))
                last_audio = time.time()
        await ws.send(json.dumps({"type": "CloseStream"}))

    async def _dg_receive(self, ws):
        async for raw in ws:
            msg = json.loads(raw)
            kind = msg.get("type")
            if kind == "Results":
                alt = ((msg.get("channel") or {}).get("alternatives") or [{}])[0]
                text = self._clean(alt.get("transcript", "")) or ""
                if msg.get("is_final"):
                    runs = self._speaker_runs(alt.get("words") or [])
                    if not runs:  # no diarize: the whole piece, as before
                        runs = [(None, text)] if text else []
                    for spk, piece in runs:
                        piece = self._clean(piece) or ""
                        if not piece:
                            continue
                        if self._segs and spk is not None and self._seg_spk is not None and spk != self._seg_spk:
                            self._end_sentence()  # another person speaks: their words start a new line
                        self._segs.append(piece)
                        if self._seg_spk is None:
                            self._seg_spk = spk
                    shown = " ".join(self._segs)
                else:
                    shown = " ".join(self._segs + ([text] if text else []))
                if shown:
                    with self._lock:
                        self._interim = self._interim_a = shown
                    self._interim_evt.set()
                    self.emit("en_partial", shown)
                if msg.get("speech_final") and self._segs:
                    self._end_sentence()
                elif msg.get("is_final") and self._segs and self._long_enough():
                    # Fluent speakers (a podcast) barely pause: Deepgram gave no speech_final for 40 s,
                    # the live Vietnamese line grew huge and was re-translated from scratch, taking
                    # seconds (VI p90 3.15 s). Close the sentence ourselves on finished pieces.
                    self._end_sentence()
            elif kind == "UtteranceEnd" and self._segs:
                self._end_sentence()

    def _long_enough(self) -> bool:
        """Finished pieces end a sentence and are >= deepgram_min_words (8), or are >= deepgram_max_words (16) anyway.
        04/12/2026, 90 s podcast: 25/12 words -> sentence committed p90 12.1 s late, first VI p90 13.8 s;
        16/8 -> p90 1.5 s and 3.8 s (12/5 was no faster and chopped sentences more)."""
        text = " ".join(self._segs).strip()
        n = len(text.split())
        return n >= int(self.cfg.get("deepgram_max_words", 16)) or (
            n >= int(self.cfg.get("deepgram_min_words", 8)) and text[-1:] in ".?!")

    BACKCHANNEL_WORDS = 2  # "Yeah.", "Mhmm", "Uh-huh" of the other person stay in the current line
    ESTABLISH_WORDS = 15   # words a diarize speaker number must say before it gets its own label

    def _speaker_runs(self, words):
        """A finished piece split where the speaker changes, word by word (04/12/2026, a two-person
        lesson video: taking the majority speaker of a whole piece glued "go. Let's go." of one person
        to "My mom is much more high stress" of the other). Runs of 1-2 words by someone else are short
        replies said over the speaker: they join the surrounding run instead of starting a new line."""
        if not words or not any(isinstance(w.get("speaker"), int) for w in words):
            return []
        runs = []  # [speaker, [words]]
        for w in words:
            spk = w.get("speaker")
            if runs and (spk == runs[-1][0] or not isinstance(spk, int)):
                runs[-1][1].append(w)
            else:
                runs.append([spk, [w]])
        # Live diarization sometimes invents extra speakers for a few words (a two-person video got
        # speakers 3, 4, 5 for "Yeah.", "How about"...). A speaker number counts only after it has said
        # ESTABLISH_WORDS words; until then its words stay with whoever is talking.
        for spk, ws in runs:
            if isinstance(spk, int):
                self._spk_words[spk] = self._spk_words.get(spk, 0) + len(ws)
                if spk not in self._spk_map and (self._spk_words[spk] >= self.ESTABLISH_WORDS or not self._spk_map):
                    self._spk_map[spk] = len(self._spk_map)  # display number: order of appearance
        current = self._seg_spk if self._seg_spk is not None else self._last_spk
        merged = []
        for i, (spk, ws) in enumerate(runs):
            prev_spk = merged[-1][0] if merged else current
            if spk not in self._spk_map and prev_spk is not None:
                spk = prev_spk  # not (yet) a real speaker: keep with the current one
            if len(ws) <= self.BACKCHANNEL_WORDS and prev_spk is not None and spk != prev_spk:
                if merged:
                    merged[-1][1].extend(ws)
                    continue
                spk = prev_spk  # at the start: belongs to whoever was already talking
            if merged and merged[-1][0] == spk:
                merged[-1][1].extend(ws)
            else:
                merged.append([spk, list(ws)])
        # Deepgram numbers inside the engine; the display number is used only when a line is sent out.
        return [(spk, " ".join(w.get("punctuated_word") or w.get("word", "") for w in ws)) for spk, ws in merged]

    @staticmethod
    def _speaker_of(words):
        """Speaker of a finished piece: the one who said most of its words (None without diarize)."""
        spk = [w["speaker"] for w in words if isinstance(w.get("speaker"), int)]
        return max(set(spk), key=spk.count) if spk else None

    def _end_sentence(self):
        text = " ".join(self._segs).strip()
        self._segs = []
        raw, self._seg_spk = self._seg_spk, None
        if raw is not None:
            self._last_spk = raw
        # display number (Người 1 = first established speaker); None without diarize
        self._cur_speaker = self._spk_map.get(raw, raw) if raw is not None else None
        if self._cur_speaker is not None and any(c.isalnum() for c in text):
            self.emit("speaker", self._cur_speaker)  # the English line that follows is this person's
        pcm, self._utt_pcm = b"".join(self._utt_pcm), []
        if not any(c.isalnum() for c in text):
            return
        self._commit(text)
        if self.second_pass:
            self._a_turn += 1
            self._second_audio[self._a_turn] = pcm
            self._second_q.put((self._a_turn, text, list(self.history[-2:])))
