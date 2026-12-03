"""English -> Vietnamese translators.

- gemini: stable Gemini text models with request budgets and hedged requests (default).
- google: free public endpoint used by Google Translate web (no key, unofficial,
  may be rate limited). Fast, sentence by sentence, no context, weak on IT terms.
- groq_llm: an LLM on Groq (free tier) with the last lines as context.
  Falls back to google on any error.
"""
import json
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import requests

GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ROUTER_URL = "http://127.0.0.1:20128/v1"  # 9router on this PC (OpenAI-compatible)
ROUTER_PREFIX = "router:"  # a model named "router:ag/gemini-4-hydrogen" goes through 9router
HEDGE_S = 1.5     # ask the second model if the first one is silent this long
GIVE_UP_S = 3.5   # then use Google so the captions keep flowing

MEETING_PROMPT = (
    "You translate live meeting speech from English to Vietnamese. "
    "Speakers are often from Singapore: expect Singlish particles (lah, leh, lor, can or not), "
    "and the text comes from speech recognition, so fix obvious mis-hearings using context. "
    "Keep person names, company names, product names and numbers as they are. "
    "{topic} "
    "Translate only what is said in the NEW text: never add facts, names or terms that are not in it. "
    "The NEW text may be a sentence cut in the middle: translate the fragment as it is, do not complete it. "
    "Singlish: shiok = đã/sướng, jialat = căng/tệ, sian = chán, paiseh = ngại, steady = ổn/giỏi, "
    "can or not = được không, lah/leh/lor/meh = particles (translate the tone, not the word). "
    "Output only the Vietnamese translation of the NEW text, nothing else."
)

# Meeting templates ("chủ đề"): the topic decides which words stay English, which Vietnamese terms
# to use, and which words Deepgram listens for. Add a topic here and it appears in the start window.
TOPICS = {
    "general": {
        "label": "Hội thoại thông thường",
        "prompt": "It is an everyday conversation. Write natural, friendly everyday Vietnamese and translate ordinary "
                  "English words into Vietnamese; keep only names and brands in English.",
        "keep": [],
        "keyterms": [],
    },
    "it": {
        "label": "IT / phần mềm",
        "prompt": "It is an IT / software meeting. Write natural, concise Vietnamese for a Vietnamese IT professional "
                  "and keep common IT terms in English as Vietnamese IT teams say them (deploy, sprint, staging, "
                  "merge request, bug, ticket, release, API...).",
        "keep": None,  # = IT_TERMS (defined below, also used by the offline translator)
        "keyterms": ["staging", "UAT", "merge request", "pull request", "sprint", "deploy", "hotfix", "backlog"],
    },
    "accounting": {
        "label": "Kế toán / tài chính",
        "prompt": "It is an accounting / finance meeting. Use standard Vietnamese accounting terms: accounts payable = "
                  "công nợ phải trả, accounts receivable = công nợ phải thu, accrual = trích trước, prepayment = trả "
                  "trước, depreciation = khấu hao, amortisation = phân bổ, invoice = hoá đơn, reconciliation = đối "
                  "chiếu, bank reconciliation = đối chiếu ngân hàng, balance sheet = bảng cân đối kế toán, P&L / "
                  "income statement = báo cáo kết quả kinh doanh, cash flow = dòng tiền, general ledger = sổ cái, "
                  "journal entry = bút toán, trial balance = bảng cân đối số phát sinh, audit = kiểm toán, "
                  "provision = dự phòng, write-off = xoá sổ, month-end closing = khoá sổ cuối tháng, fiscal year = "
                  "năm tài chính, revenue = doanh thu, expense = chi phí, budget = ngân sách, forecast = dự báo, "
                  "payroll = bảng lương, tax filing = kê khai thuế. Keep abbreviations (GST, VAT, P&L, EBITDA, IFRS, "
                  "SFRS, IRAS, ACRA, CFO) and currencies (SGD, USD, VND) as they are. Amounts, percentages and "
                  "dates must be exactly right (e.g. 1.2 million = 1,2 triệu; 120k = 120 nghìn).",
        "keep": ["GST", "VAT", "P&L", "EBITDA", "IFRS", "SFRS", "IRAS", "ACRA", "CFO", "KPI", "ROI", "SGD", "USD",
                 "VND", "Xero", "QuickBooks", "SAP"],
        "keyterms": ["accrual", "accounts payable", "accounts receivable", "reconciliation", "depreciation",
                     "amortisation", "general ledger", "journal entry", "trial balance", "GST", "IRAS", "EBITDA"],
    },
}
DEFAULT_TOPIC = "it"
AUTO = "auto"  # pick the topic from what is being said (detect_topic)
TOPIC_CHOICES = {AUTO: "Tự động (nhận theo nội dung)", **{k: t["label"] for k, t in TOPICS.items()}}

