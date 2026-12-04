"""First run on a fresh PC: install whatever is missing, without asking and without a console window.

Runs at every start (fast when nothing is missing):
1. Python packages from requirements.txt (pip, hidden window).
2. WebView2 runtime for the start window (Microsoft's bootstrapper, silent). Windows 11 ships it;
   if it still cannot be installed, the app falls back to the Tk start window.
Offline models are downloaded later by the start window itself (with a progress bar).

Uses only the standard library + Tk, because nothing else may be installed yet.
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# import name -> pip name (requirements.txt holds the versions)
PACKAGES = {"soundcard": "soundcard", "numpy": "numpy", "websockets": "websockets", "requests": "requests",
            "sv_ttk": "sv-ttk", "webview": "pywebview", "sherpa_onnx": "sherpa-onnx",
            "ctranslate2": "ctranslate2", "sentencepiece": "sentencepiece"}
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # Microsoft's Evergreen bootstrapper
WEBVIEW2_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def missing_packages() -> list:
    return [pip for mod, pip in PACKAGES.items() if importlib.util.find_spec(mod) is None]


def webview2_installed() -> bool:
    if sys.platform != "win32":
        return True
    import winreg
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + WEBVIEW2_KEY),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + WEBVIEW2_KEY),
                       (winreg.HKEY_CURRENT_USER, "Software\\" + WEBVIEW2_KEY)):
        try:
            with winreg.OpenKey(hive, path) as k:
                v = winreg.QueryValueEx(k, "pv")[0]
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def _python_console() -> str:
    """python.exe next to pythonw.exe: pip needs a real stdout (captured, window hidden)."""
    exe = Path(sys.executable)
    py = exe.with_name("python.exe")
    return str(py if py.exists() else exe)


def install_packages(names, say):
    py = _python_console()
    if subprocess.run([py, "-m", "pip", "--version"], capture_output=True, creationflags=NO_WINDOW).returncode:
        say("Đang cài pip…")
        subprocess.run([py, "-m", "ensurepip", "--upgrade"], capture_output=True, creationflags=NO_WINDOW)
    req = ROOT / "requirements.txt"
    args = ["-r", str(req)] if req.exists() else list(names)
    say("Đang cài thư viện: " + ", ".join(names) + " (lần đầu mất vài phút)…")
    r = subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", *args],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    print(r.stdout[-3000:], r.stderr[-3000:])
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["pip lỗi"])[-1])


def install_webview2(say):
    say("Đang cài WebView2 của Microsoft (cho cửa sổ chính)…")
    exe = Path(tempfile.gettempdir()) / "MicrosoftEdgeWebview2Setup.exe"
    urllib.request.urlretrieve(WEBVIEW2_URL, exe)
    subprocess.run([str(exe), "/silent", "/install"], creationflags=NO_WINDOW, timeout=600)


def ensure() -> bool:
    """Install what is missing. Returns True when the HTML start window can be used."""
    pkgs = [] if getattr(sys, "frozen", False) else missing_packages()  # the .exe bundles them
    need_wv2 = not webview2_installed()
    if not pkgs and not need_wv2:
        return True
    errors = []

    def work(say):
        if pkgs:
            try:
                install_packages(pkgs, say)
            except Exception as e:
                errors.append(f"thư viện: {e}")
        if need_wv2:
            try:
                install_webview2(say)
            except Exception as e:
                errors.append(f"WebView2: {e}")

    _splash(work)
    importlib.invalidate_caches()
    for e in errors:
        print("Setup problem:", e)
    still = missing_packages()
    core = {"soundcard", "numpy", "websockets", "requests"}
    if core & set(still):
        _fatal("Chưa cài được thư viện cần thiết: " + ", ".join(sorted(core & set(still))) +
               ".\nKiểm tra mạng rồi mở lại app.\n\nChi tiết: " + "; ".join(errors))
        sys.exit(1)
    return "pywebview" not in still and webview2_installed()


# ---------------------------------------------------------------- tiny Tk UI (stdlib only)
PAPER, INK, INK3 = "#f7f3ee", "#2b2622", "#7a6f66"


def _splash(work):
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    from .winapp import tk_icon
    tk_icon(root)
    root.title("Live Caption")
    root.configure(bg=PAPER)
    root.resizable(False, False)
    w, h = 460, 200
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 2}")
    tk.Label(root, text="live caption", bg=PAPER, fg=INK3, font=("Georgia", 13, "italic")).pack(anchor="w", padx=32, pady=(28, 4))
    tk.Label(root, text="Đang chuẩn bị lần đầu…", bg=PAPER, fg=INK, font=("Georgia", 20)).pack(anchor="w", padx=32)
    msg = tk.Label(root, text="", bg=PAPER, fg=INK3, font=("Segoe UI", 10), wraplength=400, justify="left")
    msg.pack(anchor="w", padx=32, pady=(10, 10))
    bar = ttk.Progressbar(root, mode="indeterminate", length=w - 64)
    bar.pack(anchor="w", padx=32)
    bar.start(12)

    def say(text):
        root.after(0, lambda: msg.configure(text=text))

    def run():
        try:
            work(say)
        finally:
            root.after(0, root.destroy)
    threading.Thread(target=run, daemon=True).start()
    root.mainloop()


def _fatal(text):
    import tkinter as tk
    from tkinter import messagebox
    r = tk.Tk()
    r.withdraw()
    messagebox.showerror("Live Caption", text)
    r.destroy()


if __name__ == "__main__":
    print("missing packages:", missing_packages(), "| webview2:", webview2_installed(), flush=True)
    os._exit(0)
