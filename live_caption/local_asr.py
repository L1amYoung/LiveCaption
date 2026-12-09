"""Speech recognition on this PC for the second listening pass (no network, no quota).

SenseVoice-Small (FunAudioLLM, int8, run with sherpa-onnx on the CPU) hears each finished line once, in a
background thread; second-pass windows that do not go to Gemini use these texts instead of asking Deepgram
again. Measured 09/12/2026 on human-subtitled talks:
- 45 s chunks: zh-yixi Deepgram 92.4% / SenseVoice 95.7% / Gemini 3.1 Flash-Lite 97.0%;
  zh-talk 95.6 / 95.2 / 95.4; zh-friends SenseVoice 98.4%.
- one piece at a time (~6 s, cut between subtitle sentences, offline): zh-yixi 94.9%, zh-talk 95.1%;
  2 threads: ~1.4 s per line, slowest 2.6 s (4 cores, while nothing else ran).
- cut blindly every 8 s: 94.7 / 93.0% (words cut in half) -> lines, not fixed chunks.
- Its output is Simplified Chinese: not used for zh-TW. Japanese: not measured yet.
- LIVE (09/12, no Gemini that day): per line zh-yixi 92.0% / zh-talk 93.0%, Deepgram on the window 95.1 / 95.2%:
  a line's audio is cut where Deepgram ended its text (mid-word); cutting there offline gave the same 92.2%,
  whole 45 s windows 95.8% but 6-9 s CPU each, competing with the drafts. OFF by default (no language sets it);
  model not in models.py. To try again: download it into models/ and set Lang.local_asr = "sensevoice".
Model: models/<SENSEVOICE> (sherpa-onnx asr-models release), not downloaded automatically.
"""
import threading

import numpy as np

SENSEVOICE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
_LANG = {"zh": "zh", "ja": "ja", "en": "en"}


class LocalASR:
    def __init__(self, folder, lang: str, threads: int = 2):
        import sherpa_onnx
        self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(folder / "model.int8.onnx"), tokens=str(folder / "tokens.txt"),
            num_threads=threads, use_itn=True, language=_LANG.get(lang, "auto"))
        self._lock = threading.Lock()  # one recognition at a time (CPU is shared with the drafts)

    def transcribe(self, pcm: bytes) -> str:
        """16 kHz mono int16 PCM -> text."""
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        with self._lock:
            stream = self._rec.create_stream()
            stream.accept_waveform(16000, audio)
            self._rec.decode_stream(stream)
            return stream.result.text.strip()


def load(root, spec: str, lang: str):
    """The model named in languages.py (`Lang.local_asr`), or None when it is not downloaded or
    sherpa-onnx is missing (then the second pass uses Deepgram as before)."""
    if spec != "sensevoice":
        return None
    folder = root / "models" / SENSEVOICE
    if not (folder / "model.int8.onnx").exists():
        return None
    try:
        return LocalASR(folder, lang)
    except Exception:
        return None
