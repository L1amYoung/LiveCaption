"""History panel: every sentence of the session, English above its Vietnamese, to read back during a
meeting (Ctrl+H on the caption window). The caption window itself shows only the newest lines, large.

03/12/2026 user: dimming old text in the caption box made re-reading inconvenient; a separate,
vertical panel for reading back was asked for instead.

Lines are updated in place (tag per line id): the Gemini version of a translation, or an English line
fixed by the second listening pass, replaces the text of that entry only. The panel follows the newest
entry unless the user has scrolled up.
"""
import time
import tkinter as tk


class History:
    def __init__(self, overlay, theme, font, font_vi):
        self.o = overlay
        self.theme = theme
        w = self.win = tk.Toplevel(overlay.root)
        w.title("Lịch sử · Live Caption")
        w.configure(bg=theme["bg"])
        w.attributes("-topmost", True)
        w.protocol("WM_DELETE_WINDOW", self.hide)
        w.bind("<Control-h>", lambda e: self.toggle())
        w.bind("<Escape>", lambda e: self.hide())
        try:
            from .winapp import tk_icon
            tk_icon(w)
        except Exception:
            pass
        head = tk.Frame(w, bg=theme["bg"])
        head.pack(fill="x", padx=20, pady=(14, 6))
        tk.Label(head, text="Lịch sử", bg=theme["bg"], fg=theme["vi"], font=(font, 13)).pack(side="left")
        tk.Label(head, text="Ctrl+H ẩn/hiện · chọn chữ để copy", bg=theme["bg"], fg=theme["status"],
                 font=(font, 9)).pack(side="right")
        body = tk.Frame(w, bg=theme["bg"])
        body.pack(fill="both", expand=True, padx=(20, 6), pady=(0, 14))
        bar = tk.Scrollbar(body, width=10, troughcolor=theme["bg"], bg=theme["rule"], bd=0, highlightthickness=0)
        t = self.text = tk.Text(body, wrap="word", width=1, bg=theme["bg"], fg=theme["vi"], bd=0, highlightthickness=0,
                                font=(font_vi, 13), spacing1=2, spacing3=2, padx=0, cursor="xterm",
                                yscrollcommand=bar.set, insertwidth=0)
        bar.configure(command=t.yview)
        bar.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        t.tag_configure("time", foreground=theme["status"], font=(font, 9), spacing1=14)
        t.tag_configure("en", foreground=theme["en"], font=(font, 11), spacing3=3)
        t.tag_configure("vi", foreground=theme["vi"], font=(font_vi, 13))
        t.tag_configure("wait", foreground=theme["vi_tail"], font=(font_vi, 13))
        from .overlay import SPEAKER_COLORS
        for i, c in enumerate(SPEAKER_COLORS):
            t.tag_configure(f"spk{i}", foreground=c, font=(font, 9, "bold"))
        # read-only but selectable: block typing, keep copy
        t.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a")) else "break")
        self.ids = []          # line ids that have an entry (shown once translated)
        self.en = {}           # line id -> English text (kept until its translation arrives)
        self.joined = {}       # entry id -> line ids translated together with it (merged by the engine)
        self.spk = {}          # line id -> speaker number (Deepgram diarize)
        self._auto = 0         # ids for engines without line ids
        self.visible = False
        w.withdraw()

    # ------------------------------------------------------------ window
    def toggle(self):
        self.hide() if self.visible else self.show()

    GEOMETRY_FILE = None  # set from the overlay (next to config.json)

    def show(self):
        if not self.win.winfo_ismapped():
            # A tall window of its own: the last size/place, else the right edge of the screen, full height.
            g = None
            try:
                g = self.GEOMETRY_FILE.read_text(encoding="utf-8").strip() if self.GEOMETRY_FILE else None
            except OSError:
                pass
            if not g:
                sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
                g = f"460x{sh - 120}+{sw - 480}+20"
            self.win.geometry(g)
        self.win.deiconify()
        self.o._dark_frame_of(self.win)
        self.visible = True
        self.text.see("end")

    def hide(self):
        self.save_geometry()
        self.win.withdraw()
        self.visible = False

    def save_geometry(self):
        try:
            if self.GEOMETRY_FILE and self.win.winfo_ismapped():
                self.GEOMETRY_FILE.write_text(self.win.geometry(), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------ content
    def _following(self):
        return self.text.yview()[1] >= 0.995

    def _replace(self, tag, text, tags):
        r = self.text.tag_ranges(tag)
        if r:
            self.text.delete(r[0], r[1])
            self.text.insert(r[0], text, tags)

    def _en_text(self, line):
        """English of an entry: its line plus the lines translated together with it."""
        return " ".join(t for t in [self.en.get(line, "")] + [self.en.get(i, "") for i in self.joined.get(line, [])] if t)

    def set_en(self, line, text, spk=None):
        """English of a line. Kept aside until the line is translated; an entry that already exists
        (a line fixed by the second listening pass) is updated in place."""
        self.en[line] = text.strip()
        if spk is not None:
            self.spk[line] = spk
        owner = line if line in self.ids else next((p for p, js in self.joined.items() if line in js), None)
        if owner is not None:
            self._replace(f"en{owner}", self._en_text(owner), ("en", f"en{owner}"))

    def set_vi(self, line, text):
        """The entry appears once the line is translated; a better translation later replaces it."""
        text = text.strip()
        t = self.text
        follow = self._following()
        if not text:
            # translated together with the line before it: its English joins that entry
            prev = max((i for i in self.ids if i < line), default=None)
            if prev is not None and line not in self.ids and line not in self.joined.get(prev, []):
                self.joined.setdefault(prev, []).append(line)
                self._replace(f"en{prev}", self._en_text(prev), ("en", f"en{prev}"))
            return
        if line in self.ids:
            self._replace(f"vi{line}", text, ("vi", f"vi{line}"))
        else:
            self.ids.append(line)
            t.insert("end", time.strftime("%H:%M:%S"), "time")
            if line in self.spk:
                from .overlay import SPEAKER_COLORS, speaker_label
                n = self.spk[line] % len(SPEAKER_COLORS)
                t.insert("end", "  " + speaker_label(self.spk[line]).rstrip(":"), ("time", f"spk{n}"))
            t.insert("end", "\n", "time")
            t.insert("end", self._en_text(line), ("en", f"en{line}"))
            t.insert("end", "\n")
            t.insert("end", text, ("vi", f"vi{line}"))
            t.insert("end", "\n")
        if follow:
            t.see("end")

    # engines that send plain text without line ids (offline)
    def add_plain_en(self, text):
        self._auto -= 1
        self.set_en(self._auto, text)

    def add_plain_vi(self, text):
        if self._auto in self.en:
            self.set_vi(self._auto, text)

    def clear(self):
        self.text.delete("1.0", "end")
        self.ids.clear()
        self.en.clear()
        self.joined.clear()
        self.spk.clear()
