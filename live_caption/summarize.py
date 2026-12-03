"""After the meeting: Vietnamese minutes + action items from the English transcript.

    python -m live_caption --summarize transcripts/2026-12-02_0930.md

Writes <transcript>.summary.md next to it. Uses a Gemini text model on the same key
("gemini_summary_model", default the stable gemini-3.5-flash).
"""
import re
import time
from pathlib import Path

import requests

from .translate import ROUTER_URL, router_chat

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = """You are the note-taker for a Vietnamese IT professional who just had an English call,
usually with partners in Singapore. Below is an automatic transcript (speech recognition, may
contain mis-heard words; speakers are not labelled). Fix obvious recognition errors from context.

Write in Vietnamese, Markdown, short and concrete:

## Tóm tắt
3-6 gạch đầu dòng: các chủ đề chính và kết luận.

## Quyết định
Gạch đầu dòng; ghi "Không có" nếu không có.

## Action items
Bảng | Việc | Ai | Hạn |. Use "?" when the owner or deadline was not said. Keep the English
names of people, systems and products as spoken.

## Câu hỏi còn mở
Gạch đầu dòng; ghi "Không có" nếu không có.

Do not invent facts that are not in the transcript.
{vocab}
TRANSCRIPT:
{transcript}
"""


def english_part(md: str) -> str:
    m = re.search(r"## English\s*(.*?)(?:\n## |\Z)", md, re.S)
    return (m.group(1) if m else md).strip()


FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]  # stable only
RETRYABLE = {429, 500, 502, 503, 504}


def summarize_text(cfg: dict, english: str) -> str:
    vocab = f"Names and terms that may appear: {cfg['vocabulary']}\n" if cfg.get("vocabulary") else ""
    prompt = PROMPT.format(vocab=vocab, transcript=english)
    errors = []
    # 9router first when set up (Google AI Plus via Antigravity, ag/gemini-4-hydrogen: ~14 s,
    # good minutes, does not use the Gemini key's free quota of 20 summaries/day).
    if cfg.get("router_api_key") and cfg.get("router_summary_model"):
        model = cfg["router_summary_model"]
        try:
            out = router_chat(cfg.get("router_base_url", ROUTER_URL), cfg["router_api_key"], model,
                              [{"role": "user", "content": prompt}], timeout=180)
            if out:
                return out
            errors.append(f"router {model}: empty answer")
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            errors.append(f"router {model}: {f'HTTP {code}' if code else type(e).__name__}")
    if not cfg.get("gemini_api_key"):
        raise RuntimeError("All summary models failed: " + "; ".join(errors))
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.2}}
    first = cfg.get("gemini_summary_model", FALLBACK_MODELS[0])
    models = [first] + [m for m in FALLBACK_MODELS if m != first]
    # Busy models answer 503 "high demand": retry once, then move to the next model.
    for model in models:
        for attempt in range(2):
            r = requests.post(URL.format(model=model), headers={"x-goog-api-key": cfg["gemini_api_key"]},
                              json=body, timeout=120)
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts).strip()
            errors.append(f"{model}: HTTP {r.status_code}")
            if r.status_code not in RETRYABLE:
                break
            time.sleep(3)
    raise RuntimeError("All summary models failed: " + "; ".join(errors))


def summarize_file(cfg: dict, path: Path) -> Path:
    english = english_part(path.read_text(encoding="utf-8"))
    if len(english) < 40:
        raise RuntimeError("Transcript is too short to summarise.")
    out = path.with_suffix(".summary.md")
    out.write_text(f"# Biên bản: {path.stem}\n\n{summarize_text(cfg, english)}\n", encoding="utf-8")
    return out
