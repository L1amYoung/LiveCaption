"""Gemini engine built only on stable (non-preview) models.

1. `gemini-3.5-transcribe-live` (Live API) streams the English transcript: interim text
   ~0.5 s after the words are spoken, and a final sentence when the speaker pauses.
2. Translation, hybrid by default:
   - the sentence being spoken is translated OFFLINE (Argos, ~0.2 s) every ~0.6 s;
   - a finished sentence shows its offline translation at once, then the Gemini translation
     (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`, 1-3 s) replaces it in place;
   - "translator": "offline" skips Gemini; without the offline model it works as before
     (Gemini, Google as last resort, partials only when quota is spare).
"""
import asyncio
import base64
import json
import re
import queue
import threading
import time


from .audio import AutoGain, rms
from .engine_gemini import SILENCE_100MS, GeminiLiveEngine
from .languages import get as get_lang, joiner, tokens, units, vocab_params
from .translate import GeminiTranslator


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


# CJK full stops end a sentence without a following space (languages.py)
_ENDS_SENTENCE = re.compile(r"[.!?。！？][\"')\]」』]*\s*$")
_SENTENCE_STOP = re.compile(r"[.!?][\"')\]]*(?=\s)|[。！？][」』]*")
_CJK = re.compile(r"[　-ヿ㐀-鿿가-힯＀-￯]+")


def _split_by_lines(lines: list, heard: str) -> list:
    """`heard` transcribes the audio of all `lines` together. Cut it back into one piece per line,
    by aligning words, so every line of the window can be corrected (not only the last one)."""
    import difflib
    raw = tokens(heard)  # words; single characters for Chinese/Japanese (no spaces there)
    b = [_tok(w) for w in raw]
    a, bounds = [], []
    for line in lines:
        a += [_tok(w) for w in tokens(line)]
        bounds.append(len(a))
    ops = difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()

    def to_b(i):  # position between words in `a` -> position in `b`
        if i >= len(a):
            return len(b)
        for op, i1, i2, j1, j2 in ops:
            if i1 <= i < i2 or (i1 == i2 == i):
                if i == i1:
                    return j1
                if op == "equal":
                    return j1 + (i - i1)
                return j1 + round((i - i1) * (j2 - j1) / max(1, i2 - i1))
        return len(b)

    # Words heard after the last matching word belong to the NEXT sentence: its first words are
    # already in the audio when a sentence is closed. Keeping them duplicated text on screen
    # ("for the day if you are" twice) and left cut words ("jag" for "jaguars"), tested 03/12/2026.
    equal = [(i2, j2) for op, i1, i2, j1, j2 in ops if op == "equal"]
    if equal:
        last_a, last_b = equal[-1]
        # keep as many words after the last match as the old text had there (a corrected last word,
        # "law" -> "lah"), but not more
        last_match = min(len(b), last_b + (len(a) - last_a))
    else:
        last_match = len(b)
    out, start = [], 0
    for n, end in enumerate(bounds):
        stop = last_match if n == len(bounds) - 1 else to_b(end)
        out.append("".join(raw[to_b(start):max(to_b(start), stop)]).strip())
        start = end
    return out


def _tail_after(prev_text: str, heard: str) -> str:
    """`heard` transcribes previous turns + the current one. Return the part of `heard` after the
    words that match `prev_text` (aligned word by word, so small differences are fine)."""
    import difflib
    raw = heard.split()
    a = [_tok(w) for w in prev_text.split()]
    b = [_tok(w) for w in raw]
    if not a:
        return heard
    end_b = None
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if i2 >= len(a):  # the block that contains the last previous word
            if op == "equal":
                end_b = j1 + (len(a) - i1)
            elif op == "delete":
                end_b = j1
            else:
                end_b = j2 if i2 == len(a) and op == "replace" else j1 + (len(a) - i1)
            break
    if end_b is None:
        return ""
    return " ".join(raw[end_b:]).strip()


def _tok(word: str) -> str:
    """One word without punctuation/case (keeps positions, unlike _words)."""
    return "".join(c for c in word.lower() if c.isalnum())


def _words(text: str) -> list:
    """Lower-case words without punctuation, for comparing transcripts."""
    out = []
    for w in tokens(text.lower()):  # Chinese/Japanese: one character per "word"
        w = "".join(c for c in w if c.isalnum() or c == "'")
        if w:
            out.append(w)
    return out


