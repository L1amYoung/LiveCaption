"""Chinese / Japanese recognition accuracy against human (manual) YouTube subtitles.

    python tests/cjk_eval.py prep                 # m4a -> 16 kHz wav for every clip in CLIPS
    python tests/cjk_eval.py file  <clip> [model] # Deepgram on the whole window (pre-recorded): ceiling
    (the live engine is measured by tests/cjk_live.py, which reuses `reference()` and `cer()` from here)

Accuracy = 1 - CER (character error rate) after normalisation: punctuation, spaces and fillers that
subtitlers leave out (嗯 啊 呃 / えー あの) are removed; full-width digits/letters folded.
Clips live in tests/videos (not in git); subtitles must be human-made (yt-dlp --write-subs, not auto).
"""
import html
import json
import re
import sys
import unicodedata
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
VID = HERE / "videos"
ROOT = HERE.parent

# id -> (language code for the app, subtitle file, window start, window end)  -- 3 minutes of speech each
CLIPS = {
    "zh-yixi": ("zh-CN", "D7aC1e0y-Ho.zh-CN.vtt", 12, 192),
    "zh-talk": ("zh-CN", "bvKp7KoCPWU.zh.vtt", 30, 210),
    "zh-tw": ("zh-TW", "t7ZI9c6Ze7E.zh-TW.vtt", 30, 210),
    "ja-tokyo": ("ja", "sd6OLoQW0hY.ja.vtt", 14, 194),
    "ja-himi": ("ja", "cjtmDEG-B7U.ja.vtt", 30, 210),
    # certification-exam listening (07/12/2026): HSK / JLPT style audio with human subtitles
    "hsk3": ("zh-CN", "9czthp8na5s.zh-Hans.vtt", 60, 240),          # HSK 3 H31008 exam audio (pinyin lines dropped)
    "hsk45-habits": ("zh-CN", "V1xjCi-1EKU.zh-Hans.vtt", 60, 240),   # HSK 4-5 listening practice, dialogue
    "hsk45-sanguan": ("zh-CN", "rQRUXjFpjvE.zh.vtt", 60, 240),       # HSK 4-5 listening practice
    "jlpt-n1": ("ja", "yvQIGoW6r34.ja.vtt", 120, 300),               # JLPT N1 聴解
    "jlpt-n2": ("ja", "Y_fqpQ29jus.ja.vtt", 60, 240),                # JLPT N2 listening practice
    "jlpt-n3": ("ja", "9CkeQGOhznQ.ja.vtt", 120, 300),               # JLPT N3 聴解 2025 (subtitles may be machine-made)
    "zh-friends": ("zh-CN", "MRwLE_3LmmM.zh.vtt", 60, 240),          # HSK 3-4 podcast (user's video, 07/12/2026)
}

FILLERS = {
    "zh": ["嗯", "啊", "呃", "哦", "唉", "诶", "欸", "哎"],
    "ja": ["えー", "えっと", "ええと", "あのー", "あの", "その", "まあ", "うーん", "えぇ", "ええ", "あー", "うん"],
}
_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)
# Discourse markers people say and subtitlers usually leave out. Used ONLY by cer_verbatim(): an
# insertion that consists of these (heard, said, but not in the subtitle) is not counted as an error.
# Substitutions and deletions of them still count.
MARKERS = {
    # multi-character markers and sentence particles only: 就/也/的/地 carry meaning, they still count
    "zh": ["的话", "就是", "然后", "那个", "这个", "那么", "其实", "那", "呢", "吧", "嘛", "呀", "啦", "哈"],
    "ja": ["ですね", "まあ", "ちょっと"],
}


