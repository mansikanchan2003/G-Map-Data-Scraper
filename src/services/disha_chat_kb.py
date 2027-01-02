"""
Chat with DISHA's knowledge packs (30 Dec 2026): Eko, from its public site kiosk.eko.in
(knowledge/eko-kiosk.md), and DISHA's everyday how-tos (knowledge/disha-app.md: "can I rename DISHA",
"how do I upload a sheet"). (DISHA SaaS adds a third pack, its Super Admin portal's.)

Each `##` section of a pack is one answer: its heading, its keys (an HTML comment, `<!-- keys: ... -->`,
words and phrases people ask with, Hinglish too), its text and its "Source:" or "Screen:" line. The
sections are kept in the chat's static snapshot (src/services/disha_chat_static.json, key "knowledge"),
because the server's image carries src/ only.

Eko's pack answers only for Eko: a one-company install (the live app) and, with several companies, the
founding company. Another company's chat never gets Eko's facts, instantly or in Claude's prompt.
"""
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

PACKS = {"eko": "knowledge/eko-kiosk.md",
         "app": "knowledge/disha-app.md",    # the everyday how-tos (30 Dec 2026)
         "self": "knowledge/disha-self.md"}  # DISHA about herself: "what can you do", "hello" (2 Jan 2027)
MAX_TEXT = 1_400
STRONG = 3.0        # the least score that answers instantly (one key word of a section)

_KEYS = re.compile(r"<!--\s*keys:\s*(.*?)\s*-->", re.S)
_INSTANT = re.compile(r"<!--\s*instant\s*-->")
_TOKEN = re.compile(r"[a-z0-9][a-z0-9.,+-]*[a-z0-9]|[a-z0-9]|[\u0900-\u097f]+")
_STOP = {"a", "an", "the", "is", "are", "of", "for", "to", "in", "on", "and", "or", "do", "does", "i", "me", "my", "we",
         "you", "your", "it", "this", "that", "with", "what", "how", "can", "kya", "hai", "hain", "ka", "ki", "ke", "ko",
         "se", "me", "mein", "kaise", "kare", "karu", "karun", "kar", "be", "about", "tell", "please", "batao", "bataiye",
         "hota", "hoti", "hote", "there", "any", "need", "needed", "which", "who", "kaun", "kon", "kab", "when", "where",
         "wat", "wht", "whats", "plz", "pls", "u", "ur", "r", "hi", "hello", "namaste",
         # Hindi glue words (Devanagari), so they do not drown the words that matter
         "के", "का", "की", "को", "में", "से", "पर", "और", "भी", "तो", "ही", "लिए", "बारे", "बताओ", "बताइए", "बताइये",
         "ई", "कैसे", "करें", "करे", "करना", "होता", "होती", "होते", "हैं", "मुझे", "हमें", "आप", "तुम", "liye", "bhi", "toh"}


def _tok(word: str) -> str:
    w = word.lower().strip(".,")
    w = w.replace(",", "")
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


