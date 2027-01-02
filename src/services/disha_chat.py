"""
Chat with DISHA (23 Dec 2026): the chat button on every screen. Anyone signed in asks about the
project in Hinglish, Hindi or English (what a feature does and where it is, how many tables,
agents and workers there are, which table holds what, what each agent does) and an admin can
turn an agent on or off from it.

Three tiers, fastest first:

1. The project index (disha_chat_index), read from the code itself.
2. Instant answers with no model at all: the question's intent (counts, lists, "which table",
   "what does X do", "where is X", "band karo"/"chalu karo") and a fuzzy search over the index.
   A few milliseconds; most questions end here.
3. Claude CLI for the rest. Claude cannot run inside the container: the question is queued
   (models.chat.ChatQuestion) with a compact prompt (the question with emails and numbers taken
   out, and only the 8 most relevant index entries, at most about 3,000 tokens), and the host
   bridge (scripts/run_chat_bridge.sh, Mansi's own Claude login) picks it up within seconds:
   `python -m src.services.disha_chat pending` / `... ingest <id>`. DISHA's Claude budget
   (claude_budget) and this chat's own daily cap (CHAT_CLAUDE_MAX_PER_DAY) apply; a repeated
   question is answered from the cache at no cost. Switch: "disha_chat_claude".

Nothing is done from the chat without a person confirming it, and in v1 the only change it can
make is an agent switch or a context source (agent_controls), by an admin, exactly as on Agent
quality → Controls. Everything else that writes (campaigns, templates, deletions...) is answered
with a link to the screen that does it. Claude only answers or proposes such a switch; the app
checks the proposal and shows it as a confirm card.
"""
import hashlib
import json
import logging
import os
import re
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.services import disha_chat_index as dci
from src.services import disha_chat_kb as kb
from src.services import disha_chat_live as dcl
from src.services import disha_chat_rank as rank

logger = logging.getLogger(__name__)

AGENT = "disha_chat_claude"
BUDGET_KIND = "chat"
BRIDGE_KEY = "disha_chat_bridge"
CACHE_KEY = "disha_chat_cache"
WEAK_KEY = "disha_chat_weak"   # the questions the instant answers could not settle (2 Jan 2027)
WEAK_MAX = 200
MAX_PREVIOUS = 600
CACHE_MAX = 300
BRIDGE_ALIVE = timedelta(minutes=2)
HEARTBEAT_EVERY = timedelta(seconds=20)
ASK_TIMEOUT = timedelta(minutes=3)
KEEP_DONE = timedelta(minutes=15)
PER_RUN = 2
TOP_K = 12   # 8 until 30 Dec 2026: a paraphrased question missed the entry it needed
MAX_CONTEXT_CHARS = 11_500   # the facts, about 2,900 tokens: with the rules the prompt stays under 3,500 tokens
MAX_QUESTION = 500
MAX_ANSWER = 1_500
WAITING_PER_USER = 3


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def claude_cap() -> int:
    return _int_env("CHAT_CLAUDE_MAX_PER_DAY", 20)


def claude_configured() -> bool:
    return (os.environ.get("CHAT_CLAUDE_ENABLED") or "1").strip().lower() not in ("0", "false", "no", "off")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: Optional[datetime]) -> Optional[datetime]:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# --- Words --------------------------------------------------------------------------------

_DEV = {
    "कितने": "kitne", "कितनी": "kitni", "कितना": "kitna", "एजेंट": "agent", "एजेंट्स": "agents", "टेबल": "table",
    "टेबल्स": "tables", "तालिका": "table", "तालिकाएं": "tables", "वर्कर": "worker", "वर्कर्स": "workers",
    "चालू": "chalu", "बंद": "band", "करो": "karo", "कर": "kar", "दो": "do", "कहाँ": "kahan", "कहां": "kahan",
    "कौन": "kaun", "कौनसी": "kaunsi", "कौनसा": "kaunsa", "कौन-सी": "kaunsi", "क्या": "kya", "है": "hai",
    "हैं": "hain", "में": "mein", "दिखाओ": "dikhao", "लीड": "lead", "लीड्स": "leads", "खोलो": "kholo",
    "फंक्शन": "function", "फीचर": "feature", "करता": "karta", "करती": "karti", "सारे": "sare", "सब": "sab",
    "डेटा": "data", "कुल": "total", "टैब": "tab", "स्क्रीन": "screen", "रूट": "route", "फाइल": "file",
}
# Voice (24 Dec 2026): Chrome's hi-IN speech recognition writes the English words people say in
# Devanagari ("टेम्पलेट राइटर बंद करो", "इनबॉक्स खोलो"). Each is mapped to the word the rules and
# the agent names use. Keys are written without the nukta (़): words() takes it out before looking.
_DEV.update({
    # Asking, showing, doing
    "कितनें": "kitne", "कौनसे": "kaunse", "कौन-से": "kaunse", "कहा": "kaha", "किधर": "kidhar", "किस": "kis",
    "किसमें": "kisme", "दिखा": "dikha", "दिखाइए": "dikhao", "दिखाइये": "dikhao", "दिखाना": "dikhao", "बताओ": "batao",
    "बताइए": "batao", "बताइये": "batao", "बता": "bata", "खोल": "khol", "खोलिए": "kholo", "खोलिये": "kholo",
    "ओपन": "open", "लिस्ट": "list", "सारी": "sari", "सभी": "sab", "करें": "karo", "करे": "kare", "कीजिए": "karo",
    "कीजिये": "karo", "करिए": "karo", "करिये": "karo", "करना": "karo", "दीजिए": "do", "दें": "do",
    "स्विच": "switch", "ऑफ": "off", "आफ": "off", "ऑन": "on", "डिसेबल": "disable", "इनेबल": "enable",
    "एनेबल": "enable", "स्टॉप": "stop", "स्टार्ट": "start", "रोको": "roko", "रोक": "rok", "रोकें": "roko",
    "शुरू": "shuru", "हटाओ": "hatao", "चलाओ": "chalao", "चला": "chala", "बन्द": "band", "चालु": "chalu",
    "भेजो": "bhejo", "भेजें": "bhejein", "बनाओ": "banao", "डिलीट": "delete", "मदद": "madad", "हेल्प": "help",
    "नमस्ते": "namaste", "हेलो": "hello", "हाय": "hi", "करता": "karta", "करते": "karte", "काम": "kaam",
    "मतलब": "matlab", "समझाओ": "samjhao",
    # Things in the project
    "एजेंट्स": "agents", "एजेन्ट": "agent", "एजेन्ट्स": "agents", "एजंट": "agent", "वर्कर्स": "workers",
    "टेबल्स": "tables", "टेबलें": "tables", "टेबलों": "tables", "तालिकाओं": "tables", "डेटाबेस": "database",
    "डीबी": "db", "मॉड्यूल": "module", "मॉड्यूल्स": "modules", "फाइलें": "files", "फाइल्स": "files",
    "फंक्शन्स": "functions", "फ़ंक्शन": "function", "रूट्स": "routes", "एपीआई": "api", "कॉम्पोनेंट": "component",
    "कॉम्पोनेंट्स": "components", "टैब्स": "tabs", "पेज": "page", "पैरेंट": "parent", "लीड्स": "leads",
    # Agent and screen names
    "टेम्पलेट": "template", "टेंपलेट": "template", "टेम्प्लेट": "template", "टेम्पलेट्स": "templates",
    "टेंपलेट्स": "templates", "राइटर": "writer", "रायटर": "writer", "रिप्लाई": "reply", "रीडर": "reader",
    "रिडर": "reader", "सजेस्टर": "suggester", "इनबॉक्स": "inbox", "इनबाक्स": "inbox", "इनबोक्स": "inbox",
    "बॉट": "bot", "बोट": "bot", "रिमाइंडर": "reminder", "रिमाइन्डर": "reminder", "एफएक्यू": "faq",
    "आंसर": "answer", "आन्सर": "answer", "कैंपेन": "campaign", "कैम्पेन": "campaign", "कैंपेन्स": "campaigns",
    "सेंडर": "sender", "सेन्डर": "sender", "सेंडिंग": "sending", "फॉलो": "follow", "फालो": "follow",
    "अप": "up", "प्लानर": "planner", "प्लान": "plan", "ग्रोथ": "growth", "कोच": "coach", "क्लॉड": "claude",
    "क्लाउड": "claude", "ऑटो": "auto", "ग्रीटर": "greeter", "वीडियो": "video", "इन्वेस्टमेंट": "investment",
    "डिजीलॉकर": "digilocker", "डिजिलॉकर": "digilocker", "डिजीलाकर": "digilocker", "आधार": "aadhaar",
    "पैन": "pan", "ड्राइविंग": "driving", "लाइसेंस": "licence", "डॉक्यूमेंट": "document",
    "डॉक्यूमेंट्स": "documents", "डाक्यूमेंट": "document", "दस्तावेज": "document", "चैट": "chat",
    "मैसेज": "message", "मैसेजेस": "messages", "शीट": "sheet", "बिजनेस": "business", "डैशबोर्ड": "dashboard",
    "एप्लीकेशन": "application", "एप्लिकेशन": "application", "एप्लीकेशंस": "applications",
    "एप्लीकेशन्स": "applications", "डिस्पोजिशन": "disposition", "डिस्पोजीशन": "disposition",
    "डिस्पोजिशन्स": "dispositions", "इनसाइट्स": "insights", "हिस्ट्री": "history", "कॉन्फिगरेशन": "configuration",
    "जॉब्स": "jobs", "पार्टनर": "partner", "पार्टनर्स": "partners", "अप्रूवल्स": "approvals", "स्टूडियो": "studio",
    "क्वालिटी": "quality", "कंट्रोल्स": "controls", "व्हाट्सएप": "whatsapp", "वॉट्सऐप": "whatsapp",
    "व्हाट्सऐप": "whatsapp", "सीएसपी": "csp", "डीसी": "dc",
})
# Everyday "can I / how do I" words (30 Dec 2026): "क्या मैं दिशा का नाम चेंज कर सकती हूं" found nothing.
_DEV.update({
    "मैं": "main", "मै": "main", "हम": "hum", "दिशा": "disha", "नाम": "naam", "चेंज": "change", "चेन्ज": "change",
    "बदल": "badal", "बदलना": "badalna", "बदलें": "badle", "बदले": "badle", "बदलूं": "badlu", "बदलूँ": "badlu",
    "बदलो": "badlo", "रीनेम": "rename", "एडिट": "edit", "सकती": "sakti", "सकता": "sakta", "सकते": "sakte",
    "हूं": "hoon", "हूँ": "hoon", "सेटिंग": "setting", "सेटिंग्स": "settings", "सेटिंग्ज": "settings", "लोगो": "logo",
    "रंग": "rang", "थीम": "theme", "ब्रांड": "brand", "अपलोड": "upload", "एक्सेल": "excel", "रिजल्ट": "result",
    "रिजल्ट्स": "results", "नतीजे": "natije", "नतीजा": "natija", "परिणाम": "parinam", "रिपोर्ट": "report",
    "कैसे": "kaise", "क्यों": "kyun", "क्यूं": "kyun", "देखूं": "dekhu", "देखूँ": "dekhu", "देखें": "dekhe",
    "देखना": "dekhna", "देख": "dekh", "टीम": "team", "जोड": "jod", "जोडूं": "jodu", "जोडूँ": "jodu", "जोडना": "jodna",
    "जोडें": "jodo", "पासवर्ड": "password", "भाषा": "bhasha", "फ्लो": "flow", "बिल्डर": "builder", "नंबर": "number",
    "कनेक्ट": "connect", "टूर": "tour", "सीखूं": "seekhu", "गलती": "galti", "एरर": "error", "फेल": "fail",
})
_DEV.update({k: v for k, v in dcl.DEV.items() if k not in _DEV})   # live questions (25 Dec 2026)
_NUKTA = "\u093c"


