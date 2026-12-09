"""Replay the second listening pass of a saved live run with other settings, in seconds and without quota.

A live run with debug_relisten=true (tests/cjk_live.py <clip> debug_relisten=true) saves, for every window,
which lines it held and what was heard. This script feeds the same answers to live_caption/relisten.py
with the settings given on the command line and scores the result against the subtitles.

    python tests/relisten_replay.py tests/videos/zh-yixi.live.json relisten_refix=\"lock\" relisten_max_cut=6

Approximation: in a vote window the answer also depended on the text shown at the time, which other
settings would have changed. Replaying with the settings of the run gives back that run's text exactly
(checked by the "recorded" line), so differences between settings are those of the decisions alone.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
from cjk_eval import score, CLIPS  # noqa: E402
from live_caption.languages import get as get_lang  # noqa: E402
from live_caption.relisten import Line, Policy, Window, correct  # noqa: E402

LANG = {"zh-CN": "zh", "zh-TW": "zh-TW", "ja": "ja"}


def replay(events: list, cfg: dict, lang: str) -> tuple:
    """(text after the pass, {reason: count})."""
    policy = Policy.from_cfg(cfg, get_lang(lang).cjk)
    lines, reasons = {}, {}
    for _, kind, x in events:
        if kind != "relisten_dbg" or not isinstance(x, dict):
            continue
        win = Window(trimmed=x["trimmed"])
        for turn, old, _piece, _why in x["lines"]:
            if turn not in lines:
                lines[turn] = Line(text=old, turn=turn)
            win.lines.append(lines[turn])
        for _, _, _, why in correct(win, x["heard"], x["trusted"], policy):
            key = why.split(" ")[0]
            reasons[key] = reasons.get(key, 0) + 1
    return "".join(lines[t].text for t in sorted(lines)), reasons


def recorded(events: list) -> str:
    """The text the live run ended with, for the same lines (turns) as the replay."""
    lines = {}
    for _, kind, x in events:
        if kind == "relisten_dbg" and isinstance(x, dict):
            for turn, old, piece, why in x["lines"]:
                lines.setdefault(turn, old)
                if why == "fixed":
                    lines[turn] = piece
    return "".join(lines[t] for t in sorted(lines))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    clip = path.name.split(".")[0]
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = {}
    for kv in sys.argv[2:]:
        k, v = kv.split("=", 1)
        cfg[k] = json.loads(v)
    lang = LANG[CLIPS[clip][0]]
    events = data["events"]
    if not any(k == "relisten_dbg" and isinstance(x, dict) for _, k, x in events):
        sys.exit("no relisten_dbg events (dict form): run cjk_live.py with debug_relisten=true")
    rec = score(clip, recorded(events))
    print(f"recorded   char {rec['char']:.2%} read {rec['read']:.2%} verb {rec['verb']:.2%}")
    text, reasons = replay(events, cfg, lang)
    s = score(clip, text)
    print(f"replay     char {s['char']:.2%} read {s['read']:.2%} verb {s['verb']:.2%}  {cfg or '(defaults)'}")
    print("decisions", dict(sorted(reasons.items())))