class GeminiStableEngine(GeminiLiveEngine):
    LABEL = "Gemini"
    def __init__(self, cfg, audio_q: queue.Queue, emit, translator=None, fast=None):
        super().__init__(cfg, audio_q, emit)
        self.model = cfg.get("gemini_stt_model", "gemini-3.5-transcribe-live")
        self.fast = fast  # offline translator (ArgosTranslator) or None
        if cfg.get("translator") == "offline" and fast is not None:
            self.translator = fast
        elif isinstance(translator, GeminiTranslator):
            self.translator = translator
        else:
            from .translate import translate_models
            models, custom = translate_models(cfg)  # Cài đặt › Nâng cao: Gemini models + own endpoint
            self.translator = GeminiTranslator(
                cfg.get("gemini_api_key", ""), models,
                cfg.get("vocabulary", ""), cfg.get("target_language", "vi"),
                rpm=int(cfg.get("gemini_rpm", 14)), fallback=fast, custom=custom)
        if isinstance(self.translator, GeminiTranslator):
            self.translator.profile = cfg.get("profile", "meeting")  # "game": dialogue style, 6 lines of context
        # Source language of this session (languages.py). "auto" starts as English until detected.
        src = cfg.get("source_lang", "en")
        self.lang = "en" if src == "auto" else get_lang(src).code
        cfg["_lang"] = self.lang  # read by the accurate transcript at the end
        self._next_line = 0
        self._line_gen: dict = {}  # line -> number of the latest translation request (see _translate_worker)
        self._line_q: dict = {}    # line -> quality of the translation on screen
        self._q_lock = threading.Lock()
        self._draft_for = None     # line id the live Gemini draft (vi_partial) belongs to
        self._merged_into: dict = {}  # line -> the line it was translated together with
        self._merge_group: dict = {}  # that line -> the lines merged into it
        self._topic_now = "general"  # detected topic when cfg["topic"] == "auto"
        self._turn_committed: list = []
        self._vi_cache: dict = {}  # sentence -> offline translation
        from concurrent.futures import ThreadPoolExecutor
        self._fast_pool = ThreadPoolExecutor(max_workers=1)  # runs the tail translation beside the chunk one
        self._carry, self._carry_since = "", 0.0  # unfinished sentence waiting for the next line
        self._line_utt: dict = {}    # translated line id -> utterance it covers (last one)
        self._line_time: dict = {}   # line id -> when it was queued
        self._gemini_shown: set = set()
        self._partial_utt = -1       # utterance the Vietnamese partial currently shows  # words committed early (interim reset) in the current turn
        self.fast_q: queue.Queue = queue.Queue()
        self.partials = bool(cfg.get("translate_partials", True))
        self.finals: queue.Queue = queue.Queue()
        self.history: list[str] = []
        self._utt = 0              # id of the sentence being spoken
        self._interim = ""         # its interim text (best of main + shadow session)
        self._interim_a = ""       # interim text of the main session only
        self._a_turn = 0           # turn counter (second listening pass)
        self._interim_evt = threading.Event()  # set whenever the interim text changes
        # Second listening pass (accuracy): audio of each turn -> text model -> corrected line.
        self.second_pass = bool(cfg.get("second_pass", True))
        self._second_q: queue.Queue = queue.Queue()
        self._second_audio: dict = {}  # turn -> PCM bytes
        self._turn_pcm: list = []
        self._line_unit: dict = {}     # translated line id -> English text it covers
        self._recent_turns: list = []  # [text as now shown, PCM] of the last turns (second-pass window)
        # Meeting recording for the accurate transcript (accurate.py), only with a Deepgram key.
        self._rec = None
        self.recording_path = None
        if cfg.get("accurate_transcript", True) and cfg.get("deepgram_api_key"):
            from .app import ROOT
            folder = ROOT / cfg.get("transcript_dir", "transcripts")
            folder.mkdir(parents=True, exist_ok=True)
            self.recording_path = folder / f".recording_{time.strftime('%Y%m%d_%H%M%S')}.pcm"
            self._rec = open(self.recording_path, "wb")
        self._interim_sent = ""    # interim text last sent for partial translation
        self._last_partial = 0.0
        self._lock = threading.Lock()
        self._turn_closed = threading.Event()  # set when the server confirms a turn ended

    def stop(self):
        super().stop()
        rec, self._rec = self._rec, None
        if rec is not None:
            rec.close()

    def start(self):
        # Load the offline model here (start() runs off the UI thread; first load ~9 s from disk).
        if self.fast is None and self.cfg.get("offline_translation", False):
            from .translate import make_offline_translator
            try:
                from .app import ROOT
                self.fast = make_offline_translator(self.cfg, ROOT)
            except Exception as e:
                self.emit("error", f"Offline translator not loaded: {e}")
            if self.fast is not None:
                if self.cfg.get("translator") == "offline":
                    self.translator = self.fast
                elif isinstance(self.translator, GeminiTranslator):
                    self.translator.fallback, self.translator.fallback_name = self.fast, "offline"
        if self.cfg.get("live_partials", True):
            # load the offline draft model now, while the stream connects (first draft waited 2.7 s, 07/12)
            threading.Thread(target=self._offline_draft, daemon=True).start()
        super().start()
        threading.Thread(target=self._translate_worker, daemon=True).start()
        if self.fast is not None:
            threading.Thread(target=self._fast_partials, daemon=True).start()
            threading.Thread(target=self._fast_finals, daemon=True).start()
            if isinstance(self.translator, GeminiTranslator):
                # The offline line is already on screen, so Gemini may take its time.
                self.translator.hedge_s, self.translator.give_up_s = 2.5, 8.0
        if isinstance(self.translator, GeminiTranslator) and self.cfg.get("live_partials", True):
            # drafts while speaking; with Argos (English only) _fast_partials does English, this the rest
            threading.Thread(target=self._gemini_partials, daemon=True).start()
        if self.second_pass and self.client_vad:
            threading.Thread(target=self._second_pass, daemon=True).start()

    def _setup(self):
        if self.client_vad:
            # We mark speech turns ourselves (see _send_audio): every sample is inside a turn,
            # so the server can never skip speech it failed to detect.
            vad = {"disabled": True}
        else:
            # Server VAD tuned for meetings. With the default ~1.1 s end-of-speech wait the first
            # words of the next speaker ("Yes, …") were dropped. Weakness: quiet, noisy phone
            # audio is not detected at all (10 s of speech lost in the 02/12/2026 test).
            vad = {"silenceDurationMs": 400, "prefixPaddingMs": 300,
                   "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                   "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH"}
            vad.update(self.cfg.get("gemini_vad", {}))
        # Without a language the model guesses per turn: on a sung English song it wrote Chinese
        # ("再不穿终夜的", seen 02/12/2026). Pin the source language ([] = let it guess).
        langs = self.cfg.get("gemini_language_codes", [get_lang(self.lang).gemini])
        transcription = {"languageCodes": langs} if langs else {}
        return {"setup": {"model": f"models/{self.model}", "inputAudioTranscription": transcription,
                          "realtimeInputConfig": {"automaticActivityDetection": vad}}}

    @property
    def client_vad(self) -> bool:
        return self.cfg.get("gemini_vad_mode", "client") == "client"

    async def _send_audio(self, ws):
        if not self.client_vad:
            return await super()._send_audio(ws)
        # Always inside a turn. A turn is closed (and a new one opened at once) when the speaker
        # pauses, so the server returns that sentence. Long monologues are cut at a quiet moment.
        agc = AutoGain() if self.cfg.get("auto_gain", True) else (lambda x: x)
        pause_ms = int(self.cfg.get("vad_pause_ms", 500))
        # Non-stop speech or music never has a real pause. Long turns were a disaster (tested on a
        # fast rap video: 30 s turns, the server reset its interim text and 133 words vanished).
        # So after soft_ms we cut at the next dip in loudness, and always by hard_ms.
        soft_ms = int(self.cfg.get("max_turn_ms", 7000))
        hard_ms = int(self.cfg.get("hard_turn_ms", 12000))
        recent: list = []  # loudness of the last 2 s
        noise = 0.01
        speech_ms = silence_ms = turn_ms = 0
        # The server ignores an activityStart that arrives while it is still closing the previous
        # turn (tested: the next sentence was lost). So after activityEnd we hold the audio until
        # the server reports ACTIVITY_END, then open the new turn and send the held audio.
        held: list = []
        waiting_since = None

        async def send(obj):
            await ws.send(json.dumps({"realtimeInput": obj}))
            if "activityStart" in obj:
                with self._lock:
                    self._a_turn += 1
                    self._turn_pcm = []
            elif "activityEnd" in obj and self._turn_pcm:
                # Hand this turn's audio to the second listening pass (see _second_pass).
                self._second_audio[self._a_turn] = b"".join(self._turn_pcm)
                self._turn_pcm = []

        def audio_msg(chunk):
            if self.second_pass:
                self._turn_pcm.append(chunk.tobytes())
            if self._rec is not None:
                try:
                    self._rec.write(chunk.tobytes())  # for the accurate transcript after the meeting
                except ValueError:
                    pass  # closed while stopping
            return {"audio": {"data": base64.b64encode(chunk.tobytes()).decode(),
                              "mimeType": "audio/pcm;rate=16000"}}

        self._turn_closed.clear()
        await send({"activityStart": {}})
        while not self._stop.is_set():
            pcm = await asyncio.to_thread(self._get_audio)
            chunk = agc(pcm) if pcm is not None else SILENCE_100MS
            if waiting_since is not None:
                held.append(chunk)
                if self._turn_closed.is_set() or time.time() - waiting_since > 3:
                    await send({"activityStart": {}})
                    for c in held:
                        await send(audio_msg(c))
                    held, waiting_since = [], None
            else:
                await send(audio_msg(chunk))
            r = rms(chunk)
            noise = min(r, noise * 1.002) if r < noise else noise * 1.002  # slow noise-floor follower
            noise = max(noise, 0.002)
            loud = r > max(0.02, noise * 3)
            turn_ms += 100
            if loud:
                speech_ms += 100
                silence_ms = 0
            else:
                silence_ms += 100
            recent = (recent + [r])[-20:]
            dip = len(recent) >= 10 and r < 0.6 * sorted(recent)[len(recent) // 2]
            end_of_sentence = speech_ms >= 300 and silence_ms >= pause_ms
            too_long = speech_ms > 0 and ((turn_ms >= soft_ms and (not loud or dip)) or turn_ms >= hard_ms)
            if waiting_since is None and (end_of_sentence or too_long):
                self._turn_closed.clear()
                await send({"activityEnd": {}})
                waiting_since = time.time()
                speech_ms = silence_ms = turn_ms = 0
            elif speech_ms == 0 and turn_ms >= 2000:
                turn_ms = 0  # nothing said yet: keep the open turn, just reset its clock
        await send({"activityEnd": {}})

    # (A "dual session" experiment, two staggered Gemini sessions to get interim text twice as
    # often, was tried on 03/12/2026 and removed: accuracy fell from 3% to 11% word errors.)

    @staticmethod
    def _best(final: str, interim: str) -> str:
        """The server's final transcript sometimes drops the first or last sentence that the
        interim text already had. Keep whichever version has more words."""
        f, i = final.strip(), interim.strip()
        return i if len(i.split()) > len(f.split()) else f

    async def _receive(self, ws):
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("error"):
                raise RuntimeError(msg["error"])
            if "goAway" in msg:
                self.emit("status", "Gemini · renewing session…")
                return
            if (msg.get("voiceActivity") or {}).get("type") == "ACTIVITY_END":
                self._turn_closed.set()
            sc = msg.get("serverContent") or {}
            interim = self._clean((sc.get("interimInputTranscription") or {}).get("text"))
            final = self._clean((sc.get("inputTranscription") or {}).get("text"))
            if interim:
                with self._lock:
                    prev = self._interim_a
                if prev and self._is_reset(prev, interim):
                    # The server started a new interim without sending the final for the old one:
                    # keep the old text instead of losing it.
                    with self._lock:
                        old = self._best(prev, self._interim)
                    self._commit(old)
                    self._turn_committed += _words(old)
                with self._lock:
                    self._interim_a = self._interim = interim
                self._interim_evt.set()
                self.emit("en_partial", interim)
            if final is not None:
                with self._lock:
                    text = self._best(final, self._interim)
                text = self._drop_committed(text)
                split_turn = bool(self._turn_committed)  # part of this turn was committed early
                self._turn_committed = []
                if not any(c.isalnum() for c in text):  # "." alone
                    with self._lock:
                        self._interim = self._interim_a = ""
                    self.emit("en_partial", "")
                    continue
                self._commit(text)
                if self.second_pass and not split_turn:
                    self._second_q.put((self._a_turn, text, list(self.history[-2:])))
                elif self.second_pass:
                    self.emit("second_pass", "split turn")

    def _clean(self, text):
        """Second guard for an English source: drop Chinese/Japanese/Korean characters the model
        sometimes writes for sung or unclear English, and junk like "_ _ _ _"."""
        if text is None or self.lang != "en":
            return text  # Chinese / Japanese source: CJK characters are the speech itself
        text = _CJK.sub("", text)
        letters = sum(c.isalpha() for c in text)
        if letters < 0.3 * max(1, len(text.replace(" ", ""))):
            return ""
        return " ".join(text.split())

    def _commit(self, text: str):
        """Show `text` as a finished English line and queue its translations.
        The Vietnamese partial stays on screen until this line's translation arrives, so the
        Vietnamese area never goes blank in between."""
        text = text.strip()
        with self._lock:
            utt_id = self._utt
            self._utt += 1
            self._interim = self._interim_sent = self._interim_a = ""
        self.en_final += text + "\n"
        self.emit("en_partial", "")
        self.emit("en_final", text + "\n")
        unit = self._take_unit(text)
        if unit is not None:
            self._queue_line(unit, utt_id)

    def _take_unit(self, text: str):
        """What to translate now. Turns are cut every 7-12 s, often mid-sentence ("He booked a
        one-way"), and a cut-off fragment translates badly. So an unfinished tail is kept and
        sent with the next line; returns None when the whole text is still unfinished."""
        unit = (self._carry + joiner(self._carry, text) + text).strip() if self._carry else text
        self._carry = ""
        if _ENDS_SENTENCE.search(unit):
            return unit
        ends = list(_SENTENCE_STOP.finditer(unit))
        if ends:
            head, tail = unit[:ends[-1].end()].strip(), unit[ends[-1].end():].strip()
            if units(tail) <= 8:
                self._carry, self._carry_since = tail, time.time()
                return head
            return unit
        if units(unit) >= 10:
            return unit
        self._carry, self._carry_since = unit, time.time()
        return None

    def _queue_line(self, unit: str, utt_id: int):
        line = self._next_line
        self._next_line += 1
        with self._lock:
            self._line_utt[line] = utt_id
            self._line_time[line] = time.time()
            self._line_unit[line] = unit
        self.finals.put((line, unit))
        if self.cfg.get("live_partials", True) and isinstance(self.translator, GeminiTranslator)                 and not (self.fast is not None and self.lang == "en"):  # English + Argos: _fast_finals does it
            threading.Thread(target=self._early_draft, args=(line, unit), daemon=True).start()
        self.emit("en_line", (line, unit, getattr(self, "_cur_speaker", None)))  # history pairs it with vi_line; speaker for colours
        if self.fast is not None and self.lang == "en":  # Argos is English -> Vietnamese only
            self.fast_q.put((line, unit))

    def _early_draft(self, line: int, unit: str):
        """Draft translation of a sentence the moment it is finished (offline model / Google, 0.1-0.5 s).
        Not in _translate_worker: that thread waits for Gemini/Highest on the previous sentence (1-3 s),
        so a draft made there came late (07/12/2026: VI p90 1.4-2.6 s). Rank 0: never replaces a
        Gemini/Highest line; skipped when the line was merged into another or already translated."""
        t0 = time.time()
        vi = self._draft(unit, list(self.history[-3:]))
        if self.cfg.get("debug_drafts"):
            self.emit("draft_dbg", ("early", line, round(time.time() - t0, 2), bool(vi), self._line_q.get(line, -1)))
        if not vi:
            return
        with self._q_lock:
            if self._line_q.get(line, -1) >= 0 or line in self._merged_into:
                return
            self._line_q[line] = 0
        self._show_line(line, vi, True)
        draft = self._draft_for
        if draft is not None and line >= draft:
            self._draft_for = None
            self.emit("vi_partial", "")  # this line now holds the sentence the live draft showed

    def _second_pass(self):
        """Second listening pass for accuracy. The live model is fast but makes mistakes
        (scripted tests: 90-99% of words right). A text model listening again to the whole turn,
        with the name list, got 99.4-100% on the same scripts (03/12/2026). The live line is shown
        first as usual; this corrects the English line and re-translates its Vietnamese 2-4 s later."""
        while not self._stop.is_set():
            try:
                turn, text, context = self._second_q.get(timeout=0.3)
            except queue.Empty:
                continue
            pcm = None
            for _ in range(30):  # the turn's audio is handed over at activityEnd, normally already there
                pcm = self._second_audio.pop(turn, None)
                if pcm is not None:
                    break
                time.sleep(0.1)
            if not pcm or len(pcm) < 16000 * 2 * 0.4:  # missing or < 0.4 s
                self.emit("second_pass", "no audio")
                continue
            # Rolling correction: listen to the last ~45 s (several turns) and correct EVERY line in
            # that window, not only the newest. A line is heard again a few times, each time with
            # more context after it, so it converges towards the whole-recording accuracy
            # (Deepgram whole clip 99.2-99.4%; a 3-turn window that fixed only the last line: 96.7%).
            window = self._recent_turns[-int(self.cfg.get("second_pass_turns", 6)):]
            max_bytes = int(self.cfg.get("second_pass_max_s", 45)) * 32000
            while window and sum(len(it[1]) for it in window) + len(pcm) > max_bytes:
                window = window[1:]
            trimmed = len(window) < len(self._recent_turns)  # older audio exists before this window
            entry = [text, pcm, None, 0, False]  # text on screen, audio, last suggestion, times reviewed, fixed by Gemini
            self._recent_turns.append(entry)
            self._recent_turns[:] = self._recent_turns[-12:]
            window = window + [entry]
            # Gemini (better for Chinese/Japanese, limited free quota) hears every Nth window, Deepgram the
            # others (languages.py relisten_every). A 45 s window holds ~6 lines, so every line is still heard
            # by Gemini at least once, with ~1/N of the requests (07/12: one request per sentence used up the
            # free daily quota of 4 models in a day of testing).
            every = max(1, int(self.cfg.get("relisten_every", get_lang(self.lang).relisten_every)))
            self._sp_n = getattr(self, "_sp_n", 0) + 1
            premium = self._sp_n % every == 0
            ctx = context if len(window) == 1 else []
            if premium and get_lang(self.lang).cjk and self.cfg.get("relisten_vote", True):
                heard = self._vote_listen(b"".join(it[1] for it in window), ctx, "".join(it[0] for it in window))
            else:
                heard = self._listen_again(b"".join(it[1] for it in window), ctx, premium=premium)
            # an answer from a text model (Gemini) is trusted over Deepgram's for the lines of the window
            trusted = not str(getattr(self, "_relisten_used", "")).startswith("deepgram")
            if not heard:
                self.emit("second_pass", "no answer (quota/error)")
                continue
            pieces = _split_by_lines([it[0] for it in window], heard)
            changed = 0
            for idx, (item, new) in enumerate(zip(window, pieces)):
                old = item[0]
                newest = idx == len(window) - 1
                if idx == 0 and trimmed and not newest:
                    continue  # the window starts mid-conversation: its first words get clipped
                if item[4] and not trusted:
                    continue  # Gemini already corrected this line: Deepgram does not change it back
                # A line Gemini already corrected, heard again by Gemini: each vote is 2 of 3 with the line on
                # screen as one voter, so words Gemini added once were often voted out the next window
                # (08/12/2026, Gemini every window: zh-yixi 24 of 39 fixes changed again, 7 back to the old
                # text, "所谓的" added at 38.8 s and removed at 46.2 s). relisten_refix: "agree" = change it
                # only when two windows in a row agree; "lock" = never; "free" = as any line (before 08/12).
                refix = self.cfg.get("relisten_refix", "agree")
                if item[4] and trusted and refix == "lock":
                    continue
                if not newest:
                    item[3] += 1
                    if item[3] > 3 and not trusted:
                        continue  # reviewed enough: stop touching it
                if not new or _words(new) == _words(old):
                    item[2] = None
                    if new and trusted and self.cfg.get("relisten_lock_confirmed", False):
                        item[4] = True  # Gemini heard the same: Deepgram windows must not change it later
                    continue
                n_old, n_new = len(_words(old)), len(_words(new))
                low = float(self.cfg.get("relisten_min_keep", 0.5))  # 0.85 for CJK tested 07/12: no gain (94.9 vs 95.2%)
                if not (low <= n_new / max(1, n_old) <= 2.0):
                    # suspicious split: keep the text on screen. Chinese/Japanese count characters, so a
                    # line that lost 15% lost whole words (zh-talk: 44 -> 34 chars, "当他们" gone, 04/12/2026)
                    continue
                if not newest and (not trusted or (item[4] and refix == "agree")) and item[2] != _words(new):
                    # Older line: change it only when two windows in a row agree (local agreement),
                    # otherwise lines flip back and forth ("Wha" <-> "What?").
                    item[2] = _words(new)
                    continue
                self._apply_fix(old, new)
                item[0], item[2] = new, None
                item[4] = item[4] or trusted
                changed += 1
            via = getattr(self, "_relisten_used", "?")
            self.emit("second_pass", (f"fixed {changed} line(s)" if changed else "same") + f" via {via}")

    def _apply_fix(self, old: str, new: str):
        """Replace an English line on screen and re-translate the Vietnamese line that held it."""
        i = self.en_final.rfind(old)
        if i >= 0:
            self.en_final = self.en_final[:i] + new + self.en_final[i + len(old):]
        self.emit("en_fix", (old, new))
        with self._lock:
            lines = [(ln, u) for ln, u in self._line_unit.items() if old in u]
        for ln, unit in lines[-1:]:
            new_unit = unit.replace(old, new)
            with self._lock:
                self._line_unit[ln] = new_unit
            self.finals.put((ln, new_unit))
            self.emit("en_line", (ln, new_unit))  # history panel: corrected English of that line

    def _deepgram_transcribe(self, wav: bytes, model: str, vocab: str) -> str:
        """Deepgram pre-recorded API. Names and Singlish words go in as `keyterm` hints."""
        import requests
        terms = [t.strip() for t in vocab.split(",") if t.strip()]
        lang = get_lang(self.lang)
        if model == "nova-3":
            model = lang.dg_file_model  # e.g. Japanese: nova-2 hears a whole stretch better (languages.py)
        if self.lang == "en" and self.cfg.get("profile", "meeting") == "meeting":
            from .translate import DEFAULT_TOPIC, topic_keyterms
            terms += topic_keyterms(self._topic_now if self.cfg.get("topic") == "auto"
                                    else self.cfg.get("topic", DEFAULT_TOPIC))
            terms += ["lah", "jialat", "can or not"]
        params = [("model", model), ("language", lang.deepgram), ("smart_format", "true"), ("punctuate", "true")]
        params += vocab_params(model, terms)
        try:
            r = requests.post("https://api.deepgram.com/v1/listen", params=params, timeout=15,
                              headers={"Authorization": f"Token {self.cfg['deepgram_api_key']}",
                                       "Content-Type": "audio/wav"}, data=wav)
            if r.ok:
                alt = r.json()["results"]["channels"][0]["alternatives"][0]
                return self._clean(alt.get("transcript", "").strip()) or ""
        except Exception:
            pass
        return ""

    def _vote_listen(self, pcm: bytes, context, current: str) -> str:
        """Chinese/Japanese: Gemini and Deepgram hear the window at the same time; the result is their
        majority vote with the text on screen (rover.py; zh-talk 94.7 / 94.3 -> 95.9%, 07/12/2026)."""
        import io
        import wave as wavemod
        from concurrent.futures import ThreadPoolExecutor
        from .rover import vote
        buf = io.BytesIO()
        with wavemod.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm)
        self._relisten_used = ""
        with ThreadPoolExecutor(2) as ex:
            fg = ex.submit(self._listen_again, pcm, context, True, True)
            fd = ex.submit(self._deepgram_transcribe, buf.getvalue(), "nova-3", self.cfg.get("vocabulary", ""))
            gem, dgt = fg.result(), fd.result()
        if gem and dgt:
            self._relisten_used = f"vote({self._relisten_used})"
            return vote(dgt, gem, current)
        if dgt and not gem:
            self._relisten_used = "deepgram:nova-3"
        return gem or dgt

    def _listen_again(self, pcm: bytes, context, premium: bool = True, gemini_only: bool = False) -> str:
        import io
        import wave as wavemod
        import requests
        buf = io.BytesIO()
        with wavemod.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm)
        vocab = self.cfg.get("vocabulary", "")
        lang = get_lang(self.lang)
        prompt = (f"Transcribe this {lang.prompt_source} speech exactly, word for word, with punctuation"
                  + (", in Traditional Chinese characters. " if lang.code == "zh-TW" else
                     ", in Simplified Chinese characters. " if lang.code.startswith("zh") else
                     ", in normal Japanese writing (kanji and kana). " if lang.code == "ja" else ". ")
                  + ("Speakers may be from Singapore and use Singlish words, written this way: lah, leh, lor, meh, "
                     "wah (not 'what'), can or not, jialat, shiok, sian, paiseh, alamak, kiasu. "
                     if self.cfg.get("profile", "meeting") == "meeting" and self.lang == "en"
                     else "It is dialogue from a video game. " if self.cfg.get("profile") == "game" else "")
                  + (f"Names and terms that may occur: {vocab}. " if vocab else "")
                  + ("Previous lines, for context only (do not repeat them): " + " | ".join(context) + ". " if context else "")
                  + "Output only the transcript of this audio. If there is no speech, output nothing.")
        body = {"contents": [{"parts": [{"inlineData": {"mimeType": "audio/wav",
                                                        "data": base64.b64encode(buf.getvalue()).decode()}},
                                        {"text": prompt}]}],
                "generationConfig": {"temperature": 0}}
        # gemini-flash-lite-latest first: it has its own free-tier quota, so the second pass does not
        # compete with the translations (sharing 3.1-flash-lite, 24 of 33 turns hit the 15/min limit).
        models = self.cfg.get("second_pass_models") or list(get_lang(self.lang).relisten)  # languages.py
        if not premium:
            models = [m for m in models if m.startswith("deepgram:")] or models
        elif gemini_only:
            models = [m for m in models if not m.startswith("deepgram:")]
        for model in models:
            if model.startswith("deepgram:"):
                # Deepgram nova-3 (pre-recorded): whole-clip tests 99.2-99.4% on the scripted meetings,
                # 99.2% on an IELTS clip (03/12/2026); separate quota from Gemini. Needs deepgram_api_key.
                if not self.cfg.get("deepgram_api_key"):
                    continue
                out = self._deepgram_transcribe(buf.getvalue(), model[9:], vocab)
                if out:
                    self._relisten_used = model
                    return out
                continue
            rest = self.__dict__.setdefault("_relisten_rest", {})
            if time.time() < rest.get(model, 0):
                continue  # answered 429 recently: do not spend a request (and ~0.5 s) on it every sentence
            tr = self.translator if isinstance(self.translator, GeminiTranslator) else None
            if tr is not None and model in tr._sent and tr._budget(model) <= 0:
                continue  # leave the free-tier quota to the translations
            if tr is not None and model in tr._sent:
                with tr._lock:
                    tr._sent[model].append(time.time())
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": self.cfg["gemini_api_key"]}, json=body, timeout=15)
                if r.status_code == 429:
                    # the wait Google asks for (per-minute limit: seconds); none given = daily quota likely gone
                    delay = 60.0
                    try:
                        for d in r.json()["error"].get("details", []):
                            if d.get("retryDelay"):
                                delay = float(str(d["retryDelay"]).rstrip("s")) + 1
                    except Exception:
                        pass
                    rest[model] = time.time() + delay
                    if tr is not None and model in tr._sent:
                        tr._rest(model, r)
                elif r.status_code >= 500:
                    rest[model] = time.time() + 30  # overloaded (503, seen 07/12): try the next model for a while
                if not r.ok:
                    self._relisten_skips = getattr(self, "_relisten_skips", []) + [f"{model}:{r.status_code}"]
                    continue
                parts = r.json()["candidates"][0].get("content", {}).get("parts", [])
                out = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                self._relisten_used = model
                return self._clean(re.sub(r"\[[^\]]*\]", "", out)) or ""
            except Exception:
                rest[model] = time.time() + 30  # timed out: Gemini busy
                continue
        return ""

    def _show_line(self, line: int, text: str, from_gemini: bool):
        """Put a translated line on screen. The offline version is skipped if Gemini's is
        already there; the partial is cleared once the line covering it is shown."""
        with self._lock:
            if not from_gemini and line in self._gemini_shown:
                return
            if from_gemini:
                self._gemini_shown.add(line)
            clear = self._partial_utt <= self._line_utt.get(line, -1)
            if clear:
                self._partial_utt = -1
        if clear:
            self.emit("vi_partial", "")
            self.emit("vi_tail", "")
        self.emit("vi_line", (line, text))

    @staticmethod
    def _is_reset(prev: str, new: str) -> bool:
        """New interim is not a continuation of the previous one (it restarted elsewhere)."""
        p, n = _words(prev), _words(new)
        if len(p) < 4 or len(n) > len(p):
            return False
        same = 0
        for a, b in zip(p, n):
            if a != b:
                break
            same += 1
        return same < 2

    def _drop_committed(self, text: str) -> str:
        """If the final repeats words we already committed from this turn, cut them off."""
        done = self._turn_committed
        if not done:
            return text
        words = text.split()
        norm = [_words(w)[0] if _words(w) else "" for w in words]
        k = len(done)
        if k <= len(norm) and sum(a == b for a, b in zip(norm[:k], done)) >= 0.7 * k:
            return " ".join(words[k:])
        return text

    def _fast_finals(self):
        """Offline translation of each finished sentence, shown at once (~0.2 s).
        Separate from the Gemini worker so a slow Gemini call never holds the next line back."""
        while not self._stop.is_set():
            try:
                line, text = self.fast_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                vi = self._fast_by_sentence(text)
            except Exception as e:
                self.emit("error", f"Offline translate: {str(e)[:120]}")
                continue
            # Give Gemini a head start: if its (better) translation arrives within hold_s the
            # reader never sees the offline one, so the line changes once instead of twice.
            hold = float(self.cfg.get("gemini_hold_s", 1.0)) if self.translator is not self.fast else 0.0
            with self._lock:
                wait = hold - (time.time() - self._line_time.get(line, 0.0))
            if wait > 0:
                threading.Timer(wait, self._show_line, args=(line, vi, False)).start()
            else:
                self._show_line(line, vi, False)

    def _fast_by_sentence(self, text: str, last_is_open: bool = False) -> str:
        """Offline translation, one sentence at a time with a cache: a sentence that is already
        translated keeps exactly the same Vietnamese, so the line does not keep changing.
        With last_is_open the unfinished last sentence is translated fresh (not cached)."""
        parts = [p for p in _SENTENCE_END.split(text.strip()) if p.strip()]
        out = []
        for i, part in enumerate(parts):
            key = " ".join(_words(part))
            if last_is_open and i == len(parts) - 1:
                out.append(self.fast.translate(part))
                continue
            if key not in self._vi_cache:
                self._vi_cache[key] = self.fast.translate(part)
                if len(self._vi_cache) > 500:
                    self._vi_cache.pop(next(iter(self._vi_cache)))
            out.append(self._vi_cache[key])
        return " ".join(out)

    def _translate_worker(self):
        """Gemini translation of finished sentences. With the offline model it replaces the
        offline line in place when it arrives; it may take up to ~8 s because the reader
        already has the offline line in the meantime."""
        while not self._stop.is_set():
            try:
                line, text = self.finals.get(timeout=0.2)
            except queue.Empty:
                if self._carry and time.time() - self._carry_since > 2.5:
                    # The speaker stopped mid-sentence: translate the kept fragment after all.
                    unit, self._carry = self._carry, ""
                    with self._lock:
                        last_utt = self._utt - 1
                    self._queue_line(unit, last_utt)
                elif self.fast is None and not self.cfg.get("live_partials", True):
                    # older draft path (blocks this worker); _gemini_partials replaces it when on
                    self._maybe_translate_partial()
                continue
            if self.translator is self.fast:
                continue  # offline-only mode: _fast_finals already showed the line
            # A line that was translated together with others is re-translated as the whole group
            # (04/12/2026: a second-pass fix of a merged line re-translated it alone, so its text
            # showed twice: inside the merged line and on its own).
            owner = self._merged_into.get(line, line)
            group = self._merge_group.get(owner)
            regrouped = group is not None
            if regrouped:
                with self._lock:
                    text = " ".join(self._line_unit.get(x, "") for x in [owner, *group]).strip()
                line, merged = owner, list(group)
            else:
                merged = []
            # Sentences that piled up while the last request ran go out as ONE request
            # (fewer requests against the free-tier quota: 15/min, 500/day per model).
            while not regrouped and not self.finals.empty() and len(text) < 600:
                nxt_line, nxt_text = self.finals.queue[0]
                if nxt_line != (merged[-1] if merged else line) + 1:
                    break  # only merge consecutive lines (a re-translation after a fix stays alone)
                self.finals.get_nowait()
                text += " " + nxt_text
                merged.append(nxt_line)
            if merged and not regrouped:
                self._merge_group[line] = list(merged)
                for m in merged:
                    self._merged_into[m] = line
            if isinstance(self.translator, GeminiTranslator):
                # The mode can be switched while running (Ctrl+G): follow it on every line.
                prof = self.cfg.get("profile", "meeting")
                self.translator.profile = prof
                self.translator.glossary = self.cfg.get("_vocab", {}).get(prof) or self.cfg.get("vocabulary", "")
            if isinstance(self.translator, GeminiTranslator):
                self.translator.source = self.lang  # languages.py: prompt + name rules of the source
            topic = self._current_topic(text)
            if isinstance(self.translator, GeminiTranslator):
                self.translator.topic = topic
            if self.fast is not None and hasattr(self.fast, "set_topic"):
                self.fast.set_topic(topic, self.cfg.get("vocabulary", ""))
            # Each request for a line gets a number; a translation shows only if it belongs to the latest
            # request (the English of the line may have been fixed since) and is not worse than what is
            # on screen: 0 offline/Google < 1 Gemini < 2 own endpoint ("Highest"). Without this a line
            # changed 3-4 times and a later Gemini answer overwrote the better Highest one (04/12/2026).
            with self._q_lock:
                gen = self._line_gen.get(line, 0) + 1
                self._line_gen[line] = gen
                self._line_q[line] = -1

            def put(q, vi_text, gen=gen, line=line, merged=tuple(merged)):
                with self._q_lock:
                    if self._line_gen.get(line) != gen or q < self._line_q.get(line, -1):
                        return False
                    self._line_q[line] = q
                self._show_line(line, vi_text, True)
                for m in merged:
                    self._show_line(m, "", True)  # their text is now inside `line`
                draft = self._draft_for
                if draft is not None and max([line, *merged]) >= draft:
                    self._draft_for = None
                    self.emit("vi_partial", "")  # the finished line replaces the draft of that sentence
                return True

            def late(vi_late, model, put=put):  # put bound now: the loop redefines it for later lines
                # Gemini answered after the give-up: it still replaces the offline/Google draft
                # (only the words that differ change on screen).
                if put(1, vi_late):
                    self.emit("status", f"{self.LABEL} · nghe: {self.model} · dịch: {model} (trễ)")
            try:
                if isinstance(self.translator, GeminiTranslator):
                    vi = self.translator.translate(text, context=self.history, late=late)
                else:
                    vi = self.translator.translate(text, context=self.history)
            except Exception as e:
                self.emit("error", f"Translate: {str(e)[:120]}")
                continue
            self.history = (self.history + [text])[-8:]
            used = self.translator.last_model
            if used == "offline" and self.fast is not None and not merged:
                pass  # Gemini did not answer: the offline line (already shown or due) stays
            else:
                put(0 if used in ("google", "offline") else 1, vi)
            note = f" ({self.translator.last_error})" if used in ("google", "offline") else ""
            self.emit("status", f"{self.LABEL} · nghe: {self.model} · dịch: {used}{note}")
            from .translate import refine_model
            better = refine_model(self.cfg)
            if better and isinstance(self.translator, GeminiTranslator) and used != better \
                    and better not in self.translator.last_attempted:  # already asked: no second request
                # Slower, better model (own endpoint): re-translate this line in the background; when it
                # answers (~5-7 s) only the words that differ change on screen.
                self.translator.refine(better, text, self.history[:-1], lambda vi_better, put=put: put(2, vi_better))

    def _current_topic(self, text: str) -> str:
        """Meeting template for this line. "auto": detected from the last few sentences."""
        topic = self.cfg.get("topic", "it")
        if topic != "auto":
            return topic
        from .translate import TOPIC_CHOICES, detect_topic
        recent = " ".join(self.history[-8:] + [text])
        new = detect_topic(recent, self._topic_now)
        if new != self._topic_now:
            self._topic_now = new
            self.cfg["_topic_now"] = new  # the overlay shows it in the title
            self.emit("status", f"Chủ đề tự nhận: {TOPIC_CHOICES[new]}")
        return self._topic_now

    PARTIAL_EVERY_S = 0.5  # draft translation of the words being spoken, at most this often

    def _offline_draft(self):
        """Offline draft model of the language being heard (languages.py draft_model), loaded once;
        None when the language has none or it is not downloaded (then Google drafts)."""
        name = "|".join(get_lang(self.lang).draft_models)
        cache = self.__dict__.setdefault("_opus", {})
        if name in cache:
            return cache[name]
        # one load (own lock): two threads loading at once took 5.7 s for the first draft (07/12)
        with self.__dict__.setdefault("_opus_lock", threading.Lock()):
            if name in cache:
                return cache[name]
            from .app import ROOT
            from .translate import load_draft
            found = None
            for spec in get_lang(self.lang).draft_models:
                try:
                    found = load_draft(ROOT, spec)
                except Exception as e:
                    self.emit("error", f"Offline draft model {spec}: {str(e)[:100]}")
                if found is not None:
                    break
            cache[name] = found
        return cache[name]

    def _draft(self, text, context):
        """Draft translation of an unfinished sentence. Google (default): ~0.3 s, free, no quota, so the
        Vietnamese can follow the speech within ~1 s (04/12/2026, Chinese/Japanese tests: Gemini drafts
        needed spare free-tier quota and the first Vietnamese came 7-8 s after the speech).
        cfg draft_translator = "gemini": Gemini Flash-Lite instead (better, spare quota only)."""
        if self.cfg.get("draft_translator", "google") == "gemini" and isinstance(self.translator, GeminiTranslator):
            return self.translator.quick(text, context)
        offline = self._offline_draft()
        if offline is not None:
            try:
                return offline.translate(text)
            except Exception:
                pass
        if getattr(self, "_google", None) is None:
            from .translate import GoogleTranslator
            self._google = GoogleTranslator(target=self.cfg.get("target_language", "vi"))
        try:
            return self._google.translate(text)
        except Exception:
            # Google resting after 429: Gemini Flash-Lite drafts (uses spare quota only) meanwhile
            if isinstance(self.translator, GeminiTranslator):
                return self.translator.quick(text, context)
            return None

    def _gemini_partials(self):
        """Translate the sentence that is still being spoken as soon as it changes (at most every 0.5 s),
        so Vietnamese appears while people talk instead of after the sentence ends (04/12/2026: apps such
        as Tolkora feel faster because of this). The draft shows as the live line; the finished
        translation of the sentence (Gemini / own endpoint) replaces it, only the words that differ change."""
        self._google = None
        seq = 0
        state = {"shown": 0, "busy": False}
        if self._offline_draft() is not None:  # load + warm up now: loading on the first draft cost 4-6 s
            self._offline_draft().translate("你好")
        dbg = self.emit if self.cfg.get("debug_drafts") else (lambda *_: None)
        cur_line, last_src, last_t = -1, "", 0.0
        pending = False
        while not self._stop.is_set():
            self._interim_evt.wait(0.05 if pending else 0.25)
            self._interim_evt.clear()
            with self._lock:
                interim = self._interim
            if self.fast is not None and self.lang == "en":
                continue  # English with Argos: _fast_partials
            # A finished piece too short to translate alone waits in _carry for the next one (up to
            # 2.5 s); it is on screen, so the draft covers it too (07/12/2026: "卖掉了" had no
            # Vietnamese for 2.7 s).
            carry = self._carry
            src = (carry + joiner(carry, interim) + interim).strip() if carry and interim else (carry or interim)
            line_now = self._next_line
            if line_now != cur_line:
                dbg("draft_dbg", ("line", line_now, src[:20]))
                cur_line = line_now
                if not carry:
                    # a sentence was just queued (its own draft: _early_draft); what is in `src` now belongs to it
                    last_src = src
                    continue
                # else: the kept tail (_carry) is not in the queued line: draft it now (07/12: waited 1.2 s)
            # offline draft (~0.1-0.5 s, no quota): every 0.25 s; online (Google): every 0.5 s.
            # One draft at a time, always of the newest text: parallel drafts slowed each other 2-3x
            # on a 4-core PC and held up the finished sentence's draft.
            every = 0.25 if self._offline_draft() is not None else self.PARTIAL_EVERY_S
            if src == last_src or units(src) < 2 or state["busy"] or time.time() - last_t < every:
                pending = src != last_src and units(src) >= 2  # look again in 50 ms
                continue
            pending = False
            last_src, last_t = src, time.time()
            seq += 1
            state["busy"] = True

            def run(text=src, n=seq, line=cur_line, context=list(self.history[-3:])):
                try:
                    t0 = time.time()
                    vi = self._draft(text, context)
                    dbg("draft_dbg", ("done", n, round(time.time() - t0, 2), bool(vi), self._next_line == line, text[-8:]))
                    # still the same unfinished sentence, and newer than the draft on screen?
                    if vi and n > state["shown"] and self._next_line == line:
                        state["shown"] = n
                        self._draft_for = line  # the id this sentence gets when it is committed
                        self.emit("vi_partial", vi)
                finally:
                    state["busy"] = False
                    self._interim_evt.set()  # newer text may be waiting
            threading.Thread(target=run, daemon=True).start()

    def _fast_partials(self):
        """Offline translation of the text being spoken, in frozen chunks.

        Re-translating the whole open sentence on every new word made the Vietnamese line jump
        (2-6 words rewritten per update, tested on a song). Now a chunk is translated once it is
        complete (ends with , . ; : ! ? or reaches ~9 words), and is never changed again: the
        Vietnamese only grows at the end."""
        chunks: list = []   # (english word count, vietnamese) of the current utterance
        frozen: list = []   # normalised English words already translated
        chunk_utt = -1
        last_seen, last_change = "", time.time()
        tail_src = tail_shown = stable_shown = prev_full = prev_interim = ""
        prev_toks: list = []
        cur_toks: list = []
        cover_tail = 0
        shown_utt = -1
        # Measured 02/12/2026 on the stand-up scenario (speech -> Vietnamese p50 / normalized erasure):
        #   fast = whole tail 0.87 s / 1.76 · balanced = mask-4 1.15 s / 0.68 · steady = agreement 1.42 s / 0.33
        # English-side agreement (en_agree) gave no gain, so it is off by default.
        en_agree = bool(self.cfg.get("en_agree", False))
        while not self._stop.is_set():
            # Wake as soon as new English arrives (instead of polling every 50 ms); the timeout
            # still lets the "speaker paused" rule fire.
            self._interim_evt.wait(0.1)
            self._interim_evt.clear()
            if self.lang != "en":
                continue  # Argos drafts are English -> Vietnamese only (Gemini drafts cover other languages)
            with self._lock:
                utt, interim = self._utt, self._interim
            # Style can change while running (Ctrl+M in the caption window).
            style = self.cfg.get("caption_style", "fast")
            tail_agree = bool(self.cfg.get("vi_tail_agree", style == "steady"))
            mask_k = int(self.cfg.get("vi_tail_mask_k", 4 if style == "balanced" else 0))
            if utt != chunk_utt:
                chunks, frozen, chunk_utt = [], [], utt
                tail_src = prev_full = prev_interim = ""
                prev_toks, cur_toks = [], []
            words = interim.split()
            done = sum(n for n, _ in chunks)
            if done:
                now = _words(" ".join(words[:done]))
                if len(now) != len(frozen) or sum(a != b for a, b in zip(now, frozen)) > 1:
                    chunks, frozen, done = [], [], 0  # the server rewrote earlier words: start over
            pending = words[done:]
            if interim != last_seen:
                last_seen, last_change = interim, time.time()
            # Local agreement (Whisper-Streaming's LA-2): only words that are the same in the last two
            # interim versions may be frozen; words the server may still rewrite stay in the tail.
            if interim != prev_interim:  # a new server version: the current one becomes "previous"
                prev_toks, cur_toks, prev_interim = cur_toks, [_tok(w) for w in words], interim
            agreed = len(words)
            if en_agree:
                agreed = 0
                while agreed < min(len(cur_toks), len(prev_toks)) and cur_toks[agreed] == prev_toks[agreed]:
                    agreed += 1
            room = max(0, agreed - done)  # how many pending words are agreed
            cut = None
            if len(pending) >= 3:
                for i in range(min(len(pending), room) - 1, 1, -1):
                    marks = ".!?" if i == len(pending) - 1 else ",.;:!?"
                    if pending[i][-1] in marks:
                        cut = i + 1
                        break
                if cut is None and len(pending) >= 6 and min(len(pending) - 1, room) >= 3:
                    cut = min(len(pending) - 1, room)  # no punctuation: freeze the agreed part
                if cut is None and time.time() - last_change > 0.7:
                    cut = len(pending)  # the speaker paused: the open words are stable enough
            changed = False
            tail_future = None
            if cut:
                chunk = " ".join(pending[:cut])
                rest = pending[cut:]
                # Translate the new chunk and the remaining tail at the same time (2 offline
                # translations run in parallel): the Vietnamese catches up in one step, not two.
                if rest and _words(" ".join(rest)):
                    tail_future = self._fast_pool.submit(self.fast.translate, " ".join(rest), None, 1)
                try:
                    vi = self.fast.translate(chunk)
                except Exception:
                    continue
                chunks.append((cut, vi))
                frozen += _words(chunk)
                pending = rest
                changed = True
            # Live tail: the few words not in a frozen chunk yet are translated on every update
            # (~0.1 s offline) and shown dimmed at the end. Only this short tail changes, so the
            # Vietnamese keeps pace with the English without the whole line jumping.
            tail = " ".join(pending)
            tail_vi = tail_shown
            if tail != tail_src:
                try:
                    if tail_future is not None:
                        full = tail_future.result()
                    else:
                        full = self.fast.translate(tail, beam=1) if len(pending) >= 1 and _words(tail) else ""
                except Exception:
                    full = ""
                if mask_k and not tail_agree:
                    # Mask-k (Arivazhagan et al. 2020): show the tail translation minus its last k
                    # words, which are the ones most likely to change on the next update.
                    b = full.split()
                    keep = max(0, len(b) - mask_k) if len(pending) > 1 else len(b)
                    tail_vi = " ".join(b[:keep])
                    cover_tail = round(len(pending) * keep / max(1, len(b)))
                elif tail_agree:
                    # Same idea on the output: show only the words two consecutive translations of
                    # the tail agree on (the rest is hidden, like Google's "mask-k" re-translation).
                    a, b = prev_full.split(), full.split()
                    n = 0
                    while n < min(len(a), len(b)) and a[n] == b[n]:
                        n += 1
                    tail_vi = " ".join(b[:n])
                    cover_tail = round(len(pending) * n / max(1, len(b)))
                else:
                    tail_vi, cover_tail = full, len(pending)
                prev_full = full
                tail_src = tail
                changed = changed or tail_vi != tail_shown
            if not changed:
                continue
            with self._lock:
                if self._utt != utt:
                    continue
                self._partial_utt = utt
            stable = " ".join(v for _, v in chunks)
            if stable != stable_shown or utt != shown_utt:
                self.emit("vi_partial", stable)
                stable_shown, shown_utt = stable, utt
            if tail_vi != tail_shown:
                self.emit("vi_tail", tail_vi)
                tail_shown = tail_vi
            # for latency tests: how many English words of this utterance the Vietnamese now covers
            self.emit("vi_cover", (utt, sum(n for n, _ in chunks) + (cover_tail if tail_vi else 0)))

    def _maybe_translate_partial(self):
        """Without the offline model: partial translations through Gemini, only when quota is spare."""
        if not self.partials:
            return
        with self._lock:
            utt, interim, sent = self._utt, self._interim, self._interim_sent
        if self.translator.spare_capacity() < 0.5:
            return
        if (len(interim.split()) < 6 or interim == sent
                or time.time() - self._last_partial < 1.5 or not self.finals.empty()):
            return
        self._last_partial = time.time()
        with self._lock:
            self._interim_sent = interim
        try:
            vi = self.translator.translate(interim, context=self.history)
        except Exception:
            return
        with self._lock:
            still_same_sentence = self._utt == utt
        if still_same_sentence:
            self.emit("vi_partial", vi)