# Words that point to a topic when detecting it automatically (whole words, case-insensitive).
TOPIC_HINTS = {
    "it": ["deploy", "deployment", "staging", "production", "sprint", "bug", "bugs", "api", "merge request",
           "pull request", "release", "backend", "back-end", "frontend", "front-end", "server", "database",
           "hotfix", "pipeline", "qa", "uat", "ticket", "jira", "gitlab", "github", "repo", "branch", "commit",
           "code review", "endpoint", "login", "app", "feature", "test case", "build"],
    "accounting": ["invoice", "invoices", "accrual", "accruals", "ledger", "reconciliation", "reconcile",
                   "depreciation", "amortisation", "amortization", "audit", "auditor", "gst", "vat", "tax",
                   "revenue", "expense", "expenses", "p&l", "balance sheet", "payable", "receivable", "journal",
                   "payroll", "cash flow", "fiscal", "write-off", "provision", "month-end", "closing", "iras",
                   "ebitda", "budget", "forecast", "accounts", "finance", "bookkeeping", "xero", "quickbooks"],
}
_HINT_RE = {k: re.compile(r"(?<![\w&-])(" + "|".join(re.escape(w) for w in ws) + r")(?![\w&-])", re.I)
            for k, ws in TOPIC_HINTS.items()}


def detect_topic(text: str, current: str = "general") -> str:
    """Topic of the recent conversation, from keyword counts. Needs 3 hits and a clear lead to switch,
    so one stray word ("budget" in an IT meeting) does not flip the translation style."""
    scores = {k: len(r.findall(text)) for k, r in _HINT_RE.items()}
    best = max(scores, key=scores.get)
    others = max([v for k, v in scores.items() if k != best] or [0])
    if scores[best] >= 3 and scores[best] >= 2 * others:
        return best
    if current in scores and scores[current] >= 1:
        return current  # keep the current topic while it is still being talked about
    return "general" if max(scores.values()) == 0 else current


def resolve_topic(topic: str) -> str:
    return topic if topic in TOPICS else DEFAULT_TOPIC


def meeting_prompt(topic: str) -> str:
    return MEETING_PROMPT.replace("{topic}", TOPICS[resolve_topic(topic)]["prompt"])


def topic_keep_terms(topic: str) -> list:
    t = TOPICS[resolve_topic(topic)]
    return IT_TERMS if t["keep"] is None else t["keep"]


def topic_keyterms(topic: str) -> list:
    """Words Deepgram should listen for. Auto: those of every topic (the topic is not known yet)."""
    if topic == AUTO:
        return [w for t in TOPICS.values() for w in t["keyterms"]]
    return TOPICS[resolve_topic(topic)]["keyterms"]


SYSTEM_PROMPT = meeting_prompt(DEFAULT_TOPIC)  # kept for older callers (Groq LLM translator)


GAME_PROMPT = (
    "You translate live English dialogue from a video game (cutscenes, characters talking, combat callouts) "
    "into Vietnamese subtitles, like a good Vietnamese fan-subtitle team. "
    "The text comes from speech recognition over music and sound effects, so fix obvious mis-hearings using context. "
    "Keep character names, place names, factions and invented terms in their original form. "
    "Keep the speakers' tone: casual, rough, sarcastic, archaic or emotional as in the original; translate swearing "
    "naturally, not literally. Keep pronouns (tôi/cậu, anh/em, ta/ngươi, tao/mày...) CONSISTENT with the previous lines "
    "of the same scene; pick them from the relationship and tone, and do not switch without a reason. "
    "Write short subtitle-style lines. Translate only what is said in the NEW text, never add events or names. "
    "The NEW text may be cut in the middle: translate the fragment as it is. "
    "Output only the Vietnamese translation of the NEW text, nothing else."
)
# profile -> (system prompt, how many previous lines to show as context)
PROFILES = {"meeting": (SYSTEM_PROMPT, 3), "game": (GAME_PROMPT, 6)}


def build_user_prompt(text: str, context=None, glossary: str = "", n_context: int = 3) -> str:
    user = ""
    if glossary:
        user += f"Spelling list (use only for words that ARE in the NEW text; never add them): {glossary}\n"
    if context:
        user += "Previous lines (context only, do not translate):\n" + "\n".join(context[-n_context:]) + "\n"
    return user + f"NEW text:\n{text}"


