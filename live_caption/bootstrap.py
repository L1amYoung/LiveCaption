"""First run on a fresh PC: install whatever is missing, without asking and without a console window.

Runs at every start (fast when nothing is missing):
1. Python packages from requirements.txt (pip, hidden window).
0. The .exe: clear Windows' "downloaded" mark from its own DLLs (unblock_bundle), else .NET refuses
   pythonnet and the new start window cannot open.
2. WebView2 runtime for the start window (Microsoft's bootstrapper: silent, then with its own window),
   and a check for .NET Framework 4.6.2+ (pywebview needs both). Windows 10/11 usually have them.
   If something is still missing, the app falls back to the Tk start window, which says why (PROBLEM).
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
    return webview2_folder() is not None


def webview2_folder():
    """Folder of an installed WebView2 runtime version (has msedgewebview2.exe), or None. Some managed PCs
    install the runtime without the EdgeUpdate registry key."""
    roots = [os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
             os.environ.get("LOCALAPPDATA", "")]
    for root in filter(None, roots):
        app = Path(root) / "Microsoft" / "EdgeWebView" / "Application"
        if app.is_dir():
            for v in sorted(app.iterdir(), reverse=True):
                if (v / "msedgewebview2.exe").exists():
                    return v
    return None


def dotnet_ok() -> bool:
    """.NET Framework 4.6.2+ (pywebview's Windows window needs it; Windows 10 1607+ has it built in)."""
    if sys.platform != "win32":
        return True
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as k:
            return winreg.QueryValueEx(k, "Release")[0] >= 394802
    except OSError:
        return False


def unblock_bundle() -> int:
    """Remove Windows' "downloaded from the Internet" mark (the Zone.Identifier stream) from the app's own
    files. A zip from GitHub unpacked with Explorer marks every file, and .NET then refuses to load
    pythonnet's Python.Runtime.dll -> "Failed to resolve Python.Runtime.Loader.Initialize" -> no new start
    window (seen 09/12 on another PC). Same as PowerShell Unblock-File. Returns how many files it changed."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return 0
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    done = 0
    for f in [Path(sys.executable), *base.rglob("*")]:
        if f.suffix.lower() in (".dll", ".pyd", ".exe"):
            try:
                os.remove(str(f) + ":Zone.Identifier")
                done += 1
            except OSError:
                pass  # no mark (the usual case) or read-only folder
    return done


# Why the new start window cannot be used (the old Tk one shows it); empty when all is fine
PROBLEM: list = []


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
    """Microsoft's Evergreen bootstrapper (needs internet). Silent first: per-machine with admin rights,
    otherwise for this user only; then once more with Microsoft's own window. Raises if still missing."""
    say("Đang cài WebView2 của Microsoft (cho cửa sổ chính, ~2 phút)…")
    exe = Path(tempfile.gettempdir()) / "MicrosoftEdgeWebview2Setup.exe"
    try:
        urllib.request.urlretrieve(WEBVIEW2_URL, exe)
    except Exception as e:
        raise RuntimeError(f"không tải được bộ cài ({type(e).__name__}): kiểm tra mạng / tường lửa công ty")
    codes = []
    for args in (["/silent", "/install"], ["/install"]):
        codes.append(subprocess.run([str(exe), *args], creationflags=NO_WINDOW, timeout=900).returncode)
        if webview2_installed():
            return
    raise RuntimeError(f"bộ cài của Microsoft không cài được (mã {codes}); máy có thể bị công ty chặn cài")


def ensure() -> bool:
    """Install what is missing. Returns True when the HTML start window can be used."""
    pkgs = [] if getattr(sys, "frozen", False) else missing_packages()  # the .exe bundles them
    n = unblock_bundle()
    if n:
        print(f"Unblocked {n} downloaded files (Zone.Identifier)")
    need_wv2 = not webview2_installed()
    if not dotnet_ok():
        PROBLEM.append(".NET Framework 4.6.2+: chưa có (cài từ trang Microsoft rồi mở lại app)")
    if not pkgs and not need_wv2:
        return not PROBLEM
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
    PROBLEM.extend(errors)
    still = missing_packages()
    core = {"soundcard", "numpy", "websockets", "requests"}
    if core & set(still):
        _fatal("Chưa cài được thư viện cần thiết: " + ", ".join(sorted(core & set(still))) +
               ".\nKiểm tra mạng rồi mở lại app.\n\nChi tiết: " + "; ".join(errors))
        sys.exit(1)
    if "pywebview" in still:
        PROBLEM.append("thiếu thư viện pywebview")
    if not webview2_installed() and not any(p.startswith("WebView2") for p in PROBLEM):
        PROBLEM.append("WebView2: vẫn chưa có sau khi cài")
    return not PROBLEM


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
    print("missing packages:", missing_packages(), "| webview2:", webview2_installed(), webview2_folder(),
          "| .NET 4.6.2+:", dotnet_ok(), flush=True)
    os._exit(0)
