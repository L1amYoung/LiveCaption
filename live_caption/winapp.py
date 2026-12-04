"""Windows identity of the app: its own taskbar button and icon instead of Python's.

Windows groups taskbar buttons by AppUserModelID; a python(w).exe process without one is shown
as "Python" with the Python logo, whatever the window icon is. Call `set_app_id()` before the first
window opens, then give each window ICON (Tk: `tk_icon(root)`; pywebview: `webview_icon(window)`).
"""
from pathlib import Path

APP_ID = "LiveCaption.App"
ICON = Path(__file__).resolve().parent / "ui" / "icon.ico"


def set_app_id():
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def tk_icon(root):
    """Title bar + taskbar icon of a Tk window (default=: also used by its Toplevels)."""
    try:
        root.iconbitmap(default=str(ICON))
    except Exception:
        pass


def webview_icon(window):
    """pywebview (WinForms) window icon; call once the window exists (events.shown)."""
    try:
        from System import Action  # pythonnet, loaded by pywebview's WinForms backend
        from System.Drawing import Icon
        form = window.native

        def apply():
            form.Icon = Icon(str(ICON))
        form.Invoke(Action(apply))  # WinForms objects may only be changed on their own thread
    except Exception as e:
        print("window icon:", repr(e))
