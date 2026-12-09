"""Flicker of the Vietnamese captions: normalized erasure (NE), as in Arivazhagan et al. 2020
("Re-translation strategies for long form, simultaneous, spoken language translation"):
words that had to be removed from the end of what was shown to reach the next update, divided by the
number of words finally shown. 0 = text only ever grows; 1 = on average every word was rewritten once.

Two parts, because they feel different on screen:
- ne_live:  the line being spoken (vi_partial + vi_tail drafts), re-translated while the sentence grows.
- ne_lines: finished lines (vi_line) rewritten later: offline draft -> final translation -> re-translation
            after the second listening pass corrected the source line.
Clearing the live line when its finished line arrives is not counted.

    python tests/erasure.py tests/videos/zh-talk.live.json
"""
import json
import sys


def _erased(prev: list, cur: list) -> int:
    n = 0
    while n < min(len(prev), len(cur)) and prev[n] == cur[n]:
        n += 1
    return len(prev) - n


def erasure(events: list) -> dict:
    stable = tail = ""
    prev_live: list = []
    live = 0
    lines: dict = {}
    rewritten = 0
    for _, kind, x in events:
        if kind in ("vi_partial", "vi_tail"):
            if kind == "vi_partial":
                stable = x or ""
            else:
                tail = x or ""
            cur = (stable + " " + tail).split()
            if cur:
                live += _erased(prev_live, cur)
            prev_live = cur
        elif kind == "vi_line" and x and len(x) > 1 and x[1]:
            words = str(x[1]).split()
            if x[0] in lines:
                rewritten += _erased(lines[x[0]], words)
            lines[x[0]] = words
    total = sum(len(w) for w in lines.values()) or 1
    return {"ne_live": round(live / total, 2), "ne_lines": round(rewritten / total, 2), "vi_words": total}


if __name__ == "__main__":
    for path in sys.argv[1:]:
        data = json.load(open(path, encoding="utf-8"))
        print(path, erasure(data["events"]))
