"""Start window + Settings, so nobody has to edit config.json by hand.

    python -m live_caption.launcher        (run.bat does this)

Start window: key status, "Họp" / "Game" buttons, Settings, open the transcripts folder.
Settings: API keys (masked, with a "Kiểm tra" test button), engine, name lists, font size,
opacity, audio device, live-translation style, second pass / accurate transcript / minutes.
Everything is saved to config.json; keys are never printed.
"""
import json
import os
import shutil
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .app import ENGINES, MODES, ROOT  # app.py imports only the standard library at the top

CONFIG = ROOT / "config.json"
BG, CARD, FG, DIM, ACCENT, OK, BAD = "#1c1c1c", "#2b2b2b", "#f2f2f2", "#9a9a9a", "#57c8ff", "#6ccb5f", "#ff99a4"  # Sun Valley dark
FONT = "Segoe UI"
STYLES = {"fast": "Nhanh (~0.9 s, đuôi hay đổi)", "balanced": "Cân bằng (~1.15 s)", "steady": "Ổn định (~1.4 s)"}


def load_cfg() -> dict:
    if not CONFIG.exists():
        # repo: next to the code; LiveCaption.exe: bundled inside it
        for example in (ROOT / "config.example.json", Path(__file__).resolve().parent.parent / "config.example.json"):
            if example.exists():
                shutil.copy(example, CONFIG)
                break
    return json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}


def save_cfg(cfg: dict):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def test_key(kind: str, key: str) -> tuple[bool, str]:
    """Cheap request that only checks the key (no audio, almost no cost)."""
    if not key:
        return False, "chưa nhập"
    import requests  # imported here: on a fresh PC this module loads before bootstrap installs requests
    try:
        if kind == "deepgram":
            r = requests.get("https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {key}"}, timeout=10)
        else:
            r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1},
                             headers={"x-goog-api-key": key}, timeout=10)
    except requests.RequestException as e:
        return False, f"lỗi mạng ({type(e).__name__})"
    if r.status_code == 200:
        return True, "hợp lệ ✓"
    return False, {401: "sai key", 403: "key bị từ chối", 429: "hết quota"}.get(r.status_code, f"HTTP {r.status_code}")


def audio_devices() -> list[str]:
    try:
        import soundcard as sc
        return [m.name for m in sc.all_microphones(include_loopback=True) if m.isloopback]
    except Exception:
        return []


def style(root):
    """Windows 11 look (Sun Valley theme, dark). The plain 'clam' theme looked dated: grey
    read-only combo boxes with grey text, old check boxes and sliders."""
    try:
        import sv_ttk
        sv_ttk.set_theme("dark")
    except Exception:
        ttk.Style(root).theme_use("clam")
    s = ttk.Style(root)
    s.configure("TLabel", font=(FONT, 10))
    s.configure("Dim.TLabel", foreground=DIM, font=(FONT, 9))
    s.configure("Title.TLabel", font=(FONT, 18, "bold"))
    s.configure("H.TLabel", font=(FONT, 11, "bold"))
    s.configure("Big.Accent.TButton", font=(FONT, 12, "bold"), padding=(16, 14))
    s.configure("Big.TButton", font=(FONT, 12, "bold"), padding=(16, 14))
    root.configure(bg=BG)