def _plain(text: str) -> str:
    """Devanagari as voice and keyboards both write it: one Unicode form, no nukta (फ़ = फ)."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text or "").replace(_NUKTA, ""))


_DEV = {_plain(k): v for k, v in _DEV.items()}
_STEM_KEEP = {"status", "this", "has", "was", "is", "bus", "ads", "gps", "sms", "pas", "yes", "process", "access",
              "address", "class", "less", "news", "analysis", "pass", "business", "kiosk"}

COUNT = {"kitne", "kitni", "kitna", "kitney", "count", "total", "number", "how", "many"}
TABLE = {"table", "tables", "tabel", "db", "database"}
AGENT_W = {"agent", "agents", "agnet", "ejent"}
WORKER = {"worker", "workers", "workr"}
ROUTE = {"route", "routes", "api", "apis", "endpoint", "endpoints"}
MODULE = {"module", "modules"}
TAB = {"tab", "tabs", "screen", "screens", "page", "pages", "view", "views"}
FILE = {"file", "files"}
FUNC = {"function", "functions", "func", "fn"}
COMPONENT = {"component", "components"}
OFF = {"band", "bandh", "off", "disable", "stop", "rok", "roko", "deactivate", "pause", "hatao", "bnd"}
ON = {"chalu", "chaalu", "on", "enable", "start", "shuru", "activate", "resume", "chala", "chalao"}
IMPERATIVE = {"karo", "kardo", "krdo", "kro", "kar", "kr", "do", "please", "plz", "turn", "switch", "kijiye", "kariye",
              "karein", "kare", "enable", "disable", "stop", "start", "activate", "deactivate", "rok", "roko", "pause",
              "resume", "hatao", "chalao", "chala", "shuru"}
WHERE = {"kahan", "kaha", "kahaan", "where", "kidhar", "location"}
WHICH = {"kaunsi", "konsi", "kaunsa", "konsa", "kaun", "kon", "which", "what", "kis", "kisme", "kismein"}
SHOW = {"dikhao", "dikha", "show", "list", "batao", "bata", "sab", "sare", "saare", "all", "display"}
OPEN = {"kholo", "khol", "open", "jao", "chalo", "go", "navigate", "le"}
HELP = {"help", "hi", "hello", "hey", "namaste", "madad"}
STATUS = {"status", "state", "chal", "raha", "rahi", "running", "active", "onn"}
EXPLAIN = {"karta", "karti", "karte", "does", "explain", "samjhao", "purpose", "kaam", "matlab", "about", "describe"}
STOP = {"hai", "hain", "h", "hh", "he", "mein", "me", "mai", "ka", "ki", "ke", "ko", "kya", "the", "a", "an", "is", "are",
        "of", "in", "on", "to", "for", "and", "or", "do", "does", "data", "project", "disha", "autogmap", "me", "my",
        "hota", "hoti", "se", "par", "pe", "bhi", "aur", "ye", "yeh", "wo", "woh", "it", "this", "that", "which",
        "what", "where", "how", "many", "please", "plz", "pls", "kar", "kr", "karo", "kro", "ho", "hua", "hue", "rakha",
        "rakhi", "stored", "store", "kept", "saved", "save", "milta", "milti", "find", "can", "i", "we", "our", "us",
        "jaata", "jati", "jata", "hote", "with", "from", "by", "be", "been", "there", "here", "rehta", "rehti", "rahta",
        "hold", "holds", "contain", "contains", "keep", "keeps", "wala", "wali", "wale", "kis", "kisme", "kismein",
        "tell", "about", "batao", "bata", "dikhao", "dikha", "show", "list", "all", "sab", "sare", "saare", "kaam",
        "karta", "karti", "karte", "explain", "samjhao", "kaun", "kon", "kaunsi", "konsi", "kaunsa", "konsa", "kahan",
        "kaha", "kahaan", "kidhar", "matlab", "purpose", "describe"}
GENERIC = {"agent", "bot", "the", "to", "fetch", "digilocker", "helper", "claude", "with", "disha", "chat"}
# A few of the team's own words for what the tables and screens call otherwise.
SYNONYMS = {
    "lead": ["application", "qualified", "journey"], "dukaan": ["business"], "dukan": ["business"],
    "shop": ["business"], "shops": ["business"], "message": ["whatsapp"], "chat": ["conversation", "inbox"],
    "user": ["users"], "login": ["user", "auth"], "template": ["templates"], "campaign": ["campaigns"],
    "scraping": ["discovery", "autopilot"], "scrape": ["discovery"], "scraper": ["discovery"],
    "document": ["documents", "onboarding"], "doc": ["document"], "reminder": ["nudge"], "nudge": ["reminder"],
    "call": ["calls", "recording"], "poster": ["studio", "image"], "branch": ["sbi"], "audit": ["audit"],
    "setting": ["app_settings", "setting"], "goal": ["growth", "goal"], "click": ["click", "link"],
}
MASK_WORDS = {"mask", "masking", "masked", "hide", "blur", "chhupao", "chupao", "chhupana", "chupana", "dhako"}
# Filing a chat photo or PDF as a document (the Inbox's "File as…"): "save it as their Aadhaar" is not the agent.
FILE_WORDS = {"file", "save", "attach", "store", "mark"}
# Things that change data and are done on their own screens, not from the chat (v1).
WRITE_HOWTO: List[Tuple[set, set, str, Dict[str, str]]] = [
    ({"campaign", "campaigns"}, {"send", "bhejo", "bhej", "bhejein", "bheje", "bhejna", "bhejte", "launch", "chalao", "create", "banao", "new", "start", "shuru", "naya", "banaye", "bheju", "bhejun", "bhejoon", "bhejen", "chalau", "chalaun", "chalayein", "chalana"}, "whatsapp-campaign",
     {"en": "Campaigns are launched on WhatsApp Campaign: pick the template and audience, preview, then Launch. Large ones wait for a second person's approval.",
      "hinglish": "Campaign WhatsApp Campaign tab se bhejte hain: template aur audience chuno, preview dekho, phir Launch. Bade campaign ko doosre vyakti ki approval chahiye.",
      "hi": "कैंपेन WhatsApp Campaign टैब से भेजे जाते हैं: टेम्पलेट और ऑडियंस चुनें, प्रीव्यू देखें, फिर Launch करें।"}),
    ({"template", "templates", "draft", "drafts"}, {"approve", "submit", "reject", "create", "banao", "banaye", "banana", "bana", "likho", "write", "generate", "add", "new", "naya", "nayi"}, "whatsapp-studio",
     {"en": "Template drafts are written, approved and submitted to Meta in Template Studio (approval gate first).",
      "hinglish": "Template drafts Template Studio mein likhe, approve aur Meta ko submit kiye jaate hain (pehle approval gate).",
      "hi": "टेम्पलेट ड्राफ्ट Template Studio में लिखे, approve और Meta को submit किए जाते हैं।"}),
    ({"user", "users", "access", "account", "accounts"}, {"approve", "create", "add", "banao", "remove", "revoke", "delete", "give", "grant", "dena", "dein", "dedo"}, "approvals",
     {"en": "Access requests are approved or revoked by the admin on Access Requests.",
      "hinglish": "Access requests admin Access Requests tab par approve ya revoke karti hain.",
      "hi": "Access requests एडमिन Access Requests टैब पर approve या revoke करते हैं।"}),
    ({"scraping", "discovery", "batch", "scrape", "autopilot"}, {"start", "run", "chalao", "shuru", "stop", "rok", "roko"}, "dashboard",
     {"en": "Scraping is started or stopped from the Dashboard (Discovery runner and Autopilot panel).",
      "hinglish": "Scraping Dashboard se start/stop hoti hai (Discovery runner aur Autopilot panel).",
      "hi": "स्क्रैपिंग Dashboard से शुरू/बंद होती है (Discovery runner और Autopilot panel)।"}),
    ({"faq", "bot"}, {"teach", "sikhao", "add", "jodo"}, "whatsapp-inbox",
     {"en": "Teach the bot an FAQ answer from the Inbox (Teach the bot).",
      "hinglish": "Bot ko FAQ Inbox se sikhate hain (Teach the bot).",
      "hi": "बॉट को FAQ Inbox से सिखाते हैं (Teach the bot)।"}),
    ({"document", "documents", "data", "application", "applications", "chat", "message", "messages"},
     {"delete", "erase", "hatao", "mitao", "remove"}, "agent-quality",
     {"en": "Deleting people's data is done on purpose, by an admin, from Agent quality → Personal data (or Erase in the Inbox). Not from the chat.",
      "hinglish": "Logon ka data delete karna admin Agent quality → Personal data (ya Inbox mein Erase) se karti hain, chat se nahi.",
      "hi": "लोगों का डेटा हटाना एडमिन Agent quality → Personal data (या Inbox में Erase) से करते हैं, चैट से नहीं।"}),
]


def lang_of(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text or ""):
        return "hi"
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    hinglish = {"kitne", "kitni", "kitna", "kaun", "kaunsi", "konsi", "kaunsa", "konsa", "hai", "hain", "karo", "kya",
                "kahan", "kaha", "dikhao", "mein", "batao", "band", "chalu", "kro", "krdo", "kardo", "hh", "hota",
                "kis", "sab", "sare", "wala", "kholo", "bhai", "yaar", "nahi", "haan", "kaise", "kyun", "chahiye"}
    return "hinglish" if words & hinglish else "en"


def L(lang: str, en: str, hinglish: str, hi: Optional[str] = None) -> str:
    if lang == "hi":
        return hi or hinglish
    return hinglish if lang == "hinglish" else en


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and w not in _STEM_KEEP:
        return w[:-1]
    return w


def words(text: str) -> List[str]:
    """The question's words, lower case, Devanagari mapped to the Hinglish the rules use."""
    # NFC, no nukta, and the danda (।, ॥) is a full stop, not part of a word (voice ends with it).
    text = _plain(text)
    raw = re.findall(r"[A-Za-z0-9_]+|[\u0900-\u0963\u0966-\u097F\-]+", text)
    out = []
    for w in raw:
        if w not in _DEV and w.endswith("्स") and w[:-2] in _DEV:   # "एजेंट्स" when only "एजेंट" is known
            w = _DEV[w[:-2]] + "s"
        w = _DEV.get(w, w).lower()
        out.extend(p for p in w.split("_") if p)
    return out


# The question in English for searching (30 Dec 2026): the index and the packs are written in English, so
# "naam badal", "नाम चेंज" and "rename" all have to reach "name" and "change". Words of the sentence itself
# ("main", "sakti", "hoon") are left out, or "main" finds src/main.py.
EN_WORDS: Dict[str, List[str]] = {
    "naam": ["name"], "nam": ["name"], "rename": ["rename", "name", "change"], "badal": ["change"],
    "badalna": ["change"], "badle": ["change"], "badlu": ["change"], "badlo": ["change"], "badalni": ["change"],
    "badalte": ["change"], "badla": ["change"], "change": ["change", "edit"], "edit": ["edit", "change"],
    "kaise": ["how"], "kese": ["how"], "kyun": ["why"], "kyon": ["why"], "kyu": ["why"], "dekh": ["see"],
    "dekhu": ["see"], "dekhe": ["see"], "dekhna": ["see"], "dekhun": ["see"], "natije": ["results"],
    "natija": ["results"], "nateeja": ["results"], "parinam": ["results"], "result": ["results"], "rang": ["colour"],
    "color": ["colour"], "jod": ["add"], "jodo": ["add"], "jodu": ["add"], "jodna": ["add"], "jodun": ["add"],
    "bhasha": ["language"], "upload": ["upload", "sheet"], "excel": ["sheet", "excel"], "logo": ["logo", "branding"],
    "brand": ["brand", "branding"], "theme": ["theme", "branding"], "setting": ["settings"], "settings": ["settings"],
    "team": ["team", "user"], "bhej": ["send"], "bhejo": ["send"], "bhejna": ["send"], "bheju": ["send"],
    "banao": ["create"], "banana": ["create"], "banau": ["create"], "sikhao": ["teach"], "seekhu": ["learn", "tour"],
    "galti": ["error"], "fail": ["failed", "error"], "connect": ["connect", "connection"],
}
SENTENCE = {"main", "mai", "hum", "hoon", "hu", "hun", "sakti", "sakta", "sakte", "sakun", "sakoon", "kya", "can", "i",
            "do", "how", "where", "why", "what", "my", "our", "the", "a", "an", "is", "are", "to", "please", "mujhe",
            "humein", "apna", "apni", "apne", "kaise", "kahan", "kyun", "kab"}


def search_words(question: str) -> List[str]:
    """words() with each word's English beside it, for searching the index and the packs."""
    out: List[str] = []
    for w in words(question):
        for x in ([w] if w not in SENTENCE else []) + EN_WORDS.get(w, []):
            if x not in out and x not in SENTENCE:
                out.append(x)
    return out


def search_text(question: str) -> str:
    """The question with its English search words added, for the knowledge packs' matching."""
    extra = [w for w in search_words(question) if w not in (question or "").lower()]
    return (question or "") + (" " + " ".join(extra) if extra else "")


def ident_tokens(text: str) -> List[str]:
    """An identifier or a phrase as search tokens: snake_case, CamelCase and words, stemmed."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    return [_stem(t) for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 1]


# --- Search over the index ----------------------------------------------------------------

_search_cache: Dict[str, object] = {"version": None}


def _entries(idx: dict) -> List[dict]:
    """Every searchable thing in the index, with its tokens by weight."""
    if _search_cache.get("version") == idx["version"]:
        return _search_cache["entries"]  # type: ignore[return-value]
    tab_by_id = {t["id"]: t for t in idx["tabs"]}
    out: List[dict] = []

    def add(kind, title, name, text, file="", tab="", extra=None):
        out.append({"kind": kind, "title": title, "file": file, "tab": tab, "text": text, **(extra or {}),
                    "n": set(ident_tokens(name)), "t": set(ident_tokens(title)), "x": set(ident_tokens(text))})

    for t in idx["tables"]:
        add("table", t["name"], f"{t['name']} {t['model']}", f"{t['purpose']} columns: {' '.join(t['columns'])}",
            t["file"], extra={"table": t})
    for f in idx["files"]:
        base = f["path"].rsplit("/", 1)[-1][:-3]
        add("file", f["path"], base, f"{f['module']} {f['doc']}", f["path"], extra={"module": f["module"]})
    for fn in idx["functions"]:
        base = fn["file"].rsplit("/", 1)[-1][:-3]
        add("function", f"{base}.{fn['name']}()", fn["name"], fn["doc"], f"{fn['file']}:{fn['line']}")
    for r in idx["routes"]:
        add("route", f"{' '.join(r['methods'])} {r['path']}", r["name"], f"{r['path']} {r['doc']}", r["file"])
    for t in idx["tabs"]:
        add("tab", t["label"], f"{t['id']} {t['label']}", f"{t['section']} {t['view']}", t["view_file"], t["id"])
    for c in idx["components"]:
        tab = (c.get("tabs") or [""])[0]
        where = ", ".join(tab_by_id[x]["label"] for x in c.get("tabs", []) if x in tab_by_id)
        add("component", c["name"], c["name"], f"{c['doc']} {where}", c["file"], tab)
    for d in idx["docs"]:
        add("doc", d["heading"], d["heading"], d["file"], d["file"])
    a = idx["agents"]
    for s in a["switches"]:
        add("agent", s["label"], f"{s['key']} {s['label']}", f"{s['does']} {s['model']}", "src/services/agent_controls.py",
            "agent-quality", {"key": s["key"]})
    for c in a["context"]:
        add("context", c["label"], f"{c['key']} {c['label']}", c["about"], "src/services/agent_controls.py", "agent-quality",
            {"key": c["key"]})
    for w in a["workers"]:
        add("worker", w["key"], f"{w['key']} {w['name']}", "worker of " + " ".join(w["parents"]),
            "src/services/template_workers.py")
    vocab: Dict[str, List[int]] = {}
    for i, e in enumerate(out):
        for tok in e["n"] | e["t"] | e["x"]:
            vocab.setdefault(tok, []).append(i)
    _search_cache.update(version=idx["version"], entries=out, vocab=vocab)
    return out


def _terms(ws: List[str]) -> List[Tuple[str, float]]:
    """Search terms with weights: the question's own words, then their synonyms (lighter)."""
    out: Dict[str, float] = {}
    for w in ws:
        if w in STOP or w in COUNT or w in TABLE or w in OFF or w in ON or w in IMPERATIVE or w in OPEN or len(w) < 2:
            continue
        s = _stem(w)
        out[s] = max(out.get(s, 0), 1.0)
        for syn in SYNONYMS.get(s, []) + SYNONYMS.get(w, []):
            for t in ident_tokens(syn):
                out.setdefault(t, 0.6)
    return list(out.items())


