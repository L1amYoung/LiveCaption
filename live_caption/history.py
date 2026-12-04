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
        # read-only but selectable: block typing, keep copy
        t.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a")) else "break")
        self.ids = []          # line ids in order
        self._auto = 0         # ids for engines without line ids
        self.visible = False
        w.withdraw()

    # ------------------------------------------------------------ window
    def toggle(self):
        self.hide() if self.visible else self.show()

    def show(self):
        if not self.win.winfo_ismapped():
            r = self.o.root
            r.update_idletasks()
            x = r.winfo_x() + r.winfo_width() + 8
            if x + 440 > r.winfo_screenwidth():
                x = max(0, r.winfo_x() - 448)
            self.win.geometry(f"440x{max(420, r.winfo_height())}+{x}+{r.winfo_y()}")
        self.win.deiconify()
        self.o._dark_frame_of(self.win)
        self.visible = True
        self.text.see("end")

    def hide(self):
        self.win.withdraw()
        self.visible = False

    # ------------------------------------------------------------ content
    def _following(self):
        return self.text.yview()[1] >= 0.995

    def set_en(self, line, text):
        follow = self._following()
        t = self.text
        if line in self.ids:
            r = t.tag_ranges(f"en{line}")
            if r:
                t.delete(r[0], r[1])
                t.insert(r[0], text.strip(), ("en", f"en{line}"))
        else:
            self.ids.append(line)
            t.insert("end", time.strftime("%H:%M:%S") + "\n", "time")
            t.insert("end", text.strip(), ("en", f"en{line}"))
            t.insert("end", "\n")
            t.insert("end", "…", ("wait", f"vi{line}"))
            t.insert("end", "\n")
        if follow:
            t.see("end")

    def set_vi(self, line, text):
        if line not in self.ids:
            self.set_en(line, "")
        t = self.text
        r = t.tag_ranges(f"vi{line}")
        if not r:
            return
        follow = self._following()
        t.delete(r[0], r[1])
        # "" = this line was translated together with the one above (merged by the engine)
        t.insert(r[0], text.strip() or "↑ dịch chung với câu trên", ("vi" if text.strip() else "wait", f"vi{line}"))
        if follow:
            t.see("end")

    # engines that send plain text without line ids (offline)
    def add_plain_en(self, text):
        self._auto -= 1
        self.set_en(self._auto, text)

    def add_plain_vi(self, text):
        if self.ids:
            self.set_vi(self.ids[-1], text)

    def clear(self):
        self.text.delete("1.0", "end")
        self.ids.clear()
