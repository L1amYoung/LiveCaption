"""How much of a draft translation to show while the sentence is still being spoken.

Chinese/Japanese drafts (offline OPUS-MT) re-translate the whole open sentence every 0.25 s: live text from
Deepgram has almost no punctuation, so the clause cache cannot freeze anything, and the Vietnamese line was
rewritten ~1.6 times per word (tests/erasure.py, 09/12/2026: ne_live zh-talk 1.72, zh-yixi 1.63, zh-tw 1.54;
English "steady" style: 0.33). Commercial captioners hold the unstable end back:
- "agree":  show only the words two drafts in a row agree on (LocalAgreement-2, as whisper_streaming;
            Azure's stable-partial threshold is the same idea with N confirmations);
- "mask:K": hide the last K words (Arivazhagan et al. 2020, Google re-translation with masking);
- "none":   show every draft whole (before 09/12).
Words already shown stay while the new draft still starts with them, so holding never erases by itself.
The finished line (final translation) shows everything when the sentence ends.
"""


# Caption style (Ctrl+M, same three as English) -> draft mode. Measured 09/12/2026, zh-talk / ja-tokyo,
# ne_live (words erased per word shown) and VI p90:
#   none    1.06 / 1.35   0.98 / 1.32 s   (fast: default, keeps the ~1.2 s goal)
#   mask:3  0.64 / 0.88   1.07 / 1.55 s   (balanced: 40% less flicker, +0.1-0.2 s)
#   agree   0.04 / 0.06   1.94 / 2.45 s   (steady: no flicker; the last words wait for the final line)
# mask:2 gave no gain (1.11 / 1.34); agree + flush (show all after a 0.35-0.6 s pause) brought the flicker back.
STYLE_DRAFT_HOLD = {"fast": "none", "balanced": "mask:3", "steady": "agree"}


def _common_prefix(a: list, b: list) -> list:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


class DraftHold:
    def __init__(self, mode: str = "none"):
        self.mode = mode or "none"
        self.reset()

    def reset(self):
        """A new sentence started."""
        self._prev: list = []   # previous raw draft (words)
        self._shown: list = []  # words on screen

    def feed(self, draft: str):
        """Text to show for this new draft, or None to leave the screen as it is."""
        words = draft.split()
        if self.mode == "none":
            keep = words
        elif self.mode == "agree":
            keep = _common_prefix(self._prev, words) if self._prev else []
        elif self.mode.startswith("mask:"):
            k = int(self.mode.split(":", 1)[1])
            keep = words[:-k] if len(words) > k else []
        else:
            raise ValueError(f"draft_hold: unknown mode {self.mode!r}")
        self._prev = words
        # what is on screen and still agrees with the newest draft stays, even if `keep` is shorter
        if len(keep) < len(self._shown) and words[:len(self._shown)] == self._shown:
            keep = self._shown
        if not keep or keep == self._shown:
            return None
        self._shown = keep
        return " ".join(keep)

    def flush(self):
        """No newer draft came for a while (the speaker paused): show the newest draft whole, or None.
        Without this, "agree" kept the last words until the final translation: VI p90 1.94-2.45 s
        instead of 0.98-1.32 s (09/12/2026, zh-talk / ja-tokyo)."""
        if self.mode == "none" or not self._prev or self._prev == self._shown:
            return None
        self._shown = list(self._prev)
        return " ".join(self._shown)
