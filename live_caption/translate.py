"""English -> Vietnamese translators.

- gemini: stable Gemini text models with request budgets and hedged requests (default).
- google: free public endpoint used by Google Translate web (no key, unofficial,
  may be rate limited). Fast, sentence by sentence, no context, weak on IT terms.
- offline (Argos): on this PC, shown first while Gemini works (see ArgosTranslator).
"""
import json
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import requests

GOOGLE_URL = "https://translate.googleapis.com/translate_a/single"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
HEDGE_S = 1.5     # ask the second model if the first one is silent this long
GIVE_UP_S = 3.5   # then use Google so the captions keep flowing

MEETING_PROMPT = (
    "You translate live meeting speech from {source} to Vietnamese. "
    "The text comes from speech recognition, so fix obvious mis-hearings using context. "
    "Keep person names, company names, product names and numbers as they are. "
    "{topic} {rules}"
    "Translate only what is said in the NEW text: never add facts, names or terms that are not in it. "
    "The NEW text may be a sentence cut in the middle: translate the fragment as it is, do not complete it. "
    "Output only the Vietnamese translation of the NEW text, nothing else."
)
# English meetings are mostly with Singapore partners (languages.py holds the rules of other languages)
SINGLISH_RULES = (
    "Speakers are often from Singapore: expect Singlish particles. Singlish: shiok = đã/sướng, jialat = căng/tệ, "
    "sian = chán, paiseh = ngại, steady = ổn/giỏi, can or not = được không, lah/leh/lor/meh = particles "
    "(translate the tone, not the word). ")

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


def meeting_prompt(topic: str, source: str = "en") -> str:
    from .languages import get
    lang = get(source)
    rules = SINGLISH_RULES if lang.code == "en" else lang.prompt_rules + " "
    return (MEETING_PROMPT.replace("{source}", lang.prompt_source)
            .replace("{topic}", TOPICS[resolve_topic(topic)]["prompt"]).replace("{rules}", rules))


def game_prompt(source: str = "en") -> str:
    from .languages import get
    lang = get(source)
    rules = "" if lang.code == "en" else " " + lang.prompt_rules
    return GAME_PROMPT.replace("{source}", lang.prompt_source).replace("{rules}", rules)


def topic_keep_terms(topic: str) -> list:
    t = TOPICS[resolve_topic(topic)]
    return IT_TERMS if t["keep"] is None else t["keep"]


def topic_keyterms(topic: str) -> list:
    """Words Deepgram should listen for. Auto: those of every topic (the topic is not known yet)."""
    if topic == AUTO:
        return [w for t in TOPICS.values() for w in t["keyterms"]]
    return TOPICS[resolve_topic(topic)]["keyterms"]


