"""Majority vote of three transcripts of the same audio, character by character (ROVER-style).

Used by the second listening pass for Chinese/Japanese: Deepgram (pre-recorded) and Gemini make different
mistakes, and the line on screen (Deepgram live) is a third opinion. Measured 07/12/2026 on 45 s chunks
(tests, scratchpad rover.py): zh-talk Deepgram 94.7% / Gemini 94.3% -> vote 95.9%; zh-tw 96.7 / 97.0 -> 97.0;
zh-yixi 92.5 / 70.5 (Gemini timed out on chunks) -> 93.7. The backbone is Deepgram's text: when Gemini
fails, the vote cannot fall below Deepgram's own transcript.
"""
import difflib


def _align(base: str, other: str):
    """For each position of `base`: what `other` has there ("" = missing), and what `other` inserts before it."""
    same, ins = {}, {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=base, b=other, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i1, i2):
                same[k] = base[k]
        elif op == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                same[i1 + k] = other[j1 + k]
        elif op in ("replace", "delete"):
            for k in range(i1, i2):
                same[k] = ""
            if op == "replace":
                ins[i1] = other[j1:j2]
        else:  # insert
            ins[i1] = other[j1:j2]
    return same, ins


def vote(backbone: str, second: str, third: str) -> str:
    """Keep each character of `backbone` unless the two others agree on something else; keep a piece the
    backbone lacks only when both others have it at the same place."""
    if not backbone:
        return second or third or ""
    if not second or not third:
        return backbone
    sb, ib = _align(backbone, second)
    sc, ic = _align(backbone, third)
    out = []
    for i, ch in enumerate(backbone):
        x, y = ib.get(i), ic.get(i)
        if x and x == y:
            out.append(x)
        x, y = sb.get(i, ch), sc.get(i, ch)
        out.append(x if (x == y and x != ch) else ch)
    tail_b, tail_c = ib.get(len(backbone)), ic.get(len(backbone))
    if tail_b and tail_b == tail_c:
        out.append(tail_b)
    return "".join(out)
