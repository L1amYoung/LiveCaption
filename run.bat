@echo off
rem Double-click to open Live Caption. No console stays open: the app runs with pythonw and logs to
rem logs\live-caption.log. On a PC without Python, Python is installed first (winget, per user);
rem the app then installs its own libraries, WebView2 and models on first start.
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
  echo Chua co Python. Dang cai Python 3.12 ^(lan dau, vai phut^)...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo Khong cai duoc Python tu dong. Tai tai https://www.python.org/downloads/ roi mo lai run.bat.
    pause
    exit /b 1
  )
  rem winget updates PATH for new windows only: use the fresh install directly
  set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
)
start "" pythonw -m live_caption.launcher %*
