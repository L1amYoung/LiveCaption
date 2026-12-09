"""Source languages: everything that differs between English, Chinese and Japanese lives here.

The rest of the app asks this module instead of testing for a language itself:
- codes for each service (Deepgram, Gemini transcribe, Google Translate),
- how long a sentence is (`units`): words for English, characters / 2 for Chinese and Japanese, which
  have no spaces (so "16 units" is a similar amount of speech in every language),
- where a sentence ends (`ends_sentence`), how to split text into display tokens (`tokens`),
- what to tell the translator (`prompt_source`, `prompt_rules`).

Add a language: one `Lang(...)` entry in LANGS (and its keyterms/topic hints if wanted).
"""
import re
from dataclasses import dataclass

AUTO = "auto"


@dataclass(frozen=True)
class Lang:
    code: str           # app setting value
    name_vi: str        # shown in the app
    deepgram: str       # Deepgram nova-3 `language`
    gemini: str         # Gemini transcribe `languageCodes`
    google: str         # Google Translate `sl`
    cjk: bool           # written without spaces between words
    prompt_source: str  # "English", "Chinese (Simplified)"… for the translation prompt
    prompt_rules: str   # extra translation rules for this language
    # Deepgram models, measured on human-subtitled talks (tests/cjk_eval.py, cjk_live.py, 04/12/2026):
    # live stream: Japanese nova-3 96.5% vs nova-2 93% (kana) -> nova-3 for everything live;
    # whole audio (second pass, accurate transcript): Japanese nova-2 97.9-98.7% vs nova-3 96.5-96.8%,
    # Chinese nova-3 93-97% vs nova-2 86-95%.
    dg_model: str = "nova-3"
    dg_file_model: str = "nova-3"
    # Second listening pass (re-hears the last ~45 s and corrects the lines), first that answers wins.
    # Chinese live, 04/12/2026: Deepgram 91.2 -> 95.4% after the pass; Gemini 3.5 Flash 91.6 -> 97.2%.
    # 07/12: 3.5 Flash's free daily quota ran out (429); 45 s chunks, zh-yixi / zh-talk / zh-tw:
    # 3.1-flash-lite 97.4 / 94.4 / 97.1 · 3-flash-preview 97.1 / 93.9 / 70.4 · 2.5-flash 87.4 / 92.0 / 97.3
    # · 3.5-flash-lite 93.3 / 93.0 / fails -> 3.1-flash-lite first (also the larger free quota).
    relisten: tuple = ("deepgram:nova-3", "gemini-3.1-flash-lite", "gemini-flash-lite-latest")
    # use the first (Gemini) entries of `relisten` only every Nth window; the others go to Deepgram
    relisten_every: int = 1
    # (regex, replacement) applied to every finished piece the recogniser sends (fix_text)
    fixups: tuple = ()
    # offline draft models in models/, best first; none available = Google draft
    draft_models: tuple = ()  # first one whose models are downloaded is used (translate.load_draft)
    # speech recognition on this PC for second-pass windows that do not go to Gemini (local_asr.py);
    # "" = ask Deepgram again (default everywhere). SenseVoice per line, live 09/12/2026: zh-yixi 92.0% /
    # zh-talk 93.0% vs Deepgram 95.1 / 95.2% (a line's audio is cut where its text ended, mid-word);
    # whole 45 s windows 95.8% but 6-9 s of CPU per window, which slowed the drafts. Kept off.
    local_asr: str = ""