class Settings(tk.Toplevel):
    def __init__(self, master, cfg: dict, on_saved):
        super().__init__(master)
        self.cfg, self.on_saved = cfg, on_saved
        self.title("Cài đặt · Live Caption")
        self.configure(bg=BG)
        style(self)
        self.geometry("640x760")
        self.minsize(560, 600)
        self.transient(master)
        self.grab_set()

        # Fixed footer: Save / Cancel stay visible however far the form is scrolled.
        bar = ttk.Frame(self, padding=(20, 10, 20, 14))
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Huỷ", width=10, command=self.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="Lưu", width=10, style="Accent.TButton", command=self._save).pack(side="right")
        ttk.Button(bar, text="Xuất cài đặt…", command=self._export).pack(side="left")
        ttk.Button(bar, text="Nhập…", command=self._import).pack(side="left", padx=(8, 0))
        ttk.Separator(self, orient="horizontal").pack(side="bottom", fill="x")

        canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        body = ttk.Frame(canvas, padding=20)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-1 * (e.delta // 120), "units"))
        canvas.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        self.row = 0

        def section(title):
            ttk.Label(body, text=title, style="H.TLabel").grid(row=self.row, column=0, columnspan=3, sticky="w", pady=(16, 6))
            self.row += 1

        def field(label, widget, hint=None):
            ttk.Label(body, text=label).grid(row=self.row, column=0, sticky="nw", padx=(0, 12), pady=4)
            widget.grid(row=self.row, column=1, columnspan=2, sticky="ew", pady=4)
            self.row += 1
            if hint:
                ttk.Label(body, text=hint, style="Dim.TLabel", wraplength=420).grid(row=self.row, column=1, columnspan=2, sticky="w")
                self.row += 1

        # --- keys
        section("🔑 API key")
        self.keys = {}
        for kind, label, url in (("deepgram", "Deepgram", "console.deepgram.com"),
                                 ("gemini", "Gemini", "aistudio.google.com/apikey")):
            var = tk.StringVar(value=cfg.get(f"{kind}_api_key", ""))
            frame = ttk.Frame(body)
            entry = ttk.Entry(frame, textvariable=var, show="•")
            entry.pack(side="left", fill="x", expand=True)
            result = ttk.Label(frame, text="", style="Dim.TLabel", width=14)
            show = ttk.Button(frame, text="Hiện", width=5,
                              command=lambda e=entry: e.configure(show="" if e.cget("show") else "•"))
            check = ttk.Button(frame, text="Kiểm tra", command=lambda k=kind, v=var, r=result: self._test(k, v, r))
            show.pack(side="left", padx=(6, 0)); check.pack(side="left", padx=(6, 0)); result.pack(side="left", padx=(8, 0))
            field(label, frame, f"Lấy key tại {url}")
            self.keys[kind] = var

        # --- engine & behaviour
        section("🎧 Nhận giọng nói")
        self.engine = tk.StringVar(value=cfg.get("engine", "deepgram"))
        cb = ttk.Combobox(body, state="readonly", values=[f"{k} — {v}" for k, v in ENGINES.items()])
        cb.set(next((f"{k} — {v}" for k, v in ENGINES.items() if k == self.engine.get()), ""))
        cb.bind("<<ComboboxSelected>>", lambda e: self.engine.set(cb.get().split(" — ")[0]))
        field("Engine", cb)
        devices = ["Mặc định (loa đang dùng)"] + audio_devices()
        self.device = ttk.Combobox(body, state="readonly", values=devices)
        self.device.set(cfg.get("device") or devices[0])
        field("Nghe từ", self.device, "Loa/tai nghe mà cuộc họp đang phát ra.")

        self.flags = {}
        for key, label, default in (("second_pass", "Tự sửa phụ đề sau vài giây (nghe lại, chính xác hơn)", True),
                                    ("accurate_transcript", "Transcript chính xác + tách người nói khi tắt app", True),
                                    ("summarize_on_exit", "Biên bản tiếng Việt sau buổi họp", True),
                                    ("offline_translation", "Dịch tạm offline ngay trên máy (hiện nhanh)", False)):
            var = tk.BooleanVar(value=bool(cfg.get(key, default)))
            ttk.Checkbutton(body, text=label, variable=var, style="Switch.TCheckbutton").grid(
                row=self.row, column=0, columnspan=3, sticky="w", pady=4)
            self.row += 1
            self.flags[key] = var
        # Offline model status, always shown: downloaded, or a download button.
        from .models import missing, packages_missing
        f = ttk.Frame(body)
        self.model_status = ttk.Label(f, style="Dim.TLabel", wraplength=380)
        self.model_status.pack(side="left")
        self.model_btn = ttk.Button(f, text="⬇ Tải (~150 MB)", command=self._download_models)
        if missing() or packages_missing():
            self.model_status.configure(text="Model offline: chưa tải. Không tải thì chỉ dịch bằng Gemini.")
            self.model_btn.pack(side="left", padx=(8, 0))
        else:
            self.model_status.configure(text="Model offline: ✓ đã tải", foreground=OK)
        f.grid(row=self.row, column=0, columnspan=3, sticky="w", padx=(4, 0), pady=(0, 4))
        self.row += 1

        # --- vocabulary
        section("📝 Tên riêng, thuật ngữ (cách nhau bằng dấu phẩy)")
        self.vocab = tk.Text(body, height=3, bg=CARD, fg=FG, insertbackground=FG, relief="flat", wrap="word",
                             font=(FONT, 10), padx=8, pady=6, highlightthickness=1, highlightbackground="#3a3a3a",
                             highlightcolor=ACCENT)
        self.vocab.insert("1.0", cfg.get("vocabulary", ""))
        field("Họp", self.vocab, "Tên người, dự án, sản phẩm… giúp nghe và dịch đúng.")
        self.gvocab = tk.Text(body, height=3, bg=CARD, fg=FG, insertbackground=FG, relief="flat", wrap="word",
                              font=(FONT, 10), padx=8, pady=6, highlightthickness=1, highlightbackground="#3a3a3a",
                              highlightcolor=ACCENT)
        self.gvocab.insert("1.0", cfg.get("game_vocabulary", ""))
        field("Game", self.gvocab, "Tên nhân vật, địa danh trong game.")

        # --- display
        section("🖥 Hiển thị")
        self.font = tk.IntVar(value=int(cfg.get("font_size", 20)))
        field("Cỡ chữ tiếng Việt", ttk.Spinbox(body, from_=12, to=40, textvariable=self.font, width=6))
        self.opacity = tk.DoubleVar(self, value=max(0.85, float(cfg.get("opacity", 0.97))))
        f = ttk.Frame(body)
        pct = ttk.Label(f, width=5, anchor="e")
        scale = ttk.Scale(f, from_=0.85, to=1.0, variable=self.opacity,
                          command=lambda v: pct.configure(text=f"{float(v):.0%}"))
        scale.pack(side="left", fill="x", expand=True)
        pct.pack(side="left", padx=(8, 0))
        scale.set(self.opacity.get())
        pct.configure(text=f"{self.opacity.get():.0%}")
        field("Độ đậm nền", f)
        self.style_var = ttk.Combobox(body, state="readonly", values=list(STYLES.values()))
        self.style_var.set(STYLES.get(cfg.get("caption_style", "fast"), STYLES["fast"]))
        field("Dịch tạm", self.style_var, "Nhanh: hiện sớm nhưng đuôi câu hay đổi. Ổn định: chậm hơn, ít nhảy chữ.")
        self.show_en = tk.BooleanVar(value=bool(cfg.get("show_english", True)))
        ttk.Checkbutton(body, text="Hiện dòng tiếng Anh", variable=self.show_en, style="Switch.TCheckbutton").grid(
            row=self.row, column=0, columnspan=3, sticky="w", pady=4)
        self.row += 1
        self.gap = tk.DoubleVar(value=float(cfg.get("paragraph_gap_s", 2.0)))
        field("Xuống đoạn khi nghỉ (giây)", ttk.Spinbox(body, from_=0.5, to=10, increment=0.5, textvariable=self.gap, width=6))

        # --- files
        section("📂 Lưu transcript")
        self.tdir = tk.StringVar(value=str(cfg.get("transcript_dir", "transcripts")))
        f = ttk.Frame(body)
        ttk.Entry(f, textvariable=self.tdir).pack(side="left", fill="x", expand=True)
        ttk.Button(f, text="Chọn…", command=self._pick_dir).pack(side="left", padx=(6, 0))
        field("Thư mục", f, "Có thể chọn thư mục Google Drive để tự đồng bộ.")

    def _download_models(self):
        from .models import install
        self.model_btn.configure(state="disabled")

        def say(text, color=DIM):
            self.after(0, lambda: self.model_status.configure(text=text, foreground=color))

        def run():
            try:
                install(say)
            except Exception as e:
                say(f"Tải lỗi: {e}", BAD)
                self.after(0, lambda: self.model_btn.configure(state="normal"))
                return
            c = load_cfg()
            c.pop("offline_models", None)
            save_cfg(c)
            self.after(0, self.model_btn.pack_forget)
            say("Model offline: ✓ đã tải", OK)
            self.after(0, self.on_saved)
        threading.Thread(target=run, daemon=True).start()

    # --- move settings to another computer (config.json is not in git: it holds the keys)
    PORTABLE_SKIP = ("device", "transcript_dir", "offline_models")  # differ per computer

    def _export(self):
        from tkinter import messagebox
        p = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="live-caption-settings.json",
                                         filetypes=[("JSON", "*.json")])
        if not p:
            return
        with_keys = messagebox.askyesno("Xuất cài đặt", "Kèm luôn API key?\n\nCó: máy mới khỏi nhập lại key, nhưng phải "
                                        "giữ file này cẩn thận (đừng gửi ai, đừng đưa lên git).\nKhông: chỉ xuất từ riêng "
                                        "và tuỳ chỉnh.", parent=self)
        c = {k: v for k, v in load_cfg().items()
             if k not in self.PORTABLE_SKIP and (with_keys or not k.endswith("_api_key"))}
        Path(p).write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
        messagebox.showinfo("Xuất cài đặt", f"Đã lưu: {p}", parent=self)

    def _import(self):
        from tkinter import messagebox
        p = filedialog.askopenfilename(parent=self, filetypes=[("JSON", "*.json")])
        if not p:
            return
        try:
            new = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception as e:
            messagebox.showerror("Nhập cài đặt", f"File không đọc được: {e}", parent=self)
            return
        c = load_cfg()
        c.update({k: v for k, v in new.items() if k not in self.PORTABLE_SKIP and (v or not k.endswith("_api_key"))})
        save_cfg(c)
        messagebox.showinfo("Nhập cài đặt", "Đã nhập. Mở lại Cài đặt để xem.", parent=self)
        self.on_saved()
        self.destroy()

    def _test(self, kind, var, label):
        label.configure(text="đang kiểm tra…", foreground=DIM)

        def run():
            ok, msg = test_key(kind, var.get().strip())
            self.after(0, lambda: label.configure(text=msg, foreground=OK if ok else BAD))
        threading.Thread(target=run, daemon=True).start()

    def _pick_dir(self):
        d = filedialog.askdirectory(parent=self, initialdir=str(ROOT))
        if d:
            self.tdir.set(d)

    def _save(self):
        c = self.cfg
        for kind, var in self.keys.items():
            c[f"{kind}_api_key"] = var.get().strip()
        c["engine"] = self.engine.get()
        dev = self.device.get()
        c["device"] = None if dev.startswith("Mặc định") else dev
        for key, var in self.flags.items():
            c[key] = bool(var.get())
        c["vocabulary"] = " ".join(self.vocab.get("1.0", "end").split())
        c["game_vocabulary"] = " ".join(self.gvocab.get("1.0", "end").split())
        c["font_size"] = int(self.font.get())
        c["opacity"] = round(float(self.opacity.get()), 2)
        c["caption_style"] = next((k for k, v in STYLES.items() if v == self.style_var.get()), "fast")
        c["show_english"] = bool(self.show_en.get())
        c["paragraph_gap_s"] = float(self.gap.get())
        c["transcript_dir"] = self.tdir.get().strip() or "transcripts"
        save_cfg(c)
        self.on_saved()
        self.destroy()