def cer_verbatim(ref: str, hyp: str, lang: str) -> float:
    """Levenshtein CER (as cer()) where inserting a character of a discourse marker in `hyp` is free
    (see MARKERS). Substituting or deleting reference characters always costs 1."""
    marks = MARKERS["ja" if lang.startswith("ja") else "zh"]
    free = [False] * len(hyp)
    for m in marks:
        for i in range(len(hyp)):
            if hyp.startswith(m, i):
                free[i:i + len(m)] = [True] * len(m)
    if not ref:
        return 0.0
    prev = [0] * (len(hyp) + 1)
    for j in range(1, len(hyp) + 1):
        prev[j] = prev[j - 1] + (0 if free[j - 1] else 1)
    for i, rc in enumerate(ref, 1):
        cur = [i]
        for j, hc in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + (0 if free[j - 1] else 1), prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / len(ref)


_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000, "萬": 10000, "亿": 10 ** 8, "億": 10 ** 8}
# Arabic digits right before a unit belong to it: "1亿" = 100000000 (was read as "1" + "亿"=0 -> "10", so
# zh-talk's "近1亿" vs the app's "100000000" counted 7 wrong characters, 08/12/2026).
_CN_NUM = re.compile("(?:[0-9]+(?=[十百千万萬亿億]))?[零〇一二两三四五六七八九十百千万萬亿億]+")


def _cn_value(s: str):
    """'两千' -> 2000, '九十八' -> 98, '一九九八' -> 1998 (digit by digit when there is no unit), '1亿' -> 100000000."""
    lead = re.match("[0-9]+", s)
    if lead:
        s = s[lead.end():]
    if not any(c in _CN_UNIT for c in s):
        return (lead.group(0) if lead else "") + "".join(str(_CN_DIGIT[c]) for c in s)
    total = section = 0
    num = int(lead.group(0)) if lead else 0
    for c in s:
        if c in _CN_DIGIT:
            num = _CN_DIGIT[c]
        else:
            u = _CN_UNIT[c]
            if u >= 10000:
                total += (section + num) * u
                section = num = 0
            else:
                section += (num or 1) * u
                num = 0
    return str(total + section + num)


def norm(text: str, lang: str, reading: bool = False) -> str:
    """Comparable form: NFKC, lower case, fillers and punctuation out, numbers as Arabic digits on BOTH
    sides (两千 / 2000, 一 / 1). reading=True (Japanese): compare kana readings, so 揃う / そろう or
    方 / ほう count as the same word (a spelling choice, not a recognition error)."""
    text = unicodedata.normalize("NFKC", text).lower()
    for f in FILLERS["ja" if lang.startswith("ja") else "zh"]:
        text = text.replace(f, "")
    text = _PUNCT.sub("", text)
    text = _CN_NUM.sub(lambda m: _cn_value(m.group(0)), text)
    if reading:
        global _KAKASI
        if _KAKASI is None:
            import pykakasi
            _KAKASI = pykakasi.kakasi()
        text = "".join(x["hira"] for x in _KAKASI.convert(text))
    return text


_KAKASI = None


def cer(ref: str, hyp: str) -> float:
    """Character error rate (Levenshtein / len(ref))."""
    if not ref:
        return 0.0
    prev = list(range(len(hyp) + 1))
    for i, rc in enumerate(ref, 1):
        cur = [i]
        for j, hc in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / len(ref)


def _ts(s):
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def _cues(clip: str) -> list:
    """Human subtitle cues fully inside the window: [(abs start, abs end, text)]."""
    lang, sub, start, end = CLIPS[clip]
    cues, cur = [], None
    for line in (VID / sub).read_text(encoding="utf-8").splitlines():
        m = re.match(r"(\d\d:\d\d:\d\d\.\d+) --> (\d\d:\d\d:\d\d\.\d+)", line)
        if m:
            cur = [_ts(m.group(1)), _ts(m.group(2)), ""]
            cues.append(cur)
        elif cur is not None and line.strip() and not line.startswith(("WEBVTT", "Kind:", "Language:")):
            text = re.sub(r"<[^>]*>", "", html.unescape(line)).strip()  # <font color=...> in some subtitles
            # pinyin printed next to the characters (HSK videos): only lines with tone marks. (Stripping every
            # Latin letter also removed real English words said in Chinese talks, "BAT", "App Store", and
            # scored zh-yixi 2 points too low all afternoon on 07/12.)
            if lang.startswith("zh") and re.search(r"[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ]", text):
                text = re.sub(r"[A-Za-zÀ-ɏ]+", "", text)
            if re.search(r"[぀-ヿ㐀-鿿]", text):  # pinyin / question-number lines carry no CJK: not speech text
                cur[2] += text
    return [(a, b, t) for a, b, t in cues if start <= a and b <= end]