def search(idx: dict, ws: List[str], kinds: Optional[set] = None, k: int = 8) -> List[Tuple[float, dict]]:
    entries = _entries(idx)
    vocab: Dict[str, List[int]] = _search_cache["vocab"]  # type: ignore[assignment]
    terms = _terms(ws)
    if not terms:
        return []
    scores: Dict[int, float] = {}
    hits: Dict[int, set] = {}
    for term, weight in terms:
        keys = [term] if term in vocab else []
        if len(term) >= 4:
            keys += [v for v in vocab if v != term and len(v) >= 4 and (v.startswith(term) or term.startswith(v))]
        for key in keys:
            exact = key == term
            for i in vocab[key]:
                e = entries[i]
                if kinds and e["kind"] not in kinds:
                    continue
                s = 3.0 if key in e["n"] else 2.0 if key in e["t"] else 1.0
                scores[i] = scores.get(i, 0.0) + s * weight * (1.0 if exact else 0.5)
                hits.setdefault(i, set()).add(term)
    main_terms = [t for t, w in terms if w == 1.0]
    ranked = []
    for i, s in scores.items():
        covered = len(hits[i] & set(main_terms)) / max(1, len(main_terms))
        e = entries[i]
        bonus = {"table": 1.1, "agent": 1.2, "tab": 1.15, "component": 1.05, "file": 1.0, "route": 0.9,
                 "function": 0.85, "doc": 0.8, "context": 1.0, "worker": 1.0}[e["kind"]]
        ranked.append((s * (0.5 + covered) * bonus, e))
    ranked.sort(key=lambda x: -x[0])
    return ranked[:k]


# --- Cards --------------------------------------------------------------------------------

def _card(lang: str, text: str, **kw) -> dict:
    return {"tier": "instant", "lang": lang, "text": text, "table": kw.get("table"), "items": kw.get("items") or [],
            "links": kw.get("links") or [], "sources": kw.get("sources") or [], "action": kw.get("action"),
            "suggestions": kw.get("suggestions") or [], "intent": kw.get("intent", ""),
            # Shapes the chat draws as cards (24 Dec 2026); each is there only for its own intent.
            **{k: kw[k] for k in CARD_FIELDS if kw.get(k) is not None}}


CARD_FIELDS = ("stat", "agents", "groups", "agent", "screen", "live", "rank", "change", "parts")


def _tab_link(idx: dict, tab: str) -> Optional[dict]:
    t = next((t for t in idx["tabs"] if t["id"] == tab), None)
    return {"label": t["label"], "tab": tab, "icon": t.get("icon") or "open_in_new"} if t else None


def may_switch(user) -> Tuple[bool, str]:
    role = getattr(user, "role", None)
    if role == "admin":
        return True, ""
    if role == "demo":
        return False, "The demo account looks at everything and saves nothing, so it cannot switch agents."
    if role == "member":
        return False, "You have view-only access, so agents cannot be switched from your account."
    return False, "Only an admin can switch agents (the same rule as Agent quality → Controls)."


def action_card(db: Session, user, kind: str, key: str, on: bool) -> dict:
    from src.services import agent_controls as ac
    if kind == "agent":
        meta = ac.AGENTS[key]
        current = ac.is_on(db, key)
        change = meta["on"] if on else meta["off"]
    else:
        meta = ac.CONTEXT[key]
        current = ac.context_on(db, key)
        change = (f"The template agents get “{meta['about']}” again" if on
                  else f"The template agents stop getting “{meta['about']}”")
    allowed, why = may_switch(user)
    return {"type": "switch", "kind": kind, "key": key, "label": meta["label"], "current": current, "to": bool(on),
            "change": change, "noop": current == bool(on), "allowed": allowed, "why": why}


def _match_switch(idx: dict, ws: List[str]) -> Tuple[List[Tuple[str, str, float]], bool]:
    """(kind, key, how much of its name the question has) for the agent switches and context
    sources the question names; the second value says whether exactly one is named in full."""
    q = {_stem(w) for w in ws}
    found = []
    for group, rows in (("agent", idx["agents"]["switches"]), ("context", idx["agents"]["context"])):
        for r in rows:
            best = 0.0
            for name in (r["label"], r["key"]):
                sig = [t for t in ident_tokens(name) if t not in GENERIC] or ident_tokens(name)
                if sig:
                    best = max(best, sum(1 for t in sig if t in q) / len(sig))
            if best > 0:
                found.append((group, r["key"], best))
    found.sort(key=lambda x: -x[2])
    full = [f for f in found if f[2] >= 0.999]
    return found, len(full) == 1 or (len(full) > 1 and full[0][2] > full[1][2])


def _label_named(idx: dict, ws: List[str], switches) -> bool:
    """Whether the best-matched switch is named by its whole label ("Reminder Bot", "Template
    Writer"), not only by a word of its key ("documents" is not the Chat Document Reader)."""
    if not switches:
        return False
    kind, key, _ = switches[0]
    meta = next(x for x in idx["agents"]["switches" if kind == "agent" else "context"] if x["key"] == key)
    q = {_stem(w) for w in ws}
    sig = [t for t in ident_tokens(meta["label"]) if t not in GENERIC] or ident_tokens(meta["label"])
    return bool(sig) and all(t in q for t in sig)


def _agent_rows(db: Session, idx: dict) -> List[List]:
    from src.services import agent_controls as ac
    st = {a["key"]: a["enabled"] for a in ac.state(db)["agents"]}
    workers = {p["switch"]: len(p["workers"]) for p in idx["agents"]["parents"] if p["switch"]}
    return [[s["label"], "ON" if st.get(s["key"], s["default"]) else "OFF", workers.get(s["key"], 0), s["does"]]
            for s in idx["agents"]["switches"]]


def _help(lang: str) -> dict:
    return _card(lang, L(lang,
                         "Hi! I'm here to help with DISHA: how to do things, where each screen is, today's numbers, and its code "
                         "(modules, files, every table, API route, agent and worker). Ask me anything, in English, Hinglish or हिंदी. "
                         "An admin can switch agents on or off from here.",
                         "Mujhe DISHA ka poora code pata hai: modules, files, functions, har table, API route, agent aur worker. "
                         "Poochho kitne hain, kaunsi table mein kya hai, kya karta hai aur kahan hai. Admin yahin se agent on/off kar sakti hain.",
                         "मुझे DISHA का पूरा कोड पता है: मॉड्यूल, फ़ाइलें, फ़ंक्शन, हर टेबल, API रूट, एजेंट और वर्कर। पूछिए कितने हैं, कौन-सी टेबल में क्या है, क्या करता है और कहाँ है।"),
                 suggestions=SUGGESTIONS, intent="help")


SUGGESTIONS = ["Kitne agents hain?", "Leads kaunsi table mein hain?", "Template Writer band karo", "Worker agents dikhao",
               "Kitni tables hain DB mein?", "Growth plan kahan hai?"]


def _count_card(db: Session, idx: dict, lang: str, ws: set) -> Optional[dict]:
    c = idx["counts"]
    if ws & TABLE:
        rows = dci.row_counts(db, [t["name"] for t in idx["tables"]])
        table = {"columns": ["Table", "Model", "Rows", "File"],
                 "rows": [[t["name"], t["model"], _rows_text(rows.get(t["name"])), t["file"]] for t in idx["tables"]]}
        return _card(lang, L(lang, f"The database has **{c['tables']} tables**.",
                             f"DB mein **{c['tables']} tables** hain.", f"डेटाबेस में **{c['tables']} टेबल** हैं।"),
                     table=table, sources=["src/models/"], intent="count_tables",
                     stat={"value": c['tables'], "label": "tables", "icon": "table_chart"})
    if ws & WORKER:
        return _workers_card(idx, lang)
    if ws & AGENT_W:
        return _agents_card(db, idx, lang)
    if ws & ROUTE:
        by = {}
        for r in idx["routes"]:
            by[r["file"]] = by.get(r["file"], 0) + 1
        table = {"columns": ["Router file", "Routes"], "rows": sorted([[f, n] for f, n in by.items()], key=lambda r: -r[1])}
        return _card(lang, L(lang, f"The API has **{c['routes']} routes** in {len(by)} files.",
                             f"API mein **{c['routes']} routes** hain, {len(by)} files mein.",
                             f"API में **{c['routes']} रूट** हैं, {len(by)} फ़ाइलों में।"),
                     table=table, sources=["src/main.py"], intent="count_routes",
                     stat={"value": c['routes'], "label": "API routes", "icon": "api"})
    if ws & MODULE:
        table = {"columns": ["Module", "Files"], "rows": [[m["name"], len(m["files"])] for m in idx["modules"]]}
        return _card(lang, L(lang, f"The code is cut into **{c['modules']} modules**.", f"Code **{c['modules']} modules** mein bata hai.",
                             f"कोड **{c['modules']} मॉड्यूल** में बँटा है।"),
                     table=table, sources=["src/architecture/modules.py", "ARCHITECTURE.md"], intent="count_modules",
                     stat={"value": c['modules'], "label": "modules", "icon": "view_module"})
    if ws & TAB:
        table = {"columns": ["Tab", "Screen", "Section"], "rows": [[t["label"], t["view"], t["section"]] for t in idx["tabs"]]}
        return _card(lang, L(lang, f"The website has **{c['tabs']} tabs**.", f"Website mein **{c['tabs']} tabs** hain.",
                             f"वेबसाइट में **{c['tabs']} टैब** हैं।"),
                     table=table, links=[_tab_link(idx, t["id"]) for t in idx["tabs"][:6]], sources=["frontend/src/App.tsx"],
                     intent="count_tabs",
                     stat={"value": c['tabs'], "label": "tabs", "icon": "tab"})
    if ws & FUNC:
        return _card(lang, L(lang, f"There are **{c['functions']} public functions** in {c['files']} Python files.",
                             f"**{c['functions']} public functions** hain, {c['files']} Python files mein.",
                             f"{c['files']} Python फ़ाइलों में **{c['functions']} पब्लिक फ़ंक्शन** हैं।"),
                     sources=["src/"], intent="count_functions",
                     stat={"value": c['functions'], "label": "functions", "icon": "function"})
    if ws & FILE:
        return _card(lang, L(lang, f"There are **{c['files']} Python files** under src/ and {c['components']} website components.",
                             f"src/ mein **{c['files']} Python files** hain aur {c['components']} website components.",
                             f"src/ में **{c['files']} Python फ़ाइलें** हैं और {c['components']} वेबसाइट कॉम्पोनेंट।"),
                     sources=["src/"], intent="count_files",
                     stat={"value": c['files'], "label": "Python files", "icon": "description"})
    if ws & COMPONENT:
        return _card(lang, L(lang, f"The website has **{c['components']} components**.", f"Website mein **{c['components']} components** hain.",
                             f"वेबसाइट में **{c['components']} कॉम्पोनेंट** हैं।"),
                     sources=["frontend/src/components/"], intent="count_components",
                     stat={"value": c['components'], "label": "components", "icon": "widgets"})
    return None


def _rows_text(r: Optional[dict]) -> str:
    if not r or r.get("rows") is None:
        return "?"
    return ("~" if r.get("approx") else "") + f"{r['rows']:,}"