# Hindi words people ask with, read as their Latin form.
_DEVANAGARI = {"एको": "eko", "इको": "eko", "ईको": "eko", "एसबीआई": "sbi", "एसाफ": "esaf", "ईसाफ": "esaf", "इसाफ": "esaf",
               "एचडीएफसी": "hdfc", "सीएसपी": "csp", "किओस्क": "kiosk", "कियोस्क": "kiosk", "फीस": "fee", "शुल्क": "fee",
               "रजिस्ट्रेशन": "registration", "दस्तावेज": "document", "दस्तावेज़": "document", "कागज": "kagaz",
               "कागज़": "kagaz", "कमाई": "kamai", "कमीशन": "commission", "योग्यता": "eligibility", "बनें": "bane", "बने": "bane",
               "सेवाएं": "service", "सेवाएँ": "service", "संपर्क": "contact", "खर्च": "kharcha", "क्या": "kya", "है": "hai",
               # how people say and voice-type the brands (2 Jan 2027: "इको" and "ई-सैफ़" went unrecognised)
               "ऐको": "eko", "एको़": "eko", "ईसैफ": "esaf", "ईसैफ़": "esaf", "इसैफ": "esaf", "इसैफ़": "esaf", "सैफ": "esaf",
               "सैफ़": "esaf", "एसएएफ": "esaf", "ईएसएएफ": "esaf", "एचडीएफ़सी": "hdfc", "एसबीआइ": "sbi", "स्टेट": "sbi",
               "कीओस्क": "kiosk", "क्योस्क": "kiosk", "सीएसपि": "csp", "पैसा": "paise", "पैसे": "paise", "लागत": "cost",
               "निवेश": "investment", "चाहिए": "requirement", "ट्रेनिंग": "training", "प्रशिक्षण": "training",
               "डिवाइस": "device", "मशीन": "device", "प्रक्रिया": "process", "तरीका": "process", "खोलें": "start",
               "खोलना": "start", "खोलने": "start", "शुरू": "start", "कितना": "kitna", "कितनी": "kitni", "कितने": "kitne",
               "आवेदन": "apply", "अप्लाई": "apply", "कमाई": "kamai", "आमदनी": "income", "केवाईसी": "kyc",
               # cost words said aloud (2 Jan 2027: "amount", "लगता है" went unrecognised)
               "लगता": "lagta", "लगती": "lagta", "लगते": "lagta", "लगेगा": "lagega", "लगेगी": "lagega", "लगेंगे": "lagega",
               "अमाउंट": "amount", "राशि": "amount", "रकम": "amount", "प्राइस": "price", "कीमत": "price", "दाम": "price",
               "फ्री": "free", "मुफ्त": "free", "मुफ़्त": "free", "गारंटी": "guarantee", "गारंटीड": "guaranteed",
               "कहाँ": "kahan", "कहां": "kahan", "उपलब्ध": "available", "अंतर": "difference", "फर्क": "farak", "फ़र्क": "farak"}


def tokens(text: str) -> List[str]:
    out = []
    for w in _TOKEN.findall(unicodedata.normalize("NFC", (text or "")).lower()):
        w = _DEVANAGARI.get(w, w)
        w = w.strip(".,")
        if w and w not in _STOP:
            t = _tok(w)
            if t and t not in _STOP:
                out.append(t)
    return out


# --- The packs, read from knowledge/ (for the static snapshot) -------------------------------

def parse(text: str) -> List[dict]:
    """A pack's `##` sections: {"title", "keys", "text", "source"}."""
    out: List[dict] = []
    for block in re.split(r"^## ", text or "", flags=re.M)[1:]:
        title, _, body = block.partition("\n")
        m = _KEYS.search(body)
        keys = [k.strip().lower() for k in (m.group(1).split(",") if m else []) if k.strip()]
        instant = bool(_INSTANT.search(body))
        body = _INSTANT.sub("", _KEYS.sub("", body)).strip()
        # "HL:" (Hinglish) and "HI:" (Hindi) lines: the same answer in the asker's language (disha-self.md).
        langs = {}
        kept = []
        for line in body.splitlines():
            if line.startswith(("HL:", "HI:")):
                langs["text_hl" if line.startswith("HL:") else "text_hi"] = line[3:].strip()
            else:
                kept.append(line)
        lines = kept
        source = ""
        for i, line in enumerate(lines):
            if line.startswith(("Source:", "Screen:")):
                source = " ".join(l.strip() for l in lines[i:])
                lines = lines[:i]
                break
        sec = {"title": title.strip(), "keys": keys, "text": "\n".join(lines).strip(), "source": source, **langs}
        if instant:
            sec["instant"] = True
        out.append(sec)
    return out


def build_static(read) -> Dict[str, List[dict]]:
    """read(relative path) -> text; the packs' sections for the snapshot."""
    return {kind: parse(read(path)) for kind, path in PACKS.items()}


