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
import tkinter as tk

TICK_MS = 40  # screen refresh; the typewriter reveals about one word per tick
THEME = {
    "bg": "#0f1216", "rule": "#3a4654", "status": "#66717e",
    "en": "#a9b3bf", "en_live": "#7d9bbd",
    "vi": "#f3f5f8", "vi_live": "#9cc3ee", "vi_tail": "#64809e",
}
FONT = "Segoe UI"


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
        self.shown = {"en_partial": "", "vi_partial": ""}  # what the typewriter has revealed so far
        self.dirty = True
        self.vi_size = int(cfg.get("font_size", 20))
        self.show_en = bool(cfg.get("show_english", True))
        self.topmost = True

        r = self.root = tk.Tk()
        r.configure(bg=THEME["bg"])
        r.attributes("-topmost", True)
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

        self.status = tk.Label(r, text="starting…", anchor="w", bg=THEME["bg"], fg=THEME["status"],
                               font=(FONT, 9))
        self.status.pack(fill="x", padx=16, pady=(6, 2))
        self.en = self._text(self._en_font(), THEME["en"], height=int(cfg.get("english_lines", 4)), live=THEME["en_live"])
        self.rule = tk.Frame(r, height=1, bg=THEME["rule"])
        self.vi = self._text(self._vi_font(), THEME["vi"], height=6, live=THEME["vi_live"])
        self.follow = {self.en: True, self.vi: True}  # False while the user scrolls back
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
        self._show_mode()
        r.bind("<Escape>", lambda e: self.close())
        r.protocol("WM_DELETE_WINDOW", self.close)
        r.after(100, self._poll)

    # ---------------------------------------------------------------- layout
    def _en_font(self):
        return (FONT, max(9, self.vi_size - 5))

    def _vi_font(self):
        return (FONT, self.vi_size, "bold")

    def _pack(self):
        for wdg in (self.en, self.rule, self.vi):
            wdg.pack_forget()
        if self.show_en:
            self.en.pack(fill="x", padx=16, pady=(0, 8))
            self.rule.pack(fill="x", padx=16, pady=(0, 10))
        self.vi.pack(fill="both", expand=True, padx=16, pady=(0, 10))

    def _text(self, font, fg, height, live):
        # width=1: the box takes the window's width (a default 80-character box was wider than a
        # narrow window, so new words were cut off at the right edge and seemed to arrive late).
        t = tk.Text(self.root, height=height, width=1, wrap="word", bg=THEME["bg"], fg=fg, font=font, bd=0,
                    highlightthickness=0, cursor="arrow", spacing1=2, spacing2=3, spacing3=6)
        t.tag_configure("partial", foreground=live)
        t.tag_configure("tail", foreground=THEME["vi_tail"])  # words still being heard: may still change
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
        self.root.title(f"Live Caption EN → VI · {self._mode_label()}  (Ctrl+G chế độ · Ctrl+K chủ đề)")

    def _clear(self):
        self.en_lines.clear()
        self.vi_lines.clear()
        for k in self.state:
            self.state[k] = ""
        self.dirty = True

    # ---------------------------------------------------------------- events
    def _on_event(self, kind, text, now):
        if kind == "en_final":
            piece = text.strip()
            if piece:
                self.en_lines.append([now, piece])
            elif text.endswith("\n") and self.en_lines:
                self.en_lines[-1][0] = now - self.para_gap - 1  # explicit end of turn: next text starts a paragraph
        elif kind == "vi_final":  # engines without line ids (offline, gemini preview, groq, ...)
            piece = text.strip()
            if piece:
                self._vi_auto += 1
                self.vi_lines[self._vi_auto] = [now, piece]
        elif kind == "vi_line":
            line_id, line_text = text
            if line_id in self.vi_lines:
                self.vi_lines[line_id][1] = line_text  # better translation of the same line: same place
            else:
                self.vi_lines[line_id] = [now, line_text]
        elif kind == "en_fix":  # (old, new): the second listening pass corrected a line
            old, new = text[0].strip(), text[1].strip()
            for line in reversed(self.en_lines):
                if old and old in line[1]:
                    line[1] = line[1].replace(old, new)
                    break
        elif kind in ("en_partial", "vi_partial", "vi_tail"):
            self.state[kind] = text
        elif kind == "status":
            self._status_text = (text, THEME["status"])
            self._update_hint()
            if text.startswith("Chủ đề tự nhận"):
                self._show_mode()  # auto topic changed: update the title
        elif kind == "error":
            self._status_text = ("⚠ " + text, "#e0a040")
            self._update_hint()
        else:
            return
        self.dirty = True

    def _flow(self, items) -> str:
        """Join finished pieces into running text; new paragraph only after a pause."""
        out, last_t = [], None
        for t, text in items:
            if not text:
                continue
            if last_t is None:
                out.append(text)
            elif t - last_t > self.para_gap:
                out.append("\n" + text)
            else:
                out.append(" " + text)
            last_t = t
        return "".join(out)

    def _poll(self):
        now = time.time()
        try:
            while True:
                kind, text = self.ui_q.get_nowait()
                self._on_event(kind, text, now)
        except queue.Empty:
            pass
        # Typewriter: words of the live (partial) text are revealed one by one instead of
        # jumping in 2-7 word chunks every 0.5 s (the speech server's update rhythm).
        for key in ("en_partial", "vi_partial"):
            shown = self._advance(self.shown[key], self.state[key])
            if shown != self.shown[key]:
                self.shown[key] = shown
                self.dirty = True
        if self.dirty:
            self._render(self.en, self._flow(self.en_lines), self.shown["en_partial"])
            vi = self._flow(v for _, v in sorted(self.vi_lines.items()))
            self._render(self.vi, vi, self.shown["vi_partial"], self.state["vi_tail"])
            self.dirty = False
        self.root.after(TICK_MS, self._poll)

    @staticmethod
    def _advance(shown: str, target: str) -> str:
        """One typewriter step from `shown` towards `target` (word based)."""
        if not target:
            return ""
        if shown == target:
            return shown
        s, t = shown.split(), target.split()

        def key(w):  # punctuation/case fixes ("Okay" -> "Okay,") must not restart the reveal
            return "".join(c for c in w.lower() if c.isalnum())

        same = 0
        while same < min(len(s), len(t)) and key(s[same]) == key(t[same]):
            same += 1
        if same < len(s) and same >= len(t) - 1:
            return target  # the server corrected the last words: just show the correction
        rest = len(t) - same
        step = 1 if rest <= 6 else -(-rest // 6)  # small chunks: 1 word per tick; big: catch up in ~6 ticks
        return " ".join(t[:same + step]) + (" " if same + step < len(t) else "")

    def _render(self, widget, final, partial, tail="", keep=30000):
        """Redraw a box: finished text, then the live words on the same line (not a new one).
        Keeps ~30k characters so the meeting can be scrolled back; while the user is scrolled up,
        the view stays where it is instead of jumping to the end."""
        follow = self.follow.get(widget, True)
        top = widget.index("@0,0")  # first visible character; stays valid as text only grows at the end
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        final = final[-keep:].lstrip()
        widget.insert("end", final)
        live = partial.strip()
        if live:
            widget.insert("end", (" " if final else "") + live, "partial")
        if tail:
            widget.insert("end", (" " if final or live else "") + tail.strip(), "tail")
        if follow:
            widget.see("end")
        else:
            widget.yview(top)
        widget.configure(state="disabled")

    GEOMETRY_FILE = __import__("pathlib").Path(__file__).resolve().parent.parent / ".window_geometry"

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
        try:
            self.on_close()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()
