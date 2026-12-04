"""Accurate transcript after the meeting.

Live captions only ever see a few seconds of audio, so they top out around 96-98.5% of words
right. Listening to the WHOLE recording once with Deepgram nova-3 measured 99.2-99.4% on the
scripted meetings and an IELTS interview (03/12/2026). So the app records the meeting audio to a
temporary file and, when the window closes, writes <transcript>.accurate.md (English with speaker
turns + Vietnamese) and deletes the recording. The minutes are then written from this version.
"""
import io
import wave
from pathlib import Path

import requests

DEEPGRAM_URL = "https://api.deepgram.com/v1/listen"


def pcm_to_wav(pcm_path: Path) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(Path(pcm_path).read_bytes())
    return buf.getvalue()


def deepgram_paragraphs(cfg: dict, wav: bytes) -> list[str]:
    """Whole recording -> list of paragraphs, each 'Speaker N: text'."""
    terms = [t.strip() for t in cfg.get("vocabulary", "").split(",") if t.strip()]
    from .languages import get as get_lang, vocab_params
    lang = get_lang(cfg.get("_lang", "en"))  # the language the live session ended in
    params = [("model", cfg.get("deepgram_model") or lang.dg_file_model), ("language", lang.deepgram), ("smart_format", "true"),
              ("punctuate", "true"), ("paragraphs", "true"), ("diarize", "true")]
    params += vocab_params(params[0][1], terms)
    r = requests.post(DEEPGRAM_URL, params=params, data=wav, timeout=600,
                      headers={"Authorization": f"Token {cfg['deepgram_api_key']}", "Content-Type": "audio/wav"})
    r.raise_for_status()
    alt = r.json()["results"]["channels"][0]["alternatives"][0]
    paras = (alt.get("paragraphs") or {}).get("paragraphs") or []
    out = []
    for p in paras:
        text = " ".join(s.get("text", "") for s in p.get("sentences", [])).strip()
        if text:
            out.append(f"Speaker {p.get('speaker', 0) + 1}: {text}")
    if not out and alt.get("transcript"):
        out = [alt["transcript"]]
    return out


def write_accurate(cfg: dict, pcm_path: Path, out_md: Path, translator=None, started=None) -> Path:
    paras = deepgram_paragraphs(cfg, pcm_to_wav(pcm_path))
    vi, context = [], []
    for p in paras:
        speaker, _, text = p.partition(": ") if p.startswith("Speaker ") else ("", "", p)
        try:
            t = translator.translate(text, context=context) if translator else ""
        except Exception:
            t = ""
        vi.append(f"{speaker}: {t}" if speaker else t)
        context = (context + [text])[-6:]
    title = f"# Meeting {started:%Y-%m-%d %H:%M} (accurate)" if started else "# Meeting (accurate)"
    out_md.write_text(f"{title}\n\n_English: Deepgram nova-3 listening to the whole recording; Vietnamese: "
                      f"{getattr(translator, 'last_model', None) or 'translator'}._\n\n"
                      "## English\n\n" + "\n\n".join(paras) + "\n\n## Tiếng Việt\n\n" + "\n\n".join(vi) + "\n",
                      encoding="utf-8")
    return out_md
