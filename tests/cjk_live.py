"""Live engine on a Chinese / Japanese clip, played at real speed: accuracy and response time.

    python tests/cjk_live.py <clip> [key=json ...]      e.g.  python tests/cjk_live.py ja-himi source_lang="ja"

Reports
- accuracy: finished source text vs the human subtitles (tests/cjk_eval.py: CER after normalisation;
  Japanese also on kana readings),
- source response: for every subtitle cue, seconds from the end of the cue to the moment its last
  characters are on screen (finished or live text), p50 / p90,
- Vietnamese response: seconds from the end of the cue to the first Vietnamese update (draft or line)
  after its source text appeared, p50 / p90.
Results also go to tests/videos/<clip>.live.json.
"""
import json
import os
import queue
import sys
import time
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from cjk_eval import CLIPS, norm, reference, score, window_wav  # noqa: E402
from live_caption.app import apply_mode, load_config, make_engine  # noqa: E402
from live_caption.translate import make_translator  # noqa: E402
from erasure import erasure  # noqa: E402  (flicker of the Vietnamese, tests/erasure.py)


def run(clip: str, overrides: dict) -> dict:
    lang = CLIPS[clip][0]
    cfg = load_config(ROOT / "config.json")
    apply_mode(cfg, "meeting")
    cfg.update({"source_lang": {"zh-CN": "zh", "zh-TW": "zh-TW", "ja": "ja"}[lang], "topic": "general",
                "accurate_transcript": False, "offline_translation": False, "custom_enabled": False})
    # LC_USER_CONFIG=<config.json of a real install>: translate with that install's own endpoint (Highest), as
    # the user's app does. Without it the test translates with Gemini, which also spends the Gemini quota the
    # second pass needs (07-08/12/2026: the second pass then got no Gemini answer at all).
    user_cfg = os.environ.get("LC_USER_CONFIG")
    if user_cfg:
        u = json.load(open(user_cfg, encoding="utf-8"))
        cfg.update({k: v for k, v in u.items() if k.startswith("custom_") or k in ("translate_model", "translate_backup")})
    cfg.update(overrides)
    w = wave.open(str(window_wav(clip)))
    pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    events, t0 = [], [time.time()]
    emit = lambda k, x: events.append((time.time() - t0[0], k, x))
    q = queue.Queue(maxsize=600)
    eng = make_engine(cfg.get("engine", "deepgram"), cfg, q, emit, make_translator(cfg))
    eng.start()
    time.sleep(3)
    # wait for the offline draft model like the app does before people talk. In this dev Python,
    # `import ctranslate2` also imports its converters -> transformers/torch (8 s); the .exe leaves them out.
    # Cold start (first run after the PC slept, 08/12/2026 15:05) took >15 s: zh-talk showed no
    # Vietnamese for 26 s and VI p90 2.94 s instead of 1.1 s. Wait up to 90 s, and say so if it never loads.
    for _ in range(900):
        if getattr(eng, "_opus", None):
            break
        time.sleep(0.1)
    else:
        print("WARNING: offline draft model not loaded; latency will be wrong", file=sys.stderr)
    t0[0] = time.time()
    for n, i in enumerate(range(0, len(pcm), 1600)):
        q.put(pcm[i:i + 1600])
        d = t0[0] + (n + 1) * 0.1 - time.time()
        if d > 0:
            time.sleep(d)
    for _ in range(50):
        q.put(np.zeros(1600, np.int16)); time.sleep(0.1)
    time.sleep(4)
    eng.stop()
    return analyse(clip, events, cfg)


def analyse(clip: str, events: list, cfg: dict) -> dict:
    lang = CLIPS[clip][0]
    finals = "".join(x.strip() for t, k, x in events if k == "en_final")
    acc = score(clip, finals)
    # after the second listening pass: apply its corrections (en_fix = (old, new)) to the lines
    fixed = ""
    for t, k, x in events:
        if k == "en_final":
            fixed += x.strip()
        elif k == "en_fix":
            i = fixed.rfind(x[0].strip())
            if i >= 0:
                fixed = fixed[:i] + x[1].strip() + fixed[i + len(x[0].strip()):]
    acc2 = score(clip, fixed)
    # what is on screen over time (finished + live source text), normalised
    shown, done, timeline = "", "", []
    for t, k, x in events:
        # Japanese: kana readings (kanji vs kana); the finished part is normalised once per line
        if k == "en_final":
            done += norm(x, lang, lang == "ja")
            shown = done
        elif k == "en_partial":
            shown = done + norm(x or "", lang, lang == "ja")
        else:
            continue
        timeline.append((t, shown))
    vi_times = [t for t, k, x in events if (k == "vi_partial" and x) or (k == "vi_line" and x and x[1])]
    src_lags, vi_lags, pos = [], [], 0
    for start, end, text in reference(clip):
        tail = norm(text, lang, lang == "ja")[-3:]
        if not tail:
            continue
        seen = None
        for t, s in timeline:
            i = s.find(tail, max(0, pos - 20), pos + 300)  # not a repeat far ahead
            if i >= 0:
                seen, pos = t, i + len(tail)
                break
        if seen is None:
            continue
        src_lags.append(seen - end)
        # Vietnamese for this cue = first Vietnamese update after its source text was on screen. (Was: after
        # max(seen, end), which, when speech and translation came before the subtitle's end time, waited for
        # the NEXT sentence's update: ja-himi showed 1.5-1.9 s for lines translated before they "ended".)
        vi = next((t for t in vi_times if t > seen), None)
        if vi is not None:
            vi_lags.append(vi - end)
    q = lambda xs, p: round(sorted(xs)[min(len(xs) - 1, int(p * len(xs)))], 2) if xs else None
    out = {"clip": clip, "engine": cfg.get("engine", "deepgram"), "acc_char": round(acc["char"], 4),
           "acc_read": round(acc["read"], 4), "fix_char": round(acc2["char"], 4), "fix_read": round(acc2["read"], 4), "fix_verb": round(acc2["verb"], 4),
           "fixes": sum(1 for _, k, _ in events if k == "en_fix"), "cues": len(reference(clip)), "matched": len(src_lags),
           "src_p50": q(src_lags, .5), "src_p90": q(src_lags, .9), "vi_p50": q(vi_lags, .5), "vi_p90": q(vi_lags, .9),
           "lines": sum(1 for _, k, _ in events if k == "en_final"), **erasure(events),
           "errors": [x for _, k, x in events if k == "error"][:3]}
    (HERE / "videos" / f"{clip}.live.json").write_text(json.dumps({"summary": out, "events": events}, ensure_ascii=False),
                                                       encoding="utf-8")
    return out


if __name__ == "__main__":
    clip = sys.argv[1]
    over = {}
    for kv in sys.argv[2:]:
        k, v = kv.split("=", 1)
        over[k] = json.loads(v)
    print(json.dumps(run(clip, over), ensure_ascii=False), flush=True)
    os._exit(0)
