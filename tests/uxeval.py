"""uxeval.py <engine> <scenario> [key=value ...] -> what the viewer experiences on screen.

- EN word lag: for each spoken word (reference word times), when it first shows on screen.
- EN chunkiness: how many words appear per screen update, and how often updates come.
- VI: how often the Vietnamese line changes, and lag from a finished EN line to its first VI line.
"""
import difflib, json, queue, sys, threading, time, wave
from pathlib import Path
import numpy as np
HERE = Path(__file__).parent
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from eval import norm, wer, feeder
from live_caption.app import load_config, make_engine
from live_caption.translate import make_translator

engine_name, scen = sys.argv[1], sys.argv[2]
cfg = load_config(ROOT / "config.json")
for kv in sys.argv[3:]:
    k, v = kv.split("=", 1); cfg[k] = json.loads(v) if v[:1] in "[{0123456789tf" else v
ref = json.load(open(HERE / f"{scen}.ref.json", encoding="utf-8"))
wav = HERE / f"{scen}.wav"; dur = wave.open(str(wav)).getnframes() / 16000
events, t0 = [], []
emit = lambda k, x: events.append((time.time(), k, x))
q = queue.Queue(maxsize=600)
eng = make_engine(engine_name, cfg, q, emit, make_translator(cfg))
eng.start(); time.sleep(3)
import os
if os.environ.get("CABLE"):
    # Real capture path: play into the virtual cable, capture its loopback like the app does.
    import soundcard as sc
    from live_caption.audio import Capture
    cap = Capture(q, device_name="CABLE Input"); cap.start(); time.sleep(1.0)
    def play():
        w = wave.open(str(wav)); x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        spk = sc.get_speaker("CABLE Input")
        with spk.player(samplerate=16000, channels=1, blocksize=1600) as p:
            t0.append(time.time())
            for i in range(0, len(x), 16000):
                p.play(x[i:i + 16000])
    threading.Thread(target=play, daemon=True).start()
else:
    threading.Thread(target=feeder, args=(q, wav, t0), daemon=True).start()
time.sleep(dur + 6); eng.stop(); time.sleep(0.3)
ev = [(t - t0[0], k, x) for t, k, x in events]

# --- EN on screen over time
ref_words = ref.get("words") or []
if not ref_words:  # build from line ends: spread words evenly over the line
    prev = 0.0
    for text, end in zip(ref["texts"], ref["ends"]):
        ws = text.split(); start = max(prev, end - 0.4 * len(ws))
        ref_words += [(start + (end - start) * (i + 1) / len(ws), w) for i, w in enumerate(ws)]; prev = end
rw = []
for t, w in ref_words:
    for n in norm(w):
        rw.append((t, n))
R = [w for _, w in rw]
committed, interim = [], []
first_seen = [None] * len(rw)
updates = []  # (time, words added)
shown_len = 0
for t, k, x in ev:
    if k == "en_final":
        committed += norm(x)
        interim = []
    elif k == "en_partial":
        interim = norm(x)
    else:
        continue
    disp = committed + interim
    if len(disp) > shown_len:
        updates.append((t, len(disp) - shown_len))
    shown_len = len(disp)
    sm = difflib.SequenceMatcher(a=R, b=disp, autojunk=False)
    for blk in sm.get_matching_blocks():
        for i in range(blk.a, blk.a + blk.size):
            if first_seen[i] is None:
                first_seen[i] = t
lags = sorted(first_seen[i] - rw[i][0] for i in range(len(rw)) if first_seen[i] is not None)

# Per-word Vietnamese lag: when did the Vietnamese first cover the English update that showed the word?
en_events = []  # (time, kind, interim word count)
for t, k, x in ev:
    if k == "en_partial" and x:
        en_events.append((t, "p", len(x.split())))
    elif k == "en_final":
        en_events.append((t, "f", 0))
def vi_time(te):
    kind, n = next(((k, n) for t, k, n in en_events if t == te), ("f", 0))
    for t, k, x in ev:
        if t < te:
            continue
        if kind == "p" and k == "vi_cover" and x[1] >= n:
            return t
        if k == "vi_line" or (kind == "f" and k in ("vi_partial", "vi_tail") and x):
            return t
    return None
