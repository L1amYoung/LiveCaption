"""Which language is being spoken (Ngôn ngữ người nói › Tự động).

Deepgram's live stream needs its language up front, so the engine starts in English and checks a few
seconds of speech in the background; if another language is clearly spoken, the live stream is reopened
in that language. The engine repeats the check every ~30 s so a video that switches language is followed.

How: the same 4 s are transcribed by Deepgram's pre-recorded API once per candidate language, in
parallel (~2-3 s), and the language whose transcript is most confident wins. Deepgram's own
`detect_language` was tried first (04/12/2026) and called a Mandarin clip English (0.53); comparing
per-language confidence x word coverage (see _confidence) is the score.
"""
import io
import wave
from concurrent.futures import ThreadPoolExecutor

import requests

DEEPGRAM_URL = "https://api.deepgram.com/v1/listen"
# app code -> Deepgram language tried (Traditional Chinese is heard as "zh"; pick it by hand if wanted)
CANDIDATES = {"en": "en", "zh": "zh-CN", "ja": "ja"}
SWITCH_MARGIN = 0.15  # another language must beat the current one by this much (an English clip scored 1.0 en / 0.97 zh)


def _wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm)
    return buf.getvalue()


def _confidence(api_key: str, data: bytes, dg_lang: str, timeout: float) -> float:
    r = requests.post(DEEPGRAM_URL, params={"model": "nova-3", "language": dg_lang}, data=data, timeout=timeout,
                      headers={"Authorization": f"Token {api_key}", "Content-Type": "audio/wav"})
    r.raise_for_status()
    alt = r.json()["results"]["channels"][0]["alternatives"][0]
    words = alt.get("words") or []
    if not words:
        return 0.0
    # confidence x share of the audio covered by words: a wrong-language model can be "sure" of the
    # 2-4 words it picks out (English model on Japanese: 0.84-0.99), but covers little of the speech
    # (0.2-0.5 vs 0.8-1.0). Confidence alone missed Japanese on ja-tokyo (04/12/2026).
    covered = sum(w["end"] - w["start"] for w in words) / max(0.5, (len(data) - 44) / 32000)
    return float(alt.get("confidence") or 0) * min(1.0, covered)


def detect(api_key: str, pcm: bytes, current: str = "en", timeout=12):
    """(language to use, its confidence) for 16 kHz mono int16 PCM; stays on `current` unless another
    language is clearly better."""
    data = _wav(pcm)
    with ThreadPoolExecutor(len(CANDIDATES)) as ex:
        scores = dict(zip(CANDIDATES, ex.map(lambda c: _confidence(api_key, data, CANDIDATES[c], timeout), CANDIDATES)))
    best = max(scores, key=scores.get)
    cur = "zh" if current.startswith("zh") else current
    if best != cur and scores[best] - scores.get(cur, 0.0) < SWITCH_MARGIN:
        return current, scores.get(cur, 0.0)
    if best == cur:
        return current, scores[best]  # keep "zh-TW" if that was chosen
    return best, scores[best]
