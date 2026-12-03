"""prep_manual.py <vtt> <m4a> <name> <start> <end>: cut audio + reference from MANUAL subtitles
(cue-level timing; word times are spread evenly inside each cue)."""
import json, re, sys, wave
from pathlib import Path
import numpy as np
from faster_whisper.audio import decode_audio

vtt, m4a, name, start, end = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]), float(sys.argv[5])
HERE = Path(__file__).parent


def ts(s):
    p = s.split(":")
    return (int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])) if len(p) == 3 else int(p[0]) * 60 + float(p[1])


cues, cur = [], None
for line in Path(vtt).read_text(encoding="utf-8").splitlines():
    m = re.match(r"([\d:.]+) --> ([\d:.]+)", line)
    if m:
        cur = [ts(m.group(1)), ts(m.group(2)), []]; cues.append(cur); continue
    if cur is not None and line.strip():
        cur[2].append(re.sub(r"<[^>]+>", "", line).strip())
texts, ends, words = [], [], []
for a, b, lines in cues:
    t = " ".join(lines).strip()
    if not t or b <= start or a >= end - 0.5 or t.startswith("["):
        continue
    if texts and t == texts[-1]:
        continue
    texts.append(t); ends.append(round(b - start, 2))
    ws = t.split()
    for i, w in enumerate(ws):
        words.append((round(a - start + (b - a) * (i + 1) / len(ws), 2), w))
audio = decode_audio(m4a, sampling_rate=16000)[int(start * 16000):int(end * 16000)]
audio = np.concatenate([audio, np.zeros(5 * 16000, np.float32)])
with wave.open(str(HERE / f"{name}.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
json.dump({"ends": ends, "texts": texts, "words": words, "source": f"{vtt} {start}-{end}"},
          open(HERE / f"{name}.ref.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(name, f"{len(audio)/16000:.0f}s", len(texts), "cues", len(words), "words", f"{len(words)/(end-start):.1f} words/s")
