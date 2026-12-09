"""Vietnamese minutes: topic, summary of what was said, goal, what was decided and by whom, action items, open questions.
Written by the own endpoint first (Cài đặt › Nâng cao, e.g. "Highest"), Gemini only when that fails.

After the meeting (from the saved transcript) or any time from the history panel (Tóm tắt button).

    python -m live_caption --summarize transcripts/2026-12-02_0930.md

Writes <transcript>.summary.md next to it. Uses a Gemini text model on the same key
("gemini_summary_model", default the stable gemini-3.5-flash).
"""
import re
import time
from pathlib import Path

import requests

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = """You are the note-taker for a Vietnamese professional. Below is an automatic transcript of a
meeting, call or talk (speech recognition: may contain mis-heard words; the source language may be English,
Chinese or Japanese; a Vietnamese machine translation may follow each line). Lines may start with a speaker
label such as "Người 1" (voice-based, not a real name). Fix obvious recognition errors from context.

Write in Vietnamese, Markdown, short and concrete, with exactly these sections:

## Chủ đề
1-2 câu: buổi này nói về gì, giữa ai với ai (nếu biết).

## Tóm tắt
Gạch đầu dòng theo thứ tự thời gian: từng ý chính đã được nói ra, mỗi ý 1 dòng ngắn, mở đầu bằng người nói khi
biết ("Người 1: ..."). Gộp các câu cùng một ý; bỏ câu chào hỏi, từ đệm. Đủ để người không nghe vẫn nắm được đã nói gì.

## Mục tiêu
Gạch đầu dòng: mục tiêu của buổi / của người nói (điều họ muốn đạt được).

## Đã chốt
Bảng | Chốt gì | Ai chốt | Lúc |. "Ai chốt" = người đã quyết định hoặc đồng ý cuối cùng: tên nếu được nói ra,
không thì nhãn người nói ("Người 1"); "?" nếu không rõ. "Lúc" = giờ của dòng đó. Ghi "Chưa chốt gì" nếu không có.

## Việc cần làm
Bảng | Việc | Ai | Hạn |. "?" khi không nói ai hoặc hạn. Ghi "Không có" nếu không có.

## Còn mở
Gạch đầu dòng: câu hỏi / vấn đề chưa có kết luận; "Không có" nếu không có.

Keep names of people, systems and products as spoken. Do not invent facts that are not in the transcript.
{vocab}
TRANSCRIPT:
{transcript}
"""


def transcript_of(rows) -> str:
    """History rows (line, time, speaker, source text, Vietnamese) -> transcript text for PROMPT."""
    from .overlay import speaker_label
    out = []
    for _line, t0, spk, src, vi in rows:
        who = (speaker_label(spk).rstrip(":") + ": ") if spk is not None else ""
        stamp = time.strftime("%H:%M:%S", time.localtime(t0))
        out.append(f"[{stamp}] {who}{src}" + (f"\n    VI: {vi}" if vi else ""))
    return "\n".join(out)


def english_part(md: str) -> str:
    m = re.search(r"## English\s*(.*?)(?:\n## |\Z)", md, re.S)
    return (m.group(1) if m else md).strip()


FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]  # stable only
RETRYABLE = {429, 500, 502, 503, 504}


def summarize_text(cfg: dict, english: str) -> str:
    return summarize(cfg, english)[0]


def summarize(cfg: dict, english: str) -> tuple:
    """(minutes in Markdown, "model that wrote them" + why an earlier one was skipped, if any)."""
    vocab = f"Names and terms that may appear: {cfg['vocabulary']}\n" if cfg.get("vocabulary") else ""
    prompt = PROMPT.format(vocab=vocab, transcript=english)
    errors = []
    # Own endpoint first when it is switched on (Cài đặt › Nâng cao): better minutes, and it does not
    # use the Gemini key's free quota (20 summaries/day).
    if cfg.get("custom_enabled") and cfg.get("custom_base_url") and cfg.get("custom_model"):
        from .translate import chat
        try:
            out = chat(cfg["custom_base_url"], cfg.get("custom_api_key", ""), cfg["custom_model"],
                       [{"role": "user", "content": prompt}], timeout=240)
            if out:
                return out, cfg["custom_model"]
            errors.append(f"{cfg['custom_model']}: empty answer")
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            errors.append(f"{cfg['custom_model']}: {f'HTTP {code}' if code else type(e).__name__}")
    if not cfg.get("gemini_api_key"):
        raise RuntimeError("All summary models failed: " + "; ".join(errors) if errors else "Missing gemini_api_key")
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
                note = f" ({'; '.join(errors)})" if errors else ""
                return "".join(p.get("text", "") for p in parts).strip(), model + note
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