def router_chat(base_url, api_key, model, messages, timeout=15, temperature=0.2) -> str:
    """One chat completion through 9router. It may answer as SSE even with stream=false,
    so both shapes are read. Raises on HTTP errors; returns "" for an empty answer."""
    r = requests.post(base_url.rstrip("/") + "/chat/completions",
                      headers={"Authorization": f"Bearer {api_key}"},
                      json={"model": model, "messages": messages, "temperature": temperature, "stream": False},
                      timeout=timeout)
    r.raise_for_status()
    raw = r.content.decode("utf-8", "replace")
    if raw.lstrip().startswith("data:"):
        out = []
        for line in raw.splitlines():
            if line.startswith("data:") and "[DONE]" not in line:
                for c in json.loads(line[5:]).get("choices", []):
                    out.append((c.get("delta") or {}).get("content") or "")
        return "".join(out).strip()
    return (json.loads(raw)["choices"][0]["message"].get("content") or "").strip()


class GoogleTranslator:
    def __init__(self, target="vi", source="en"):
        self.target, self.source = target, source
        self.session = requests.Session()

    def translate(self, text: str, context=None) -> str:
        params = {"client": "gtx", "sl": self.source, "tl": self.target, "dt": "t", "q": text}
        r = self.session.get(GOOGLE_URL, params=params, timeout=8)
        r.raise_for_status()
        data = r.json()
        return "".join(part[0] for part in data[0] if part and part[0])


class GroqLLMTranslator:
    def __init__(self, api_key, model, glossary="", target="vi"):
        self.api_key, self.model, self.glossary = api_key, model, glossary
        self.fallback = GoogleTranslator(target=target)
        self.session = requests.Session()

    def translate(self, text: str, context=None) -> str:
        try:
            r = self.session.post(
                GROQ_CHAT_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "temperature": 0.2,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": build_user_prompt(text, context, self.glossary)},
                    ],
                },
                timeout=10,
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception:
            return self.fallback.translate(text)


