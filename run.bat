@echo off
rem Double-click to open the Live Caption start window (choose Họp / Game, Settings, keys).
cd /d "%~dp0"
python -m live_caption.launcher %*
if errorlevel 1 pause