GAME_PROMPT = (
    "You translate live {source} dialogue from a video game (cutscenes, characters talking, combat callouts) "
    "into Vietnamese subtitles, like a good Vietnamese fan-subtitle team.{rules} "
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
PROFILES = {"meeting": (None, 3), "game": (None, 6)}  # prompt built per line: meeting_prompt / game_prompt


def build_user_prompt(text: str, context=None, glossary: str = "", n_context: int = 3) -> str:
    user = ""
    if glossary:
        user += f"Spelling list (use only for words that ARE in the NEW text; never add them): {glossary}\n"
    if context:
        user += "Previous lines (context only, do not translate):\n" + "\n".join(context[-n_context:]) + "\n"
    return user + f"NEW text:\n{text}"


CUSTOM_PREFIX = "custom:"  # a model named "custom:ag/gemini-4-hydrogen-low" goes to the custom endpoint


def chat(base_url, api_key, model, messages, timeout=20, temperature=0.2) -> str:
    """One chat completion on an OpenAI-compatible endpoint (9router, a tunnel, OpenRouter…).
    9router may answer as SSE even with stream=false, so both shapes are read."""
    url = base_url.rstrip("/")
    url += "/chat/completions" if url.endswith("/v1") else "/v1/chat/completions"
    r = requests.post(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout,
                      json={"model": model, "messages": messages, "temperature": temperature, "stream": False})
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


_NOTE = re.compile(r"^\s*(skipped|risk|risks|note|notes|ghi chú|lưu ý|explanation|giải thích|translation|bản dịch)\s*:", re.I)


def clean_translation(out: str) -> str:
    """Only the translation from a chatty model. 04/12/2026: the tunnel model "Highest" answered
    "<translation>\\n\\nSkipped: pronoun tone variants…\\nRisk: extra lines…" and the notes reached the screen."""
    if not out:
        return out
    keep = []
    for line in out.strip().splitlines():
        if not line.strip():
            if keep:
                break  # the translation is the first paragraph; what follows is commentary
            continue
        if _NOTE.match(line) and keep:
            break
        keep.append(line.strip())
    text = " ".join(keep).strip()
    return re.sub(r"^\s*(translation|bản dịch)\s*:\s*", "", text, flags=re.I).strip('"“” ')


def list_custom_models(base_url, api_key) -> list:
    url = base_url.rstrip("/")
    url += "/models" if url.endswith("/v1") else "/v1/models"
    r = requests.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
    r.raise_for_status()
    return [m.get("id") for m in r.json().get("data", []) if m.get("id")]


GEMINI_MODELS = [("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite · nhanh (mặc định)"),
                 ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite · dự phòng"),
                 ("gemini-flash-lite-latest", "Gemini Flash-Lite latest"),
                 ("gemini-3.5-flash", "Gemini 3.5 Flash · hay hơn, chậm hơn")]


def translate_models(cfg) -> tuple:
    """(model list for GeminiTranslator, custom endpoint or None) from the settings."""
    main = cfg.get("translate_model") or (cfg.get("gemini_translate_models") or ["gemini-3.5-flash-lite"])[0]
    backup = cfg.get("translate_backup") or "gemini-3.1-flash-lite"
    models = [main] + ([backup] if backup != main else [])
    custom = None
    if cfg.get("custom_enabled") and cfg.get("custom_base_url") and cfg.get("custom_model"):
        custom = {"base_url": cfg["custom_base_url"], "api_key": cfg.get("custom_api_key", "")}
        use = cfg.get("custom_use", "translate")
        name = CUSTOM_PREFIX + cfg["custom_model"]
        if use == "translate":
            models = [name] + models
        elif use == "backup":
            models = models[:1] + [name] + models[1:]
        elif use == "refine":
            # last resort: asked only when no Gemini model has quota left (GeminiTranslator.translate)
            models = models + [name]
    if not cfg.get("gemini_api_key"):
        models = [m for m in models if m.startswith(CUSTOM_PREFIX)]
    return models, custom


class GoogleTranslator:
    def __init__(self, target="vi", source="en"):
        self.target, self.source = target, source
        self.session = requests.Session()
        self.rest_until = 0.0

    REST_S = 30  # after a 429 (the free endpoint limits bursts; seen 04/12/2026 with drafts every 0.5 s)

    def translate(self, text: str, context=None) -> str:
        if time.time() < self.rest_until:
            raise RuntimeError("Google translate resting after 429")
        # "auto": the source may be English, Chinese or Japanese (languages.py); Google detects it itself
        params = {"client": "gtx", "sl": "auto", "tl": self.target, "dt": "t", "q": text}
        r = self.session.get(GOOGLE_URL, params=params, timeout=8)
        if r.status_code == 429:
            self.rest_until = time.time() + self.REST_S
        r.raise_for_status()
        data = r.json()
        return "".join(part[0] for part in data[0] if part and part[0])


class GeminiTranslator:
    """Stable Gemini text models (default gemini-3.5-flash-lite, ~0.5-1 s per sentence).

    Measured 02/12/2026 on a free-tier key:
    - only 15 requests/minute per model, so each model has its own budget and a model that
      answers 429 rests for the delay the server asks for;
    - latency swings from 0.6 s to 30 s+, so requests are hedged: if the first model is silent
      after HEDGE_S the second one is asked too, the first answer wins, and after GIVE_UP_S
      Google free is used (weak on IT terms: "staging" -> "dàn dựng").
    """

    def __init__(self, api_key, models, glossary="", target="vi", rpm=14, fallback=None, custom=None):
        """`custom`: {"base_url", "api_key"} of an OpenAI-compatible endpoint (e.g. 9router behind a
        tunnel); models named "custom:<id>" in `models` go there (Cài đặt › Nâng cao)."""
        self.api_key, self.models, self.glossary = api_key, models, glossary
        self.custom = custom or {}
        # custom model at the end of `models` = last resort only (refine mode), see translate()
        self.custom_last = bool(models) and models[-1].startswith(CUSTOM_PREFIX) and not models[0].startswith(CUSTOM_PREFIX)
        self.last_attempted: list = []
        self.rpm = rpm
        self.fallback = fallback or GoogleTranslator(target=target)
        self.fallback_name = "offline" if fallback is not None else "google"
        self.hedge_s, self.give_up_s = HEDGE_S, GIVE_UP_S
        self.profile = "meeting"  # or "game" (set from cfg["profile"])
        self.topic = DEFAULT_TOPIC  # meeting template (TOPICS), set from cfg["topic"]
        self.source = "en"          # source language (languages.py), set by the engine per line
        self._pool = ThreadPoolExecutor(max_workers=6)
        self.last_model = None
        self.last_error = ""
        self._sent: dict = {}        # model -> request times in the last minute
        self._rest_until: dict = {}  # model -> time it may be asked again (after 429)
        self._lock = threading.Lock()

    def _budget(self, model) -> int:
        now = time.time()
        with self._lock:
            self._sent[model] = [t for t in self._sent.get(model, []) if now - t < 60]
            if now < self._rest_until.get(model, 0.0):
                return 0
            if model.startswith(CUSTOM_PREFIX):
                return 60 - len(self._sent[model])  # own endpoint: no free-tier limit to respect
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
            self._sent.setdefault(model, []).append(time.time())
        if model.startswith(CUSTOM_PREFIX):
            try:
                messages = [{"role": "system", "content": body["systemInstruction"]["parts"][0]["text"]},
                            {"role": "user", "content": body["contents"][0]["parts"][0]["text"]}]
                out = clean_translation(chat(self.custom["base_url"], self.custom["api_key"], model[len(CUSTOM_PREFIX):],
                                             messages, timeout=60, temperature=body["generationConfig"]["temperature"]))
                if out:
                    return out
                self.last_error = f"{model}: empty answer"
            except requests.HTTPError as e:
                code = e.response.status_code
                self.last_error = f"{model}: HTTP {code}"
                if code in (429, 503):
                    with self._lock:
                        self._rest_until[model] = time.time() + 60
            except (requests.RequestException, KeyError, IndexError, ValueError) as e:
                self.last_error = f"{model}: {type(e).__name__}"
            return None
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

    def _first_result(self, futures, until):
        pending = set(futures)
        while pending and time.time() < until:
            finished, pending = wait(pending, timeout=max(0.0, until - time.time()), return_when=FIRST_COMPLETED)
            for f in finished:
                if f.result():
                    self.last_model = futures[f]
                    return f.result()
        return None

    def _body(self, text, context):
        _, n_context = PROFILES.get(self.profile, PROFILES["meeting"])
        prompt = game_prompt(self.source) if self.profile == "game" else meeting_prompt(self.topic, self.source)
        return {"systemInstruction": {"parts": [{"text": prompt}]},
                "contents": [{"parts": [{"text": build_user_prompt(text, context, self.glossary, n_context)}]}],
                "generationConfig": {"temperature": 0.2}}

    def quick(self, text, context, reserve=0.5):
        """Draft translation of the words being spoken (not a finished sentence): one Gemini request, no
        hedging, no fallback. Only uses spare quota: a model is skipped unless more than `reserve` of its
        per-minute budget is left, so the finished lines always have quota (free tier: 15/min)."""
        for model in self.models:
            if model.startswith(CUSTOM_PREFIX):
                continue  # the own endpoint is slow (5-7 s): no use for drafts
            if self._budget(model) > self.rpm * reserve:
                return self._call(model, self._body(text, context))
        return None

    def refine(self, model, text, context, done):
        """Ask a slower, better model (e.g. "custom:Highest" behind a tunnel, ~5-7 s) in the background;
        `done(better)` replaces the line when it answers (Cài đặt › Nâng cao › Dịch lại cho hay hơn)."""
        body = self._body(text, context)

        def run():
            if self._budget(model) <= 0:
                return
            out = self._call(model, body)
            if out:
                done(out)
        self._pool.submit(run)

    def translate(self, text: str, context=None, late=None) -> str:
        """Best translation within give_up_s, else the fallback's. `late(text, model)`, when given, is
        called if a Gemini answer still arrives after the give-up (04/12/2026: on the slower backup
        model, ~3.4 s, answers came just after the 3.5 s give-up and were thrown away, so a wrong
        offline draft such as "frees up" -> "thoải mái" stayed on screen)."""
        body = self._body(text, context)
        self.last_error = ""
        models = [m for m in self.models if self._budget(m) > 0]
        if self.custom_last:
            # "Dịch lại cho hay hơn": the own endpoint already re-translates every line; ask it here only
            # when every Gemini model is out of quota (04/12/2026: the app fell back to offline instead).
            models = [m for m in models if not m.startswith(CUSTOM_PREFIX)] or models
        elif models and models[0].startswith(CUSTOM_PREFIX):
            # "Dịch chính" with the own endpoint (04/12/2026: "Highest" is the translation): no Gemini hedge.
            # It is slow (6-36 s): after give_up_s the free fallback shows, and the late answer replaces it.
            models = models[:1]
        self.last_attempted = models[:2]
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
        if late is not None and futures:
            delivered = threading.Event()

            def on_done(f, model):
                try:
                    out = f.result()
                except Exception:
                    return
                if out and not delivered.is_set():
                    delivered.set()
                    late(out, model)
            for f, model in futures.items():
                f.add_done_callback(lambda f, m=model: on_done(f, m))
        self.last_model = self.fallback_name
        return self.fallback.translate(text)


class OpusTranslator:
    """Offline Chinese/Japanese -> Vietnamese draft (Helsinki-NLP opus-mt-zh-vi / opus-mt-ja-vi, converted
    to CTranslate2 int8, ~75 MB each). ~0.1-0.2 s per sentence on CPU, no quota, no network.

    Only for the live draft: weaker than Gemini/Highest, whose translation replaces it within seconds.
    Why (04/12/2026): online drafts set the response time. Google free took 0.5-2.1 s per new sentence
    and answered 429 after bursts; Gemini Flash-Lite 0.8-1.5 s. With these the Vietnamese p90 stayed
    1.4-2.6 s after the speech; the goal is ~1.2 s."""

    def __init__(self, folder):
        import ctranslate2
        import sentencepiece as spm
        from pathlib import Path
        d = Path(folder)
        self.tr = ctranslate2.Translator(str(d), device="cpu", compute_type="int8", inter_threads=2, intra_threads=2)
        self.src = spm.SentencePieceProcessor(model_file=str(d / "source.spm"))
        self.tgt = spm.SentencePieceProcessor(model_file=str(d / "target.spm"))
        self.last_model, self.last_error = "offline", ""
        self._cache: dict = {}  # clause -> Vietnamese (insertion order = age)
        self._cache_lock = threading.Lock()

    @staticmethod
    def folder(root, name: str):
        from pathlib import Path
        d = Path(root) / "models" / name
        return d if name and (d / "model.bin").exists() else None

    # A clause ends at a comma / full stop; text after the last one is the clause still being spoken.
    _CLAUSE = re.compile(r"[^，,、。！？!?；;：:]+[，,、。！？!?；;：:]*")

    def translate(self, text: str, context=None) -> str:
        """Clause by clause, with a cache: while a sentence grows, only its newest clause is translated
        (07/12/2026, i5 4 cores: whole growing sentence 0.25 s p50 / 0.71 s p90; re-translating the full
        prefix each time is the known cost of "re-translation" live MT). The finished sentence's draft
        then comes almost free from the cache."""
        clauses = [c.strip() for c in self._CLAUSE.findall(text or "") if c.strip()]
        todo = [c for c in dict.fromkeys(clauses) if c not in self._cache]
        if todo:
            batch = [self.src.encode(c, out_type=str) + ["</s>"] for c in todo]
            res = self.tr.translate_batch(batch, beam_size=1, max_decoding_length=200)
            with self._cache_lock:
                for c, r in zip(todo, res):
                    self._cache[c] = self.tgt.decode(r.hypotheses[0]).strip()
                while len(self._cache) > 2000:
                    self._cache.pop(next(iter(self._cache)))
        return " ".join(self._cache.get(c, "") for c in clauses).strip()


class PivotTranslator:
    """Japanese -> English (opus-mt-ja-en) -> Vietnamese (Argos, already used for English drafts), clause by
    clause. 07/12/2026 on an N5 dialogue video: opus-mt-ja-vi wrote "(Vỗ tay)" for どうもありがとうございました and
    "Vườn trứng là đường số hai" for 甲子園は何番線ですか; the pivot gives "Cảm ơn rất nhiều", "Từ 9 giờ đến 4 giờ,
    ngày nghỉ là ngày gì?" at 0.1-0.35 s. (m2m100_418M direct: no better, 0.4-1.1 s, 490 MB.) One clause per
    Argos call: given two sentences it often dropped one."""

    def __init__(self, first, second):
        self.first, self.second = first, second
        self.last_model, self.last_error = "offline", ""
        self._cache: dict = {}
        self._lock = threading.Lock()

    def translate(self, text: str, context=None) -> str:
        out = []
        for c in [c.strip() for c in OpusTranslator._CLAUSE.findall(text or "") if c.strip()]:
            if c not in self._cache:
                vi = self.second.translate(self.first.translate(c), beam=1)
                with self._lock:
                    self._cache[c] = vi
                    while len(self._cache) > 2000:
                        self._cache.pop(next(iter(self._cache)))
            out.append(self._cache[c])
        return " ".join(out).strip()


def load_draft(root, spec: str):
    """Offline draft translator for a languages.py `draft_models` entry, or None if its models are missing.
    "opus-mt-zh-vi": one model; "opus-mt-ja-en>argos": that model, then Argos English -> Vietnamese."""
    first, _, then = spec.partition(">")
    folder = OpusTranslator.folder(root, first)
    if folder is None:
        return None
    if not then:
        return OpusTranslator(folder)
    if then == "argos" and ArgosTranslator.available(root):
        return PivotTranslator(OpusTranslator(folder), ArgosTranslator(root, "", "general"))
    return None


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
    if cfg.get("offline_translation", False) and ArgosTranslator.available(root):
        return ArgosTranslator(root, cfg.get("vocabulary", ""), cfg.get("topic", DEFAULT_TOPIC))
    return None


def make_translator(cfg) -> object:
    kind = cfg.get("translator", "google")
    models, custom = translate_models(cfg)
    if kind == "gemini" and models:
        return GeminiTranslator(cfg.get("gemini_api_key", ""), models, cfg.get("vocabulary", ""),
                                cfg.get("target_language", "vi"), rpm=int(cfg.get("gemini_rpm", 14)), custom=custom)
    return GoogleTranslator(target=cfg.get("target_language", "vi"))


def refine_model(cfg):
    """"custom:<id>" when the custom endpoint should re-translate every line (Nâng cao › Dịch lại cho hay hơn)."""
    if cfg.get("custom_enabled") and cfg.get("custom_base_url") and cfg.get("custom_model") \
            and cfg.get("custom_use", "refine") == "refine":
        return CUSTOM_PREFIX + cfg["custom_model"]
    return None