class GeminiTranslator:
    """Stable Gemini text models (default gemini-3.5-flash-lite, ~0.5-1 s per sentence).

    Measured 02/12/2026 on a free-tier key:
    - only 15 requests/minute per model, so each model has its own budget and a model that
      answers 429 rests for the delay the server asks for;
    - latency swings from 0.6 s to 30 s+, so requests are hedged: if the first model is silent
      after HEDGE_S the second one is asked too, the first answer wins, and after GIVE_UP_S
      Google free is used (weak on IT terms: "staging" -> "dàn dựng").
    """

    def __init__(self, api_key, models, glossary="", target="vi", rpm=14, fallback=None,
                 router_url=ROUTER_URL, router_key=""):
        # "router:..." models need a 9router key; without one they are dropped.
        models = [m for m in models if not m.startswith(ROUTER_PREFIX) or router_key]
        self.api_key, self.models, self.glossary = api_key, models, glossary
        self.router_url, self.router_key = router_url, router_key
        self.rpm = rpm
        self.fallback = fallback or GoogleTranslator(target=target)
        self.fallback_name = "offline" if fallback is not None else "google"
        self.hedge_s, self.give_up_s = HEDGE_S, GIVE_UP_S
        self.profile = "meeting"  # or "game" (set from cfg["profile"])
        self.topic = DEFAULT_TOPIC  # meeting template (TOPICS), set from cfg["topic"]
        self._pool = ThreadPoolExecutor(max_workers=6)
        self.last_model = None
        self.last_error = ""
        self._sent = {m: [] for m in models}       # request times in the last minute
        self._rest_until = {m: 0.0 for m in models}
        self._lock = threading.Lock()

    def _budget(self, model) -> int:
        now = time.time()
        with self._lock:
            self._sent[model] = [t for t in self._sent[model] if now - t < 60]
            if now < self._rest_until[model]:
                return 0
            return self.rpm - len(self._sent[model])

    def spare_capacity(self) -> float:
        """Share of the per-minute budget still free, across all models (0..1)."""
        return sum(max(0, self._budget(m)) for m in self.models) / (self.rpm * len(self.models))

    def _rest(self, model, resp):
        delay = 30.0
        try:
            for d in resp.json()["error"].get("details", []):
                if d.get("retryDelay"):
                    delay = float(str(d["retryDelay"]).rstrip("s")) + 1
        except Exception:
            pass
        with self._lock:
            self._rest_until[model] = time.time() + delay

    def _call(self, model, body):
        """One request. Returns the translation, or None (and records why)."""
        with self._lock:
            self._sent[model].append(time.time())
        if model.startswith(ROUTER_PREFIX):
            return self._call_router(model, body)
        try:
            r = requests.post(GEMINI_URL.format(model=model), headers={"x-goog-api-key": self.api_key},
                              json=body, timeout=15)
            if r.status_code == 200:
                parts = r.json()["candidates"][0].get("content", {}).get("parts", [])
                out = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                if out:
                    return out
                self.last_error = f"{model}: empty answer"
            else:
                self.last_error = f"{model}: HTTP {r.status_code}"
                if r.status_code == 429:
                    self._rest(model, r)
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            self.last_error = f"{model}: {type(e).__name__}"
        return None

    def _call_router(self, model, body):
        """Same request through 9router (Google AI Plus via Antigravity). Measured 02/12/2026 with
        ag/gemini-4-hydrogen: good Vietnamese but 4-18 s per sentence (median 6.8 s), so it is
        meant as the last model in the list, used when the Gemini key is out of quota."""
        messages = [{"role": "system", "content": body["systemInstruction"]["parts"][0]["text"]},
                    {"role": "user", "content": body["contents"][0]["parts"][0]["text"]}]
        try:
            out = router_chat(self.router_url, self.router_key, model[len(ROUTER_PREFIX):], messages,
                              timeout=20, temperature=body["generationConfig"]["temperature"])
            if out:
                return out
            self.last_error = f"{model}: empty answer"
        except requests.HTTPError as e:
            code = e.response.status_code
            self.last_error = f"{model}: HTTP {code}"
            if code in (429, 503):  # 9router locks a model for ~2 min after an upstream error
                with self._lock:
                    self._rest_until[model] = time.time() + 120
        except (requests.RequestException, KeyError, IndexError, ValueError) as e:
            self.last_error = f"{model}: {type(e).__name__}"
        return None

    def _first_result(self, futures, until):
        pending = set(futures)
        while pending and time.time() < until:
            finished, pending = wait(pending, timeout=max(0.0, until - time.time()), return_when=FIRST_COMPLETED)
            for f in finished:
                if f.result():
                    self.last_model = futures[f]
                    return f.result()
        return None

    def translate(self, text: str, context=None) -> str:
        prompt, n_context = PROFILES.get(self.profile, PROFILES["meeting"])
        if self.profile == "meeting":
            prompt = meeting_prompt(self.topic)
        body = {"systemInstruction": {"parts": [{"text": prompt}]},
                "contents": [{"parts": [{"text": build_user_prompt(text, context, self.glossary, n_context)}]}],
                "generationConfig": {"temperature": 0.2}}
        self.last_error = ""
        models = [m for m in self.models if self._budget(m) > 0]
        futures, start = {}, time.time()
        for i, model in enumerate(models[:2]):
            if i == 1:
                done = self._first_result(futures, until=start + self.hedge_s)
                if done:
                    return done
            futures[self._pool.submit(self._call, model, body)] = model
        done = self._first_result(futures, until=start + self.give_up_s)
        if done:
            return done
        if not self.last_error:
            self.last_error = "no model answered in time" if futures else "all models out of quota"
        self.last_model = self.fallback_name
        return self.fallback.translate(text)


ARGOS_DIR = "models/argos_en_vi/translate-en_vi-1_9"
# Kept in English, as Vietnamese IT teams say them (the offline model turned "OTP" into
# "máy ợ nóng", "staging" into "dàn xếp", "code" into "mật mã").
IT_TERMS = ["merge request", "pull request", "code review", "stand-up", "standup", "back-end", "backend",
            "front-end", "frontend", "API", "OTP", "UAT", "QA", "staging", "production", "deploy", "deployment",
            "sprint", "GitLab", "GitHub", "DevOps", "Jira", "Confluence", "Sentry", "dashboard", "pipeline",
            "pipelines", "blocker", "blockers", "hotfix", "CI/CD", "commit", "code", "repo", "branch",
            "bug", "bugs", "ticket", "tickets", "task", "tasks", "deadline", "release", "feature"]


_PARTICLES = re.compile(r",?\s*\b(?:lah|leh|lor|meh|sia|hor)\b", re.I)
_MANGLED = re.compile(r"""["“”«»'‘’]\s*(\d{1,2})\s*["“”«»'‘’]|<\s*(?=\d)(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*>""")