def _agents_card(db: Session, idx: dict, lang: str, only: Optional[bool] = None) -> dict:
    c = idx["counts"]
    rows = _agent_rows(db, idx)
    on = sum(1 for r in rows if r[1] == "ON")
    agents = [{"key": s["key"], "label": s["label"], "on": r[1] == "ON", "workers": r[2], "does": s["does"],
               "model": s.get("model", "")} for s, r in zip(idx["agents"]["switches"], rows)]
    stat = {"value": c["agents"], "label": "agents", "icon": "smart_toy", "on": on, "off": c["agents"] - on}
    if only is not None:
        pick = [a for a in agents if a["on"] is only]
        state = "ON" if only else "OFF"
        names = ", ".join(a["label"] for a in pick) or "-"
        text = L(lang, f"**{len(pick)} of {c['agents']} agents** are **{state}**: {names}.",
                 f"**{c['agents']} mein se {len(pick)} agents** abhi **{state}** hain: {names}.",
                 f"**{c['agents']} में से {len(pick)} एजेंट** अभी **{state}** हैं: {names}।")
        return _card(lang, text, table={"columns": ["Agent", "State", "Workers", "What it does"],
                                        "rows": [r for r in rows if (r[1] == "ON") is only]},
                     links=[_tab_link(idx, "agent-quality")], sources=["src/services/agent_controls.py"],
                     intent="agents", agents=pick, stat=stat)
    text = L(lang,
             f"DISHA has **{c['agents']} agents** with an on/off switch ({on} on, {c['agents'] - on} off). "
             f"{c['parent_agents']} parent agents run **{c['workers']} worker types**.",
             f"DISHA mein **{c['agents']} agents** hain jinka on/off switch hai ({on} ON, {c['agents'] - on} OFF). "
             f"{c['parent_agents']} parent agents **{c['workers']} worker types** chalate hain.",
             f"DISHA में **{c['agents']} एजेंट** हैं जिनका on/off स्विच है ({on} ON, {c['agents'] - on} OFF)। "
             f"{c['parent_agents']} पैरेंट एजेंट **{c['workers']} वर्कर टाइप** चलाते हैं।")
    return _card(lang, text, table={"columns": ["Agent", "State", "Workers", "What it does"], "rows": rows},
                 links=[_tab_link(idx, "agent-quality")], sources=["src/services/agent_controls.py", "src/services/template_workers.py"],
                 suggestions=["Worker agents dikhao", "Reminder Bot band karo"], intent="agents", agents=agents, stat=stat)


def _workers_card(idx: dict, lang: str, parent: Optional[str] = None) -> dict:
    parents = idx["agents"]["parents"]
    if parent:
        parents = [p for p in parents if p["switch"] == parent or p["key"] == parent]
    rows = []
    for p in parents:
        for w in p["workers"]:
            rows.append([w, p["label"], p["key"]])
    n = len({r[0] for r in rows})
    groups = [{"key": p["key"], "label": p["label"], "switch": p["switch"], "workers": list(p["workers"])}
              for p in parents if p["workers"]]
    text = (L(lang, f"**{parents[0]['label']}** runs **{n} workers**.", f"**{parents[0]['label']}** ke **{n} workers** hain.",
              f"**{parents[0]['label']}** के **{n} वर्कर** हैं।") if parent and parents else
            L(lang, f"There are **{n} worker types**, run by **{len(parents)} parent agents** through typed contracts (template_workers.execute checks who may run which).",
              f"**{n} worker types** hain, jinhe **{len(parents)} parent agents** chalate hain (template_workers.execute check karta hai kaun kise chala sakta hai).",
              f"**{n} वर्कर टाइप** हैं, जिन्हें **{len(parents)} पैरेंट एजेंट** चलाते हैं।"))
    return _card(lang, text, table={"columns": ["Worker", "Parent agent", "Parent key"], "rows": rows},
                 links=[_tab_link(idx, "agent-quality")], sources=["src/services/template_workers.py"], intent="workers",
                 groups=groups, stat={"value": n, "label": "worker types", "icon": "engineering"})


def _agent_card(db: Session, idx: dict, lang: str, key: str, user) -> dict:
    from src.services import agent_controls as ac
    s = next(x for x in idx["agents"]["switches"] if x["key"] == key)
    on = ac.is_on(db, key)
    workers = next((p["workers"] for p in idx["agents"]["parents"] if p["switch"] == key), [])
    state = "ON" if on else "OFF"
    text = L(lang, f"**{s['label']}** is **{state}**. {s['does']}", f"**{s['label']}** abhi **{state}** hai. {s['does']}",
             f"**{s['label']}** अभी **{state}** है। {s['does']}")
    items = [{"title": "Model", "sub": s["model"]}, {"title": "When on", "sub": s["on_means"]},
             {"title": "When off", "sub": s["off_means"]}]
    if workers:
        items.append({"title": "Workers", "sub": ", ".join(workers)})
    return _card(lang, text, items=items, links=[_tab_link(idx, "agent-quality")],
                 sources=["src/services/agent_controls.py"], action=action_card(db, user, "agent", key, not on),
                 intent="agent", agent={"key": key, "label": s["label"], "on": on, "model": s["model"], "does": s["does"],
                                        "on_means": s["on_means"], "off_means": s["off_means"], "workers": list(workers)})


def _tables_card(db: Session, idx: dict, lang: str, ws: List[str]) -> dict:
    found = search(idx, ws, {"table"}, k=5)
    if not found:
        return _count_card(db, idx, lang, TABLE)  # type: ignore[return-value]
    rows = dci.row_counts(db, [e["table"]["name"] for _, e in found])
    top = found[0][1]["table"]
    items = [{"title": e["table"]["name"], "sub": (e["table"]["purpose"] or e["table"]["model"])[:200],
              "file": e["table"]["file"], "meta": f"{_rows_text(rows.get(e['table']['name']))} rows · "
                                                  f"{', '.join(e['table']['columns'][:8])}"} for _, e in found]
    text = L(lang, f"Most likely **{top['name']}** ({top['model']}, {top['file']}). The closest tables:",
             f"Sabse zyada chance **{top['name']}** table ka hai ({top['model']}, {top['file']}). Sabse milti-julti tables:",
             f"सबसे संभावित टेबल **{top['name']}** है ({top['model']}, {top['file']})। मिलती-जुलती टेबलें:")
    return _card(lang, text, items=items, sources=[top["file"]], intent="which_table")


def _results_card(idx: dict, lang: str, found: List[Tuple[float, dict]]) -> dict:
    top = found[0][1]
    items = []
    for _, e in found[:6]:
        items.append({"title": e["title"], "sub": (e["text"] or "")[:180], "file": e["file"], "kind": e["kind"],
                      "tab": e.get("tab") or ""})
    links = []
    for _, e in found[:6]:
        if e.get("tab") and _tab_link(idx, e["tab"]) and e["tab"] not in [l["tab"] for l in links]:
            links.append(_tab_link(idx, e["tab"]))
    where = f" ({top['file']})" if top["file"] and top["file"] != top["title"] else ""
    text = L(lang, f"**{top['title']}**{where}: {(top['text'] or '').strip()[:220]}",
             f"**{top['title']}**{where}: {(top['text'] or '').strip()[:220]}",
             f"**{top['title']}**{where}: {(top['text'] or '').strip()[:220]}")
    return _card(lang, text, items=items, links=links[:3], sources=[e["file"] for _, e in found[:3] if e["file"]],
                 intent="search")


# --- Screens: what each tab is for, so "X kya hai / kahan hai" needs no model ---------------

SCREENS: Dict[str, Tuple[str, str, List[str]]] = {
    # tab id: (English, Hinglish, the team's other words for it)
    "dashboard": ("Live telemetry: today's numbers, scraping (Discovery runner, Autopilot), the goal and the alerts.",
                  "Live telemetry: aaj ke numbers, scraping (Discovery runner, Autopilot), goal aur alerts.", ["home", "telemetry"]),
    "businesses": ("Every business found on Google Maps, with filters, its lead state and export.",
                   "Google Maps se mili har business, filters, lead state aur export ke saath.", ["dukaan", "dukan", "shop", "maps"]),
    "jobs": ("The scraping jobs: what is running, done or failed, and their logs.",
             "Scraping jobs: kya chal raha hai, kya ho gaya ya fail hua, aur unke logs.", ["job", "scraping"]),
    "config": ("Configuration: sources, states and districts, SBI branches and settings.",
               "Configuration: sources, states/districts, SBI branches aur settings.", ["setting", "settings", "sbi", "branch"]),
    "whatsapp-campaign": ("Build and launch a WhatsApp campaign: template, audience, preview, approval.",
                          "WhatsApp campaign banao aur bhejo: template, audience, preview, approval.", ["campaign", "bulk"]),
    "whatsapp-templates": ("The WhatsApp templates Meta approved, with their status and preview.",
                           "Meta se approved WhatsApp templates, status aur preview ke saath.", ["template"]),
    "whatsapp-studio": ("Template Studio: write template drafts with AI, approve them and submit them to Meta.",
                        "Template Studio: AI se template drafts likho, approve karo aur Meta ko submit karo.", ["draft", "poster"]),
    "whatsapp-insights": ("Campaign Insights: how each campaign did through the funnel, and the growth plan.",
                          "Campaign Insights: har campaign funnel mein kaisa chala, aur growth plan.", ["insight", "growth", "plan", "report"]),
    "whatsapp-history": ("Every campaign sent, with its numbers and who sent it.",
                         "Har bheja gaya campaign, uske numbers aur kisne bheja.", ["history", "sent"]),
    "whatsapp-inbox": ("The WhatsApp Inbox: every chat with leads, the bot's replies, handover and dispositions.",
                       "WhatsApp Inbox: leads ke saare chats, bot ke jawab, handover aur dispositions.", ["chat", "chats", "message", "conversation"]),
    "applications": ("Applications: the leads who applied, their documents and where each one stands.",
                     "Applications: jin leads ne apply kiya, unke documents aur har ek kahan hai.", ["lead", "leads", "applicant", "kiosk", "esaf"]),
    "dispositions": ("Dispositions: every chat's outcome by category, who recorded it, and the action items.",
                     "Dispositions: har chat ka outcome category ke hisaab se, kisne record kiya, aur action items.", ["outcome", "disposition"]),
    "agent-quality": ("Agent Quality: every agent's switch, how often people accepted its work, and what it learned.",
                      "Agent Quality: har agent ka switch, logon ne uska kaam kitna accept kiya, aur usne kya seekha.", ["control", "controls", "learning"]),
    "harness": ("Bot Rules: DISHA's platform rules, Eko's standing rules and Eko's own, kept by the bot, reminders and template agents.",
                "Bot Rules: DISHA ke platform rules, Eko ke standing rules aur Eko ke apne, jo bot, reminders aur template agents maante hain.",
                ["rule", "rules", "harness", "quiet", "blocked", "phrase"]),
    "partners": ("Partner organisations and their keys for the leads API.",
                 "Partner organisations aur leads API ke unke keys.", ["partner", "organisation"]),
    "approvals": ("Access requests: who asked to sign in, approved or revoked by the admin.",
                  "Access requests: kisne sign-in maanga, admin approve ya revoke karti hain.", ["access", "approval", "user", "users"]),
    "dc-data": ("District coordinators and the CSPs near each DC.",
                "District coordinators aur har DC ke paas ke CSPs.", ["dc", "csp", "coordinator"]),
}
PRODUCT_MAP_CHARS = 1_600   # the always-on map of the screens in Claude's prompt


def product_map(idx: dict) -> str:
    """Every screen of this app and what it is for, in one line: Claude always knows where things are."""
    parts = []
    for t in idx["tabs"]:
        about = SCREENS.get(t["id"], ("", "", []))[0]
        if about.lower().startswith(t["label"].lower() + ":"):
            about = about.split(": ", 1)[1]
        parts.append(f"{t['label']} ({t['id']}): {about.rstrip('.')}" if about else f"{t['label']} ({t['id']})")
    line = "[screens] " + "; ".join(parts) + "."
    return line if len(line) <= PRODUCT_MAP_CHARS else line[:PRODUCT_MAP_CHARS].rsplit(";", 1)[0] + "."


def _match_screen(idx: dict, ws: List[str]) -> Tuple[Optional[dict], int]:
    """The tab the question names (all of its label's words, or one of its other names), and how
    many words matched."""
    q = {_stem(w) for w in ws}
    best, n = None, 0
    for t in idx["tabs"]:
        label = [x for x in ident_tokens(t["label"]) if x not in {"whatsapp"}] or ident_tokens(t["label"])
        hit = len(label) if label and all(x in q for x in label) else 0
        if not hit and any(_stem(a) in q for a in SCREENS.get(t["id"], ("", "", []))[2]):
            hit = 1
        if hit > n:
            best, n = t, hit
    return best, n


def _screen_card(idx: dict, lang: str, t: dict) -> dict:
    en, hing, _ = SCREENS.get(t["id"], (f"{t['label']} ({t['section']}).", f"{t['label']} ({t['section']}).", []))
    text = L(lang, f"**{t['label']}** ({t['section']} section): {en}", f"**{t['label']}** ({t['section']} section): {hing}")
    return _card(lang, text, links=[_tab_link(idx, t["id"])], sources=[t["view_file"]], intent="screen",
                 screen={"id": t["id"], "label": t["label"], "icon": t.get("icon") or "web", "section": t["section"],
                         "about": L(lang, en, hing), "view": t["view"]})


IDENT = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b[A-Za-z_][A-Za-z0-9_]*(?=\(\))")


def _named(idx: dict, question: str) -> List[Tuple[float, dict]]:
    """Entries named exactly in the question (send_message, qualified_leads, foo()): first."""
    names = {m.group(0).lower() for m in IDENT.finditer(question or "")}
    if not names:
        return []
    out = []
    for e in _entries(idx):
        if e["kind"] == "function" and e["title"].split(".")[-1][:-2].lower() in names:
            out.append((99.0, e))
        elif e["kind"] == "table" and e["title"].lower() in names:
            out.append((99.0, e))
        elif e["kind"] == "file" and e["title"].rsplit("/", 1)[-1][:-3].lower() in names:
            out.append((98.0, e))
    return out[:8]


