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
         "app": "knowledge/disha-app.md"}   # the everyday how-tos (30 Dec 2026)
MAX_TEXT = 1_400
STRONG = 3.0        # the least score that answers instantly (one key word of a section)

_KEYS = re.compile(r"<!--\s*keys:\s*(.*?)\s*-->", re.S)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9.,+-]*[a-z0-9]|[a-z0-9]|[\u0900-\u097f]+")
_STOP = {"a", "an", "the", "is", "are", "of", "for", "to", "in", "on", "and", "or", "do", "does", "i", "me", "my", "we",
         "you", "your", "it", "this", "that", "with", "what", "how", "can", "kya", "hai", "hain", "ka", "ki", "ke", "ko",
         "se", "me", "mein", "kaise", "kare", "karu", "karun", "kar", "be", "about", "tell", "please", "batao", "bataiye",
         "hota", "hoti", "hote", "there", "any", "need", "needed", "which", "who", "kaun", "kon", "kab", "when", "where"}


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
               "सेवाएं": "service", "सेवाएँ": "service", "संपर्क": "contact", "खर्च": "kharcha", "क्या": "kya", "है": "hai"}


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
        body = _KEYS.sub("", body).strip()
        lines = body.splitlines()
        source = ""
        for i, line in enumerate(lines):
            if line.startswith(("Source:", "Screen:")):
                source = " ".join(l.strip() for l in lines[i:])
                lines = lines[:i]
                break
        out.append({"title": title.strip(), "keys": keys, "text": "\n".join(lines).strip(), "source": source})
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
         "kitna", "kitni", "difference", "farak", "fark", "compare", "offer", "work", "kaam", "start", "kyc", "proof"}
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
    if _disha_hits(q, text):
        return False
    if "eko" in q or "kiosk.eko.in" in text or "\u090f\u0915\u094b" in text:
        return True
    offer = bool(q & OFFER) or any(p in text for p in OFFER_PHRASES)
    return offer and bool(q & TOPIC)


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
