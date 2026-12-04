"""Start window + settings drawn with HTML (live_caption/ui) in a pywebview window (WebView2 on Windows).

Design: claude.ai/artifact/KiR9n8s4d6w6RSfXn9EdLV. The caption session itself runs in a child process
(the Tk overlay), so the two GUI toolkits never share a thread; this window hides while it runs and
comes back when the session ends.

Everything the page calls is a method of `Api` (window.pywebview.api.<name> in ui/app.js). pywebview
exposes every public attribute of the object, so internal state is kept in `_underscored` names.
"""
import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from .app import ROOT
from .languages import CHOICES as LANG_CHOICES
from .launcher import LOG, audio_devices, load_cfg, save_cfg, test_key

UI = Path(__file__).resolve().parent / "ui"

ENGINES = [("deepgram", "Deepgram · chính xác nhất"), ("gemini-stable", "Gemini · nhanh hơn chút"),
           ("offline", "Trên máy · không gửi đi đâu")]
ENGINE_SHORT = {"deepgram": "nghe bằng Deepgram", "gemini-stable": "nghe bằng Gemini", "offline": "chạy hoàn toàn trên máy"}
TOPICS = [("auto", "Tự động"), ("it", "IT"), ("accounting", "Kế toán"), ("general", "Thường ngày")]
STYLES = [("fast", "Nhanh"), ("balanced", "Cân bằng"), ("steady", "Ít nhảy chữ")]
# Fields the settings page may change (anything else in config.json is left alone).
EDITABLE = ("deepgram_api_key", "gemini_api_key", "engine", "device", "second_pass", "accurate_transcript",
            "summarize_on_exit", "offline_translation", "vocabulary", "game_vocabulary", "font_size", "opacity",
            "caption_style", "show_english", "live_partials", "history_open", "transcript_dir", "theme", "topic",
            "source_lang",
            # Nâng cao: Gemini models + an own OpenAI-compatible endpoint (9router behind a tunnel…)
            "translate_model", "translate_backup", "custom_enabled", "custom_base_url", "custom_api_key",
            "custom_model", "custom_use")
DEFAULTS = {"engine": "deepgram", "second_pass": True, "accurate_transcript": True, "summarize_on_exit": True,
            "offline_translation": False, "font_size": 20, "opacity": 0.97, "caption_style": "fast",
            "show_english": True, "transcript_dir": "transcripts", "theme": "auto", "topic": "auto",
            "source_lang": "auto",
            "translate_model": "gemini-3.5-flash-lite", "translate_backup": "gemini-3.1-flash-lite",
            "custom_enabled": False, "custom_base_url": "", "custom_api_key": "", "custom_model": "",
            "custom_use": "refine", "history_open": False, "live_partials": True}
CUSTOM_USES = [("translate", "Dịch chính"), ("refine", "Dịch lại cho hay hơn (chậm)"), ("minutes", "Chỉ viết biên bản")]
PORTABLE_SKIP = ("device", "transcript_dir", "offline_models")  # differ per computer


def need_keys(cfg) -> list:
    eng = cfg.get("engine", "deepgram")
    out = []
    if eng == "deepgram" and not cfg.get("deepgram_api_key"):
        out.append("Deepgram")
    own = cfg.get("custom_enabled") and cfg.get("custom_model") and cfg.get("custom_use") == "translate"
    if eng != "offline" and not cfg.get("gemini_api_key") and not own:
        out.append("Gemini")  # translation and minutes (not needed when the own endpoint translates)
    return out


def session_command(mode: str) -> list:
    """Command that runs one caption session (Tk overlay) without a console window."""
    if getattr(sys, "frozen", False):  # packaged .exe
        return [sys.executable, "--session", mode]
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return [str(pyw if pyw.exists() else exe), "-m", "live_caption.launcher", "--session", mode]


