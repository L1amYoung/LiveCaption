"""Download the offline models (not in git: ~400 MB to download, ~145 MB kept).

    python -m live_caption.models          # pip-install the offline packages + download what is missing
    (or the "Tải model offline" button in the start window; "Không tải, dùng Gemini" skips it)

- Argos en->vi (~76 MB): instant Vietnamese draft shown before Gemini's translation.
- opus-mt zh->vi, ja->vi (~75 MB each): the same for Chinese and Japanese.
- sherpa-onnx streaming zipformer (int8, ~70 MB kept): speech recognition for the `offline` engine.
The app works without them (Deepgram/Gemini only); they make the first translation faster and
allow fully offline captions.
"""
import subprocess
import sys
import tarfile
import zipfile

import requests

from .app import ROOT

MODELS_DIR = ROOT / "models"
MODELS = [
    # (name, folder that proves it is installed, url, archive type, extract into)
    ("Argos dịch EN→VI (~76 MB)", "argos_en_vi/translate-en_vi-1_9",
     "https://argos-net.com/v1/translate-en_vi-1_9.argosmodel", "zip", "argos_en_vi"),
    # Chinese/Japanese -> Vietnamese instant drafts (translate.OpusTranslator, languages.py draft_model).
    # Helsinki-NLP opus-mt-zh-vi / opus-mt-ja-vi (CC-BY 4.0), converted to CTranslate2 int8 by us:
    #   python -m ctranslate2.converters.transformers --model Helsinki-NLP/opus-mt-zh-vi
    #     --output_dir models/opus-mt-zh-vi --quantization int8 --copy_files source.spm target.spm
    ("Dịch nháp Trung→Việt (~75 MB)", "opus-mt-zh-vi",
     "https://github.com/L1amYoung/LiveCaption/releases/download/models-cjk-1/opus-mt-zh-vi.zip", "zip", ""),
    ("Dịch nháp Nhật→Anh (~75 MB, rồi Argos Anh→Việt)", "opus-mt-ja-en",
     "https://github.com/L1amYoung/LiveCaption/releases/download/models-cjk-1/opus-mt-ja-en.zip", "zip", ""),
    # SenseVoice (local_asr.py) is not downloaded: off by default, see languages.py Lang.local_asr.
    ("sherpa-onnx nghe tiếng Anh (tải ~320 MB, giữ ~70 MB)", "sherpa-onnx-streaming-zipformer-en-2023-06-26",
     "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
     "sherpa-onnx-streaming-zipformer-en-2023-06-26.tar.bz2", "tar", ""),
]


def missing() -> list:
    return [m for m in MODELS if not (MODELS_DIR / m[1]).exists()]


def download(progress=print):
    """Download and unpack every missing model. `progress(text)` gets status lines."""
    MODELS_DIR.mkdir(exist_ok=True)
    for name, _check, url, kind, into in missing():
        tmp = MODELS_DIR / ("_download." + kind)
        with requests.get(url, stream=True, timeout=30) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            done = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    pct = f"{done * 100 // total}%" if total else f"{done >> 20} MB"
                    progress(f"Đang tải {name}: {pct}")
        progress(f"Đang giải nén {name}…")
        dest = MODELS_DIR / into
        if kind == "zip":
            with zipfile.ZipFile(tmp) as z:
                z.extractall(dest)
        else:
            with tarfile.open(tmp, "r:bz2") as t:
                t.extractall(dest, filter="data")
        tmp.unlink()
    prune()
    progress("Đã có đủ model offline ✓")


def prune():
    """Delete files the app never loads: the offline engine uses only the int8 sherpa model
    (the full-precision copies and sample wavs are ~265 MB)."""
    import shutil
    d = MODELS_DIR / "sherpa-onnx-streaming-zipformer-en-2023-06-26"
    if not d.exists():
        return
    for f in d.glob("*.onnx"):
        if ".int8." not in f.name:
            f.unlink()
    shutil.rmtree(d / "test_wavs", ignore_errors=True)
    for f in d.glob("*.sh"):
        f.unlink()


def packages_missing() -> list:
    """Python packages the offline parts need (installed with requirements.txt)."""
    import importlib.util
    if getattr(sys, "frozen", False):
        return []  # bundled in LiveCaption.exe
    return [p for p in ("sherpa_onnx", "ctranslate2", "sentencepiece") if importlib.util.find_spec(p) is None]


def install(progress=print):
    """Python packages (pip) + model files: everything the offline parts need."""
    pkgs = packages_missing()
    if pkgs:
        progress("Đang cài thư viện offline (pip)…")
        names = {"sherpa_onnx": "sherpa-onnx", "ctranslate2": "ctranslate2", "sentencepiece": "sentencepiece"}
        r = subprocess.run([sys.executable, "-m", "pip", "install", *(names[p] for p in pkgs)],
                           capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode:
            raise RuntimeError("pip install lỗi: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    download(progress)


if __name__ == "__main__":
    install()
