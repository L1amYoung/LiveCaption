"""flicker.py <result json>: normalized erasure (NE) of the Vietnamese live text, as in
Arivazhagan et al. 2020: words removed from the screen / words finally shown (lower = steadier)."""
import json, sys
r = json.load(open(sys.argv[1], encoding="utf-8"))
stable = tail = ""
prev = []
erased = 0
for t, k, x in r["events"]:
    if k == "vi_partial":
        stable = x
    elif k == "vi_tail":
        tail = x
    elif k == "vi_line":
        continue
    else:
        continue
    cur = (stable + " " + tail).split()
    n = 0
    while n < min(len(prev), len(cur)) and prev[n] == cur[n]:
        n += 1
    if cur:  # clearing the live line when its final line arrives is not flicker
        erased += len(prev) - n
    prev = cur
lines = {}
for t, k, x in r["events"]:
    if k == "vi_line":
        lines[x[0]] = x[1]
total = sum(len(v.split()) for v in lines.values()) or 1
print(f"{sys.argv[1].split('ux_')[-1]}: erased words {erased}, final words {total}, NE = {erased/total:.2f}")
