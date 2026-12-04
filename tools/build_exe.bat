@echo off
rem Build dist\LiveCaption\LiveCaption.exe (one folder, starts fast). Zip dist\LiveCaption to give it to
rem someone: they unzip and double-click LiveCaption.exe. Models, config.json, transcripts and logs are
rem created next to the exe on first run.
rem Built in a clean venv (.venv-build) with only requirements.txt: built from the everyday Python it
rem pulled in torch, OpenCV, scipy... (1.2 GB) that the app never uses.
cd /d "%~dp0.."
if not exist .venv-build\Scripts\python.exe python -m venv .venv-build
set PY=.venv-build\Scripts\python.exe
%PY% -m pip install -q --disable-pip-version-check pyinstaller -r requirements.txt
%PY% -m PyInstaller --noconfirm --clean --windowed --name LiveCaption ^
  --icon "%CD%\live_caption\ui\icon.ico" ^
  --add-data "%CD%\live_caption\ui;live_caption\ui" ^
  --add-data "%CD%\config.example.json;." ^
  --collect-all webview --collect-all sherpa_onnx --collect-binaries ctranslate2 ^
  --collect-data soundcard --collect-data sv_ttk ^
  --hidden-import clr ^
  --exclude-module ctranslate2.converters --exclude-module tkinter.test ^
  --distpath dist --workpath build --specpath build ^
  tools\LiveCaption.py