LANGS = {
    "en": Lang("en", "Tiếng Anh", "en", "en-US", "en", False, "English", ""),
    "zh": Lang("zh", "Tiếng Trung", "zh-CN", "cmn-Hans-CN", "zh-CN", True, "Chinese (Mandarin, Simplified)",
               "Write Chinese names of people and places in Sino-Vietnamese (Hán Việt), e.g. 岐山 = Kỳ Sơn, "
               "王小明 = Vương Tiểu Minh, and keep the same reading for a name every time it occurs. "
               "Translate Chinese idioms (成语) by meaning.", draft_models=("opus-mt-zh-vi",), relisten=("gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3-flash-preview", "deepgram:nova-3"), relisten_every=2),
    "ja": Lang("ja", "Tiếng Nhật", "ja", "ja-JP", "ja", True, "Japanese",
               "Keep Japanese names in romaji with their honorific when one is used (Tanaka-san, Sato-sensei); "
               "choose Vietnamese pronouns from the speakers' politeness level (keigo = polite).", dg_file_model="nova-2",
               draft_models=("opus-mt-ja-en>argos", "opus-mt-ja-vi"),
               # Deepgram's live finals drop the ん of さん (07/12: "大家さの代わりに", "皆さに", 9x in 3 min)
               # while its interims had it. Only words where "…さ" + particle cannot be right (長さ, 高さ are).
               fixups=((r"(皆|大家|お客|奥|お母|お父|お兄|お姉|おばあ|おじい|赤ちゃ)さ(?=[にのがをはもとへで、。！？]|$)", r"\1さん"),),
               # 07/12: nova-2 re-listen 96.3 -> 95.3% on ja-tokyo (mixed over runs); 3.1-flash-lite 98.1% (45 s)
               relisten=("gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3-flash-preview", "deepgram:nova-3"), relisten_every=3),
    "zh-TW": Lang("zh-TW", "Trung phồn thể", "zh-TW", "cmn-Hant-TW", "zh-TW", True,
                  "Chinese (Mandarin, Traditional)",
                  "Write Chinese names of people and places in Sino-Vietnamese (Hán Việt) and keep the same "
                  "reading for a name every time it occurs. Translate idioms by meaning.", draft_models=("opus-mt-zh-vi",), relisten=("gemini-3.1-flash-lite", "gemini-3.5-flash", "deepgram:nova-3"), relisten_every=2),
}
# choices shown in the app, in order
CHOICES = [(AUTO, "Tự động")] + [(k, v.name_vi) for k, v in LANGS.items()]

_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯ｦ-ﾟ]")
_TOKEN = re.compile(r"\s*[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯ｦ-ﾟ"
                    r"　-〿！-･]|\s*[^\s぀-ヿ㐀-䶿一-鿿豈-﫿"
                    r"가-힯ｦ-ﾟ　-〿！-･]+")
SENTENCE_END = ".?!。？！…"


def get(code) -> Lang:
    return LANGS.get(code) or LANGS["en"]


def vocab_params(model: str, terms) -> list:
    """Deepgram query params for name/term hints: nova-3 takes `keyterm`; older models (nova-2, used for
    Japanese) reject it with 400 and take `keywords` instead (04/12/2026: the live connection kept failing)."""
    terms = [t for t in terms if t][:50]
    if model.startswith("nova-3") or model.startswith("flux"):
        return [("keyterm", t) for t in terms]
    return [("keywords", f"{t}:2") for t in terms]


def fix_text(code: str, text: str) -> str:
    """Language-specific corrections of systematic recogniser slips (Lang.fixups)."""
    for pat, rep in get(code).fixups:
        text = re.sub(pat, rep, text)
    return text


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text or ""))


def units(text: str) -> int:
    """Length of `text` in English-word-sized units: words, plus CJK characters / 2."""
    cjk = len(_CJK.findall(text or ""))
    rest = _CJK.sub(" ", text or "")
    return len(rest.split()) + (cjk + 1) // 2


def ends_sentence(text: str) -> bool:
    return (text or "").rstrip()[-1:] in SENTENCE_END


def tokens(text: str) -> list:
    """Display tokens with their leading space: words for Latin text, single characters for CJK, so
    typing in and "replace only what changed" work the same way for Chinese and Japanese."""
    return [m.group(0) for m in _TOKEN.finditer(text or "")]


def joiner(prev: str, nxt: str) -> str:
    """Separator between two finished pieces: a space between Latin words, nothing between CJK text."""
    if prev and nxt and (has_cjk(prev[-1]) or prev[-1] in "。？！，、") and has_cjk(nxt[0]):
        return ""
    return " "