ME = {"you", "tum", "aap", "tu", "yourself"}
# Words the typo fixer leaves alone: they are words already ("start" is not "stat").
KNOWN = (COUNT | TABLE | AGENT_W | WORKER | ROUTE | MODULE | TAB | FILE | FUNC | COMPONENT | OFF | ON | IMPERATIVE | WHERE |
         WHICH | SHOW | OPEN | HELP | STATUS | EXPLAIN | STOP | dcl.HOW | dcl.WHY | dcl.DEFINE | dcl.NEG |
         {"kaise", "start", "state", "stats", "reply", "chat", "chats", "today", "week", "month", "send", "sent", "doing"})


# --- Tier 2: the instant answer -----------------------------------------------------------

STRONG = 6.0   # a search result this good is an answer; below it, Claude is asked


def eko_card(question: str, lang: str) -> Optional[dict]:
    """An Eko question answered from knowledge/eko-kiosk.md, citing kiosk.eko.in; None when the
    question is not about Eko (or names DISHA's own words)."""
    if not kb.eko_allowed() or not kb.wants_eko(question):
        return None
    found = kb.eko_answer(question)
    if not found or found[0] < kb.STRONG:
        return None
    sec = found[1]
    intro = L(lang, "", "Eko ki website (kiosk.eko.in) ke hisaab se:", "Eko की वेबसाइट (kiosk.eko.in) के अनुसार:")
    text = (intro + "\n" if intro else "") + kb.card_text(sec) + "\n\n_Source: " + kb.source_label(sec) + "_"
    return _card(lang, text, sources=["kiosk.eko.in: " + sec["title"]], intent="eko")


APP_STRONG = 6.0   # two key words of a how-to (knowledge/disha-app.md) answer it instantly


def app_card(question: str, lang: str) -> Optional[dict]:
    """An everyday "can I / how do I / where do I" question answered from knowledge/disha-app.md, warmly,
    with the screen to open; None when no how-to matches well."""
    found = kb.best("app", search_text(question))
    if not found or found[0][0] < APP_STRONG:
        return None
    sec = found[0][1]
    intro = L(lang, "Happy to help!", "Zaroor, batati hoon!", "ज़रूर, बताती हूँ!")
    text = f"{intro}\n{kb.card_text(sec)}"
    links = []
    screen = (sec.get("source") or "").replace("Screen: ", "").strip().rstrip(".").lower()
    tab = next((t for t in dci.get()["tabs"] if t["label"].lower() == screen), None)
    if tab:
        links.append(_tab_link(dci.get(), tab["id"]))
    return _card(lang, text, links=[l for l in links if l], sources=["knowledge/disha-app.md: " + sec["title"]],
                 intent="howto_app")


SMALL_TALK_HINGLISH = {"kaisi", "kaise", "ho", "tum", "tumhe", "tumhara", "aap", "aapka", "aapko", "kisne", "banaya", "sakti",
                       "karti", "naam", "haal", "theek", "matlab", "madad", "namaste", "namaskar", "sunao", "chutkula",
                       "mazak", "alvida", "parichay", "apna"}


def self_card(question: str, lang: str) -> Optional[dict]:
    """ "What can you do", "tum kya kya kar sakti ho", "aap kaun ho", "hello", "kaisi ho", "who made you": DISHA's
    own answer from knowledge/disha-self.md, in the asker's language (2 Jan 2027, the owner: "it can't answer even
    such basic questions"). None when the question is more than small talk."""
    sec = kb.self_answer(question)
    if sec is None:
        return None
    if lang == "en" and set(kb.norm(question).split()) & SMALL_TALK_HINGLISH:
        lang = "hinglish"   # "kaisi ho", "tumhe kisne banaya": Hinglish words lang_of does not know
    opener = sec["title"] in ("What can you do", "Who are you", "Hello")
    return _card(lang, kb.self_text(sec, lang), suggestions=SUGGESTIONS if opener else [],
                 sources=["knowledge/disha-self.md: " + sec["title"]], intent="self")


