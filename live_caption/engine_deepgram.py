"""Deepgram live engine: speech recognition by Deepgram nova-3 streaming instead of Gemini.

Everything after the English text is shared with the Gemini stable engine (offline + Gemini
translation, caption window, second listening pass, accurate transcript), so the two can be
compared on the same tests. Deepgram sends word-level interim results and closes a sentence at
a pause (`speech_final`, or `UtteranceEnd` as a backup).
"""
import asyncio
import threading
from collections import deque
import json
import time
from urllib.parse import urlencode

import websockets

from .audio import AutoGain, rms
from .engine_gemini import SILENCE_100MS
from .languages import ends_sentence, fix_text, joiner, units, vocab_params
from .languages import get as get_lang
from .engine_gemini_stable import GeminiStableEngine

DG_WS = "wss://api.deepgram.com/v1/listen"


class DeepgramEngine(GeminiStableEngine):
    LABEL = "Deepgram"
    def __init__(self, cfg, audio_q, emit, translator=None):
        super().__init__(cfg, audio_q, emit, translator)
        self.model = cfg.get("deepgram_live_model", "nova-3")
        self._segs: list = []      # finalised pieces of the sentence being spoken
        # Ngôn ngữ người nói › Tự động: start in English, detect in the background (langdetect.py)
        self._auto = cfg.get("source_lang", "en") == "auto"
        self._det_vote, self._det_switched = None, False  # language detection hysteresis
        self._det_buf = deque(maxlen=self.DETECT_CHUNKS * 2)
        self._det_busy, self._det_next, self._det_checks = False, 0.0, 0
        self._pending_lang = None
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
        if self.cfg.get("profile", "meeting") == "meeting" and self.lang == "en":  # English topic words + Singlish
            from .translate import DEFAULT_TOPIC, topic_keyterms
            terms += [t for t in topic_keyterms(self.cfg.get("topic", DEFAULT_TOPIC))
                      if t.lower() not in {x.lower() for x in terms}]
            terms += ["lah", "jialat"]
        lang = get_lang(self.lang)
        self.model = self.cfg.get("deepgram_live_model") or lang.dg_model  # per language (languages.py)
        params = [("model", self.model), ("language", lang.deepgram), ("encoding", "linear16"), ("sample_rate", "16000"),
                  ("channels", "1"), ("interim_results", "true"), ("smart_format", "true"), ("punctuate", "true"),
                  ("endpointing", str(self.cfg.get("deepgram_endpointing_ms", 300))),
                  ("utterance_end_ms", "1000"), ("vad_events", "true")]
        if self.cfg.get("speaker_labels", False):  # off and hidden since 04/12/2026: too often wrong live
            params.append(("diarize", "true"))  # each word gets a speaker number: "Người 1 / 2" on screen
        params += vocab_params(self.model, terms)
        return DG_WS + "?" + urlencode(params)

    async def _session(self):
        headers = {"Authorization": f"Token {self.cfg['deepgram_api_key']}"}
        async with websockets.connect(self._url(), additional_headers=headers, max_size=None, open_timeout=15) as ws:
            name = get_lang(self.lang).name_vi + (" (tự nhận)" if self._auto else "")
            self.emit("status", f"● Sẵn sàng · đang nghe {name} (Deepgram)")
            sender = asyncio.create_task(self._dg_send(ws))
            try:
                await self._dg_receive(ws)
            finally:
                sender.cancel()
        if self._pending_lang:
            # language detected (langdetect.py): finish the open sentence, then the caller reconnects
            # at once and _url() uses the new language
            if self._segs:
                self._end_sentence()
            self.lang, self._pending_lang = self._pending_lang, None
            self.cfg["_lang"] = self.lang
            self._det_buf.clear()
            # lines heard in the wrong language must not be in the second pass's window: aligned
            # against the new language they made it worse (ja-tokyo auto: 93.1 -> 91.8%)
            self._recent_turns.clear()

    # ------------------------------------------------------------------ language detection (Tự động)
    DETECT_CHUNKS = 30   # 3 s of speech (100 ms chunks) per check: earlier switch, less text lost
    VOICE_RMS = 0.008    # a chunk louder than this counts as speech

    def _feed_detector(self, chunk):
        if rms(chunk) > self.VOICE_RMS:
            self._det_buf.append(chunk.tobytes())
        if self._det_busy or len(self._det_buf) < self.DETECT_CHUNKS or time.time() < self._det_next:
            return
        self._det_busy = True
        pcm = b"".join(list(self._det_buf)[-self.DETECT_CHUNKS:])

        def run():
            from .langdetect import detect
            try:
                code, _conf = detect(self.cfg["deepgram_api_key"], pcm, self.lang)
                if code == self.lang:
                    self._det_vote, self._det_switched = None, True  # first check confirmed the language
                elif not self._det_switched or self._det_vote == code:
                    # the first guess decides at once (start-up language is only a default); after that
                    # two checks in a row must agree, so one odd window (music, a name) does not flip the
                    # language back (04/12/2026: ja-tokyo went ja -> en -> ja in 25 s)
                    self._pending_lang, self._det_vote, self._det_switched = code, None, True
                else:
                    self._det_vote = code
            except Exception as e:
                print("language detection:", repr(e))
            finally:
                self._det_checks += 1
                # often at the start (the first guess decides the session), then every 30 s
                self._det_next = time.time() + (10 if self._det_checks < 3 else 30)
                self._det_busy = False
        threading.Thread(target=run, daemon=True).start()

    async def _dg_send(self, ws):
        agc = AutoGain() if self.cfg.get("auto_gain", True) else (lambda x: x)
        last_audio = time.time()
        while not self._stop.is_set():
            pcm = await asyncio.to_thread(self._get_audio)
            # Loopback sends nothing during silence; Deepgram needs to hear it to close sentences.
            chunk = agc(pcm) if pcm is not None else SILENCE_100MS
            if self._auto and pcm is not None:
                self._feed_detector(chunk)
                if self._pending_lang:
                    break  # another language: close this stream, _session reopens it in that language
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
                text = fix_text(self.lang, self._clean(alt.get("transcript", "")) or "")
                if msg.get("is_final"):
                    runs = self._speaker_runs(alt.get("words") or [])
                    if not runs:  # no diarize: the whole piece, as before
                        runs = [(None, text)] if text else []
                    for spk, piece in runs:
                        piece = fix_text(self.lang, self._clean(piece) or "")
                        if not piece:
                            continue
                        if self._segs and spk is not None and self._seg_spk is not None and spk != self._seg_spk:
                            self._end_sentence()  # another person speaks: their words start a new line
                        self._segs.append(piece)
                        if self._seg_spk is None:
                            self._seg_spk = spk
                    shown = self._joined(self._segs)
                else:
                    shown = self._joined(self._segs + ([text] if text else []))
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
        text = self._joined(self._segs).strip()
        n = units(text)  # words; Chinese/Japanese characters count half (languages.py)
        return n >= int(self.cfg.get("deepgram_max_words", 16)) or (
            n >= int(self.cfg.get("deepgram_min_words", 8)) and ends_sentence(text))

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

    @staticmethod
    def _joined(parts) -> str:
        """Finished pieces as one text: spaces between words, none between Chinese/Japanese characters."""
        out = ""
        for p in parts:
            out += (joiner(out, p) if out else "") + p
        return out

    def _end_sentence(self):
        text = self._joined(self._segs).strip()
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
        if self.second_pass:  # re-listen for accuracy; works per character for Chinese/Japanese
            self._a_turn += 1
            self._second_audio[self._a_turn] = pcm
            self._second_q.put((self._a_turn, text, list(self.history[-2:])))