def audio_span(clip: str) -> tuple:
    """The audio cut follows the cues (first start - 0.2 s, last end + 0.3 s): cutting at round seconds
    let the recogniser hear half a sentence that is not in the reference (counted as an error)."""
    c = _cues(clip)
    return max(0.0, c[0][0] - 0.2), c[-1][1] + 0.3


def reference(clip: str) -> list:
    """[(start, end, text)] of the human subtitles, times relative to the audio cut."""
    a0, _ = audio_span(clip)
    return [(a - a0, b - a0, t) for a, b, t in _cues(clip)]


def window_wav(clip: str) -> Path:
    lang, sub, _, _ = CLIPS[clip]
    start, end = audio_span(clip)
    vid = sub.split(".")[0]
    out = VID / f"{clip}.wav"
    if not out.exists():
        src = wave.open(str(VID / f"{vid}.wav"))
        src.setpos(int(start * 16000))
        data = src.readframes(int((end - start) * 16000))
        w = wave.open(str(out), "wb")
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(data); w.close()
    return out


def prep():
    import numpy as np
    from faster_whisper.audio import decode_audio  # PyAV underneath; only used for test preparation
    for clip, (lang, sub, s, e) in CLIPS.items():
        vid = sub.split(".")[0]
        wav = VID / f"{vid}.wav"
        if not wav.exists():
            a = decode_audio(str(VID / f"{vid}.m4a"), sampling_rate=16000)
            w = wave.open(str(wav), "wb")
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()); w.close()
        window_wav(clip)
        print(clip, "ok", len(reference(clip)), "cues")


def deepgram_file(clip: str, model="nova-3", **extra) -> str:
    import requests
    lang = CLIPS[clip][0]
    key = json.load(open(ROOT / "config.json", encoding="utf-8"))["deepgram_api_key"]
    r = requests.post("https://api.deepgram.com/v1/listen",
                      params={"model": model, "language": lang, "smart_format": "true", "punctuate": "true", **extra},
                      headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
                      data=window_wav(clip).read_bytes(), timeout=300)
    r.raise_for_status()
    return r.json()["results"]["channels"][0]["alternatives"][0]["transcript"]


def score(clip: str, hyp: str) -> dict:
    """{'char': accuracy on characters, 'read': on kana readings (Japanese only; = char for Chinese)}."""
    lang = CLIPS[clip][0]
    ref_text = "".join(t for _, _, t in reference(clip))
    out = {"char": 1 - cer(norm(ref_text, lang), norm(hyp, lang))}
    out["read"] = 1 - cer(norm(ref_text, lang, True), norm(hyp, lang, True)) if lang == "ja" else out["char"]
    # same, but discourse markers that were said and left out of the subtitle are not errors
    out["verb"] = 1 - (cer_verbatim(norm(ref_text, lang, True), norm(hyp, lang, True), lang) if lang == "ja"
                       else cer_verbatim(norm(ref_text, lang), norm(hyp, lang), lang))
    return out


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prep":
        prep()
    elif cmd == "file":
        clips = [sys.argv[2]] if len(sys.argv) > 2 and sys.argv[2] != "all" else list(CLIPS)
        model = sys.argv[3] if len(sys.argv) > 3 else "nova-3"
        extra = dict(a.split("=", 1) for a in sys.argv[4:])
        for c in clips:
            hyp = deepgram_file(c, model, **extra)
            s = score(c, hyp)
            print(f"{c:10s} {model} {extra}: char {s['char']:.1%} · reading {s['read']:.1%}", flush=True)