def sections(kind: str) -> List[dict]:
    from src.services import disha_chat_index as dci
    return list((dci.get().get("knowledge") or {}).get(kind) or [])


# --- Who may hear Eko -------------------------------------------------------------------------

def eko_allowed() -> bool:
    """Eko's pack is Eko's alone: a one-company install, or the founding company's work."""
    try:
        from src import tenancy
    except ImportError:     # the live app has one company and no tenancy module
        return True
    return tenancy.founding_or_single()


# --- Matching ---------------------------------------------------------------------------------

OFFER = {"eko", "sbi", "esaf", "hdfc", "csp", "kiosk", "iibf", "kiosk.eko.in"}
OFFER_PHRASES = ("kiosk operator", "banking agent", "banking outlet", "touch point", "customer service point", "bank mitra")
TOPIC = {"fee", "registration", "document", "doc", "kagaz", "kaagaz", "paper", "eligibility", "eligible", "qualification",
         "earn", "earning", "income", "commission", "kamai", "service", "step", "process", "apply", "join", "become",
         "bane", "banna", "banne", "cost", "investment", "invest", "charge", "coverage", "state", "contact", "device",
         "training", "certification", "compliance", "safe", "safety", "requirement", "required", "kharcha", "paise",
         "kitna", "kitni", "difference", "farak", "fark", "compare", "offer", "work", "kaam", "start", "kyc", "proof",
         "requirement", "chahiye", "chaiye", "lagta", "lagega", "lagenge", "paisa", "kholna", "kholne", "khole", "income",
         "loan", "machine", "training", "benefit", "fayda", "faida", "age", "umar", "education", "padhai",
         # 2 Jan 2027: "SBI kiosk ka amount", "esaf me kitne paise lagte", "HDFC kahan available hai", "micro atm price"
         "amount", "price", "rate", "rupee", "rupees", "lagta", "lagte", "lagti", "lagega", "lage", "matm", "atm", "micro",
         "available", "kahan", "area", "location", "village", "gaon", "himachal", "free", "guarantee", "guaranteed",
         "rbi", "approved", "genuine", "fraud", "scam", "real", "fake", "vs", "versus", "better", "banne", "banna"}
# A question about trust or price that names no offer ("is it free", "zero investment hai kya", "guaranteed income
# hai?") is still about the offers: DISHA's own screens cost nothing to ask about.
TRUST = {"free", "muft", "guarantee", "guaranteed", "fraud", "scam", "genuine", "fake", "rbi"}
TRUST_PHRASES = ("zero investment", "no investment", "bina paise", "bina investment", "koi paisa nahi", "is it real",
                 "is eko real", "is it safe")
BRANDS = {"eko", "sbi", "esaf", "hdfc"}
# Voice typing (2 Jan 2027): Chrome's hi-IN recognition writes "Eko" as "एक" (one). A question that is only "एक",
# or "एक" with words of asking about something ("एक क्या है", "एक कंपनी के बारे में बताओ"), means Eko.
_EK = "\u090f\u0915"
_EK_ALONE = {"\u0915\u094d\u092f\u093e", "\u0939\u0948", "\u0915\u0902\u092a\u0928\u0940", "\u0915\u0947",
             "\u092c\u093e\u0930\u0947", "\u092e\u0947\u0902", "\u092c\u0924\u093e\u0913", "\u092c\u0924\u093e\u0907\u090f",
             "\u0915\u094c\u0928", "\u0938\u0940", "\u0915\u0940", "\u091c\u093e\u0928\u0915\u093e\u0930\u0940",
             "kya", "hai", "company", "kaun", "about", "batao", "what", "is"}


def voice_fix(question: str) -> str:
    """The question with a voice-typed brand put right: "एक" alone (or "एक क्या है") is Eko."""
    words_ = norm(question).split()
    if _EK in words_ and all(w == _EK or w in _EK_ALONE for w in words_) and words_.count(_EK) == 1:
        return " ".join("Eko" if w == _EK else w for w in words_)
    return question