class Api:
    def __init__(self):
        self._window = None
        self._models = {"ready": False, "busy": False, "text": "", "pct": 0, "error": ""}
        self._proc = None

    # ------------------------------------------------------------ state
    def get_state(self):
        cfg = load_cfg()
        view = {k: cfg.get(k, DEFAULTS.get(k, "")) for k in EDITABLE}
        if view["topic"] not in dict(TOPICS):
            view["topic"] = "auto"
        if self._models["busy"] is False and not self._models["error"]:
            from .models import missing, packages_missing
            self._models["ready"] = not missing() and not packages_missing()
        from .translate import GEMINI_MODELS
        return {"cfg": view, "engines": ENGINES, "devices": audio_devices(), "topics": TOPICS, "styles": STYLES,
                "gemini_models": GEMINI_MODELS, "custom_uses": CUSTOM_USES, "source_langs": LANG_CHOICES,
                "models": dict(self._models), "need_keys": need_keys(cfg),
                "engine_label": ENGINE_SHORT.get(cfg.get("engine", "deepgram"), "")}

    def _js(self, code):
        """Run JS in the page; ignored once the window is closed (a download may still be running)."""
        try:
            if self._window is not None:
                self._window.evaluate_js(code)
        except Exception:
            pass

    def _push(self):
        self._js(f"window.lc && window.lc.update({json.dumps(self.get_state())})")

    def set_topic(self, topic):
        cfg = load_cfg()
        cfg["topic"] = topic
        save_cfg(cfg)
        return True

    def set_source_lang(self, code):
        """Language spoken in the meeting/video (languages.py): auto, en, zh, zh-TW, ja."""
        cfg = load_cfg()
        cfg["source_lang"] = code
        save_cfg(cfg)
        return True

    def save(self, form):
        cfg = load_cfg()
        for k in EDITABLE:
            if k in form:
                cfg[k] = form[k]
        cfg["opacity"] = max(0.85, min(1.0, float(cfg.get("opacity", 0.97))))
        save_cfg(cfg)
        return self.get_state()

    def test_key(self, kind, key):
        ok, msg = test_key(kind, key)
        return [ok, msg.replace(" ✓", "")]

    # ------------------------------------------------------------ own endpoint (Nâng cao)
    def list_models(self, base_url, key):
        """Models the endpoint offers (called as soon as URL + key are filled in)."""
        from .translate import list_custom_models
        try:
            return {"ok": True, "models": list_custom_models(base_url.strip(), key.strip())}
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            msg = {401: "sai key", 403: "key bị từ chối"}.get(code, f"HTTP {code}" if code else "không kết nối được")
            return {"ok": False, "error": msg}

    def test_custom(self, base_url, key, model):
        """Translate one sentence: shows the time it takes and the result."""
        import time
        from .translate import chat
        t = time.time()
        try:
            out = chat(base_url.strip(), key.strip(), model, [
                {"role": "system", "content": "Translate the user's English to natural Vietnamese. Output only the translation."},
                {"role": "user", "content": "Can we push the release to Friday? QA still found two bugs."}], timeout=60)
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            return [False, f"lỗi: {'HTTP ' + str(code) if code else type(e).__name__}"]
        s = time.time() - t
        speed = "nhanh, dịch chính được" if s < 2 else ("hợp để dịch lại cho hay hơn" if s < 12 else "chậm, nên chỉ viết biên bản")
        return [True, f"{s:.1f} s · {speed} · “{out[:80]}”"]

    def title_bar(self, dark):
        """Dark/light Windows title bar to match the page (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
        try:
            import ctypes
            hwnd = int(self._window.native.Handle.ToInt64())
            value = ctypes.c_int(1 if dark else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
            # Windows repaints the frame only when the window changes: nudge it.
            self._window.resize(self._window.width + 1, self._window.height)
            self._window.resize(self._window.width - 1, self._window.height)
        except Exception as e:
            print("title bar:", repr(e))
        return True

    # ------------------------------------------------------------ files & links
    def open_transcripts(self):
        d = Path(load_cfg().get("transcript_dir", "transcripts"))
        d = d if d.is_absolute() else ROOT / d
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(d)

    def open_link(self, url):
        if url.startswith("https://"):
            webbrowser.open(url)

    def pick_dir(self):
        import webview
        r = self._window.create_file_dialog(webview.FOLDER_DIALOG, directory=str(ROOT))
        return r[0] if r else ""

    def export_settings(self, with_keys):
        import webview
        r = self._window.create_file_dialog(webview.SAVE_DIALOG, directory=str(Path.home() / "Desktop"),
                                            save_filename="live-caption-settings.json")
        if not r:
            return ""
        p = r if isinstance(r, str) else r[0]
        c = {k: v for k, v in load_cfg().items()
             if k not in PORTABLE_SKIP and (with_keys or not k.endswith("_api_key"))}
        Path(p).write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def import_settings(self):
        import webview
        r = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("JSON (*.json)",))
        if not r:
            return None
        new = json.loads(Path(r[0]).read_text(encoding="utf-8"))
        c = load_cfg()
        c.update({k: v for k, v in new.items() if k not in PORTABLE_SKIP and (v or not k.endswith("_api_key"))})
        save_cfg(c)
        return self.get_state()

    # ------------------------------------------------------------ offline models (downloaded automatically)
    def _ensure_models(self):
        from .models import install, missing, packages_missing
        if not missing() and not packages_missing():
            self._models.update(ready=True, busy=False)
            return
        self._models.update(ready=False, busy=True, text="Đang chuẩn bị bản dịch trên máy…", pct=0, error="")

        def progress(text):
            m = re.search(r"(\d+)%", text)
            self._models["text"] = text
            if m:
                self._models["pct"] = int(m.group(1))
            self._js(f"window.lc && window.lc.models({json.dumps(self._models)})")

        def run():
            try:
                install(progress)
                cfg = load_cfg()
                cfg.pop("offline_models", None)
                save_cfg(cfg)
                self._models.update(ready=True, busy=False, pct=100, text="Bản dịch trên máy đã sẵn sàng")
            except Exception as e:
                print("Model download failed:", repr(e))
                self._models.update(busy=False, error=type(e).__name__)
            self._push()
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ caption session
    def start(self, mode):
        cfg = load_cfg()
        if need_keys(cfg):
            return {"need_keys": need_keys(cfg)}
        if self._proc is not None and self._proc.poll() is None:
            return {"running": True}
        # A session that was killed leaves an empty recording behind: drop those.
        for p in (ROOT / cfg.get("transcript_dir", "transcripts")).glob(".recording_*.pcm"):
            if p.stat().st_size == 0:
                p.unlink(missing_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(session_command(mode), cwd=str(ROOT), creationflags=flags,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._window.hide()

        def wait():
            code = self._proc.wait()
            if code not in (0, None):
                print(f"Caption session ended with code {code} (details above in {LOG})")
            self._window.show()
            self._window.restore()
            self._push()
        threading.Thread(target=wait, daemon=True).start()
        return {"started": True}


def windows_dark() -> bool:
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def run():
    """Open the start window. Returns when the user closes it."""
    import webview
    api = Api()
    theme = load_cfg().get("theme", "auto")
    dark = theme == "dark" or (theme == "auto" and windows_dark())
    window = webview.create_window("Live Caption", url=str(UI / "index.html"), js_api=api, width=980, height=720,
                                   min_size=(720, 560), background_color="#1c1916" if dark else "#f7f3ee")
    api._window = window
    from .winapp import webview_icon
    window.events.shown += lambda: webview_icon(window)
    webview.start(api._ensure_models, private_mode=True)
