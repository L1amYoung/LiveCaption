"""Always-on-top caption window: English (small) above Vietnamese (large).

Text flows as running paragraphs: finished sentences are joined with a space and a new paragraph
starts only after a pause (`paragraph_gap_s`, default 2 s), usually a new speaker. (Before, every
finished sentence got its own line, so the captions broke after a few words.)

Shortcuts: Ctrl+= / Ctrl+- font size · Ctrl+E show/hide English · Ctrl+T pin on top
· Ctrl+L clear · Ctrl+M live-translation style (fast / balanced / steady)
· Ctrl+G mode (meeting / game) · mouse wheel scrolls back, End resumes
· Esc or closing the window quits (transcript is saved).
"""
import queue
import time

from .languages import ends_sentence, joiner, tokens
import tkinter as tk

TICK_MS = 40  # screen refresh; the typewriter reveals about one word per tick
# Warm charcoal + ivory, as in the design (claude.ai/artifact/KiR9n8s4d6w6RSfXn9EdLV, "Phụ đề · Họp").
THEME = {
    "bg": "#211d1a", "rule": "#3a342f", "status": "#9c9288",
    "en": "#a39a90", "en_live": "#8a8178", "en_old": "#6f6861",
    "vi": "#f3ede4", "vi_live": "#b9d0bd", "vi_tail": "#7f776f", "vi_old": "#9a9289",
}
# One colour per speaker (Deepgram diarize numbers them 0, 1, 2…): sage, clay, blue, rose.
SPEAKER_COLORS = ["#a9c8af", "#e0a585", "#9db8e0", "#d9a0b4"]


def speaker_label(spk: int) -> str:
    return f"Người {spk + 1}:"


