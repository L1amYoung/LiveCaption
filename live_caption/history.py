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
        head.pack(fill="x", padx=20, pady=(14, 4))
        tk.Label(head, text="Lịch sử", bg=theme["bg"], fg=theme["vi"], font=(font, 13)).pack(side="left")
        btn = dict(bg="#2c2723", fg=theme["en"], font=(font, 9), padx=10, pady=3, cursor="hand2")
        export = tk.Label(head, text="Xuất ▾", **btn)
        export.pack(side="right")
        self._export_menu = tk.Menu(w, tearoff=0, bg="#2c2723", fg=theme["vi"], activebackground="#3a342f",
                                    activeforeground=theme["vi"], bd=0, font=(font, 10))
        self._export_menu.add_command(label="Phụ đề song ngữ (.srt)", command=lambda: self.export("srt"))
        self._export_menu.add_command(label="Văn bản (.txt)", command=lambda: self.export("txt"))
        self._export_menu.add_separator()
        self._export_menu.add_command(label="Copy toàn bộ tiếng Việt", command=lambda: self.copy_all("vi"))
        self._export_menu.add_command(label="Copy toàn bộ Anh + Việt", command=lambda: self.copy_all("both"))
        export.bind("<Button-1>", lambda e: self._export_menu.tk_popup(e.x_root, e.y_root))
        # AI summary of everything so far: topic, goal, what was decided and by whom (summarize.py)
        summary = tk.Label(head, text="Tóm tắt", **btn)
        summary.pack(side="right", padx=(0, 6))
        summary.bind("<Button-1>", lambda e: self.summarize())
        self._font = font
        # search: type to highlight, Enter for the next match
        search = tk.Frame(w, bg=theme["bg"])
        search.pack(fill="x", padx=20, pady=(2, 8))
        self.query = tk.StringVar()
        self.search_entry = tk.Entry(search, textvariable=self.query, bg="#2c2723", fg=theme["vi"], bd=0,
                                     insertbackground=theme["vi"], font=(font, 10), relief="flat")
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=5, ipadx=8)
        self.search_info = tk.Label(search, text="Ctrl+F tìm", bg=theme["bg"], fg=theme["status"], font=(font, 9))
        self.search_info.pack(side="left", padx=(8, 0))
        self.query.trace_add("write", lambda *a: self.find(restart=True))
        self.search_entry.bind("<Return>", lambda e: self.find())
        self.search_entry.bind("<Escape>", lambda e: (self.query.set(""), self.text.focus_set()))
        w.bind("<Control-f>", lambda e: (self.search_entry.focus_set(), self.search_entry.select_range(0, "end")))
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
        t.tag_configure("hit", background="#5a4a2c")
        t.tag_configure("hit_now", background="#8a6a34")
        # read-only but selectable: block typing, keep copy
        t.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a", "f")) else "break")
        # right click on a sentence: copy it
        self._line_menu = tk.Menu(w, tearoff=0, bg="#2c2723", fg=theme["vi"], activebackground="#3a342f",
                                  activeforeground=theme["vi"], bd=0, font=(font, 10))
        t.bind("<Button-3>", self._on_right_click)
        self.times = {}        # line id -> time the entry appeared (for .srt)
        self.started = time.time()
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
            self.times[line] = time.time()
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

    # ------------------------------------------------------------ search, copy, export
    def find(self, restart=False):
        t, q = self.text, self.query.get().strip()
        t.tag_remove("hit", "1.0", "end")
        t.tag_remove("hit_now", "1.0", "end")
        if not q:
            self.search_info.configure(text="Ctrl+F tìm")
            return
        hits, idx = [], "1.0"
        while True:
            idx = t.search(q, idx, nocase=True, stopindex="end")
            if not idx:
                break
            end = f"{idx}+{len(q)}c"
            t.tag_add("hit", idx, end)
            hits.append(idx)
            idx = end
        if not hits:
            self.search_info.configure(text="không thấy")
            return
        self._hit = 0 if restart or not hasattr(self, "_hit") else (self._hit + 1) % len(hits)
        cur = hits[self._hit]
        t.tag_add("hit_now", cur, f"{cur}+{len(q)}c")
        t.see(cur)
        self.search_info.configure(text=f"{self._hit + 1}/{len(hits)}")

    def _entry_at(self, index):
        for tag in self.text.tag_names(index):
            if tag[:2] in ("vi", "en") and tag[2:].lstrip("-").isdigit():
                return int(tag[2:])
        return None

    def _vi_of(self, line):
        r = self.text.tag_ranges(f"vi{line}")
        return self.text.get(r[0], r[1]) if r else ""

    def _copy(self, text):
        self.win.clipboard_clear()
        self.win.clipboard_append(text)

    def _on_right_click(self, e):
        line = self._entry_at(self.text.index(f"@{e.x},{e.y}"))
        if line is None:
            return
        m = self._line_menu
        m.delete(0, "end")
        m.add_command(label="Copy câu tiếng Việt", command=lambda: self._copy(self._vi_of(line)))
        m.add_command(label="Copy câu tiếng Anh", command=lambda: self._copy(self._en_text(line)))
        m.add_command(label="Copy cả hai", command=lambda: self._copy(self._en_text(line) + "\n" + self._vi_of(line)))
        m.tk_popup(e.x_root, e.y_root)

    def _entries(self):
        return [(line, self.times.get(line, self.started), self.spk.get(line), self._en_text(line), self._vi_of(line))
                for line in self.ids]

    def copy_all(self, which):
        rows = self._entries()
        if which == "vi":
            self._copy("\n".join(vi for *_, vi in rows))
        else:
            self._copy("\n\n".join(f"{en}\n{vi}" for *_, en, vi in rows))

    def export(self, kind):
        from tkinter import filedialog
        rows = self._entries()
        if not rows:
            return
        name = time.strftime("live-caption_%Y-%m-%d_%H%M") + "." + kind
        path = filedialog.asksaveasfilename(parent=self.win, initialfile=name, defaultextension="." + kind,
                                            filetypes=[("SRT", "*.srt")] if kind == "srt" else [("Text", "*.txt")])
        if not path:
            return
        from .overlay import speaker_label
        if kind == "srt":
            def ts(s):
                s = max(0.0, s)
                return f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{int(s % 60):02d},{int(s * 1000 % 1000):03d}"
            out = []
            for i, (line, t0, spk, en, vi) in enumerate(rows):
                start = t0 - self.started
                end = (rows[i + 1][1] - self.started) if i + 1 < len(rows) else start + 4
                end = max(end, start + 1.5)
                who = (speaker_label(spk) + " ") if spk is not None else ""
                out.append(f"{i + 1}\n{ts(start)} --> {ts(end)}\n{who}{vi}\n{en}\n")
            text = "\n".join(out)
        else:
            text = "\n\n".join(
                time.strftime("%H:%M:%S", time.localtime(t0)) + ("  " + speaker_label(spk).rstrip(":") if spk is not None else "")
                + f"\n{en}\n{vi}" for _, t0, spk, en, vi in rows)
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(text + "\n")
        self.search_info.configure(text="đã xuất ✓")

    # ------------------------------------------------------------ AI summary
    def summarize(self):
        """Summary window: sections Chủ đề / Tóm tắt / Mục tiêu / Đã chốt (what, who, when) / Việc cần làm / Còn mở,
        written by the own endpoint (Cài đặt › Nâng cao) or Gemini from the lines so far. Runs in a thread;
        the window polls for the answer (Tk is not thread-safe)."""
        import threading
        rows = self._entries()
        win = getattr(self, "_sum_win", None)
        if win is None or not win.winfo_exists():
            win = self._sum_win = tk.Toplevel(self.win)
            win.title("Tóm tắt · Live Caption")
            win.configure(bg=self.theme["bg"])
            win.geometry("560x640")
            win.attributes("-topmost", True)
            bar = tk.Frame(win, bg=self.theme["bg"])
            bar.pack(fill="x", padx=16, pady=(12, 4))
            btn = dict(bg="#2c2723", fg=self.theme["en"], font=(self._font, 9), padx=10, pady=3, cursor="hand2")
            again = tk.Label(bar, text="Tóm tắt lại", **btn)
            again.pack(side="right")
            again.bind("<Button-1>", lambda e: self.summarize())
            copy = tk.Label(bar, text="Copy", **btn)
            copy.pack(side="right", padx=(0, 6))
            copy.bind("<Button-1>", lambda e: self._copy(self._sum_text.get("1.0", "end").strip()))
            self._sum_info = tk.Label(bar, text="", bg=self.theme["bg"], fg=self.theme["status"], font=(self._font, 9))
            self._sum_info.pack(side="left")
            t = self._sum_text = tk.Text(win, wrap="word", bg=self.theme["bg"], fg=self.theme["vi"], bd=0,
                                         highlightthickness=0, font=(self._font, 11), padx=16, pady=8)
            t.pack(fill="both", expand=True)
            t.tag_configure("h", foreground=self.theme["en"], font=(self._font, 12, "bold"), spacing1=10, spacing3=4)
            t.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a")) else "break")
            try:
                self.o._dark_frame_of(win)
            except Exception:
                pass
        win.deiconify()
        win.lift()
        if not rows:
            self._show_summary("Chưa có câu nào để tóm tắt.")
            return
        self._sum_info.configure(text=f"Đang tóm tắt {len(rows)} câu…")
        result = {}

        def work():
            from .summarize import summarize, transcript_of
            try:
                result["text"], result["model"] = summarize(self.o.cfg, transcript_of(rows))
            except Exception as e:
                result["text"] = f"Không tóm tắt được: {str(e)[:300]}"

        def poll():
            if "text" not in result:
                win.after(300, poll)
                return
            self._show_summary(result["text"])
            by = f" · {result['model'][:60]}" if result.get("model") else ""
            self._sum_info.configure(text=time.strftime("Cập nhật %H:%M:%S") + f" · {len(rows)} câu{by}")

        threading.Thread(target=work, daemon=True).start()
        win.after(300, poll)

    def _show_summary(self, md: str):
        t = self._sum_text
        t.delete("1.0", "end")
        for line in md.splitlines():
            if line.startswith("#"):
                t.insert("end", line.lstrip("#").strip() + "\n", "h")
            else:
                t.insert("end", line + "\n")

    def clear(self):
        self.text.delete("1.0", "end")
        self.ids.clear()
        self.en.clear()
        self.joined.clear()
        self.spk.clear()