class Launcher:
    def __init__(self):
        self.cfg = load_cfg()
        self.choice = None
        r = self.root = tk.Tk()
        from .winapp import tk_icon
        tk_icon(r)
        r.title("Live Caption EN → VI")
        r.configure(bg=BG)
        r.minsize(560, 420)  # height follows the content (the offline-model offer adds a block)
        r.resizable(False, False)
        style(r)
        box = ttk.Frame(r, padding=26)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="Live Caption  EN → VI", style="Title.TLabel").pack(anchor="w")
        ttk.Label(box, text="Phụ đề + dịch trực tiếp cho mọi cuộc họp và game", style="Dim.TLabel").pack(anchor="w", pady=(2, 16))
        self.status = ttk.Label(box, text="", style="Dim.TLabel", justify="left")
        self.status.pack(anchor="w", pady=(0, 16))
        row = ttk.Frame(box)
        row.pack(fill="x")
        row.columnconfigure((0, 1), weight=1)
        ttk.Button(row, text=MODES["meeting"]["label"], style="Big.Accent.TButton",
                   command=lambda: self._start("meeting")).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(row, text=MODES["game"]["label"], style="Big.Accent.TButton",
                   command=lambda: self._start("game")).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        # Meeting template: how terms are translated (IT keeps "deploy", accounting says "trích trước"...).
        from .translate import DEFAULT_TOPIC, TOPIC_CHOICES
        trow = ttk.Frame(box)
        trow.pack(fill="x", pady=(10, 0))
        ttk.Label(trow, text="Chủ đề họp:").pack(side="left")
        self.topic = ttk.Combobox(trow, state="readonly", width=28, values=list(TOPIC_CHOICES.values()))
        self.topic.set(TOPIC_CHOICES.get(self.cfg.get("topic", DEFAULT_TOPIC), TOPIC_CHOICES[DEFAULT_TOPIC]))
        self.topic.pack(side="left", padx=(8, 0))
        self.topic.bind("<<ComboboxSelected>>", lambda e: self._set_topic())
        ttk.Label(trow, text="(Ctrl+K đổi khi đang chạy)", style="Dim.TLabel").pack(side="left", padx=(8, 0))
        tools = ttk.Frame(box)
        tools.pack(fill="x", pady=(14, 0))
        ttk.Button(tools, text="⚙  Cài đặt", command=self._settings).pack(side="left")
        ttk.Button(tools, text="📂  Transcript", command=self._open_transcripts).pack(side="left", padx=8)
        # Offline models are not in git (~150 MB after download): offer a one-click download when missing.
        self.offer = ttk.Frame(box)
        ttk.Label(self.offer, text="Chưa có model offline (~150 MB). Có model thì bản dịch đầu hiện nhanh hơn ~1 s "
                  "và dùng được engine offline; không có thì dịch hoàn toàn bằng Gemini.",
                  style="Dim.TLabel", wraplength=480, justify="left").pack(anchor="w")
        btns = ttk.Frame(self.offer)
        btns.pack(anchor="w", pady=(6, 0))
        self.dl = ttk.Button(btns, text="⬇  Tải model offline", command=self._download_models)
        self.dl.pack(side="left")
        ttk.Button(btns, text="Không tải, dùng Gemini", command=self._skip_models).pack(side="left", padx=8)
        self.hint = ttk.Label(box, text="Trong lúc chạy: Ctrl+G Họp/Game · Ctrl+K chủ đề · Ctrl +/− cỡ chữ · Ctrl+E ẩn tiếng Anh · Esc thoát",
                              style="Dim.TLabel", wraplength=460)
        self.hint.pack(anchor="w", pady=(18, 0))
        self._refresh()

    def _refresh(self):
        c = self.cfg = load_cfg()
        eng = c.get("engine", "deepgram")
        need = "deepgram" if eng == "deepgram" else ("gemini" if eng != "offline" else None)
        mark = lambda k: "✓" if c.get(f"{k}_api_key") else "✗ chưa có"
        lines = [f"Engine: {ENGINES.get(eng, eng)}",
                 f"Deepgram key: {mark('deepgram')}    ·    Gemini key: {mark('gemini')}"]
        if need and not c.get(f"{need}_api_key"):
            lines.append(f"⚠ Cần nhập key {need.title()} trong Cài đặt trước khi bắt đầu.")
        from .bootstrap import PROBLEM
        if PROBLEM:  # why this old window and not the new one
            lines.append("⚠ Giao diện mới chưa mở được: " + "; ".join(PROBLEM)[:220])
            lines.append(f"   Chi tiết: {LOG}")
        from .models import missing, packages_missing
        ready = not missing() and not packages_missing()
        skipped = c.get("offline_models") == "skip"
        if ready:
            lines.append("Model offline: ✓ (dịch tạm trên máy, rồi Gemini dịch lại)")
        elif skipped:
            lines.append("Model offline: không dùng (dịch bằng Gemini) · tải lại được trong Cài đặt")
        if eng == "offline" and not ready:
            lines.append("⚠ Engine offline cần model offline.")
        if not ready and (not skipped or eng == "offline"):
            self.offer.pack(anchor="w", fill="x", pady=(14, 0), before=self.hint)
        else:
            self.offer.pack_forget()
        self.status.configure(text="\n".join(lines))

    def _set_topic(self):
        from .translate import TOPIC_CHOICES
        key = next(k for k, label in TOPIC_CHOICES.items() if label == self.topic.get())
        c = load_cfg()
        c["topic"] = key
        save_cfg(c)
        self.cfg = c

    def _skip_models(self):
        c = load_cfg()
        c["offline_models"] = "skip"
        c["offline_translation"] = False
        save_cfg(c)
        self._refresh()

    def _download_models(self):
        from .models import install
        self.dl.configure(state="disabled")

        def run():
            try:
                install(lambda t: self.root.after(0, lambda: self.status.configure(text=t)))
            except Exception as e:
                msg = f"Tải model lỗi: {e}"
                self.root.after(0, lambda: self.status.configure(text=msg))
                self.root.after(0, lambda: self.dl.configure(state="normal"))
                return
            c = load_cfg()
            c.pop("offline_models", None)
            save_cfg(c)
            self.root.after(1500, self._refresh)
        threading.Thread(target=run, daemon=True).start()

    def _settings(self):
        Settings(self.root, self.cfg, self._refresh)

    def _open_transcripts(self):
        d = Path(self.cfg.get("transcript_dir", "transcripts"))
        d = d if d.is_absolute() else ROOT / d
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(d)  # Windows

    def _start(self, mode):
        eng = self.cfg.get("engine", "deepgram")
        need = "deepgram" if eng == "deepgram" else ("gemini" if eng != "offline" else None)
        if need and not self.cfg.get(f"{need}_api_key"):
            self._settings()
            return
        self.choice = mode
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        return self.choice


