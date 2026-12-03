"""report.py -> prints a Markdown table of all results/*.json (median latencies, WER, judge)."""
import json, sys
from pathlib import Path

R = sorted((Path(__file__).parent / "results").glob("*.json"))


def med(vals):
    v = sorted(x for x in vals if x is not None)
    return "–" if not v else f"{v[len(v) // 2]:.1f}"


rows = []
for p in R:
    r = json.loads(p.read_text(encoding="utf-8"))
    L = r["latency"]
    miss = sum(1 for x in L if x["final"] is None)
    j = r.get("judge") or {}
    used = [x.split("+")[-1].strip().split(" ")[0] for t, k, x in r.get("events", []) if k == "status" and "+" in x]
    fb = f"{sum(1 for u in used if u == 'google')}/{len(used)}" if used else "–"
    rows.append((r["scenario"], r["engine"], f"{r['wer'] * 100:.0f}%", med(x["seen"] for x in L),
                 med(x["final"] for x in L), med(x["vi"] for x in L),
                 "–" if r["vi_last_after_speech_end"] is None else f"{r['vi_last_after_speech_end']:.1f}",
                 f"{miss}/{len(L)}", f"{j.get('accuracy')}/{j.get('naturalness')}", fb))
print("| Kịch bản | Engine | WER | EN thấy chữ (s) | EN chốt câu (s) | VI (s) | VI trễ cuối (s) | Câu khớp thiếu | Điểm dịch (đúng/tự nhiên) | Câu dịch bằng Google |")
print("|---|---|---|---|---|---|---|---|---|---|")
for row in sorted(rows):
    print("| " + " | ".join(str(c) for c in row) + " |")
if "-v" in sys.argv:
    for p in R:
        r = json.loads(p.read_text(encoding="utf-8"))
        print(f"\n### {r['engine']} · {r['scenario']}\nJudge errors: {r['judge'].get('errors')}\nRuntime errors: {r['errors'][:3]}")
