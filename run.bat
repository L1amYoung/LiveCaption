@echo off
rem Double-click to open Live Caption (start window: Họp / Game, chủ đề, Cài đặt).
rem pythonw = no console window; messages go to logs\live-caption.log.
rem For debugging with a console: python -m live_caption.launcher
cd /d "%~dp0"
start "" pythonw -m live_caption.launcher %*