def instant(db: Session, question: str, user=None, previous: Optional[str] = None) -> Optional[dict]:
    """The answer from the index alone, or None when only Claude could answer it. `previous` is the exchange
    before ("Q: ...\nA: ..."): "I am asking about the amount" after a campaign question is what the campaigns cost."""
    started = time.perf_counter()
    question = kb.voice_fix(question)   # "एक" said for "Eko" (2 Jan 2027)
    card = _lesson(db, question) or _spend_follow_up(db, question, user, previous) or \
        _multi(db, question, user) or _instant(db, question, user)
    if card is not None:
        card["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return card


def _lesson(db: Session, question: str) -> Optional[dict]:
    """A lesson learned from the team's feedback on this same question (services/disha_chat_feedback)."""
    from src.services import disha_chat_feedback as fb
    lang = lang_of(question)
    try:
        item = fb.match(db, question, lang)
    except Exception:
        db.rollback()
        return None
    return fb.lesson_card(item, lang) if item else None


def _spend_follow_up(db: Session, question: str, user, previous: Optional[str]) -> Optional[dict]:
    """"I am asking about the amount" right after a campaign question (2 Jan 2027: answered with the kiosk's
    set-up cost every time): what the WhatsApp campaigns have cost."""
    ws = words(question)
    if not previous or dcl.wants_spend(ws, question) or not dcl.spend_follow_up(ws, previous):
        return None
    return dcl.live_card(db, "whatsapp_spend", dcl.fix(ws, dcl.VOCAB, KNOWN), lang_of(question), user, question)


_SPLIT = re.compile(r"\s+(?:aur|and|also|plus|tatha|\u0914\u0930)\s+|\s*;\s*|\?\s+", re.I)
SINGLE_ONLY = {"help", "self", "clarify", "switch", "switch_noop", "context", "out_of_scope"}


def _multi(db: Session, question: str, user) -> Optional[dict]:
    """Two questions in one ("aaj kitne leads aaye aur kitne templates approved hain", 2 Jan 2027): both answered,
    one after the other. Only when each half has three words or more and each is answered on its own, differently."""
    parts = [p.strip(" ,.?") for p in _SPLIT.split(question or "") if p and p.strip(" ,.?")]
    if len(parts) != 2 or any(len(p.split()) < 3 for p in parts):
        return None
    cards = [_instant(db, p, user) for p in parts]
    if any(c is None or c.get("action") or c.get("intent") in SINGLE_ONLY for c in cards) or \
            cards[0].get("text") == cards[1].get("text"):
        return None
    links, sources = [], []
    for c in cards:
        links += [l for l in c.get("links") or [] if l and l.get("tab") not in [x.get("tab") for x in links]]
        sources += [x for x in c.get("sources") or [] if x not in sources]
    return _card(lang_of(question), cards[0]["text"] + "\n\n" + cards[1]["text"], links=links, sources=sources,
                 intent="multi", parts=[c.get("intent") for c in cards])


def _instant(db: Session, question: str, user) -> Optional[dict]:
    idx = dci.get()
    lang = lang_of(question)
    ws = words(question)
    wset = set(ws)
    card = self_card(question, lang)
    if card is not None:
        return card
    if not ws or (wset <= HELP | STOP | {"what", "can", "you", "do", "kya", "sakti", "sakte", "ho"} and wset & HELP):
        return _help(lang)
    # "who are you", "chat with disha kya hai", "Claude kya hai": the chat itself.
    if (wset & ME and len(ws) <= 6 and not (wset & (AGENT_W | WORKER | TABLE))) or \
            ({"chat", "disha"} <= wset and len(ws) <= 6) or wset <= {"claude", "kya", "hai", "what", "is", "who"} | STOP and "claude" in wset:
        return _help(lang)
    switches, one = _match_switch(idx, ws)
    # 0. The team's everyday questions (25 Dec 2026): a word of the project ("CSP kya hai"), "why"
    #    and "how do I see", and live numbers from the database ("aaj kitne leads aaye").
    lw = dcl.fix(ws, dcl.VOCAB, KNOWN)
    named_agent = _label_named(idx, ws, switches) if switches and one else False
    if named_agent and "aadhaar" in lw and set(lw) & (MASK_WORDS | FILE_WORDS) and \
            not set(lw) & {"agent", "fetch", "digilocker", "switch"}:
        named_agent = False   # "how do I mask / file an Aadhaar" is about the documents, not the Aadhaar Fetch agent
    # "Which template / campaign brought the most leads?" (25 Dec 2026): before the definitions, so
    # "what campaign brought the most leads" is not read as "what is a lead".
    # "WhatsApp campaigns par ab tak kitna amount spend hua" (2 Jan 2027): what the campaigns cost, not how many
    # there were and not the kiosk's set-up cost (money beside kiosk / SBI / ESAF / HDFC stays with the Eko pack).
    if not named_agent and dcl.wants_spend(lw, question):
        card = dcl.live_card(db, "whatsapp_spend", lw, lang, user, question)
        if card:
            return card
    found = None if named_agent else rank.wants_rank(lw, question)
    if found:
        card = rank.rank_card(db, found, lw, lang, user, question)
        if card:
            return card
    # Two offers compared, HDFC, or "zero investment hai kya" (2 Jan 2027): Eko's pack answers these better than
    # the glossary ("SBI vs ESAF" was answered with ESAF's definition, "HDFC kiosk kya hai" with a CSP's).
    if not named_agent and kb.eko_first(question):
        card = eko_card(question, lang)
        if card:
            return card
    found = dcl.wants_define(lw, question)
    if found and not named_agent:
        return dcl.define_card(db, found, lang, user)
    # Eko and its offers, from kiosk.eko.in (30 Dec 2026): knowledge/eko-kiosk.md (disha_chat_kb).
    if not named_agent:
        card = eko_card(question, lang)
        if card:
            return card
    found = dcl.wants_why(lw)
    if found:
        return dcl.why_card(db, found, lang, user)
    found = dcl.wants_see(lw)
    if found and not named_agent:
        return dcl.see_card(db, found, lang, user)
    metric = None if named_agent else dcl.wants_live(lw, question)
    if metric:
        card = dcl.live_card(db, metric, lw, lang, user, question)
        if card:
            return card
    lset = set(lw)
    if lset & (dcl.HOW | {"how"}) and not (lset & (COUNT - {"how"})):
        for objects, verbs, tab, howto in WRITE_HOWTO:
            if lset & objects and lset & verbs:
                return _card(lang, L(lang, howto["en"], howto["hinglish"], howto["hi"]), links=[_tab_link(idx, tab)], intent="howto")
    opening = bool(wset & OPEN or wset & {"dikhao"})
    # A word of a hyphenated name is not an order ("what does the Drop-off Rescuer do").
    sw = {w for i, w in enumerate(ws) if not (i and ws[i - 1] == "-")}
    wants_off, wants_on = bool(sw & OFF), bool(sw & ON - {"on"}) or ("on" in sw and bool(sw & IMPERATIVE))
    if "off" in sw and not (sw & IMPERATIVE - {"do"}):
        wants_off = False   # "is X off?" asks, it does not tell
    asking = bool(wset & {"kya", "is", "status", "state"}) or question.strip().endswith("?")
    imperative = bool(wset & IMPERATIVE)

    # 1. Turn an agent or a context source on or off.
    if switches and (wants_off or wants_on) and (imperative or not asking) and not (wset & COUNT):
        if not one:
            options = [(k, key) for k, key, s in switches[:4]]
            labels = []
            for kind, key in options:
                meta = next(x for x in idx["agents"]["switches" if kind == "agent" else "context"] if x["key"] == key)
                labels.append(meta["label"])
            verb = "band karo" if wants_off else "chalu karo"
            return _card(lang, L(lang, "Which one do you mean?", "Kaunsa wala?", "कौन-सा?"),
                         suggestions=[f"{lab} {verb}" for lab in labels], intent="clarify")
        kind, key, _ = switches[0]
        card = action_card(db, user, kind, key, wants_on and not wants_off)
        if card["noop"]:
            text = L(lang, f"**{card['label']}** is already **{'ON' if card['current'] else 'OFF'}**.",
                     f"**{card['label']}** pehle se **{'ON' if card['current'] else 'OFF'}** hai.",
                     f"**{card['label']}** पहले से **{'ON' if card['current'] else 'OFF'}** है।")
            return _card(lang, text, links=[_tab_link(idx, "agent-quality")], intent="switch_noop")
        text = L(lang, f"Turn **{card['label']}** {'ON' if card['to'] else 'OFF'}? It is {'ON' if card['current'] else 'OFF'} now.",
                 f"**{card['label']}** ko {'ON' if card['to'] else 'OFF'} karein? Abhi {'ON' if card['current'] else 'OFF'} hai.",
                 f"**{card['label']}** को {'ON' if card['to'] else 'OFF'} करें? अभी {'ON' if card['current'] else 'OFF'} है।")
        if not card["allowed"]:
            text += " " + card["why"]
        return _card(lang, text, action=card, sources=["src/services/agent_controls.py"], intent="switch")

    # 2. Something that writes and is done on its own screen.
    for objects, verbs, tab, howto in WRITE_HOWTO:
        if wset & objects and wset & verbs and not (wset & (COUNT - {"how"})):
            return _card(lang, L(lang, howto["en"], howto["hinglish"], howto["hi"]) + " " +
                         L(lang, "(Not done from the chat in v1.)", "(v1 mein chat se nahi hota.)", "(v1 में चैट से नहीं होता।)"),
                         links=[_tab_link(idx, tab)], intent="howto")

    # 3. How many.
    if wset & COUNT or ("how" in wset and "many" in wset):
        card = _count_card(db, idx, lang, wset)
        if card:
            return card

    # 4. Workers (of one parent agent, when one is named).
    if wset & WORKER:
        parent = switches[0][1] if switches and one and switches[0][0] == "agent" else None
        if parent and not any(p["switch"] == parent for p in idx["agents"]["parents"]):
            parent = None
        return _workers_card(idx, lang, parent)

    # 5. A screen named in a "what / where" question ("agent quality kya hai", "dispositions kahan
    #    hain"), unless an agent is named more fully than the screen.
    screen, screen_n = _match_screen(idx, ws)
    if screen and not opening and not (wset & (TABLE | FUNC | ROUTE | FILE | MODULE | COMPONENT)) and not _named(idx, question):
        agent_n = 0
        if switches and one:
            meta = next(x for x in idx["agents"]["switches" if switches[0][0] == "agent" else "context"] if x["key"] == switches[0][1])
            q = {_stem(w) for w in ws}
            agent_n = sum(1 for t in ident_tokens(meta["label"]) if t in q and t not in GENERIC)
        own = [t for t, w in _terms(ws) if w == 1.0 and t not in WHERE | WHICH | EXPLAIN | {"why", "how", "see", "dekh"}]
        if screen_n > agent_n and not (wset & AGENT_W and screen_n < 2) and len(own) <= screen_n + 1:
            return _screen_card(idx, lang, screen)

    # 6. One agent: what it does, whether it is on ("which table stores documents" is about a table).
    if switches and one and switches[0][0] == "agent" and not (wset & TABLE and not _label_named(idx, ws, switches)):
        return _agent_card(db, idx, lang, switches[0][1], user)
    if switches and one and switches[0][0] == "context":
        from src.services import agent_controls as ac
        c = next(x for x in idx["agents"]["context"] if x["key"] == switches[0][1])
        card = action_card(db, user, "context", c["key"], not ac.context_on(db, c["key"]))
        return _card(lang, f"**{c['label']}** ({'ON' if card['current'] else 'OFF'}): {c['about']}.", action=card,
                     links=[_tab_link(idx, "agent-quality")], sources=["src/services/agent_controls.py"], intent="context")

    # 7. All the agents, or only the ones on / off ("kaunse agents band hain").
    if wset & AGENT_W:
        only = False if wset & OFF else True if wset & (ON | {"chal", "running", "active"}) else None
        return _agents_card(db, idx, lang, only)

    # 8. Which table holds what.
    if wset & TABLE and not _named(idx, question):
        subject = [w for w in ws if w not in TABLE and w not in STOP and w not in COUNT]
        return _tables_card(db, idx, lang, subject) if subject else _count_card(db, idx, lang, TABLE)

    # 9. Open a tab.
    if opening:
        tab_hit = search(idx, ws, {"tab"}, k=1)
        if tab_hit and tab_hit[0][0] >= 3:
            t = tab_hit[0][1]
            return _card(lang, L(lang, f"Opening **{t['title']}**.", f"**{t['title']}** khol rahi hoon.", f"**{t['title']}** खोल रही हूँ।"),
                         links=[_tab_link(idx, t["tab"])], sources=[t["file"]], intent="open", )

    # 10. Routes, modules, or anything else in the index; a name written exactly comes first.
    kinds = {"route"} if wset & ROUTE else {"file"} if wset & MODULE else None
    named = _named(idx, question)
    # 9b. The everyday how-tos (30 Dec 2026): "can I rename DISHA", "how do I upload a sheet", after every
    #     rule above and before the code search, unless the question names something in the code.
    if not named and not kinds and not (wset & (TABLE | FUNC | FILE | COMPONENT)):
        card = app_card(question, lang)
        if card:
            return card
    found = named + [f for f in search(idx, ws, kinds, k=8) if all(f[1] is not n[1] for n in named)]
    if found and found[0][0] >= STRONG:
        return _results_card(idx, lang, found)
    return None


# --- Tier 3: Claude -----------------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_NUMBER = re.compile(r"\+?\d[\d\s-]{5,}\d")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")


def redact(text: str, names: List[str] = ()) -> str:
    """No emails, phone or ID numbers and no team member's name ever reach Claude."""
    t = _EMAIL.sub("[email]", text or "")
    t = _PAN.sub("[id]", t)
    t = _NUMBER.sub("[number]", t)
    for n in names:
        for part in (n or "").split():
            if len(part) >= 3:
                t = re.sub(rf"\b{re.escape(part)}\b", "[name]", t, flags=re.IGNORECASE)
    return " ".join(t.split())[:MAX_QUESTION]


def _team_names(db: Session) -> List[str]:
    from src.models import User
    try:
        return [n for (n,) in db.query(User.full_name).all() if n]
    except Exception:
        db.rollback()
        return []


def _entry_line(e: dict) -> str:
    kind = e["kind"]
    if kind == "table":
        t = e["table"]
        line = f"[table] {t['name']} (model {t['model']}, {t['file']}): {t['purpose']} | columns: {', '.join(t['columns'][:25])}"
    else:
        line = f"[{kind}] {e['title']}" + (f" ({e['file']})" if e["file"] and e["file"] != e["title"] else "") + \
               (f": {e['text']}" if e["text"] else "") + (f" | tab: {e['tab']}" if e.get("tab") else "")
        if kind == "agent":
            line += f" | key: {e['key']}"
        if kind == "context":
            line += f" | context key: {e['key']}"
    return " ".join(line.split())[:420]


# How Claude answers (30 Dec 2026, the owner: "such a simple question it was, but even Claude couldn't answer
# this ... fix this for every question type, reply in a warm and pleasant tone"). The old rule, "use ONLY the
# facts; if they do not cover the question, say so in one line", turned every near miss into a cold refusal.
WARM_RULES = (
    "Tone: warm, friendly and helpful, like a kind colleague who knows the app well. A short friendly opener is fine "
    "(no fluff). In Hindi, use आप and stay polite; in Hinglish, use aap.\n"
    "Answer directly. For how-to questions give concrete steps: which screen, which card or button, what to click. "
    "Use the facts below first; the [screens] line says what every screen is for, so when the facts point to a screen, "
    "reason from it. When the answer is no (for example a thing that cannot be changed), say so kindly and say what "
    "they can do instead.\n"
    "Never reply with a bare 'I don't know' or 'this is not in my information'. If you are not sure, say what you do "
    "know, the best screen to look at, and that the team is happy to help.\n"
    "Never invent files, tables, figures, prices or settings. Never write names, phone numbers or emails.\n")


# Who DISHA is, for every Claude answer (2 Jan 2027; knowledge/disha-self.md): never a "growth assistant".
PERSONA = ("You are DISHA, Eko's acquisition assistant (never call yourself a growth assistant): you help the team find "
           "shops and sign them up as SBI Kiosk Operators, ESAF Banking Agents or HDFC Bank Kiosk Operators. You are a woman: "
           "in Hindi and Hinglish always use feminine forms for yourself (मैं बता सकती हूँ, मुझे नहीं मिली, main dekh rahi hoon), "
           "never masculine ones (सकता, पाया, रहा हूँ). When the facts hold Eko's confirmed FAQ answers, answer from them. "
           "Say Eko, never a spelling of the Hindi word for one. A question that is unclear, voice-typed or misspelt: read it "
           "as the nearest question about the app, Eko or its offers, answer that, and say what you understood.\n")


def faq_lines(question: str, k: int = 2, limit: int = 1_600) -> List[str]:
    """The WhatsApp bot's confirmed Eko FAQ answers for this question (eko_knowledge: the same words the bot
    tells applicants), so DISHA knows everything the bot knows (2 Jan 2027: "it hardly has any knowledge")."""
    # The bot's FAQ is written for the SBI Kiosk Operator offer: never for a question about ESAF or HDFC
    # (their cost, documents and steps differ; the eko pack has those).
    named = set(kb.tokens(question))
    if named & {"esaf", "hdfc"} and "sbi" not in named:
        return []
    try:
        from src.services import eko_knowledge as ek
        ids = ek.match(question, limit=k)
    except Exception:
        return []
    out, used = [], 0
    for i in ids:
        f = ek._BY_ID.get(i) or {}
        text = " ".join(((f.get("answer") or {}).get("en") or "").split())
        if not text:
            continue
        line = f"[Eko FAQ, SBI Kiosk Operator offer: {f.get('question') or i}] {text}"
        if used + len(line) > limit:
            break
        out.append(line)
        used += len(line)
    return out


def build_prompt(db: Session, question: str, lang: str, user=None, previous: str = "") -> Tuple[str, int]:
    """The compact prompt for Claude: rules, the top index entries for this question, today's
    counts (numbers only, limited to what this account may see), the earlier exchange when the
    question follows up on it, the question."""
    idx = dci.get()
    ws = words(question)
    # A follow-up ("I am asking about the amount") is searched with the question it follows.
    asked_before = previous.split("\nA:")[0].replace("Q:", "").strip() if previous else ""
    found = search(idx, search_words(f"{question} {asked_before}"), k=TOP_K)
    how = search_text(f"{question} {asked_before}".strip())
    app = kb.best("app", how)
    lines = kb.prompt_lines("app", how, k=3, limit=2_400, min_score=kb.STRONG) + [_entry_line(e) for _, e in found]
    # Eko's facts when the question is about Eko, or matches Eko better than any how-to of the app.
    about = f"{question} {asked_before}".strip()
    eko = kb.prompt_lines("eko", about) if kb.eko_allowed() and (kb.wants_eko(about) or any(
        s >= kb.STRONG and s > (app[0][0] if app else 0) for s, _ in kb.best("eko", about))) else []
    lines = eko + kb.prompt_lines("self", question, k=2, limit=1_200, min_score=kb.STRONG) + lines
    if kb.eko_allowed():
        lines = faq_lines(about) + lines
    # What the team taught her through feedback on questions like this one (services/disha_chat_feedback).
    try:
        from src.services import disha_chat_feedback as fb
        lines = fb.prompt_facts(db, about) + lines
    except Exception:
        db.rollback()
    c = idx["counts"]
    head = (f"[project] DISHA (AutoGMap): FastAPI + Postgres backend in src/, React frontend. {c['modules']} modules, "
            f"{c['files']} Python files, {c['tables']} tables, {c['routes']} API routes, {c['agents']} agent switches, "
            f"{c['workers']} worker types, {c['tabs']} tabs ({', '.join(t['id'] for t in idx['tabs'])}).")
    if set(ws) & (AGENT_W | WORKER | OFF | ON):
        head += " [agents] " + "; ".join(f"{s['key']}={s['label']}" for s in idx["agents"]["switches"])
    facts = [head, product_map(idx)]
    try:
        live = dcl.prompt_summary(db, user)
    except Exception:
        db.rollback()
        live = ""
    if live:
        facts.append(live[:LIVE_CHARS])
    try:
        results = rank.prompt_line(db, user)
    except Exception:
        db.rollback()
        results = ""
    if results:
        facts.append(results[:RESULTS_CHARS])
    used = sum(len(f) for f in facts)
    for line in lines:
        if used + len(line) > MAX_CONTEXT_CHARS:
            break
        facts.append(line)
        used += len(line)
    language = {"hi": "Hindi (Devanagari)", "hinglish": "Hinglish (Hindi in Latin letters)", "en": "English"}[lang]
    prompt = (
        "You are Chat with DISHA. You answer the DISHA team's questions about their own app: how to use it, its "
        "screens, its code and today's numbers (the [live] line holds today's counts).\n"
        + PERSONA
        + WARM_RULES + (EKO_RULES if eko else "") +
        f"Reply in {language}, at most 120 words, plain text (**bold** allowed).\n"
        "Only when the user asks you to change something: kindly say you cannot change it from the chat yourself, say "
        "where they can, and if they asked to turn an agent or a context source on or off, or to open a screen, "
        "propose it as the action and the app will ask them to confirm.\n"
        'Reply with one JSON object only, no code fence and no other text: {"answer": "...", "action": null} where action may be '
        '{"kind": "agent"|"context", "key": "<key from the facts>", "on": true|false} or {"kind": "open", "tab": "<tab id>"}.\n'
        "Facts:\n" + "\n".join(f"- {f}" for f in facts) +
        (f"\nEarlier in this chat (the question may follow up on it; answer the new question in its light):\n{previous}\n"
         if previous else "") +
        f"\nQuestion: {question}\n"
    )
    return prompt, (len(prompt) + 3) // 4


def _norm(question: str) -> str:
    return " ".join(words(question))


def cache_key(question: str, lang: str) -> str:
    return hashlib.sha1(f"{_norm(question)}|{lang}|{dci.get()['version']}".encode()).hexdigest()[:40]


def _setting(db: Session, key: str) -> Optional[str]:
    from src.models import AppSetting
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else None


def _put_setting(db: Session, key: str, value: str) -> None:
    from src.models import AppSetting
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        row = AppSetting(key=key)
        db.add(row)
    row.value = value
    db.commit()


def _cache(db: Session) -> dict:
    try:
        return json.loads(_setting(db, CACHE_KEY) or "{}")
    except ValueError:
        return {}


def bridge_alive(db: Session) -> bool:
    try:
        at = _aware(datetime.fromisoformat(_setting(db, BRIDGE_KEY) or ""))
    except ValueError:
        return False
    return at is not None and _now() - at < BRIDGE_ALIVE


def beat(db: Session) -> None:
    """The bridge is running: written at most every 20 seconds."""
    try:
        at = _aware(datetime.fromisoformat(_setting(db, BRIDGE_KEY) or ""))
    except ValueError:
        at = None
    if at is None or _now() - at >= HEARTBEAT_EVERY:
        _put_setting(db, BRIDGE_KEY, _now().isoformat())


def used_today(db: Session) -> int:
    from src.services import claude_budget
    return int(claude_budget.summary(db)["today_ist"]["by_kind"].get(BUDGET_KIND, 0))


def claude_status(db: Session) -> dict:
    from src.services import agent_controls, claude_budget
    used = used_today(db)
    room = max(0, min(claude_budget.room(db), claude_cap() - used))
    switched_on = claude_configured() and agent_controls.is_on(db, AGENT)
    alive = bridge_alive(db)
    return {"enabled": switched_on, "bridge_alive": alive, "used_today": used, "cap_today": claude_cap(),
            "left_today": room, "available": switched_on and alive and room > 0}


EKO_RULES = ("Facts marked [eko] are about Eko and its banking-agent offers, from Eko's public site kiosk.eko.in: answer "
             "Eko questions from them and say they come from kiosk.eko.in. Never give an ESAF commission or earnings figure; "
             "never say zero investment, free, guaranteed, RBI approved or official; give SBI earnings only as the site's "
             "range and say it is not a promise; HDFC's offer is the HDFC Bank Kiosk Operator, never a Banking Touch Point.\n")
LIVE_CHARS = 1200   # the [live] counts line in Claude's prompt
RESULTS_CHARS = 700   # the [campaign results] line: top templates, campaigns and states


def _look_links(idx: dict, question: str, user) -> List[dict]:
    """The screens to open when nothing answered: a fallback is never a dead end."""
    return [l for l in (_tab_link(idx, t) for t in dcl.where_to_look(words(question), user)) if l]


def _unavailable(lang: str, st: dict) -> str:
    if not st["enabled"]:
        return L(lang, "I don't have a ready answer for this one, and Claude is turned off for the chat. The closest "
                       "things I found and the screens to look at are below, and the team is happy to help.",
                 "Iska ready jawab mere paas nahi hai, aur chat ke liye Claude band hai. Sabse kareeb jo mila aur kahan "
                 "dekhein, woh neeche hai; team bhi khushi se madad karegi.",
                 "इसका तैयार जवाब मेरे पास नहीं है, और चैट के लिए Claude बंद है। सबसे क़रीब जो मिला और कहाँ देखें, वह नीचे है; "
                 "टीम भी ख़ुशी से मदद करेगी।")
    if not st["bridge_alive"]:
        return L(lang, "I don't have a ready answer for this one, and Claude is not reachable right now (the server's Claude bridge is not running). The closest things I found are below; quick answers still work.",
                 "Iska ready jawab mere paas nahi hai, aur Claude abhi nahi mil raha (server par Claude bridge nahi chal raha). Sabse kareeb jo mila woh neeche hai; instant answers chalte rahenge.",
                 "इसका तैयार जवाब मेरे पास नहीं है, और Claude अभी उपलब्ध नहीं है (सर्वर पर Claude bridge नहीं चल रहा)। सबसे क़रीब जो मिला वह नीचे है; Instant जवाब चलते रहेंगे।")
    return L(lang, "I don't have a ready answer for this one, and today's Claude budget for the chat is used up. The closest things I found are below; quick answers still work, and Claude is back tomorrow.",
             "Iska ready jawab mere paas nahi hai, aur aaj ka chat ka Claude budget khatam ho gaya. Sabse kareeb jo mila woh neeche hai; instant answers chalte rahenge, aur Claude kal phir milega.",
             "इसका तैयार जवाब मेरे पास नहीं है, और आज के चैट के Claude सवाल ख़त्म हो गए। सबसे क़रीब जो मिला वह नीचे है; Instant जवाब चलते रहेंगे, और Claude कल फिर मिलेगा।")


def _fallback_items(idx: dict, question: str) -> List[dict]:
    found = search(idx, words(question), k=4)
    return [{"title": e["title"], "sub": (e["text"] or "")[:160], "file": e["file"], "kind": e["kind"], "tab": e.get("tab") or ""}
            for _, e in found]


def _claude_card(db: Session, user, lang: str, answer: dict, cached: bool = False) -> dict:
    idx = dci.get()
    action, links, intent = None, [], "claude"
    a = answer.get("action")
    if isinstance(a, dict):
        if a.get("kind") in ("agent", "context"):
            action = action_card(db, user, a["kind"], a["key"], bool(a.get("on")))
        elif a.get("kind") == "open" and _tab_link(idx, a.get("tab", "")):
            links.append(_tab_link(idx, a["tab"]))
            # "Open Applications" answered by Claude opens it too, as the instant answer does.
            intent = "open"
    card = _card(lang, answer.get("answer", ""), action=action, links=links, intent=intent)
    card.update(tier="claude", cached=cached)
    return card


# Words that lean on the question before ("phir se batao", "uska amount", "the same for ESAF").
FOLLOW_UP = {"previous", "again", "above", "same", "that", "those", "it", "its", "iska", "uska", "iski", "uski", "iske",
             "uske", "isme", "usme", "phir", "fir", "dobara", "pichla", "pichhla", "upar", "wahi", "vahi",
             "\u0907\u0938\u0915\u093e", "\u0909\u0938\u0915\u093e", "\u092b\u093f\u0930",
             "\u0926\u094b\u092c\u093e\u0930\u093e", "\u092a\u093f\u091b\u0932\u093e", "\u0935\u0939\u0940"}


def follows_up(question: str) -> bool:
    """A question that leans on the one before it ("I am asking about the amount", "aur ESAF ka?", "phir se batao"):
    a short one, or one that points back. A long question that stands alone is asked alone."""
    ws = kb.norm(question).split()
    return len(ws) <= 6 or (len(ws) <= 12 and bool(set(ws) & FOLLOW_UP))


def previous_turn(previous: Optional[str], names: List[str] = ()) -> str:
    """The earlier exchange the app sent ("Q: ...\nA: ..."), cut to size, with no emails, numbers or team names."""
    text = "\n".join(" ".join(line.split()) for line in (previous or "").splitlines() if line.strip())
    return redact(text, names)[:MAX_PREVIOUS]


WEAK_HINTS = ("not sure", "i don't have", "i do not have", "don't know", "not in my", "couldn't find", "could not find",
              "\u091c\u093e\u0928\u0915\u093e\u0930\u0940 \u0928\u0939\u0940\u0902",   # जानकारी नहीं
              "\u092a\u0924\u093e \u0928\u0939\u0940\u0902",                              # पता नहीं
              "pata nahi", "jaankari nahi", "maloom nahi")


def note_weak(db: Session, question: str, lang: str, why: str, user=None) -> None:
    """Keep a question the instant answers could not settle (or Claude could not answer well), so the team can
    teach DISHA: the text with emails, numbers and team names already taken out, the last 200, admins only.
    The demo account saves nothing."""
    if getattr(user, "role", None) == "demo":
        return
    try:
        items = json.loads(_setting(db, WEAK_KEY) or "[]")
        if not isinstance(items, list):
            items = []
    except ValueError:
        items = []
    q = " ".join((question or "").split())[:200]
    if not q:
        return
    key = _norm(q) or q.lower()
    hit = next((i for i in items if i.get("key") == key), None)
    if hit is not None:
        items.remove(hit)
        hit.update(n=int(hit.get("n") or 1) + 1, at=_now().isoformat(), why=why, lang=lang)
    else:
        hit = {"key": key, "q": q, "lang": lang, "why": why, "n": 1, "at": _now().isoformat()}
    items.append(hit)
    try:
        _put_setting(db, WEAK_KEY, json.dumps(items[-WEAK_MAX:], ensure_ascii=False))
    except Exception:
        db.rollback()


def weak_questions(db: Session) -> List[dict]:
    """The kept questions, newest first (for the admin)."""
    try:
        items = json.loads(_setting(db, WEAK_KEY) or "[]")
    except ValueError:
        return []
    return [{k: i.get(k) for k in ("q", "lang", "why", "n", "at")} for i in reversed(items if isinstance(items, list) else [])]


def ask(db: Session, user, question: str, previous: Optional[str] = None) -> dict:
    """The chat's answer: instant when the index settles it, else from the cache, else queued for
    Claude ({"pending": id}), else a polite note with the closest index entries. `previous` is the
    exchange before ("Q: ...\nA: ..."), given to Claude when the question follows up on it."""
    question = " ".join((question or "").split())[:MAX_QUESTION]
    # A change asked for in words (1 Jan 2027, services/chat_changes): a card to Apply, never saved here.
    from src.services import chat_changes
    card = chat_changes.command(db, user, question)
    if card is not None:
        return card
    # Feedback on her last answer ("galat hai", "aise bolo…", "feedback: …"): kept and learned from (2 Jan 2027).
    from src.services import disha_chat_feedback as fb
    card = fb.typed(db, user, question, previous)
    if card is not None:
        return card
    card = instant(db, question, user, previous)
    if card is not None:
        return card
    lang = lang_of(question)
    idx = dci.get()
    names = _team_names(db)
    clean = redact(question, names)
    before = previous_turn(previous, names) if previous and follows_up(question) else ""
    key = cache_key(clean + (" || " + before if before else ""), lang)
    hit = _cache(db).get(key)
    if hit:
        note_weak(db, clean, lang, "cached", user)
        return _claude_card(db, user, lang, hit, cached=True)
    st = claude_status(db)
    if getattr(user, "role", None) == "demo":
        st = {**st, "available": False, "enabled": False}
    if not st["available"]:
        note_weak(db, clean, lang, "no_claude", user)
        c = _card(lang, _unavailable(lang, st), items=_fallback_items(idx, question), links=_look_links(idx, question, user),
                  intent="no_claude")
        c["claude"] = st
        return c
    from src.models.chat import ChatQuestion
    _tidy(db)
    uid = getattr(user, "user_id", None) or "anonymous"
    waiting = db.query(ChatQuestion).filter(ChatQuestion.user_id == uid,
                                            ChatQuestion.status.in_(("waiting", "asking"))).count()
    if waiting >= WAITING_PER_USER:
        return _card(lang, L(lang, "Claude is still on your earlier questions; ask again in a moment.",
                             "Claude abhi aapke pichhle sawalon par hai; thodi der mein phir poochiye.",
                             "Claude अभी आपके पिछले सवालों पर है; थोड़ी देर में फिर पूछिए।"), intent="busy")
    prompt, tokens = build_prompt(db, clean, lang, user, before)
    note_weak(db, clean, lang, "claude", user)
    row = ChatQuestion(id=uuid.uuid4().hex[:16], user_id=uid, status="waiting", lang=lang, question=clean,
                       prompt=prompt, cache_key=key, context_tokens=tokens)
    db.add(row)
    db.commit()
    return {"tier": "claude", "pending": row.id, "lang": lang, "context_tokens": tokens,
            "text": L(lang, "Claude is thinking…", "Claude soch raha hai…", "Claude सोच रहा है…"), "claude": st}


def status(db: Session, user, qid: str) -> Optional[dict]:
    from src.models.chat import ChatQuestion
    _tidy(db)
    row = db.query(ChatQuestion).filter(ChatQuestion.id == qid).first()
    if row is None or row.user_id != (getattr(user, "user_id", None) or "anonymous"):
        return None
    if row.status == "answered" and isinstance(row.answer, dict):
        return {"id": row.id, "status": "answered", "card": _claude_card(db, user, row.lang, row.answer)}
    if row.status == "failed":
        why = (row.answer or {}).get("why") if isinstance(row.answer, dict) else None
        return {"id": row.id, "status": "failed",
                "card": _card(row.lang, why or L(row.lang, "Claude could not answer this time.", "Claude is baar jawab nahi de paya.",
                                                 "Claude इस बार जवाब नहीं दे पाया।"),
                              items=_fallback_items(dci.get(), row.question),
                              links=_look_links(dci.get(), row.question, user), intent="claude_failed")}
    return {"id": row.id, "status": row.status}


def _fail(row, why: str, reason: str = "", subtype: str = "", detail: str = "") -> None:
    """A question Claude did not answer, with the person's reason and, for the logs and the owner,
    the machine one (reason: e.g. cli_exit_1, error_max_turns, not_json; subtype: the CLI's own;
    detail: the end of the CLI's own error, see failure_detail)."""
    row.status = "failed"
    row.prompt = None
    row.answer = {"why": why, **({"reason": reason} if reason else {}), **({"subtype": subtype} if subtype else {}),
                  **({"detail": detail} if detail else {})}


def failure_detail(outer) -> str:
    """The end of the CLI's error text (25 Dec 2026: "cli_error" alone could not tell a spent
    credit from an outage), at most 160 characters, emails and numbers masked, on one line."""
    if not isinstance(outer, dict):
        return ""
    text = " ".join(str(outer.get("result") or outer.get("error") or "").split())
    text = _EMAIL.sub("[email]", text)
    text = re.sub(r"\d[\d\s-]{5,}\d", "[number]", text)
    return text[-160:]


def _tidy(db: Session) -> None:
    """Give up on questions nobody is answering, and forget finished ones after 15 minutes."""
    from src.models.chat import ChatQuestion
    now = _now()
    changed = False
    alive = None
    for row in db.query(ChatQuestion).all():
        created, updated = _aware(row.created_at) or now, _aware(row.updated_at) or now
        if row.status in ("answered", "failed") and now - updated > KEEP_DONE:
            db.delete(row)
            changed = True
        elif row.status == "asking" and now - updated > ASK_TIMEOUT:
            _fail(row, "Claude took too long to answer.", "timeout")
            changed = True
        elif row.status == "waiting" and now - created > timedelta(seconds=45):
            alive = bridge_alive(db) if alive is None else alive
            if not alive or now - created > ASK_TIMEOUT:
                _fail(row, "Claude is not reachable right now (the server's Claude bridge is not running).", "no_bridge")
                changed = True
    if changed:
        db.commit()


# --- The host bridge's side ---------------------------------------------------------------

def pending(db: Session) -> List[dict]:
    """For scripts/run_chat_bridge.sh: the questions to put to Claude now (marked as being asked),
    each with its prompt. Also the bridge's heartbeat."""
    from src.models.chat import ChatQuestion
    beat(db)
    _tidy(db)
    rows = (db.query(ChatQuestion).filter(ChatQuestion.status == "waiting")
            .order_by(ChatQuestion.created_at).limit(PER_RUN).all())
    out = []
    for row in rows:
        if not claude_status(db)["available"]:
            _fail(row, "Today's Claude budget for the chat is used up.", "budget")
            continue
        row.status = "asking"
        out.append({"id": row.id, "prompt": row.prompt or ""})
    db.commit()
    # Feedback to learn from (services/disha_chat_feedback), as "fb-<id>", only when the questions left room and
    # Claude is there: without the bridge or the budget the feedback simply waits as "pending".
    if len(out) < PER_RUN:
        try:
            if claude_status(db)["available"]:
                from src.services import disha_chat_feedback as fb
                out += fb.for_bridge(db, PER_RUN - len(out))
        except Exception:
            db.rollback()
            logger.warning("disha_chat event=LESSON_QUEUE_FAILED")
    return out



def wait_pending(db: Session, wait: float, step: float = 1.0) -> List[dict]:
    """pending(), but waiting up to `wait` seconds for a question to come: the bridge starts one
    process a minute while nobody asks (starting Python in the container every 2 s cost seconds of
    CPU each time), and a new question is still picked up within `step` seconds."""
    from src.models.chat import ChatQuestion
    end = time.monotonic() + max(0.0, wait)
    out = pending(db)
    while not out and time.monotonic() < end:
        db.rollback()                                   # no transaction held open while waiting
        time.sleep(step)
        if db.query(ChatQuestion.id).filter(ChatQuestion.status == "waiting").first() is not None:
            out = pending(db)
    db.rollback()
    return out

def _outer(claude_output: str) -> Optional[dict]:
    """The CLI's own result object (`--output-format json`), also when it came as stream lines
    (the last line with "type": "result"), or None."""
    text = (claude_output or "").strip()
    if not text:
        return None
    try:
        o = json.loads(text)
        if isinstance(o, dict):
            return o
        if isinstance(o, list):   # some CLI versions print the whole event list
            res = [e for e in o if isinstance(e, dict) and e.get("type") == "result"]
            return res[-1] if res else None
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict) and o.get("type") == "result":
            return o
    return None