LOG = ROOT / "logs" / "live-caption.log"


def _log_to_file(force=False):
    """Started with pythonw (no console window), or as a caption session child (its stdout is
    discarded): send prints and errors to logs/live-caption.log."""
    if not force and sys.stdout is not None and sys.stderr is not None:
        return  # started from a console: keep printing there
    LOG.parent.mkdir(exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 2_000_000:
        LOG.replace(LOG.with_suffix(".old.log"))
    f = open(LOG, "a", encoding="utf-8", buffering=1)
    f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start\n")
    sys.stdout = sys.stderr = f


def main(argv=None):
    """Start the app.

    1. bootstrap: install missing Python packages / WebView2 (first run on a fresh PC).
    2. HTML start window (webui.py); each caption session runs as a child process:
       `launcher --session meeting|game`.
    3. If the HTML window cannot be used (no WebView2), the older Tk start window below.
    """
    argv = sys.argv[1:] if argv is None else argv
    _log_to_file(force=argv[:1] == ["--session"])
    from .winapp import set_app_id
    set_app_id()  # own taskbar button + icon, not Python's
    try:
        if argv[:1] == ["--session"]:
            from .app import main as run_app
            run_app(["--mode", argv[1] if len(argv) > 1 else "meeting"])
            return
        from .bootstrap import ensure
        if ensure():
            try:
                from .webui import run as run_webui
                run_webui()
                return
            except Exception as e:
                import traceback
                traceback.print_exc()
                print("HTML start window failed: using the Tk one")
                from .bootstrap import PROBLEM
                PROBLEM.append(f"{type(e).__name__}: {str(e)[:120]}")
        while True:
            mode = Launcher().run()
            if not mode:
                return
            from .app import main as run_app
            run_app(["--mode", mode])
            # back to the start window after the meeting ends (Esc)
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        from tkinter import messagebox
        r = tk.Tk(); r.withdraw()
        messagebox.showerror("Live Caption", f"App gặp lỗi và phải dừng. Chi tiết trong:\n{LOG}")
        raise


if __name__ == "__main__":
    main()