# Words of DISHA itself: a question with one is about the app, not about Eko's offers.
DISHA_WORDS = {"tab", "agent", "campaign", "template", "lead", "dashboard", "table", "route", "file", "branch",
               "function", "module", "worker", "inbox", "sheet", "nudge", "disposition", "journey", "studio",
               "application", "count", "many", "kitne", "today", "aaj", "week", "yesterday", "sent", "replied",
               "screen", "open", "dikhao", "switch", "poster", "goal", "setting", "role", "manager", "member", "demo"}


def _disha_hits(q: set, text: str) -> set:
    hits = q & DISHA_WORDS
    if "banking agent" in text or q & {"esaf", "hdfc"}:
        hits -= {"agent"}
    return hits


def wants_eko(question: str) -> bool:
    """A question about Eko or its offers (not about DISHA, the app)."""
    q = set(tokens(question))
    text = " ".join((question or "").lower().split())
    hits = _disha_hits(q, text)
    # "esaf me kitne paise lagte hain": a count word is not about DISHA when a brand is named and nothing else of DISHA's.
    if hits and q & BRANDS and hits <= {"kitne", "count", "many"}:
        hits = set()
    if hits:
        return False
    if "eko" in q or "kiosk.eko.in" in text or "\u090f\u0915\u094b" in text:
        return True
    if q & TRUST or any(p in text for p in TRUST_PHRASES):
        return True
    offer = bool(q & OFFER) or any(p in text for p in OFFER_PHRASES)
    # "HDFC ke baare mein batao", "ESAF?": a brand and nothing else is a question about that offer.
    if q and q <= OFFER | {"bank", "operator", "agent", "banking"} and q & BRANDS:
        return True
    return offer and bool(q & TOPIC)


COMPARE = {"compare", "comparison", "difference", "farak", "fark", "vs", "versus", "better", "differ"}


def eko_first(question: str) -> bool:
    """An offer question the glossary would answer less well than Eko's pack: two offers compared ("SBI vs ESAF"),
    or HDFC (the glossary has no HDFC entry), or a trust question ("zero investment hai kya")."""
    if not eko_allowed():
        return False
    q = set(tokens(question))
    text = " ".join((question or "").lower().split())
    if _disha_hits(q, text) - {"kitne", "count", "many"}:
        return False
    if len(q & {"sbi", "esaf", "hdfc"}) >= 2 and q & COMPARE:
        return True
    return "hdfc" in q or bool(q & TRUST) or any(p in text for p in TRUST_PHRASES)


GENERIC = {"eko", "sbi", "esaf", "hdfc", "kiosk", "operator", "banking", "agent", "bank", "csp", "offer"}


def score(section: dict, qtokens: List[str], question: str) -> float:
    text = (question or "").lower()
    keys = section["keys"]
    key_tokens = {t for k in keys for t in tokens(k)}
    title_tokens = set(tokens(section["title"]))
    body_tokens = set(tokens(section["text"]))
    q = set(qtokens)
    # The offer's own name says which offer, not which part of it: when the question has other words,
    # those decide ("documents for SBI kiosk operator" is SBI's documents, not SBI's kit).
    light = GENERIC if q - GENERIC else set()
    s = 0.0
    for t in q:
        w = 1.0 if t in light else 3.0
        s += w if t in key_tokens else w * 2 / 3 if t in title_tokens else 0.5 if t in body_tokens else 0.0
    for k in keys:
        if " " in k and not set(tokens(k)) <= GENERIC and re.search(rf"\b{re.escape(k)}\b", text):
            s += 1.0
    return s


def best(kind: str, question: str, k: int = 1) -> List[Tuple[float, dict]]:
    q = tokens(question)
    ranked = sorted(((score(sec, q, question), sec) for sec in sections(kind)), key=lambda x: -x[0])
    return [r for r in ranked[:k] if r[0] > 0]