vi_lags = []
for i in range(len(rw)):
    if first_seen[i] is not None:
        tv = vi_time(first_seen[i])
        if tv is not None:
            vi_lags.append(tv - rw[i][0])
vi_lags.sort()
gaps = sorted(b[0] - a[0] for a, b in zip(updates, updates[1:]))
chunk = sorted(n for _, n in updates)
pct = lambda v, p: None if not v else round(v[min(len(v) - 1, int(len(v) * p))], 2)

# --- VI
vi_times = [t for t, k, x in ev if (k == "vi_partial" and x) or k in ("vi_line", "vi_final")]
vgaps = sorted(b - a for a, b in zip(vi_times, vi_times[1:]) if a > 2)
en_final_t = [t for t, k, x in ev if k == "en_final"]
line_first = {}
for t, k, x in ev:
    if k == "vi_line":
        line_first.setdefault(x[0], t)
vi_after_final = sorted(line_first[i] - en_final_t[i] for i in line_first if i < len(en_final_t))
en_upd = [t for t, k, x in ev if k == "en_partial" and x]
vi_lag_en = []
for tv in [t for t, k, x in ev if k == "vi_partial" and x]:
    prev = [t for t in en_upd if t <= tv]
    if prev:
        vi_lag_en.append(tv - prev[-1])
# VI catch-up: after each English update with n words, how long until the Vietnamese covers n words
vi_catch = []
seq = [(t, k, x) for t, k, x in ev if k in ("en_partial", "en_final", "vi_cover")]
for i, (t, k, x) in enumerate(seq):
    if k != "en_partial" or not x:
        continue
    n = len(x.split())
    for t2, k2, x2 in seq[i + 1:]:
        if k2 == "en_final":
            break
        if k2 == "vi_cover" and x2[1] >= n:
            vi_catch.append(t2 - t)
            break
vi_catch.sort()
en_all = "".join(x for t, k, x in ev if k == "en_final")
res = {
    "engine": engine_name, "scenario": scen, "cfg": {k: v for k, v in cfg.items() if "key" not in k},
    "wer": round(wer(norm(" ".join(ref["texts"])), norm(en_all)), 3),
    "en_word_lag": {"p50": pct(lags, .5), "p75": pct(lags, .75), "p90": pct(lags, .9), "seen": f"{len(lags)}/{len(rw)}"},
    "vi_word_lag": {"p50": pct(vi_lags, .5), "p75": pct(vi_lags, .75), "p90": pct(vi_lags, .9), "n": len(vi_lags)},
    "en_update_gap": {"p50": pct(gaps, .5), "p90": pct(gaps, .9)},
    "en_words_per_update": {"p50": pct(chunk, .5), "p90": pct(chunk, .9)},
    "vi_update_gap": {"p50": pct(vgaps, .5), "p90": pct(vgaps, .9), "max": pct(vgaps, 1)},
    "vi_line_after_en_final": {"p50": pct(vi_after_final, .5), "p90": pct(vi_after_final, .9)},
    "en_finals": len(en_final_t),
    "vi_catch_up": {"p50": pct(vi_catch, .5), "p90": pct(vi_catch, .9), "n": len(vi_catch)},
    "vi_after_en_update": {"p50": pct(sorted(vi_lag_en), .5), "p90": pct(sorted(vi_lag_en), .9)},
}
# per-word detail for analysis: (word end, first seen, how it was first seen, vi time)
seen_kind = [None] * len(rw)
committed2, interim2 = [], []
for t, k, x in ev:
    if k not in ("en_final", "en_partial"):
        continue
    if k == "en_final":
        committed2 += norm(x); interim2 = []
    else:
        interim2 = norm(x)
    for i in range(len(rw)):
        if first_seen[i] == t and seen_kind[i] is None:
            seen_kind[i] = k
res["word_detail"] = [(rw[i][0], first_seen[i], seen_kind[i]) for i in range(len(rw))]
print(json.dumps({k: v for k, v in res.items() if k != "word_detail"}, ensure_ascii=False))
json.dump({**res, "events": [(round(t, 2), k, x) for t, k, x in ev]},
          open(HERE / "results" / f"ux_{engine_name}_{scen}.json", "w", encoding="utf-8"), ensure_ascii=False)