def _load_fonts():
    """Be Vietnam Pro ships with the app (ui/fonts); register it for this process only."""
    try:
        import ctypes
        from pathlib import Path
        for p in (Path(__file__).resolve().parent / "ui" / "fonts").glob("BeVietnamPro-*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(p), 0x10, 0)  # FR_PRIVATE
        return True
    except Exception:
        return False


FONT = FONT_VI = "Segoe UI"
if _load_fonts():
    FONT, FONT_VI = "Be Vietnam Pro", "Be Vietnam Pro Medium"


class Overlay:
    def __init__(self, ui_q: queue.Queue, cfg: dict, on_close):
        self.ui_q = ui_q
        self.cfg = cfg  # same dict as the engine's: Ctrl+M / Ctrl+G change it live
        self.on_close = on_close
        self.para_gap = float(cfg.get("paragraph_gap_s", 2.0))
        # finished text: [time it arrived, text]; a later version of a line replaces it
        self.en_lines: list = []
        self.vi_lines: dict = {}       # line id -> [time first seen, text]
        self._vi_auto = 10 ** 9        # ids for engines that send plain "vi_final" text
        self.state = {"en_partial": "", "vi_partial": "", "vi_tail": ""}
        self._vi_min_id = -1           # older line ids were dropped from the screen (history cap)
        self._last_heard = 0.0         # last time English text moved (partial or final)
        self._en_speaker = None        # speaker of the next English line (Deepgram diarize)
        self._line_spk: dict = {}      # line id -> speaker
        self._ready_at = 0.0           # when the engine said it is listening (status "● Sẵn sàng…")
        self._hint = ""                # hint shown in the empty Vietnamese box
        self._en_break = self._vi_break = False  # a silence happened: the next line starts a paragraph
        self.dirty = True
        self.vi_size = int(cfg.get("font_size", 20))
        self.show_en = bool(cfg.get("show_english", True))
        self.topmost = True

        from .winapp import set_app_id, tk_icon
        set_app_id()
        r = self.root = tk.Tk()
        tk_icon(r)
        r.configure(bg=THEME["bg"])
        r.attributes("-topmost", True)
        self._dark_frame()
        # Below ~0.85 the windows behind show through the letters and the captions become hard to
        # read (user report 03/12/2026 at 0.6), so the opacity is clamped.
        r.attributes("-alpha", max(0.85, min(1.0, float(cfg.get("opacity", 0.97)))))
        # Big enough to read back several sentences (users found 2-3 lines hard to follow).
        # The last size/position is remembered between runs.
        saved = self._load_geometry()
        if saved:
            r.geometry(saved)
        else:
            w, h = 1100, 460
            x = (r.winfo_screenwidth() - w) // 2
            y = max(0, r.winfo_screenheight() - h - 70)
            r.geometry(f"{w}x{h}+{x}+{y}")
        r.minsize(420, 160)

        top = tk.Frame(r, bg=THEME["bg"])
        top.pack(fill="x", padx=28, pady=(12, 6))
        # A visible way to the history window (Ctrl+H was easy to miss)
        self.hist_btn = tk.Label(top, text="☰  Lịch sử", bg="#2c2723", fg=THEME["en"], font=(FONT, 9),
                                 padx=12, pady=3, cursor="hand2")
        self.hist_btn.pack(side="right")
        self.hist_btn.bind("<Button-1>", lambda e: self.history.toggle())
        self.hist_btn.bind("<Enter>", lambda e: self.hist_btn.configure(fg=THEME["vi"]))
        self.hist_btn.bind("<Leave>", lambda e: self.hist_btn.configure(fg=THEME["en"]))
        self.status = tk.Label(top, text="Đang kết nối…", anchor="w", bg=THEME["bg"], fg=THEME["status"],
                               font=(FONT, 9))
        self.status.pack(side="left", fill="x", expand=True)
        self.en = self._text(self._en_font(), THEME["en"], height=int(cfg.get("english_lines", 4)), live=THEME["en_live"], old=THEME["en_old"])
        self.rule = tk.Frame(r, height=1, bg=THEME["rule"])
        self.vi = self._text(self._vi_font(), THEME["vi"], height=6, live=THEME["vi_live"], old=THEME["vi_old"], spacing=(4, 7, 12))
        self.follow = {self.en: True, self.vi: True}  # False while the user scrolls back
        self._screen = {self.en: [], self.vi: []}  # words now drawn in each box: [(text, tag)]
        self._target = {self.en: [], self.vi: []}  # words that should be drawn
        self._status_text = None
        self._pack()
        r.bind("<End>", lambda e: self._follow_again())

        r.bind("<Control-equal>", lambda e: self._font(+1))
        r.bind("<Control-minus>", lambda e: self._font(-1))
        r.bind("<Control-e>", lambda e: self._toggle_en())
        r.bind("<Control-t>", lambda e: self._toggle_top())
        r.bind("<Control-l>", lambda e: self._clear())
        r.bind("<Control-m>", lambda e: self._cycle_style())
        r.bind("<Control-g>", lambda e: self._toggle_mode())
        r.bind("<Control-k>", lambda e: self._cycle_topic())
        from .history import History
        History.GEOMETRY_FILE = self.GEOMETRY_FILE.with_name(".history_geometry")
        self.history = History(self, THEME, FONT, FONT_VI)
        self._has_line_ids = False  # engines with line ids send en_line/vi_line pairs for the history
        r.bind("<Control-h>", lambda e: self.history.toggle())
        if cfg.get("history_open"):
            r.after(300, self.history.show)  # Cài đặt › Hiển thị › Mở khung lịch sử khi bắt đầu
        self._show_mode()
        r.bind("<Escape>", lambda e: self.close())
        r.protocol("WM_DELETE_WINDOW", self.close)
        r.after(100, self._poll)

    # ---------------------------------------------------------------- layout
    def _en_font(self):
        return (FONT, max(9, self.vi_size - 5))

    def _dark_frame(self):
        self._dark_frame_of(self.root)

    @staticmethod
    def _dark_frame_of(win):
        """Dark title bar and rounded corners (Windows 11 DWM), to match the charcoal window."""
        try:
            import ctypes
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            for attr, val in ((20, 1), (33, 2)):  # DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_WINDOW_CORNER_PREFERENCE=round
                v = ctypes.c_int(val)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
        except Exception:
            pass

    def _vi_font(self):
        # Medium weight (the design's 500) when the bundled font is there; bold Segoe UI otherwise.
        return (FONT_VI, self.vi_size) if FONT_VI != "Segoe UI" else (FONT_VI, self.vi_size, "bold")

    def _pack(self):
        for wdg in (self.en, self.rule, self.vi):
            wdg.pack_forget()
        if self.show_en:
            self.en.pack(fill="x", padx=28, pady=(0, 10))
            self.rule.pack(fill="x", padx=28, pady=(0, 12))
        self.vi.pack(fill="both", expand=True, padx=28, pady=(0, 18))

    def _text(self, font, fg, height, live, old, spacing=(3, 4, 8)):
        # width=1: the box takes the window's width (a default 80-character box was wider than a
        # narrow window, so new words were cut off at the right edge and seemed to arrive late).
        t = tk.Text(self.root, height=height, width=1, wrap="word", bg=THEME["bg"], fg=fg, font=font, bd=0,
                    highlightthickness=0, cursor="arrow", spacing1=spacing[0], spacing2=spacing[1], spacing3=spacing[2])
        t.tag_configure("partial", foreground=live)
        t.tag_configure("old", foreground=old)  # older sentences: dimmed
        for i, c in enumerate(SPEAKER_COLORS):
            t.tag_configure(f"spk{i}", foreground=c)  # "Người N:" label
        t.tag_configure("tail", foreground=THEME["vi_tail"])  # words still being heard: may still change
        t.tag_configure("hint", foreground=THEME["status"], font=(FONT, max(11, self.vi_size - 6)))  # empty-box hint
        t.configure(state="disabled")
        # Mouse wheel scrolls back through the meeting; captions keep following once you
        # scroll back to the bottom.
        t.bind("<MouseWheel>", lambda e, w=t: self._wheel(w, e))
        return t

    def _wheel(self, widget, event):
        widget.yview_scroll(-1 * (event.delta // 120 or (1 if event.delta > 0 else -1)), "units")
        self.follow[widget] = widget.yview()[1] >= 0.999
        self._update_hint()
        return "break"

    def _update_hint(self):
        paused = not all(self.follow.values())
        if paused:
            self.status.configure(text="⏸ Đang xem lại · cuộn xuống cuối (hoặc bấm End) để chạy tiếp", fg="#e0c060")
        elif self._status_text is not None:
            self.status.configure(text=self._status_text[0], fg=self._status_text[1])

    def _follow_again(self):
        for w in self.follow:
            self.follow[w] = True
        self._update_hint()
        self.dirty = True

    def _font(self, d):
        self.vi_size = max(10, min(40, self.vi_size + d))
        self.vi.configure(font=self._vi_font())
        self.en.configure(font=self._en_font())

    def _toggle_en(self):
        self.show_en = not self.show_en
        self._pack()

    def _toggle_top(self):
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)

    STYLES = {"fast": "Nhanh (~0.9 s, đuôi hay đổi)", "balanced": "Cân bằng (~1.15 s)",
              "steady": "Ổn định (~1.4 s, ít nhảy chữ)"}

    def _cycle_style(self):
        """Ctrl+M: trade speed for steadiness of the live Vietnamese tail (engine reads cfg live)."""
        order = list(self.STYLES)
        cur = self.cfg.get("caption_style", "fast")
        self.cfg["caption_style"] = order[(order.index(cur) + 1) % len(order)] if cur in order else "fast"
        self._status_text = ("Chế độ dịch tạm: " + self.STYLES[self.cfg["caption_style"]], "#7fb07f")
        self._update_hint()

    def _toggle_mode(self):
        """Ctrl+G: meeting <-> game (translation style, name list, minutes on exit)."""
        from .app import apply_mode
        apply_mode(self.cfg, "game" if self.cfg.get("mode", "meeting") == "meeting" else "meeting")
        self._show_mode()
        self._status_text = (f"Chế độ: {self._mode_label()} · áp dụng từ câu tiếp theo", "#7fb07f")
        self._update_hint()

    def _mode_label(self):
        from .app import MODES
        from .translate import DEFAULT_TOPIC, TOPIC_CHOICES
        mode = self.cfg.get("mode", "meeting")
        label = MODES.get(mode, MODES["meeting"])["label"]
        if mode == "meeting":
            topic = self.cfg.get("topic", DEFAULT_TOPIC)
            if topic == "auto":
                label += f" · Tự động: {TOPIC_CHOICES.get(self.cfg.get('_topic_now', 'general'))}"
            else:
                label += " · " + TOPIC_CHOICES.get(topic, TOPIC_CHOICES[DEFAULT_TOPIC])
        return label

    def _cycle_topic(self):
        """Ctrl+K: next meeting template (auto -> general -> IT -> accounting ...), from the next sentence."""
        from .translate import DEFAULT_TOPIC, TOPIC_CHOICES
        keys = list(TOPIC_CHOICES)
        cur = self.cfg.get("topic", DEFAULT_TOPIC)
        self.cfg["topic"] = keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else DEFAULT_TOPIC
        self._show_mode()
        self._status_text = (f"Chủ đề: {TOPIC_CHOICES[self.cfg['topic']]} · áp dụng từ câu tiếp theo", "#7fb07f")
        self._update_hint()

    def _show_mode(self):
        self.root.title(f"Live Caption EN → VI · {self._mode_label()}  (Ctrl+H lịch sử · Ctrl+G chế độ · Ctrl+K chủ đề)")

    def _clear(self):
        self.en_lines.clear()
        self.vi_lines.clear()
        for k in self.state:
            self.state[k] = ""
        self.dirty = True

    # ---------------------------------------------------------------- events
    def _heard(self, now):
        """English text moved. A silence longer than `paragraph_gap_s` before it starts a new paragraph
        in both boxes. (Before, the gap between two finished sentences was used, so any sentence longer
        than the gap started a new line: the text broke after every sentence.)"""
        if self._last_heard and now - self._last_heard > self.para_gap:
            self._en_break = self._vi_break = True
        self._last_heard = now

    def _on_event(self, kind, text, now):
        if kind == "en_final":
            piece = text.strip()
            if piece:
                self._heard(now)
                self.en_lines.append([self._en_break, piece, self._en_speaker])
                self._en_break = False
                if not self._has_line_ids:
                    self.history.add_plain_en(piece)
            elif text.endswith("\n"):
                self._en_break = self._vi_break = True  # explicit end of turn: next text starts a paragraph
        elif kind == "vi_final":  # engines without line ids (offline)
            piece = text.strip()
            if piece:
                self._vi_auto += 1
                self.vi_lines[self._vi_auto] = [self._vi_break, piece]
                self._vi_break = False
                self.history.add_plain_vi(piece)
        elif kind == "en_line":  # (line id, English text[, speaker]): history panel + speaker of that line
            self._has_line_ids = True
            line_id, en_text, spk = (tuple(text) + (None,))[:3]
            if spk is not None:
                self._line_spk[line_id] = spk
            self.history.set_en(line_id, en_text, self._line_spk.get(line_id))
            if line_id in self.vi_lines and spk is not None:
                self.dirty = True
            return
        elif kind == "speaker":  # the next English line is this person's
            self._en_speaker = text
            return
        elif kind == "vi_line":
            line_id, line_text = text
            self.history.set_vi(line_id, line_text)
            if line_id <= self._vi_min_id:
                return  # a late fix of a line that is no longer on screen
            if line_id in self.vi_lines:
                self.vi_lines[line_id][1] = line_text  # better translation of the same line: same place
            else:
                self.vi_lines[line_id] = [self._vi_break, line_text]
                self._vi_break = False
        elif kind == "en_fix":  # (old, new): the second listening pass corrected a line
            old, new = text[0].strip(), text[1].strip()
            for line in reversed(self.en_lines):
                if old and old in line[1]:
                    line[1] = line[1].replace(old, new)
                    break
        elif kind in ("en_partial", "vi_partial", "vi_tail"):
            if kind == "en_partial" and text.strip():
                self._heard(now)
            self.state[kind] = text
        elif kind == "status":
            ready = text.startswith("● Sẵn sàng")
            if ready and not self._ready_at:
                self._ready_at = now
            self._status_text = (text, "#8fb197" if ready else THEME["status"])
            self._update_hint()
            if text.startswith("Chủ đề tự nhận"):
                self._show_mode()  # auto topic changed: update the title
        elif kind == "error":
            self._status_text = ("⚠ " + text, "#e0a040")
            self._update_hint()
        else:
            return
        self.dirty = True

    PARA_MAX = 320  # characters; see _flow

    def _flow(self, items) -> str:
        """Join finished pieces into running text; new paragraph after a pause, or after ~320 characters
        at a sentence end. Tk re-wraps a whole paragraph on every change, so one endless paragraph (a talk
        or podcast with no pauses) made each update slower as the meeting went on (03/12/2026: 150
        sentences took >60 s to draw)."""
        return "".join(p for p, _ in self._flow_parts(items))

    def _flow_parts(self, items) -> list:
        """The pieces of _flow as (text with its separator in front, speaker label or None).
        items: (brk, text) or (brk, text, speaker); a new speaker starts a paragraph with a label."""
        out, labels, para, prev_spk = [], [], 0, None
        for item in items:  # brk: a silence came before this piece
            brk, text = item[0], item[1]
            spk = item[2] if len(item) > 2 else None
            if not text:
                continue
            new_speaker = spk is not None and spk != prev_spk
            if spk is not None:
                prev_spk = spk
            if not out:
                out.append(text)
                para = len(text)
            elif brk or new_speaker or (para > self.PARA_MAX and ends_sentence(out[-1])):
                out.append("\n" + text)
                para = len(text)
            else:
                out.append(joiner(out[-1], text) + text)  # no space between Chinese/Japanese sentences
                para += len(text) + 1
            labels.append(spk if new_speaker else None)
        return list(zip(out, labels))

    # The caption box shows only the newest sentences, large; everything said is in the History panel
    # (Ctrl+H). 03/12/2026 user: the box was a wall of text, hard to read; dimming old text made
    # re-reading inconvenient, so old text moved to its own panel instead.
    MAIN_EN, MAIN_VI = 2, 2  # finished sentences kept in each box (plus the live words); 4 overflowed the box

    def _flow_tokens(self, items, partial="", tail=""):
        """Tokens of the running text (finished pieces, then the live words on the same line)."""
        parts = self._flow_parts(items)
        toks = []
        for i, (p, spk) in enumerate(parts):
            words = tokens(p.lstrip() if i == 0 else p)  # words, or single CJK characters (languages.py)
            if spk is not None and words:
                # "Người 2:" in that person's colour at the start of their paragraph
                toks.append((("\n" if i else "") + speaker_label(spk), f"spk{spk % len(SPEAKER_COLORS)}"))
                words[0] = " " + words[0].lstrip()
            toks += [(w, "") for w in words]
        live = self._tokens("", partial, tail)
        if live and toks and not live[0][0][:1].isspace() and joiner(toks[-1][0], live[0][0]) == " ":
            live[0] = (" " + live[0][0], live[0][1])  # live words continue the same line
        return toks + live

    def _poll(self):
        now = time.time()
        try:
            while True:
                kind, text = self.ui_q.get_nowait()
                self._on_event(kind, text, now)
        except queue.Empty:
            pass
        # Until the first words arrive, the empty box says what is going on (users asked "when is it
        # ready?": the only sign was a small "Deepgram nova-3 · live" status line).
        hint = ""
        if not self.en_lines and not self.vi_lines and not self.state["en_partial"]:
            if not self._ready_at:
                hint = "Đang kết nối…"
            elif now - self._ready_at < 10:
                hint = "Sẵn sàng. Phụ đề sẽ hiện ở đây khi có người nói."
            else:
                hint = ("Chưa nghe thấy tiếng nào. Hãy bật âm thanh cuộc họp hoặc video "
                        "(app nghe từ loa/tai nghe đang dùng; đổi trong Cài đặt › Nghe từ).")
        if hint != self._hint:
            self._hint, self.dirty = hint, True
        if self.dirty:
            self._trim_history()
            self._target[self.en] = self._flow_tokens(self.en_lines[-self.MAIN_EN:], self.state["en_partial"])
            vi_items = [(v[0], v[1], self._line_spk.get(i)) for i, v in sorted(self.vi_lines.items())][-self.MAIN_VI:]
            self._target[self.vi] = self._flow_tokens(vi_items, self.state["vi_partial"], self.state["vi_tail"])
            if self._hint:
                self._target[self.vi] = [(t, "hint") for t, _ in self._tokens(self._hint)]
            self.dirty = False
        for w in (self.en, self.vi):
            if self._screen[w] != self._target[w]:
                self._step(w)
        self.root.after(TICK_MS, self._poll)

    # Smooth drawing (03/12/2026, user: captions "đơ đơ", popping in). Before, every update deleted and
    # re-inserted the whole box (up to 30k characters) every 40 ms: heavier as the meeting went on, and a
    # replaced line (offline draft -> Gemini) jumped in at once. Now the screen keeps a word list; each tick
    # only the words after the first difference are rewritten, and new or changed words are typed in
    # (1 word per tick, or ~6 ticks to catch up on a long change).
    HISTORY_CHARS = 20000  # ~25-30 min to scroll back (the full transcript is saved to file)

    @staticmethod
    def _tokens(final, partial="", tail=""):
        """Words with their leading space/newline, tagged: "" finished, "partial" live, "tail" may change."""
        out = []
        for text, tag in ((final, ""), (partial, "partial"), (tail, "tail")):
            text = text.strip() if tag else text.lstrip()
            for i, tok in enumerate(tokens(text)):
                if i == 0 and out and not tok[:1].isspace() and joiner(out[-1][0], tok) == " ":
                    tok = " " + tok  # live words continue the same line
                out.append((tok, tag))
        return out

    @staticmethod
    def _norm(tok):  # punctuation/case fixes ("Okay" -> "Okay,") count as the same word
        return "".join(c for c in tok.lower() if c.isalnum())

    @staticmethod
    def _insert_runs(widget, index, tokens):
        """Insert tokens at a char offset, one call per run of same-colour words (one call per word took
        seconds on a long meeting)."""
        pos, run, run_tag = index, [], None
        for tok, tag in tokens + [(None, None)]:
            if run and (tok is None or tag != run_tag):
                text = "".join(run)
                widget.insert(f"1.0 + {pos} chars", text, run_tag or ())
                pos += len(text)
                run = []
            if tok is not None:
                run.append(tok)
                run_tag = tag
        return pos

    def _step(self, widget):
        """Move the screen one step towards the target.

        New words at the end are typed in (1 word per tick, ~6 ticks for a long burst). A changed line
        (offline draft -> Gemini, a fixed English line) is NOT retyped from the first difference: the words
        are compared and only the parts that differ are swapped in place; equal words do not move
        (03/12/2026 user: the whole line poured in again from the start and was hard to read)."""
        shown, target = self._screen[widget], self._target[widget]
        n = min(len(shown), len(target))
        same = 0  # words that stay exactly as they are (text and colour)
        while same < n and shown[same] == target[same]:
            same += 1
        follow = self.follow.get(widget, True)
        top = widget.index("@0,0")
        widget.configure(state="normal")
        starts = [0]
        for t, _ in shown:
            starts.append(starts[-1] + len(t))

        if same == len(shown):
            # Only new words at the end: typewriter.
            rest = len(target) - same
            step = 1 if rest <= 6 else -(-rest // 6)
            new = target[:same + step]
            self._insert_runs(widget, starts[same], new[same:])
        else:
            # Edits inside the text: word diff (by letters, so "okay" -> "Okay," is the same word).
            import difflib
            a, b = shown[same:], target[same:]
            ops = difflib.SequenceMatcher(None, [self._norm(t) for t, _ in a], [self._norm(t) for t, _ in b],
                                          autojunk=False).get_opcodes()
            typed_later = 0
            if ops and ops[-1][0] == "insert" and ops[-1][1] == len(a):
                typed_later = ops[-1][4] - ops[-1][3]  # words added at the very end: typed in next ticks
                ops = ops[:-1]
            for op, i1, i2, j1, j2 in reversed(ops):  # back to front: earlier offsets stay valid
                if op == "equal":
                    # same words; swap only those whose punctuation, spacing or colour changed
                    for k in range(i2 - i1 - 1, -1, -1):
                        if a[i1 + k] != b[j1 + k]:
                            s, e = starts[same + i1 + k], starts[same + i1 + k + 1]
                            widget.delete(f"1.0 + {s} chars", f"1.0 + {e} chars")
                            self._insert_runs(widget, s, [b[j1 + k]])
                    continue
                s, e = starts[same + i1], starts[same + i2]
                if e > s:
                    widget.delete(f"1.0 + {s} chars", f"1.0 + {e} chars")
                self._insert_runs(widget, s, b[j1:j2])
            new = target[:len(target) - typed_later]

        if follow:
            widget.see("end")
        else:
            widget.yview(top)
        widget.configure(state="disabled")
        self._screen[widget] = new

    def _trim_history(self):
        """Keep ~20k characters on screen (enough to scroll back a long meeting). Old lines are dropped
        in one batch, so the box is redrawn from the top only rarely."""
        if sum(len(l[1]) for l in self.en_lines) > self.HISTORY_CHARS * 1.25:
            while sum(len(l[1]) for l in self.en_lines) > self.HISTORY_CHARS:
                self.en_lines.pop(0)
        if sum(len(v[1]) for v in self.vi_lines.values()) > self.HISTORY_CHARS * 1.25:
            for k in sorted(self.vi_lines):
                if sum(len(v[1]) for v in self.vi_lines.values()) <= self.HISTORY_CHARS:
                    break
                self._vi_min_id = max(self._vi_min_id, k)
                del self.vi_lines[k]

    from .app import ROOT as _ROOT
    GEOMETRY_FILE = _ROOT / ".window_geometry"

    def _load_geometry(self):
        try:
            g = self.GEOMETRY_FILE.read_text(encoding="utf-8").strip()
            return g if "x" in g and "+" in g else None
        except OSError:
            return None

    def close(self):
        try:
            self.GEOMETRY_FILE.write_text(self.root.geometry(), encoding="utf-8")  # remember size/position
        except Exception:
            pass
        self.history.save_geometry()
        try:
            self.on_close()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()
