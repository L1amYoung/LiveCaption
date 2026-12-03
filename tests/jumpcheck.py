import json, sys, requests
from pathlib import Path
from collections import Counter
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from live_caption.app import load_config
r = json.load(open(f"results/ux_gemini-stable_{sys.argv[1]}.json", encoding="utf-8"))
ev = r["events"]
parts = [x for t, k, x in ev if k == "vi_partial" and x]
def cp(a, b):
    a, b = a.split(), b.split(); n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]: n += 1
    return n
rew = [len(a.split()) - cp(a, b) for a, b in zip(parts, parts[1:]) if len(b) >= len(a) * 0.5]
lines = {}
for t, k, x in ev:
    if k == "vi_line": lines.setdefault(x[0], []).append((t, x[1]))
changes = Counter(len({txt for _, txt in v}) for v in lines.values())
print("VI partial updates:", len(parts), "| words rewritten per update median/p90/max:",
      sorted(rew)[len(rew)//2] if rew else 0, sorted(rew)[int(len(rew)*.9)] if rew else 0, max(rew) if rew else 0)
print("lines:", len(lines), "| shown once:", changes.get(1, 0), "| changed after shown:", sum(v for k, v in changes.items() if k > 1))
print("vi_line_after_en_final:", r.get("vi_line_after_en_final"), "| vi_update_gap:", r.get("vi_update_gap"))
en = " ".join(x.strip() for t, k, x in ev if k == "en_final")
vi = "\n".join(v[-1][1] for _, v in sorted(lines.items()) if v[-1][1])
cfg = load_config(Path(__file__).resolve().parent.parent / "config.json")
prompt = ("Rate this Vietnamese translation of an English transcript (song lyrics or speech) from 1-10 for meaning accuracy "
          "and 1-10 for naturalness; list the 3 worst errors in Vietnamese. JSON: {\"accuracy\":n,\"naturalness\":n,\"errors\":[...]}\n\n"
          f"ENGLISH:\n{en}\n\nVIETNAMESE:\n{vi}")
for m in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"):
    try:
        rr = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", headers={"x-goog-api-key": cfg["gemini_api_key"]},
                           json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}, timeout=60)
        if rr.ok:
            print("judge:", rr.json()["candidates"][0]["content"]["parts"][-1]["text"][:500]); break
    except Exception as e:
        print("judge fail", e)
