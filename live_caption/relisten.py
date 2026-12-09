"""Second listening pass: which corrections reach the screen.

The engine (engine_gemini_stable.py) collects the audio of the last lines (a ~45 s window), has it heard
again (Gemini / Deepgram / their vote, rover.py), splits the answer back into one piece per line
(`split_by_lines`) and asks `decide` for each line whether to show the new text. Everything here is pure
(no audio, no network, no threads), so a policy can be tested offline by replaying the `relisten_dbg`
events of a saved run (tests/relisten_replay.py) in seconds instead of a 5-minute live run.

Measured rules (08/12/2026 unless noted) are documented where they are applied.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from .languages import tokens


def tok(word: str) -> str:
    """One word without punctuation/case (keeps positions, unlike `words`)."""
    return "".join(c for c in word.lower() if c.isalnum())


def words(text: str) -> list:
    """Lower-case words without punctuation, for comparing transcripts (Chinese/Japanese: characters)."""
    out = []
    for w in tokens(text.lower()):
        w = "".join(c for c in w if c.isalnum() or c == "'")
        if w:
            out.append(w)
    return out


def split_by_lines(lines: list, heard: str) -> list:
    """`heard` transcribes the audio of all `lines` together. Cut it back into one piece per line,
    by aligning words, so every line of the window can be corrected (not only the last one)."""
    raw = tokens(heard)  # words; single characters for Chinese/Japanese (no spaces there)
    b = [tok(w) for w in raw]
    a, bounds = [], []
    for line in lines:
        a += [tok(w) for w in tokens(line)]
        bounds.append(len(a))
    ops = difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()

    def to_b(i):  # position between words in `a` -> position in `b`
        if i >= len(a):
            return len(b)
        for op, i1, i2, j1, j2 in ops:
            if i1 <= i < i2 or (i1 == i2 == i):
                if i == i1:
                    return j1
                if op == "equal":
                    return j1 + (i - i1)
                return j1 + round((i - i1) * (j2 - j1) / max(1, i2 - i1))
        return len(b)

    # Words heard after the last matching word belong to the NEXT sentence: its first words are
    # already in the audio when a sentence is closed. Keeping them duplicated text on screen
    # ("for the day if you are" twice) and left cut words ("jag" for "jaguars"), tested 03/12/2026.
    equal = [(i2, j2) for op, i1, i2, j1, j2 in ops if op == "equal"]
    if equal:
        last_a, last_b = equal[-1]
        # keep as many words after the last match as the old text had there (a corrected last word,
        # "law" -> "lah"), but not more
        last_match = min(len(b), last_b + (len(a) - last_a))
    else:
        last_match = len(b)
    out, start = [], 0
    for n, end in enumerate(bounds):
        stop = last_match if n == len(bounds) - 1 else to_b(end)
        out.append("".join(raw[to_b(start):max(to_b(start), stop)]).strip())
        start = end
    return out


def longest_change(old: str, new: str) -> tuple:
    """(most words removed in one place, most words added in one place) going from `old` to `new`
    (Chinese/Japanese: characters). A second pass that drops a long stretch has almost always misaligned or
    lost the window's audio; speech recognizers rarely invent fluent text that was never said."""
    a, b = words(old), words(new)
    cut = add = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op != "equal":
            cut = max(cut, (i2 - i1) - (j2 - j1))
            add = max(add, (j2 - j1) - (i2 - i1))
    return cut, add


@dataclass
class Line:
    """One finished line in the correction window."""
    text: str                      # as shown now
    pcm: bytes = b""               # its audio
    turn: int = 0                  # id (debug / replay)
    suggestion: list | None = None  # words a previous window suggested (local agreement)
    suggestion_trusted: bool = False  # ... and whether that window was Gemini
    reviews: int = 0               # windows that heard it again
    by_gemini: bool = False        # Gemini already corrected it
    local: str | None = None       # heard by the on-PC recogniser (local_asr.py), None = not yet / none


@dataclass
class Policy:
    """Settings (config keys in brackets)."""
    refix: str = "agree"          # [relisten_refix] lines Gemini already corrected: agree / lock / free
    min_keep: float = 0.5         # [relisten_min_keep] new/old length below this: bad split (0.85 for CJK: no gain, 07/12)
    max_change: int = 8           # [relisten_max_cut] longest stretch cut (or added by Deepgram); 5 for word languages
    lock_confirmed: bool = False  # [relisten_lock_confirmed] Gemini heard it unchanged: lock it (no gain measured, 07/12)
    max_reviews: int = 3          # [relisten_max_reviews] Deepgram stops touching a line after this many windows
    skip_first: bool = True       # [relisten_skip_first] leave the first line of a trimmed window alone

    @classmethod
    def from_cfg(cls, cfg: dict, cjk: bool) -> "Policy":
        return cls(refix=cfg.get("relisten_refix", "agree"),
                   min_keep=float(cfg.get("relisten_min_keep", 0.5)),
                   max_change=int(cfg.get("relisten_max_cut", 8 if cjk else 5)),
                   lock_confirmed=bool(cfg.get("relisten_lock_confirmed", False)),
                   max_reviews=int(cfg.get("relisten_max_reviews", 3)),
                   skip_first=bool(cfg.get("relisten_skip_first", True)))


