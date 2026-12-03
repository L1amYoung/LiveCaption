"""eval.py <engine> <scenario> ...  -> results/<engine>__<scenario>.json + printed summary.
Plays the scenario WAV in real time into the engine, records every caption event, then scores
English WER, latency per sentence (from the end of the spoken sentence), and translation quality."""
import json, queue, re, sys, threading, time, wave, difflib
from pathlib import Path
import numpy as np, requests

ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from live_caption.app import load_config, make_engine
from live_caption.translate import make_translator

HERE = Path(__file__).parent; OUT = HERE / "results"; OUT.mkdir(exist_ok=True)
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
ORD = {"1st": "first", "2nd": "second", "3rd": "third", "15th": "fifteenth", "5th": "fifth"}


def num_words(n: int) -> str:
    if n < 20: return ONES[n]
    if n < 100: return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000: return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " and " + num_words(n % 100))
    return num_words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + num_words(n % 1000))


def norm(text: str) -> list[str]:
    t = text.lower().replace("’", "'").replace("‘", "'")  # curly apostrophes
    # Same meaning, different formatting (pre-recorded APIs write dates and money as numbers):
    # done first, while the digits are still digits.
    t = re.sub(r"\bsgd\s*", "s$", t)
    t = re.sub(r"s\$\s*([\d,.]+)", r"\1 singapore dollars", t)   # "S$120,000" -> "120000 singapore dollars"
    t = re.sub(r"\$\s*([\d,.]+)", r"\1 dollars", t)
    t = t.replace("s$", "singapore dollars ").replace("$", " dollars ")
    months = "january|february|march|april|may|june|july|august|september|october|november|december"
    t = re.sub(rf"\b({months}) (\d{{1,2}})(st|nd|rd|th)?\b", lambda m: f"{m.group(2)} {m.group(1)}", t)
    t = re.sub(rf"\bthe (\w+) of ({months})", r"\1 \2", t)          # "the fifteenth of January"
    t = re.sub(rf"\b(\d{{1,2}})(st|nd|rd|th)? (of )?({months})",
               lambda m: f"{ORD.get(m.group(1) + 'th', num_words(int(m.group(1))) + 'th')} {m.group(4)}", t)
    t = re.sub(r"(\d+)\.(\d+)", lambda m: f"{m.group(1)} point {' '.join(m.group(2))}", t)
    t = re.sub(r"(\d),(\d{3})", r"\1\2", t)
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: ORD.get(m.group(0), num_words(int(m.group(1))) + "th"), t)
    t = re.sub(r"\b(\d+):00\b", r"\1", t)
    t = re.sub(r"\d+", lambda m: " " + num_words(int(m.group(0))) + " ", t)
    t = t.replace("p.m.", "pm").replace("a.m.", "am").replace("-", " ")
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)  # subtitle notes like "(chuckles)", "[music]"
    for short, full in CONTRACTIONS:  # "they're" = "they are"
        t = re.sub(rf"\b{short}\b", full, t)
    t = re.sub(r"[^a-z0-9' ]", " ", t)
    # Spelling variants are not recognition errors ("stand up" = "standup", "all right" = "alright").
    t = " " + t + " "
    for a, b in SAME_WORD:
        t = t.replace(f" {a} ", f" {b} ")
    return [w for w in t.split() if w not in FILLERS]


# Hesitations and back-channel sounds: human subtitles write them inconsistently ("mm-hmm",
# "mhm", or leave them out), so they are not counted either way.
CONTRACTIONS = [("they're", "they are"), ("we're", "we are"), ("you're", "you are"), ("i'm", "i am"),
                ("it's", "it is"), ("that's", "that is"), ("there's", "there is"), ("what's", "what is"),
                ("i've", "i have"), ("we've", "we have"), ("you've", "you have"), ("i'll", "i will"),
                ("we'll", "we will"), ("i'd", "i would"), ("don't", "do not"), ("doesn't", "does not"),
                ("didn't", "did not"), ("can't", "cannot"), ("won't", "will not"), ("isn't", "is not"),
                ("aren't", "are not"), ("haven't", "have not"), ("let's", "let us"), ("he's", "he is"),
                ("she's", "she is")]
FILLERS = {"uh", "um", "er", "erm", "ah", "mm", "hmm", "mhm", "mmhmm", "hm", "uhhuh", "huh"}


SAME_WORD = [("stand up", "standup"), ("all right", "alright"), ("to day", "today"), ("to morrow", "tomorrow"),
             ("back end", "backend"), ("front end", "frontend"), ("time line", "timeline"), ("go live", "golive"),
             ("ok", "okay"), ("e mail", "email"), ("log in", "login"), ("per cent", "percent"), ("wei ming", "weiming"),
             ("mm hmm", "mmhmm"), ("uh huh", "uhhuh"), ("sequel", "sql"), ("ms in", "msc"),
             ("cyberarmor", "cyberarmour"), ("licence", "license"), ("fifteenth", "fifteenth")]


def wer(ref: list[str], hyp: list[str]) -> float:
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    errs = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")
    return errs / max(1, len(ref))


def feeder(q, wav_path, t0_box):
    w = wave.open(str(wav_path)); pcm = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    t0 = time.time(); t0_box.append(t0)
    for n, i in enumerate(range(0, len(pcm), 1600)):
        q.put(pcm[i:i + 1600])
        d = t0 + (n + 1) * 0.1 - time.time()
        if d > 0: time.sleep(d)