def _first_answer_object(text: str) -> Optional[dict]:
    """The first balanced {...} in the text that parses and holds a string "answer" (Claude may
    wrap it in a ```json fence or a sentence)."""
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        depth, in_str, esc = 0, False, False
        for j in range(i, len(text)):
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        o = json.loads(text[i:j + 1])
                    except ValueError:
                        break
                    if isinstance(o, dict) and isinstance(o.get("answer"), str):
                        return o
                    break
    return None


def _parse(claude_output: str) -> dict:
    """Claude's {"answer", "action"} from what the CLI printed: its result object with the reply
    as `result` (clean JSON, fenced JSON, JSON in prose, or plain prose), stream lines, or the
    reply itself."""
    text = claude_output or ""
    outer = _outer(text)
    if isinstance(outer, dict):
        if isinstance(outer.get("result"), str):
            text = outer["result"]
        elif isinstance(outer.get("answer"), str):
            return outer
    found = _first_answer_object(text)
    if found is not None:
        return found
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    return {"answer": text.strip(), "action": None}


def diagnose(claude_output: str) -> Tuple[Optional[str], str]:
    """Why the CLI did not answer, or (None, subtype) when it did: (reason, subtype). The reason is
    a short code for the row and the bridge's log (never the prompt or the answer)."""
    text = (claude_output or "").strip()
    if not text:
        return "empty", ""
    outer = _outer(text)
    if outer is None:
        return None, ""          # plain text: Claude's reply itself (an older bridge, or a test)
    subtype = str(outer.get("subtype") or "")[:40]
    if outer.get("is_error") or (subtype and subtype != "success"):
        if subtype and subtype != "success":
            return subtype, subtype              # error_max_turns, error_during_execution, cli_exit_1 ...
        r = str(outer.get("result") or "").lower()
        if re.search(r"log ?in|logged|auth|credential|oauth|api key", r):
            return "not_logged_in", subtype
        if re.search(r"credit|balance|billing|payment", r):
            return "no_credit", subtype
        if re.search(r"rate|limit|quota|overloaded|usage", r):
            return "rate_limited", subtype
        if r.startswith("api error"):
            return "api_error", subtype
        return "cli_error", subtype
    return None, subtype or "success"


