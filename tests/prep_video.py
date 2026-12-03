"""prep_video.py <video_dir> <id> <name> <start_s> <end_s>
Cuts [start, end] of <id>.m4a to <name>.wav (16 kHz mono) and builds <name>.ref.json from the
YouTube auto-caption word timings (<id>.en-orig.vtt), grouped into phrases at pauses."""
import json, re, sys, wave
from pathlib import Path
import numpy as np
from faster_whisper.audio import decode_audio

vdir, vid, name, start, end = Path(sys.argv[1]), sys.argv[2], sys.argv[3], float(sys.argv[4]), float(sys.argv[5])
HERE = Path(__file__).parent


def ts(s):
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


words = []  # (time, word)
cue_start = None
for line in (vdir / f"{vid}.en-orig.vtt").read_text(encoding="utf-8").splitlines():
    m = re.match(r"(\d\d:\d\d:\d\d\.\d+) --> ", line)
    if m:
        cue_start = ts(m.group(1)); continue
    if "<c>" not in line or cue_start is None:
        continue
    first = re.match(r"^([^<]+)", line)
    if first and first.group(1).strip():
        words.append((cue_start, first.group(1).strip()))
    for t, w in re.findall(r"<(\d\d:\d\d:\d\d\.\d+)><c>\s*([^<]+)</c>", line):
        words.append((ts(t), w.strip()))
words = [(t - start, w) for t, w in words if start <= t < end - 0.5]

lines, cur, ends, last_t = [], [], [], None
for t, w in words:
    if cur and (t - last_t > 0.7 or len(cur) >= 14):
        lines.append(" ".join(cur)); ends.append(round(last_t + 0.35, 2)); cur = []
    cur.append(w); last_t = t
if cur:
    lines.append(" ".join(cur)); ends.append(round(last_t + 0.35, 2))

audio = decode_audio(str(vdir / f"{vid}.m4a"), sampling_rate=16000)
seg = audio[int(start * 16000):int(end * 16000)]
seg = np.concatenate([seg, np.zeros(5 * 16000, np.float32)])
with wave.open(str(HERE / f"{name}.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes((np.clip(seg, -1, 1) * 32767).astype(np.int16).tobytes())
word_ends = []
for i, (t, w) in enumerate(words):
    nxt = words[i + 1][0] if i + 1 < len(words) else t + 0.5
    word_ends.append((round(min(nxt, t + 0.6), 2), w))  # a word is finished when the next starts (max 0.6 s)
json.dump({"ends": ends, "texts": lines, "words": word_ends, "source": f"youtube:{vid} {start}-{end}s (auto captions as reference)"},
          open(HERE / f"{name}.ref.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(name, f"{len(seg)/16000:.0f}s", len(words), "words", len(lines), "phrases |", " ".join(lines)[:200])