class ArgosTranslator:
    """Offline EN->VI on this PC (Argos Translate 1.9 model, CTranslate2 int8).

    ~0.15 s per sentence on an i5-3330, no quota, nothing leaves the machine. Weaker than Gemini
    on informal speech. IT terms and the `vocabulary` list are swapped for <0>, <1>… before
    translating and put back after, so they stay in English (tested: 4/4 kept)."""

    def __init__(self, root, vocabulary="", topic=DEFAULT_TOPIC):
        import ctranslate2
        import sentencepiece as spm
        from pathlib import Path
        d = Path(root) / ARGOS_DIR
        self.tr = ctranslate2.Translator(str(d / "model"), device="cpu", compute_type="int8",
                                         inter_threads=2, intra_threads=2)  # 2 translations at once
        self.sp = spm.SentencePieceProcessor(model_file=str(d / "sentencepiece.model"))
        self._ph = re.compile(r"<\s*(\d+)\s*>")
        self.last_model, self.last_error = "offline", ""
        self.topic = None
        self.set_topic(topic, vocabulary)

    def set_topic(self, topic, vocabulary=""):
        """Words kept in English depend on the meeting template (IT keeps "deploy"; accounting translates
        "invoice" but keeps "GST")."""
        if (topic, vocabulary) == (self.topic, getattr(self, "_vocab", None)):
            return
        extra = [t.strip() for t in vocabulary.split(",") if t.strip()]
        terms = sorted(set(topic_keep_terms(topic) + extra), key=len, reverse=True)
        # A pattern that never matches when the list is empty (general conversation, no names).
        alt = "|".join(re.escape(t) for t in terms) or r"(?!x)x"
        self._re = re.compile(r"(?<![\w/])(" + alt + r")(?![\w/])", re.I)
        self.topic, self._vocab = topic, vocabulary

    @staticmethod
    def available(root) -> bool:
        from pathlib import Path
        return (Path(root) / ARGOS_DIR / "model" / "model.bin").exists()

    def spare_capacity(self) -> float:
        return 1.0

    def translate(self, text: str, context=None, beam: int = 2) -> str:
        """beam=1 (greedy) is faster; used for the live tail, which is replaced soon anyway."""
        found: list[str] = []

        def hide(m):
            found.append(m.group(0))
            return f"<{len(found) - 1}>"

        # Singlish particles confuse the offline model ("lah" -> "<h"): drop them here only.
        src = self._re.sub(hide, _PARTICLES.sub("", text))
        pieces = self.tr.translate_batch([self.sp.encode(src, out_type=str)], beam_size=beam,
                                         max_decoding_length=300)[0].hypotheses[0]
        out = " ".join("".join(pieces).replace("▁", " ").split())
        used: set[int] = set()

        def put_back(m):
            i = int(m.group(1))
            if i < len(found):
                used.add(i)
                return found[i]
            return ""

        out = self._ph.sub(put_back, out)
        # The model sometimes mangles the brackets: <0> -> "0" / «0» / '0' / <0 / 0>.
        def mangled(m):
            i = int(next(g for g in m.groups() if g))
            if i < len(found) and i not in used:
                used.add(i)
                return found[i]
            return m.group(0)

        if len(used) < len(found):
            out = _MANGLED.sub(mangled, out)
        # ... or drops the number ("<>"): fill those with the unused terms in order.
        rest = [t for i, t in enumerate(found) if i not in used]
        out = re.sub(r"<\s*>", lambda m: rest.pop(0) + " " if rest else "", out)
        out = out.replace("<", "").replace(">", "")  # stray bracket pieces ("<h")
        out = out.replace("♪", "").replace("♫", "")  # the model learnt from film subtitles
        return " ".join(out.split())


def make_offline_translator(cfg, root):
    if cfg.get("offline_translation", True) and ArgosTranslator.available(root):
        return ArgosTranslator(root, cfg.get("vocabulary", ""), cfg.get("topic", DEFAULT_TOPIC))
    return None


def make_translator(cfg) -> object:
    kind = cfg.get("translator", "google")
    if kind == "gemini" and cfg.get("gemini_api_key"):
        models = cfg.get("gemini_translate_models", ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        return GeminiTranslator(cfg["gemini_api_key"], models, cfg.get("vocabulary", ""),
                                cfg.get("target_language", "vi"), rpm=int(cfg.get("gemini_rpm", 14)),
                                router_url=cfg.get("router_base_url", ROUTER_URL),
                                router_key=cfg.get("router_api_key", ""))
    if kind == "groq_llm" and cfg.get("groq_api_key"):
        return GroqLLMTranslator(cfg["groq_api_key"], cfg.get("groq_llm_model", "llama-3.3-70b-versatile"),
                                 cfg.get("vocabulary", ""), cfg.get("target_language", "vi"))
    return GoogleTranslator(target=cfg.get("target_language", "vi"))