_WHY = {  # the person's reason, by the machine one
    "error_max_turns": "Claude tried to use a tool instead of answering.",
    "not_logged_in": "The server's Claude login has expired.",
    "rate_limited": "Claude's usage limit is reached for now.",
    "timeout": "Claude took too long to answer.",
    "no_credit": "The server's Claude account has no credit left.",
    "api_error": "Claude's service returned an error; it usually passes in a few minutes.",
}


# DISHA is a woman (2 Jan 2027: Claude still wrote "मैं समझ नहीं पाया", "दे रहा हूँ", "मदद कर दूँगा"). Only forms
# that are about the speaker are changed: "हूँ" / "hoon" is always the first person.
_FEM = [
    (re.compile(r"(\S+)\u0924\u093e (\u0939\u0942[\u0901\u0902])"), "\\1\u0924\u0940 \\2"),                 # सकता हूँ -> सकती हूँ
    (re.compile(r"(\s)\u0930\u0939\u093e (\u0939\u0942[\u0901\u0902])"), "\\1\u0930\u0939\u0940 \\2"),     # रहा हूँ -> रही हूँ
    (re.compile(r"(\s)\u0917\u092f\u093e (\u0939\u0942[\u0901\u0902])"), "\\1\u0917\u0908 \\2"),           # गया हूँ -> गई हूँ
    (re.compile(r"(\u0942[\u0901\u0902])\u0917\u093e(?![\u0901-\u0963])"), "\\1\u0917\u0940"),            # दूँगा -> दूँगी
    (re.compile(r"(\u092e\u0948\u0902[^\u0964!?]{0,40}?)\u092a\u093e\u092f\u093e(?![\u0901-\u0963])"), "\\1\u092a\u093e\u0908"),  # मैं … पाया -> पाई
    (re.compile(r"\b(\w+)ta (hoon|hun|hu)\b", re.I), r"\1ti \2"),        # sakta hoon -> sakti hoon
    (re.compile(r"\braha (hoon|hun|hu)\b", re.I), r"rahi \1"),
    (re.compile(r"\b(kar|d|bata|dikha|samjha|bhej|dekh|kah)unga\b", re.I), r"\1ungi"),
]


def feminine(text: str) -> str:
    """Claude's Hindi or Hinglish with DISHA's own verbs in the feminine."""
    for rx, rep in _FEM:
        text = rx.sub(rep, text)
    return text


def validate(raw: dict) -> dict:
    """Claude's reply as the app will show it: its answer cut to size with no emails or phone
    numbers, and an action only if it is one the chat may offer (an agent switch, a context
    source, or opening a tab that exists)."""
    from src.services import agent_controls as ac
    answer = raw.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("no answer")
    answer = _EMAIL.sub("[email]", answer)
    answer = re.sub(r"\+?\d[\d\s-]{8,}\d", "[number]", answer).strip()[:MAX_ANSWER]
    answer = feminine(answer)
    action = raw.get("action")
    ok = None
    if isinstance(action, dict):
        kind = action.get("kind")
        if kind == "agent" and action.get("key") in ac.AGENTS and isinstance(action.get("on"), bool):
            ok = {"kind": "agent", "key": action["key"], "on": action["on"]}
        elif kind == "context" and action.get("key") in ac.CONTEXT and isinstance(action.get("on"), bool):
            ok = {"kind": "context", "key": action["key"], "on": action["on"]}
        elif kind == "open" and any(t["id"] == action.get("tab") for t in dci.get()["tabs"]):
            ok = {"kind": "open", "tab": action["tab"]}
    return {"answer": answer, "action": ok}


def ingest(db: Session, qid: str, claude_output: str) -> dict:
    """For the bridge: Claude's reply to one question. Recorded against the budget when it reached
    the model, checked, kept for the person to read (and in the cache), the prompt cleared. A
    failure keeps its reason on the row ({"why", "reason", "subtype"}) and in the result, which the
    bridge logs: {"ok", "id", "reason"?, "subtype"?}."""
    from src.models.chat import ChatQuestion
    from src.services import claude_budget
    if qid.startswith("fb-"):   # a lesson from feedback (pending() handed it out)
        from src.services import disha_chat_feedback as fb
        return fb.ingest(db, qid[3:], claude_output)
    reason, subtype = diagnose(claude_output)
    outer = _outer(claude_output)
    try:
        # Only a call that reached the model costs budget: a CLI that is not found or not logged in
        # used no tokens, and counting it would lock the chat out after 15 such failures.
        if reason is None or (isinstance(outer, dict) and (outer.get("usage") or outer.get("total_cost_usd"))):
            claude_budget.record(db, BUDGET_KIND, claude_output)
    except Exception:
        db.rollback()
    row = db.query(ChatQuestion).filter(ChatQuestion.id == qid).first()
    if row is None:
        return {"ok": False, "id": qid, "reason": "no_such_question"}
    try:
        if reason is not None:
            raise ValueError(reason)
        answer = validate(_parse(claude_output))
    except Exception as e:
        db.rollback()
        code = reason or ("no_answer" if str(e) == "no answer" else "invalid")
        detail = failure_detail(outer) if reason is not None else ""
        _fail(row, _WHY.get(code, "Claude could not answer this time."), code, subtype, detail)
        db.commit()
        note_weak(db, row.question, row.lang, "claude_failed")
        logger.warning(f"disha_chat event=CLAUDE_FAILED reason={code} subtype={subtype or '-'} detail={detail or '-'}")
        return {"ok": False, "id": qid, "reason": code, **({"subtype": subtype} if subtype else {}),
                **({"detail": detail} if detail else {})}
    row.status = "answered"
    row.answer = answer
    row.prompt = None
    if any(h in answer["answer"].lower() for h in WEAK_HINTS):
        note_weak(db, row.question, row.lang, "unsure")
    cache = _cache(db)
    cache[row.cache_key] = answer
    if len(cache) > CACHE_MAX:
        cache = dict(list(cache.items())[-CACHE_MAX:])
    db.commit()
    _put_setting(db, CACHE_KEY, json.dumps(cache, ensure_ascii=False))
    return {"ok": True, "id": qid, "subtype": subtype or "success"}


# --- The confirmed action -----------------------------------------------------------------

class NotAllowed(Exception):
    pass


def confirm(db: Session, user, kind: str, key: str, on: bool) -> dict:
    """Carry out a switch the person confirmed: the same change and record as Agent quality →
    Controls (agent_controls keeps who and when; the audit log keeps the request)."""
    from src.services import agent_controls as ac
    allowed, why = may_switch(user)
    if not allowed:
        raise NotAllowed(why)
    if kind == "agent":
        ac.set_agent(db, key, on, user.email)
        label = ac.AGENTS[key]["label"]
    elif kind == "context":
        ac.set_context(db, key, on, user.email)
        label = ac.CONTEXT[key]["label"]
    else:
        raise KeyError(kind)
    card = action_card(db, user, kind, key, on)
    return {"ok": True, "label": label, "on": card["current"], "change": card["change"]}


def summary(db: Session, user) -> dict:
    idx = dci.get()
    allowed, why = may_switch(user)
    return {"counts": idx["counts"], "version": idx["version"], "claude": claude_status(db),
            "today": dcl.today_tiles(db, user),
            "can_switch": allowed, "why_not": why, "suggestions": SUGGESTIONS, "eko": kb.eko_allowed()}


def main(argv: List[str]) -> int:
    from src.database import SessionLocal
    if not argv or argv[0] not in ("pending", "ingest", "ask"):
        sys.stderr.write("usage: python -m src.services.disha_chat pending [--wait SECONDS] | ingest <id> < claude.json | ask <question>\n")
        return 2
    db = SessionLocal()
    try:
        if argv[0] == "pending":
            wait = float(argv[2]) if len(argv) > 2 and argv[1] == "--wait" else 0.0
            sys.stdout.write(json.dumps(wait_pending(db, min(wait, 90.0)), ensure_ascii=False) + "\n")
        elif argv[0] == "ingest":
            sys.stdout.write(json.dumps(ingest(db, argv[1], sys.stdin.read()), ensure_ascii=False) + "\n")
        else:
            from types import SimpleNamespace
            card = instant(db, " ".join(argv[1:]), SimpleNamespace(role="member", user_id="cli", email="cli"))
            sys.stdout.write(json.dumps(card, ensure_ascii=False, default=str, indent=1) + "\n")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
