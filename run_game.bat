@echo off
rem Start straight in game mode (character dialogue style, no minutes).
cd /d "%~dp0"
python -m live_caption --mode game %*
if errorlevel 1 pause