def run(engine_name, scen):
    cfg = load_config(ROOT / "config.json")
    ref = json.load(open(HERE / f"{scen}.ref.json", encoding="utf-8"))
    wav = HERE / f"{scen}.wav"; dur = wave.open(str(wav)).getnframes() / 16000
    events, t0_box = [], []
    def emit(kind, text):
        events.append((time.time(), kind, text))
    q = queue.Queue(maxsize=600)
    eng = make_engine(engine_name, cfg, q, emit, make_translator(cfg))
    eng.start(); time.sleep(2.0)
    threading.Thread(target=feeder, args=(q, wav, t0_box), daemon=True).start()
    time.sleep(dur + 6); eng.stop(); time.sleep(0.5)
    t0 = t0_box[0]
    ev = [(round(t - t0, 2), k, x) for t, k, x in events]
    en = "".join(x for t, k, x in ev if k == "en_final")
    lines_first, lines_last, lines_text = {}, {}, {}
    for t, k, x in ev:
        if k == "vi_line":
            lines_first.setdefault(x[0], t); lines_last[x[0]] = t; lines_text[x[0]] = x[1]
    if lines_text:
        vi = "".join(lines_text[i] + "\n" for i in sorted(lines_text))
    else:
        vi = "".join(x for t, k, x in ev if k == "vi_final")
    ref_words = norm(" ".join(ref["texts"])); hyp_words = norm(en)

    # latency: when do the last 2 words of each reference line first show up (partial) / get final / get translated
    lat = []
    finals = [(t, x) for t, k, x in ev if k == "en_final" and x.strip()]
    if lines_first:
        vfinals = [(lines_first[i], "") for i in sorted(lines_first)]
        vlast = [(lines_last[i], "") for i in sorted(lines_last)]
    else:
        vfinals = [(t, x) for t, k, x in ev if k == "vi_final" and x.strip()]
        vlast = vfinals
    cum, cum_words = [], []
    for t, x in finals:
        cum_words += norm(x); cum.append((t, len(cum_words)))
    pos = 0
    for i, (text, end) in enumerate(zip(ref["texts"], ref["ends"])):
        tail = norm(text)[-2:]
        seen = next((t for t, k, x in ev if k in ("en_partial", "en_final") and t > end - 3 and
                     " ".join(tail) in " ".join(norm(x))), None)
        hit = None
        for j in range(pos, len(cum_words) - 1):
            if cum_words[j:j + 2] == tail:
                hit = j + 2; pos = hit; break
        fin_t = vi_t = vi2_t = None
        if hit is not None:
            k = next(n for n, (t, c) in enumerate(cum) if c >= hit)
            fin_t = cum[k][0]
            if engine_name in ("gemini-stable", "offline") and k < len(vfinals):
                vi_t, vi2_t = vfinals[k][0], vlast[k][0]
        lat.append({"line": i, "end": end,
                    "seen": None if seen is None else round(seen - end, 2),
                    "final": None if fin_t is None else round(fin_t - end, 2),
                    "vi": None if vi_t is None else round(vi_t - end, 2),
                    "vi_best": None if vi2_t is None else round(vi2_t - end, 2)})
    last_vi = max((t for t, k, x in ev if k in ("vi_final", "vi_line")), default=None)
    res = {"engine": engine_name, "scenario": scen, "wer": round(wer(ref_words, hyp_words), 3),
           "latency": lat, "vi_last_after_speech_end": None if last_vi is None else round(last_vi - ref["ends"][-1], 2),
           "en": en.strip(), "vi": vi.strip(), "errors": [x for t, k, x in ev if k == "error"],
           "events": [e for e in ev if e[1] != "en_partial"]}
    res["judge"] = judge(cfg, ref["texts"], res["vi"])
    json.dump(res, open(OUT / f"{engine_name}__{scen}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return res


def judge(cfg, ref_lines, vi):
    prompt = ("Rate this live Vietnamese translation of an English meeting for a Vietnamese IT engineer. "
              "Score 1-10 for meaning accuracy (are all facts, numbers, dates, names, requests kept?) and 1-10 for "
              "naturalness. List each meaning error briefly in Vietnamese. Reply as JSON: "
              '{"accuracy": n, "naturalness": n, "errors": ["..."]}\n\nENGLISH (reference):\n' + "\n".join(ref_lines) +
              "\n\nVIETNAMESE (live output):\n" + vi)
    for model in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"):
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": cfg["gemini_api_key"]}, timeout=90,
                              json={"contents": [{"parts": [{"text": prompt}]}],
                                    "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
            if r.ok:
                txt = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"] if not p.get("thought"))
                return json.loads(txt)
        except Exception as e:
            err = str(e)
    return {"accuracy": None, "naturalness": None, "errors": ["judge failed"]}


def summary(r):
    L = r["latency"]
    def med(key):
        v = sorted(x[key] for x in L if x[key] is not None)
        return None if not v else v[len(v) // 2]
    miss = sum(1 for x in L if x["final"] is None)
    j = r["judge"]
    used = [x.split("+")[-1].strip().split(" ")[0] for t, k, x in r.get("events", []) if k == "status" and "+" in x]
    g = sum(1 for u in used if u == "google")
    return (f"[google fallback {g}/{len(used)}] " + f"{r['engine']:14} {r['scenario']:18} WER={r['wer']*100:5.1f}%  EN seen med={med('seen')}s  "
            f"EN final med={med('final')}s  VI first med={med('vi')}s  VI best med={med('vi_best')}s  VI end lag={r['vi_last_after_speech_end']}s  "
            f"unmatched={miss}/{len(L)}  judge acc={j.get('accuracy')} nat={j.get('naturalness')}  errors={len(r['errors'])}")


if __name__ == "__main__":
    engine = sys.argv[1]
    for scen in sys.argv[2:]:
        r = run(engine, scen)
        print(summary(r), flush=True)
