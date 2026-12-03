@echo off
rem Start straight in meeting/conversation mode (minutes written when you close the window).
cd /d "%~dp0"
python -m live_caption --mode meeting %*
if errorlevel 1 pause