def _offer_named(q: set, question: str) -> Optional[str]:
    """Which offer the question names, so "documents for ESAF" does not answer with SBI's list."""
    for name in ("esaf", "hdfc", "sbi"):
        if name in q:
            return name
    return None


def eko_answer(question: str) -> Optional[Tuple[float, dict]]:
    """The section that answers an Eko question, preferring the offer it names."""
    found = best("eko", question, k=6)
    if not found:
        return None
    named = _offer_named(set(tokens(question)), question)
    if named:
        label = {"sbi": "SBI", "esaf": "ESAF", "hdfc": "HDFC"}[named]
        same = [f for f in found if label in f[1]["title"]]
        if same and same[0][0] >= found[0][0] - 3.0:
            return same[0]
    return found[0]


def card_text(section: dict) -> str:
    text = section["text"]
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT].rsplit(" ", 1)[0] + "…"
    return f"**{section['title']}**\n{text}"


def source_label(section: dict) -> str:
    return section["source"].replace("Source: ", "").replace("Screen: ", "Screen: ")[:240]


# --- Claude's prompt ---------------------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_NUMBER = re.compile(r"\+?\d[\d\s-]{7,}\d")


def prompt_lines(kind: str, question: str, k: int = 4, limit: int = 3_000, min_score: float = 0.0) -> List[str]:
    """The pack's sections closest to the question (scoring at least min_score), as facts for Claude:
    no email or phone number."""
    out, used = [], 0
    for score_, sec in best(kind, question, k=k):
        if score_ < min_score:
            continue
        line = f"[{kind}] {sec['title']}: {' '.join(sec['text'].split())} ({source_label(sec)})"
        line = _NUMBER.sub("[number]", _EMAIL.sub("[email]", line))[:900]
        if used + len(line) > limit:
            break
        out.append(line)
        used += len(line)
    return out


# --- DISHA about herself (knowledge/disha-self.md, 2 Jan 2027) -------------------------------------
# "what can you do", "tum kya kya kar sakti ho", "aap kaun ho", "hello", "kaisi ho", "who made you": the scorer
# above drops stop words ("what", "can", "you", "do", "kya", "kaun" are all dropped), so these are matched as whole
# phrases in the normalised question. A section answers only when the question is small talk and nothing more:
# "hello, how many leads today" still goes to today's numbers.

# Words that carry no subject of their own in small talk ("tum kya kya kar sakti ho": "tum", "ho").
FILLER = {"tum", "tu", "aap", "ap", "ho", "hai", "hain", "h", "hoon", "ji", "yaar", "yar", "bhai", "dear", "disha", "please",
          "pls", "plz", "batao", "bataiye", "btao", "mujhe", "muje", "mujhko", "kya", "kaise", "toh", "to", "bhi", "na", "naa",
          "re", "ok", "okay", "acha", "achha", "accha", "so", "the", "a", "an", "do", "can", "could", "would", "will",
          "what", "who", "are", "is", "am", "i", "me", "my", "you", "your", "u", "r", "and", "aur", "sab", "all", "tell",
          "about", "yourself", "apne", "apna", "baare", "bare", "mein", "me", "main", "mai", "ke", "ki", "ka", "ko", "ne",
          "kar", "karti", "karte", "sakti", "sakte", "sakta", "chahiye", "there", "now", "abhi", "aaj", "today", "madam",
          "didi", "oh", "hmm", "hey", "hi", "hello", "namaste", "ab", "kuch", "something", "thoda", "zara",
          "\u0924\u0941\u092e", "\u0906\u092a", "\u0939\u094b", "\u0939\u0948", "\u0939\u0948\u0902",
          "\u091c\u0940", "\u0915\u094d\u092f\u093e", "\u092e\u0941\u091d\u0947", "\u092c\u0924\u093e\u0913",
          "\u092c\u0924\u093e\u0907\u090f", "\u0926\u093f\u0936\u093e", "\u0914\u0930", "\u092d\u0940",
          "\u0905\u092a\u0928\u0947", "\u092c\u093e\u0930\u0947", "\u092e\u0947\u0902", "\u0915\u0947",
          "\u0915\u0940", "\u0915\u093e", "\u0915\u0930", "\u0915\u0930\u0924\u0940", "\u0938\u0915\u0924\u0940",
          "\u0906\u091c", "\u0905\u092d\u0940", "\u0915\u0941\u091b", "\u092f\u093e\u0930"}