def decide(line: Line, new: str, *, first_of_trimmed: bool, newest: bool, trusted: bool, policy: Policy) -> str:
    """What to do with `line` given the text `new` heard for it. Returns "fixed" when the caller must show
    `new` (this function has already updated `line`), otherwise the reason it is kept ("same", "skip:...",
    "wait:agree"). `trusted` = the answer came from Gemini (alone or in the vote), not Deepgram alone."""
    old = line.text
    if first_of_trimmed and not newest and policy.skip_first:
        return "skip:first-of-trimmed"  # the window starts mid-conversation: its first words get clipped
    # A line Gemini already corrected. Heard again by Gemini: each vote is 2 of 3 with the line on screen as
    # one voter, so words Gemini added once were often voted out the next window (Gemini every window:
    # zh-yixi 24 of 39 fixes changed again, 7 back to the old text, "所谓的" added at 38.8 s, removed at 46.2 s).
    #   "agree" (default): change it only when two windows in a row suggest the same text and at least one is
    #     Gemini. Deepgram's windows count (debug_relisten: Deepgram heard "搜索那个" and "唱吧" right on such
    #     lines and was ignored); two Deepgram windows never do.
    #   "lock": never change it again; "free": as any other line (before 08/12).
    locked = line.by_gemini and policy.refix == "agree"
    if line.by_gemini and not trusted and not locked:
        return "skip:gemini-locked"
    if line.by_gemini and trusted and policy.refix == "lock":
        return "skip:locked"
    if not newest:
        line.reviews += 1
        if line.reviews > policy.max_reviews and not trusted:
            return "skip:reviewed-enough"
    if not new or words(new) == words(old):
        line.suggestion = None
        if new and trusted and policy.lock_confirmed:
            line.by_gemini = True
        return "same" if new else "empty"
    n_old, n_new = len(words(old)), len(words(new))
    if not (policy.min_keep <= n_new / max(1, n_old) <= 2.0):
        # suspicious split: Chinese/Japanese count characters, so a line that lost 15% lost whole words
        # (zh-talk: 44 -> 34 chars, "当他们" gone, 04/12/2026)
        return f"skip:length {n_old}->{n_new}"
    # One long stretch dropped: a Gemini vote cut "找不到一个非常好的途径去进入茶的世界" (20 of 39 characters,
    # which the length rule let through: zh-talk 95.6 -> 93.5%; of 442 saved fixes this blocks 3, all wrong).
    # Deepgram alone may not ADD a long stretch either: on Japanese it added "ジャパニーズ・ウィメンズの"
    # (ja-tokyo 96.5 -> 96.0%). Gemini may: it restored "跟大家一起聊聊风口", "所谓的连续创业者就是".
    cut, add = longest_change(old, new)
    if cut >= policy.max_change:
        return f"skip:cut {cut}"
    if add >= policy.max_change and not trusted:
        return f"skip:add {add}"
    agreed = line.suggestion == words(new) and (not locked or trusted or line.suggestion_trusted)
    if not newest and (not trusted or locked) and not agreed:
        # Older line: change it only when two windows in a row agree (local agreement), otherwise lines flip
        # back and forth ("Wha" <-> "What?").
        line.suggestion, line.suggestion_trusted = words(new), trusted
        return "wait:agree"
    line.text, line.suggestion = new, None
    line.by_gemini = line.by_gemini or trusted
    return "fixed"


@dataclass
class Window:
    """Lines heard together in one second-pass request."""
    lines: list = field(default_factory=list)
    trimmed: bool = False  # older audio exists before the first line (its start may be clipped)


def correct(window: Window, heard: str, trusted: bool, policy: Policy) -> list:
    """Apply one answer to a window. Returns [(line, old text, piece, reason)] for every line;
    the caller shows the lines whose reason is "fixed"."""
    pieces = split_by_lines([ln.text for ln in window.lines], heard)
    out = []
    for idx, (line, new) in enumerate(zip(window.lines, pieces)):
        old = line.text
        why = decide(line, new, first_of_trimmed=idx == 0 and window.trimmed,
                     newest=idx == len(window.lines) - 1, trusted=trusted, policy=policy)
        out.append((line, old, new, why))
    return out