_NOT_WORD = re.compile(r"[^a-z0-9\u0900-\u097f\s]")
_EDGE = "a-z0-9\u0900-\u097f"


def norm(text: str) -> str:
    """Lower case, NFC, punctuation and hyphens as spaces ("क्या-क्या" is "क्या क्या"), one space between words."""
    text = unicodedata.normalize("NFC", text or "").lower().replace("\u2019", "'").replace("'", "")
    text = _REPEAT.sub(r"\1", text)   # "hellooo", "hiiii", "okkk" (2 Jan 2027)
    return " ".join(_SHORT.get(w, w) for w in _NOT_WORD.sub(" ", text).split())


# Chat shorthand, read as the words (2 Jan 2027: "who built u", "what can u do" found nothing).
_SHORT = {"u": "you", "r": "are", "ur": "your", "wat": "what", "wht": "what", "whats": "what is", "plz": "please",
          "pls": "please", "thx": "thanks", "thnx": "thanks", "ty": "thanks", "gn": "good night", "hlo": "hello",
          "helo": "hello", "hellow": "hello", "hii": "hi", "hy": "hi"}
_REPEAT = re.compile(r"([a-z])\1{2,}")


def phrase_in(phrase: str, normalised_question: str) -> bool:
    """A whole key (one word or several) found in the normalised question, on word edges."""
    p = norm(phrase)
    return bool(p) and re.search(rf"(?<![{_EDGE}]){re.escape(p)}(?![{_EDGE}])", normalised_question) is not None


def phrase_score(section: dict, question: str) -> Tuple[float, set]:
    """How strongly the section's keys are found whole in the question: each key found scores 3 plus 1 a word
    (so "kya kya kar sakti" beats "madad"), and the question's words those keys cover."""
    q = norm(question)
    score_, covered = 0.0, set()
    for k in section.get("keys") or []:
        if phrase_in(k, q):
            words_ = norm(k).split()
            score_ = max(score_, 3.0 + len(words_)) + (0.1 if score_ else 0.0)
            covered |= set(words_)
    return score_, covered


def self_answer(question: str) -> Optional[dict]:
    """The section of DISHA about herself that answers a small-talk question, or None. It answers only when,
    beside the words its keys cover and small-talk fillers, at most one word is left, and that word is not one
    of the app's or the offers' (so "hello, kitne leads aaye" is left to the live numbers)."""
    words_ = norm(question).split()
    if not words_ or len(words_) > 12:
        return None
    best_sec, best_score = None, 0.0
    for sec in sections("self"):
        if not sec.get("instant"):
            continue
        s, covered = phrase_score(sec, question)
        if s <= best_score:
            continue
        left = [w for w in words_ if w not in covered and w not in FILLER]
        if len(left) > 1 or any(_tok(w) in DISHA_WORDS | OFFER | TOPIC or w in DISHA_WORDS | OFFER | TOPIC for w in left):
            continue
        best_sec, best_score = sec, s
    return best_sec


def self_text(section: dict, lang: str) -> str:
    """The section's answer in the asker's language: "hi" Hindi, "hinglish" Hinglish (else Hindi), "en" English."""
    if lang == "hi":
        return section.get("text_hi") or section["text"]
    if lang == "hinglish":
        return section.get("text_hl") or section.get("text_hi") or section["text"]
    return section["text"]
