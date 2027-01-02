"""
Chat with DISHA's live answers (25 Dec 2026): the numbers the team asks about every day (leads
today, documents submitted, applications, campaign results, replies, templates approved,
scraping by state, worker health, the Claude budget), the project's own words (qualified lead,
CSP, ESAF, roles), "how do I" and "why" questions, each with the screen to open.

Before this, such questions went to Claude, whose prompt held only the code index, so the best
it could say was "I don't have live numbers". Now they are answered from the database in
milliseconds, and Claude's prompt carries a compact line of the same counts.

Only counts: never a person's name, phone, email or message text, here or in Claude's prompt.
A number is shown only to an account that may open the screen it comes from (an account limited
to some tabs sees only those; Access Requests is the admin's alone). The demo account sees
everything and saves nothing (nothing here writes).
"""
import difflib
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

IST = timezone(timedelta(hours=5, minutes=30))

# --- Words ----------------------------------------------------------------------------------

# Devanagari words for the live questions (keys without the nukta; disha_chat._plain applies).
DEV = {
    # 2 Jan 2027: "आज स्क्रैपिंग कितने बजे शुरू हुई", "होम क्या है", "ईसैफ क्या है"
    "बजे": "baje", "टाइम": "time", "समय": "time", "कब": "kab", "चल": "chal", "चालू": "chalu", "होम": "home",
    "ईसैफ": "esaf", "इसैफ": "esaf", "ईसैफ़": "esaf", "सैफ": "esaf", "एचडीएफसी": "hdfc", "एसबीआई": "sbi",
    "एको": "eko", "इको": "eko", "ऐको": "eko", "टारा": "tara", "तारा": "tara", "गोल": "goal", "टारगेट": "target", "लक्ष्य": "goal",
    "आज": "aaj", "हफ्ते": "hafte", "हफ्ता": "hafta", "सप्ताह": "week", "महीने": "mahine", "महीना": "mahina",
    "जमा": "jama", "हुए": "hue", "हुई": "hui", "हुआ": "hua", "आए": "aaye", "आये": "aaye", "आईं": "aayi", "आई": "aayi",
    "आवेदन": "applications", "फॉर्म": "form", "फार्म": "form", "कियोस्क": "kiosk", "किओस्क": "kiosk",
    "अप्रूव": "approve", "अप्रूवड": "approved", "रिजेक्ट": "reject", "रिजेक्टेड": "rejected", "क्यों": "kyun",
    "क्यूं": "kyun", "कैसे": "kaise", "देखें": "dekhe", "देखे": "dekhe", "देखूं": "dekhu", "देखूँ": "dekhu",
    "देखना": "dekhna", "राज्य": "state", "हिसाब": "hisab", "स्क्रैपिंग": "scraping", "स्क्रेपिंग": "scraping",
    "दुकान": "dukaan", "दुकानें": "dukaan", "दुकानों": "dukaan", "जवाब": "jawab", "बजट": "budget", "बचे": "bache",
    "बाकी": "baki", "सवाल": "sawal", "क्वालिफाइड": "qualified", "योग्य": "qualified", "होता": "hota",
    "एसाफ": "esaf", "ईसाफ": "esaf", "इसाफ": "esaf", "रोल": "role", "रोल्स": "roles", "भूमिका": "role",
    "एक्सेस": "access", "हैंडओवर": "handover", "अटका": "stuck", "अटके": "stuck", "अटकी": "stuck",
    "हेल्थ": "health", "प्रोग्रेस": "progress", "रिजल्ट": "result", "रिज़ल्ट": "result", "नतीजे": "results",
    "रिप्लाई": "reply", "रिप्लाइज": "replies", "जवाबों": "jawab", "नया": "naya", "नई": "nayi", "बनाएं": "banaye",
    "बनाये": "banaye", "बनाए": "banaye", "जोड़ें": "add", "जोडें": "add", "दिख": "dikh", "रहे": "rahe", "रही": "rahi",
    "नहीं": "nahi", "नही": "nahi", "मिले": "mile", "मिली": "mili", "अर्थ": "matlab", "परिभाषा": "define",
    "लीड": "lead", "कुल": "total", "स्टेट": "state", "स्टेट्स": "states", "बिजनेस": "business",
    "भेजे": "bheje", "भेजा": "bheja", "भेजी": "bheji", "भेजीं": "bheji", "गए": "gaye", "गये": "gaye", "कल": "kal",
    "डिलीवर": "delivered",
    # 25 Dec 2026, the accuracy battery: "पिछला कैंपेन कैसा रहा", "अब तक", "ध्यान", states by name.
    "पिछला": "pichla", "पिछले": "pichhle", "पिछली": "pichli", "कैसा": "kaisa", "कैसी": "kaisi", "रहा": "raha",
    "ध्यान": "attention", "अब": "ab", "अभी": "abhi", "तक": "tak", "दिन": "din", "पढ़े": "read", "पढ़ा": "read",
    "पढ़ी": "read", "फेल": "failed", "फ़ेल": "failed", "मिलीं": "mili", "दुकानें": "dukaan", "आधार": "aadhaar",
    "मास्क": "mask", "पंजाब": "punjab", "गुजरात": "gujarat", "हरियाणा": "haryana", "चंडीगढ़": "chandigarh",
    "राजस्थान": "rajasthan", "दिल्ली": "delhi", "महाराष्ट्र": "maharashtra", "बिहार": "bihar",
    "अहमदाबाद": "ahmedabad", "सूरत": "surat", "वडोदरा": "vadodara", "राजकोट": "rajkot", "लुधियाना": "ludhiana",
    "अमृतसर": "amritsar", "जालंधर": "jalandhar", "पटियाला": "patiala", "मोहाली": "mohali",
    "क्वालीफाई": "qualify", "क्वालिफाई": "qualify",
    # 25 Dec 2026, the generated battery: "कितने टेम्पलेट पेंडिंग हैं?".
    "पेंडिंग": "pending", "पेन्डिंग": "pending", "डिलीवर्ड": "delivered",
    # 25 Dec 2026, rankings: "सबसे ज़्यादा लीड्स किस कैंपेन के टेम्पलेट से आई हैं?".
    "सबसे": "sabse", "ज्यादा": "zyada", "जादा": "zyada", "अधिक": "adhik", "सर्वाधिक": "most", "कम": "kam",
    "से": "se", "के": "ke", "का": "ka", "की": "ki", "सा": "sa", "सी": "si", "वाला": "wala", "वाली": "wali",
    "वाले": "wale", "बेस्ट": "best", "टॉप": "top", "वर्स्ट": "worst", "खराब": "kharab", "बेकार": "bekar",
    "कमजोर": "kamzor", "अच्छा": "accha", "अच्छी": "achhi", "अच्छे": "accha", "बढिया": "badhiya", "बेहतर": "behtar",
    "जिला": "district", "जिले": "district", "जिलों": "districts", "डिस्ट्रिक्ट": "district", "शहर": "city",
    "शहरों": "cities", "कैटेगरी": "category", "कैटेगरीज": "categories", "श्रेणी": "category", "समय": "samay",
    "टाइम": "time", "टाइमिंग": "timing", "वक्त": "waqt", "भाषा": "bhasha", "लैंग्वेज": "language",
    "अप्लाई": "apply", "यूज": "use", "इस्तेमाल": "istemal", "करके": "karke", "रेट": "rate", "परसेंट": "percent",
    "प्रतिशत": "percent", "कन्वर्जन": "conversion", "परफॉर्म": "perform", "परफॉर्मेंस": "performance",
    "रिस्पॉन्स": "response", "रिस्पांस": "response", "क्लिक": "click", "टैप": "tap", "कब": "kab", "सुबह": "subah",
    "शाम": "shaam", "दोपहर": "dopahar", "रात": "raat", "रैंक": "rank", "रैंकिंग": "ranking", "तुलना": "compare",
    # 2 Jan 2027, WhatsApp spend: "व्हाट्सएप कैंपेन पर अब तक कितना खर्चा हुआ", "बिल कितना आया".
    "खर्चा": "kharcha", "ख़र्चा": "kharcha", "ख़र्च": "kharch", "खर्चे": "kharche", "बिल": "bill", "कॉस्ट": "cost",
    "स्पेंड": "spend", "कैंपेन": "campaign", "कैम्पेन": "campaign", "कैंपेन्स": "campaigns", "व्हाट्सएप": "whatsapp",
    "व्हाट्सऐप": "whatsapp", "वॉट्सऐप": "whatsapp", "मैसेज": "message", "मैसेजेस": "messages", "रुपये": "rupaye",
    "रुपए": "rupaye", "लगे": "lage", "लगा": "laga", "लगी": "lagi",
}

# Indian states by the words a question names them with (a district is looked up in the data).
STATES: Dict[str, str] = {
    "gujarat": "Gujarat", "punjab": "Punjab", "haryana": "Haryana", "chandigarh": "Chandigarh",
    "rajasthan": "Rajasthan", "delhi": "Delhi", "maharashtra": "Maharashtra", "uttar pradesh": "Uttar Pradesh",
    "madhya pradesh": "Madhya Pradesh", "bihar": "Bihar", "goa": "Goa", "kerala": "Kerala", "karnataka": "Karnataka",
    "tamil nadu": "Tamil Nadu", "telangana": "Telangana", "andhra pradesh": "Andhra Pradesh", "odisha": "Odisha",
    "west bengal": "West Bengal", "assam": "Assam", "jharkhand": "Jharkhand", "chhattisgarh": "Chhattisgarh",
    "uttarakhand": "Uttarakhand", "himachal pradesh": "Himachal Pradesh", "himachal": "Himachal Pradesh",
    "jammu": "Jammu and Kashmir", "kashmir": "Jammu and Kashmir",
}


def state_named(ws: List[str]) -> Optional[str]:
    """The state a question names ("Punjab mein", "पंजाब में", "in uttar pradesh"), or None."""
    text = " " + " ".join(ws) + " "
    for words_, name in sorted(STATES.items(), key=lambda kv: -len(kv[0])):
        if f" {words_} " in text:
            return name
    return None

LIVE_COUNT = {"kitne", "kitni", "kitna", "kitney", "count", "total", "number", "numbers", "tally"}
TIME = {"today", "aaj", "week", "hafte", "hafta", "weekly", "month", "mahine", "mahina", "yesterday", "now",
        "abhi", "currently", "current", "latest", "last", "recent", "recently", "daily", "tonight", "morning"}
STATUS = {"result", "results", "progress", "health", "healthy", "stuck", "left", "bache", "bacha", "baki",
          "remaining", "kaisa", "kaisi", "performance", "perform", "performed", "report", "stats", "stat",
          "statistics", "summary", "status", "overview", "backlog", "pending", "failing", "failed", "running",
          "working", "rate", "yesterday", "kal"}
CODE = {"table", "tables", "tabel", "db", "database", "route", "routes", "api", "apis", "endpoint", "endpoints",
        "module", "modules", "tab", "tabs", "screen", "screens", "file", "files", "function", "functions", "func",
        "component", "components", "agent", "agents", "class", "model", "models", "column", "columns", "code"}
WHY = {"why", "kyun", "kyon", "kyu", "kyo", "kiyu", "reason", "wajah"}
HOW = {"kaise", "kaisey", "kese", "kaese", "kaisa"}
DEFINE = {"matlab", "meaning", "means", "define", "definition", "kya", "what", "whats", "explain", "samjhao"}
WHERE = {"kahan", "kaha", "kahaan", "where", "kidhar", "dekhu", "dekhe", "dekhna", "dekhein", "dekhun", "find"}
NEG = {"not", "nahi", "nhi", "nahin", "no", "missing", "gayab", "dikh", "showing", "show", "visible", "appear",
       "appearing"}

# The words the live answers listen for, so a typo ("tempalte", "aplications") still lands.
_TYPO_ALIASES = {"leds": "leads", "led": "lead", "lede": "lead", "leeds": "leads", "lidz": "leads", "lid": "lead",
                 "docs": "documents", "doc": "document", "dcuments": "documents", "replys": "replies",
                 "repl": "reply", "templete": "template", "templet": "template", "budjet": "budget",
                 "qualifed": "qualified", "qualifid": "qualified", "scrapping": "scraping", "skraping": "scraping",
                 "aaj": "aaj", "aj": "aaj", "hfte": "hafte", "campain": "campaign", "campaing": "campaign",
                 "kampain": "campaign", "documnets": "documents", "documnet": "document", "dokument": "document",
                 "aye": "aaye", "ayi": "aayi", "atka": "stuck", "atki": "stuck", "atke": "stuck", "phasa": "stuck",
                 "fasa": "stuck", "aadhar": "aadhaar", "adhar": "aadhaar", "adhaar": "aadhaar", "msg": "message",
                 "msgs": "messages", "qualifies": "qualify", "qualifying": "qualify",
                 # 2 Jan 2027: swapped letters
                 "ledas": "leads", "laeds": "leads", "leasd": "leads", "temaplte": "template", "temaplate": "template",
                 "tempalte": "template", "tamplate": "template", "aproved": "approved", "aprooved": "approved",
                 "approvd": "approved", "dispostion": "disposition", "dispositon": "disposition",
                 "disposion": "disposition", "dispostions": "dispositions", "scraaping": "scraping",
                 "scarping": "scraping", "bussiness": "business", "busines": "business", "buisness": "business",
                 "applicaton": "application", "aplication": "application", "campagin": "campaign"}


def fix(ws: List[str], vocab: Set[str], known: Set[str] = frozenset()) -> List[str]:
    """The question's words with typos of the words the live answers know put right (words of
    six letters or more that are not words already; "tempalte", "aplications")."""
    out = []
    for w in ws:
        w = _TYPO_ALIASES.get(w, w)
        if len(w) >= 6 and w not in vocab and w not in known:
            near = difflib.get_close_matches(w, [v for v in vocab if len(v) >= 6], n=1, cutoff=0.84)
            if near:
                w = near[0]
        out.append(w)
    return out


def _stemset(ws: List[str]) -> Set[str]:
    out = set(ws)
    for w in ws:
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            out.add(w[:-1])
    return out


# --- Who may see what -----------------------------------------------------------------------

def may_see(user, tab: str) -> bool:
    """Whether this account may open the screen a number comes from (the same rule the website
    follows): admin and demo see everything, Access Requests is the admin's, and an account
    limited to some tabs sees only those."""
    role = getattr(user, "role", None)
    if role in ("admin", "demo") or user is None:
        return True
    if tab == "approvals":
        return False
    allowed = getattr(user, "allowed_tabs", None)
    return not allowed or tab in allowed


# --- Counting -------------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _windows(now: Optional[datetime] = None) -> Dict[str, datetime]:
    now = now or _now()
    midnight = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return {"today": midnight.astimezone(timezone.utc), "week": now - timedelta(days=7),
            "month": now - timedelta(days=30), "yesterday": (midnight - timedelta(days=1)).astimezone(timezone.utc)}


def _safe(db: Session, fn: Callable, default=None):
    try:
        return fn()
    except Exception:
        db.rollback()
        return default


def _by_window(db: Session, col, *filters) -> Dict[str, int]:
    """How many rows: today (IST), in the last 7 and 30 days, and in all."""
    base = db.query(func.count()).select_from(col.class_)
    for f in filters:
        base = base.filter(f)
    out = {"total": int(base.scalar() or 0)}
    w = _windows()
    for name, since in w.items():
        out[name] = int(base.filter(col >= since).scalar() or 0)
    out["yesterday"] -= out["today"]   # yesterday's IST day only
    return out


def _leads(db):
    from src.models.inbox import WhatsAppConversation as C
    return _by_window(db, C.documents_submitted_at, C.documents_submitted_at.isnot(None))


def _documents(db):
    from src.models.inbox import OnboardingDocument as D
    out = _by_window(db, D.uploaded_at)
    out["people"] = _leads(db)
    return out


def _qualified(db):
    from src.models.application import QualifiedLead as Q
    out = _by_window(db, Q.qualified_at, Q.qualified_at.isnot(None))
    out["strongly"] = int(db.query(func.count()).select_from(Q).filter(Q.strongly_qualified_at.isnot(None)).scalar() or 0)
    return out


def _applications(db):
    from types import SimpleNamespace
    from src.models.inbox import WhatsAppConversation as C
    from src.services import applications as apps
    w = _windows()
    out = {"total": 0, "today": 0, "week": 0, "month": 0, "yesterday": 0}
    for step, data, docs, created in db.query(C.bot_step, C.bot_data, C.documents_submitted_at, C.created_at).yield_per(500):
        if not apps.is_application(SimpleNamespace(bot_step=step, bot_data=data, documents_submitted_at=docs)):
            continue
        out["total"] += 1
        created = created if created is None or created.tzinfo else created.replace(tzinfo=timezone.utc)
        for name, since in w.items():
            if created and created >= since:
                out[name] += 1
    out["yesterday"] -= out["today"]
    out["kiosk"] = _kiosk_form()
    return out


def _kiosk_form() -> Optional[Dict[str, int]]:
    """The Kiosk Application Form's rows as last read (kiosk_form_api keeps them for 2 minutes):
    never read from here, so a question never waits on the form."""
    try:
        from src.services import kiosk_form_api, kiosk_form_leads
        leads = kiosk_form_api._cache.get("leads")
        if not isinstance(leads, list):
            return None
        ours = sum(1 for l in leads if re.search(r"autogmap|disha", kiosk_form_leads.source_label(l) or "", re.I))
        return {"rows": len(leads), "ours": ours, "read_at": kiosk_form_api._cache.get("read_at")}
    except Exception:
        return None


def business_categories(db, span: str = "total") -> Dict[str, int]:
    """Businesses found by category, in all or in one window ("today", "yesterday", "week", "month")."""
    from src.models import Business
    q = db.query(Business.category, func.count()).group_by(Business.category)
    if span in ("today", "yesterday", "week", "month"):
        w = _windows()
        q = q.filter(Business.discovered_at >= w[span])
        if span == "yesterday":
            q = q.filter(Business.discovered_at < w["today"])
    out: Dict[str, int] = {}
    for name, n in q.all():
        key = (name or "").strip() or "Unknown"
        out[key] = out.get(key, 0) + int(n or 0)
    return out


def _templates(db):
    from src.models import WhatsAppTemplate as T
    rows = db.query(T.status, func.count()).group_by(T.status).all()
    by = {}
    for st, n in rows:
        by[(st or "?").upper()] = by.get((st or "?").upper(), 0) + int(n)
    return {"by_status": by, "approved": by.get("APPROVED", 0) + by.get("ACTIVE", 0),
            "rejected": by.get("REJECTED", 0), "pending": by.get("PENDING", 0) + by.get("SUBMITTED", 0) + by.get("IN_APPEAL", 0),
            "total": sum(by.values())}


def _campaigns(db):
    from src.models.whatsapp import WhatsAppCampaign as K, WhatsAppCampaignRecipient as R
    w = _windows()
    out = {"campaigns": _by_window(db, K.created_at)}
    for name, since in (("week", w["week"]), ("today", w["today"])):
        q = db.query(func.coalesce(func.sum(K.successful_count), 0), func.coalesce(func.sum(K.failed_count), 0),
                     func.coalesce(func.sum(K.total_contacts), 0)).filter(K.created_at >= since).one()
        out[f"sent_{name}"], out[f"failed_{name}"], out[f"contacts_{name}"] = (int(x or 0) for x in q)
    last = db.query(K).order_by(K.created_at.desc()).first()
    if last is not None:
        delivered = int(db.query(func.count()).select_from(R).filter(R.campaign_id == last.campaign_id,
                                                                  R.delivered_at.isnot(None)).scalar() or 0)
        read = int(db.query(func.count()).select_from(R).filter(R.campaign_id == last.campaign_id,
                                                             R.read_at.isnot(None)).scalar() or 0)
        out["last"] = {"status": last.status, "contacts": last.total_contacts or 0, "sent": last.successful_count or 0,
                       "failed": last.failed_count or 0, "skipped": last.skipped_count or 0,
                       "pending": last.pending_count or 0, "delivered": delivered, "read": read,
                       "at": (last.created_at.isoformat() if last.created_at else None),
                       # The campaign's own label, written by the team (never a person's name):
                       # shown in the card, never put in Claude's prompt.
                       "name": last.name}
    return out


# whatsapp_messages.direction is "IN" or "OUT" (models/inbox.py, String(3)), as inbox.py writes it.
INBOUND = "IN"


def _replies(db):
    from src.models.inbox import WhatsAppMessage as M
    out = _by_window(db, M.created_at, M.direction == INBOUND)
    w = _windows()
    spans = {"today": (w["today"], None), "yesterday": (w["yesterday"], w["today"]), "week": (w["week"], None),
             "month": (w["month"], None), "total": (None, None)}
    for name, (a, b) in spans.items():
        out[f"people_{name}"] = int(db.query(func.count(func.distinct(M.phone))).filter(
            M.direction == INBOUND, *([M.created_at >= a] if a is not None else []),
            *([M.created_at < b] if b is not None else [])).scalar() or 0)
    return out


def _attention(db):
    from src.models.inbox import WhatsAppConversation as C
    need = int(db.query(func.count()).select_from(C).filter(C.needs_attention.is_(True)).scalar() or 0)
    handled = int(db.query(func.count()).select_from(C).filter(C.handled_by.isnot(None)).scalar() or 0)
    paused = int(db.query(func.count()).select_from(C).filter(C.bot_paused.is_(True)).scalar() or 0)
    return {"needs_attention": need, "with_a_person": handled, "bot_paused": paused}


def _scraping(db):
    from sqlalchemy import case
    from src.models import Business, Job
    w = _windows()
    names = ("today", "yesterday", "week", "month")
    # One pass over businesses: every state's and district's count, in all and by window.
    rows = db.query(Business.state, Business.district, func.count(),
                    *[func.sum(case((Business.discovered_at >= w[n], 1), else_=0)) for n in names]
                    ).group_by(Business.state, Business.district).all()
    spans = ("total",) + names
    zero = lambda: dict.fromkeys(spans, 0)
    out, by_state, districts = zero(), {}, {}
    for state, district, *ns in rows:
        ns = [int(x or 0) for x in ns]
        ns[2] -= ns[1]   # yesterday's IST day only
        st = by_state.setdefault(state or "Unknown", zero())
        di = districts.setdefault((district or "").strip().lower(), {"name": (district or "").strip(), **zero()})
        for span, n in zip(spans, ns):
            out[span] += n
            st[span] += n
            di[span] += n
    districts.pop("", None)
    jobs = dict((st or "?", int(n)) for st, n in db.query(Job.status, func.count()).group_by(Job.status).all())
    # When scraping ran today (IST): the first and the latest job attempt.
    first, latest = db.query(func.min(Job.last_attempt_at), func.max(Job.last_attempt_at)).filter(
        Job.last_attempt_at >= w["today"]).one()
    out["first_today"], out["latest_today"] = _ist_clock(first), _ist_clock(latest)
    out.update({"by_state": sorted([[s, c["total"]] for s, c in by_state.items()], key=lambda r: -r[1]),
                "state_spans": by_state, "districts": districts, "jobs": jobs})
    try:
        from src.models.autopilot import DiscoveryRound as RD
        last = db.query(RD).order_by(RD.created_at.desc()).first()
        if last is not None:
            out["autopilot"] = {"state": last.state, "status": last.status, "batches_done": last.batches_done}
    except Exception:
        db.rollback()
    return out


def _ist_clock(at) -> Optional[str]:
    """"09:41" (IST) for a stored time; None for none."""
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(IST).strftime("%H:%M")


def _sent(db):
    """Campaign messages by when they went out (whatsapp_campaign_recipients.sent_at), counted as the
    Daily Brief counts "Messages sent"; delivered and read are of those messages, failed by when
    the send failed."""
    from src.models.whatsapp import WhatsAppCampaignRecipient as R
    w = _windows()
    spans = {"today": (w["today"], None), "yesterday": (w["yesterday"], w["today"]),
             "week": (w["week"], None), "month": (w["month"], None), "total": (None, None)}

    def n(col, a, b, *extra):
        return int(db.query(func.count()).select_from(R).filter(
            col >= a if a is not None else col.isnot(None), *([col < b] if b is not None else []), *extra).scalar() or 0)

    return {name: {"sent": n(R.sent_at, a, b), "delivered": n(R.sent_at, a, b, R.delivered_at.isnot(None)),
                   "read": n(R.sent_at, a, b, R.read_at.isnot(None)), "failed": n(R.failed_at, a, b)}
            for name, (a, b) in spans.items()}


def _workers(db):
    from src.models.inbox import WhatsAppInboundTask as I, WhatsAppOutboundIntent as O
    from src.models.work_queue import QueuedTask as Q
    from src.services import agent_controls as ac
    now = _now()
    group = lambda col: {(k or "?"): int(n) for k, n in db.query(col, func.count()).group_by(col).all()}
    inbound = group(I.status)
    stale = int(db.query(func.count()).select_from(I).filter(I.status == "PROCESSING", I.lease_expires_at < now).scalar() or 0)
    st = ac.state(db)["agents"]
    return {"queue": group(Q.status), "inbound": inbound, "inbound_stale": stale, "outbound": group(O.state),
            "agents_on": sum(1 for a in st if a["enabled"]), "agents": len(st)}


def _claude(db):
    from src.services import claude_budget, disha_chat
    st = disha_chat.claude_status(db)
    s = claude_budget.summary(db)
    return {**st, "room_now": s["room_now"], "tokens_today": s["today_ist"]["tokens"],
            "tokens_per_day": s["limits"]["tokens_per_day"]}


METRICS: Dict[str, Tuple[Callable, str]] = {
    # metric: (how it is counted, the screen it comes from)
    "leads": (_leads, "applications"), "documents": (_documents, "applications"),
    "applications": (_applications, "applications"), "qualified": (_qualified, "applications"),
    "templates": (_templates, "whatsapp-templates"), "campaigns": (_campaigns, "whatsapp-history"),
    "sent": (_sent, "whatsapp-history"),
    "replies": (_replies, "whatsapp-inbox"), "attention": (_attention, "whatsapp-inbox"),
    "scraping": (_scraping, "dashboard"), "workers": (_workers, "agent-quality"), "claude": (_claude, "agent-quality"),
}


def count(db: Session, metric: str):
    return _safe(db, lambda: METRICS[metric][0](db))


def today_tiles(db: Session, user) -> Dict[str, Optional[int]]:
    """Today's (IST) numbers on the chat's welcome card, with yesterday's beside them (early in the
    day "today" is mostly 0): leads (documents submitted), people who wrote to us, campaign
    messages sent (by when they went out, as the Daily Brief and the "sent" answer count them),
    and chats waiting for a person now. One cheap count each, read every time the chat opens.
    None where this account may not open the screen the number comes from, or it could not be read."""
    from src.models.inbox import WhatsAppConversation as C, WhatsAppMessage as M
    from src.models.whatsapp import WhatsAppCampaignRecipient as R
    w = _windows()
    today, yday = w["today"], w["yesterday"]

    def window(col, a, b):
        return [col >= a] + ([col < b] if b is not None else [])

    tiles = {
        "leads": ("applications", lambda a, b: db.query(func.count()).select_from(C).filter(
            *window(C.documents_submitted_at, a, b))),
        "replied": ("whatsapp-inbox", lambda a, b: db.query(func.count(func.distinct(M.phone))).filter(
            M.direction == INBOUND, *window(M.created_at, a, b))),
        "sent": ("whatsapp-history", lambda a, b: db.query(func.count()).select_from(R).filter(
            *window(R.sent_at, a, b))),
    }
    out: Dict[str, Optional[int]] = {}
    for key, (tab, q) in tiles.items():
        seen = may_see(user, tab)
        out[key] = _safe(db, lambda: int(q(today, None).scalar() or 0)) if seen else None
        out[f"{key}_yesterday"] = _safe(db, lambda: int(q(yday, today).scalar() or 0)) if seen else None
    out["attention"] = _safe(db, lambda: int(db.query(func.count()).select_from(C).filter(
        C.needs_attention.is_(True)).scalar() or 0)) if may_see(user, "whatsapp-inbox") else None
    return out


# --- Which number the question asks for ------------------------------------------------------

NOUNS: List[Tuple[str, Set[str]]] = [
    # In this order: the first that matches wins ("qualified leads" are not "leads").
    ("qualified", {"qualified", "strongly", "qualify"}),
    ("claude", {"claude"}),
    ("documents", {"document", "documents", "dastavej", "upload", "uploads", "uploaded", "jama", "submitted", "submit"}),
    ("applications", {"application", "applications", "applied", "applicant", "applicants", "aavedan", "form", "kiosk"}),
    ("attention", {"attention", "handover", "escalated", "escalation", "takeover", "waiting", "unanswered", "unread"}),
    ("replies", {"reply", "replies", "replied", "jawab", "inbound", "responded", "response", "responses", "received", "came",
                 "receive", "incoming", "wrote"}),
    ("templates", {"template", "templates"}),
    # Messages that went out, by when (whatsapp_campaign_recipients.sent_at), as the Daily Brief counts them.
    ("sent", {"sent", "send", "bheje", "bheja", "bheji", "bhejte", "bhejna", "delivered", "delivery", "deliver"}),
    ("campaigns", {"campaign", "campaigns", "broadcast"}),
    ("leads", {"lead", "leads"}),
    ("scraping", {"scraping", "scrape", "scraped", "business", "businesses", "dukaan", "dukan", "shop", "shops",
                  "discovery", "state", "states", "district", "districts", "autopilot", "batch", "batches"}),
    ("workers", {"worker", "workers", "queue", "queues", "stuck", "backlog", "outbox", "inbound"}),
]
# Words that name a metric only when no other noun does: "how many leads came in" is leads, "templates waiting
# for approval" are templates; "how many came in today" / "chats waiting" still are replies / attention.
WHEN_WORDS = {"baje", "time", "kab", "when", "start", "started", "shuru", "begin", "began", "timing"}
WEAK_NOUN_WORDS = {"came", "received", "receive", "incoming", "wrote", "waiting"}
VOCAB = set().union(*(n for _, n in NOUNS)) | LIVE_COUNT | TIME | STATUS | {"approved", "rejected", "pending"}


def wants_live(ws: List[str], question: str) -> Optional[str]:
    """The metric a question asks the live number of, or None."""
    q = _stemset(ws)
    counting = bool(q & LIVE_COUNT) or ({"how", "many"} <= q) or ({"how", "much"} <= q)
    timed = bool(q & TIME) or _window_asked(q, " ".join(ws)) is not None
    status = bool(q & STATUS) or ({"how", "did"} <= q) or ({"how", "is"} <= q and bool(q & {"doing", "going"}))
    # "Which chats need attention?" asks for the list the Inbox keeps, not for why or how.
    status = status or (bool(q & {"attention", "handover", "escalated", "unanswered"})
                        and bool(q & {"which", "who", "need", "kaun", "kaunsi", "konsi", "kis", "kisko"})
                        and not q & {"why", "kyun", "kyu", "kyon", "how", "kaise"})
    # "aaj scraping kitne baje shuru hui", "scraping chal rahi hai kya" (2 Jan 2027): when it ran, and whether it runs.
    status = status or (bool(q & SCRAPING_NOUNS) and bool(q & (WHEN_WORDS | {"chal", "chalu", "running", "active"})))
    # "businesses in haryana" asks for a number without saying "how many".
    counting = counting or (bool(q & SCRAPING_NOUNS) and state_named(ws) is not None and not q & (WHY | HOW | {"how"}))
    if not (counting or timed or status):
        return None
    howto = not (counting or status) and bool(q & ({"how"} | HOW))
    strong = {m for m, n in NOUNS if (q & n) - WEAK_NOUN_WORDS}
    if "waiting" in q and q & {"reply", "replies", "jawab", "response", "responses", "answer"}:
        strong.add("attention")   # "waiting for a reply" is a chat that needs attention
    for metric, nouns in NOUNS:
        if q & nouns and (not strong or metric in strong):
            if q & CODE and not (metric == "workers" and q & {"health", "healthy", "stuck", "queue", "backlog"}):
                return None
            if metric == "workers" and not (q & {"health", "healthy", "stuck", "queue", "backlog", "pending", "status",
                                                  "failed", "failing", "outbox"} or counting):
                return None
            if metric == "claude" and not (q & {"budget", "left", "bache", "baki", "remaining", "sawal", "question",
                                                 "questions", "call", "calls", "used", "token", "tokens", "bridge",
                                                 "running", "available", "working"} or counting):
                return None
            if metric == "applications" and q & {"form"} and not (q & {"kiosk", "application", "applications", "aavedan"}):
                return None
            # "How did the last campaign do?" / "kitne campaign bheje" are the campaign card; "How do I send…" is a how-to.
            if metric == "sent" and ((q & {"campaign", "campaigns", "broadcast"} and not q & {"message", "messages", "msg", "msgs"})
                                     or howto):
                continue
            # "How many campaign messages went out?" counts the messages; "the last campaign's messages" is the campaign.
            if metric == "campaigns" and q & {"message", "messages", "msg", "msgs"} and not _asks_last(q):
                return "sent"
            return metric
    # "aaj kitne messages gaye", "how many messages failed": messages with no other noun are the
    # campaign messages that went out; "kitne message aaye" are the ones that came in.
    if q & {"message", "messages"} and not (q & CODE or howto):
        return "replies" if q & {"aaye", "aayi", "aaya", "aate", "aati", "mile", "mila", "mili"} else "sent"
    return None


SCRAPING_NOUNS = next(n for m, n in NOUNS if m == "scraping")
# Which figure of the campaign messages a question asks for, the first that matches.
SENT_FIELDS = (("failed", {"fail", "failed", "failing", "failure", "failures", "undelivered", "error", "errors", "bounced"}),
               ("read", {"read", "padhe", "padha", "padhi", "seen", "opened"}),
               ("delivered", {"deliver", "delivered", "delivery", "pahunche", "pahuncha", "pahunchi"}))
TEMPLATE_FIELDS = (("rejected", {"reject", "rejected", "rejection", "declined"}),
                   ("pending", {"pending", "waiting", "submitted", "review", "baki", "bache", "atke"}),
                   ("approved", {"approve", "approved", "active", "live"}))
# "how many campaigns" counts campaigns; "the last campaign" / "campaign results" is the last one's result.
LAST_WORDS = {"last", "latest", "pichla", "pichhla", "pichhle", "previous", "recent", "result", "results", "perform",
              "performance", "performed", "kaisa", "kaisi", "raha", "rahi", "gaya", "reach", "reached", "status", "did"}


# Words the typo fixer must leave alone ("messages" is not "messaged", "approve" is not "approved").
VOCAB |= set().union(*(w for _, w in SENT_FIELDS + TEMPLATE_FIELDS)) | LAST_WORDS | {
    "message", "messages", "approve", "submit", "create", "mask", "masking", "people", "person"}


# "last 7 days", "pichhle hafte": the word "last" belongs to the span, not to "the last campaign".
SPAN_WORDS = {"week", "weeks", "month", "months", "day", "days", "din", "hafte", "hafta", "mahine", "mahina", "7", "30",
              "seven", "thirty", "saat", "tees"}


def _asks_last(q: Set[str]) -> bool:
    hit = q & LAST_WORDS
    if hit and q & SPAN_WORDS:
        hit -= {"last", "latest", "pichla", "pichhla", "pichhle", "pichle", "previous", "recent", "past"}
    return bool(hit)


def _field(q: Set[str], fields) -> Optional[str]:
    return next((name for name, ws_ in fields if q & ws_), None)


# Spans said in words ("last 7 days", "pichhle 30 din", "ab tak", "so far"), on the question's
# words (Devanagari already romanised: "अब तक" is "ab tak").
_WEEK_RX = re.compile(r"\b(7|seven|saat)\s+(days?|din)\b|\blast\s+week\b|\bpichh?le\s+hafte\b")
_MONTH_RX = re.compile(r"\b(30|thirty|tees)\s+(days?|din)\b|\blast\s+month\b|\bpichh?le\s+mahine\b")
_TOTAL_RX = re.compile(r"\b(total|overall|kul|ever|so\s+far|till\s+now|until\s+now|up\s+to\s+now|to\s+date|all\s+time|in\s+all|"
                       r"(aaj|ab|abhi)\s+tak|shuru\s+se)\b")


KAL_PAST = {"the", "thi", "tha", "hue", "hui", "hua", "aaye", "aayi", "mile", "kiye", "gaye", "gaya", "gayi", "bheje",
            "bheja", "bheji", "kiya", "aaya"}
# "kal" is also tomorrow: a question that looks ahead is not about yesterday's numbers.
KAL_AHEAD = {"tomorrow", "hoga", "hogi", "honge", "hoge", "karenge", "karega", "karegi", "karunga", "karungi", "bhejenge",
             "bhejega", "bhejegi", "bhejunga", "bhejungi", "bhejna", "bhejni", "karna", "karni", "jayega", "jayegi", "jayenge",
             "jaega", "jaegi", "jaenge", "aayega", "aayegi", "aayenge", "milega", "milegi", "milenge", "will", "plan", "schedule"}


def _window_asked(q: Set[str], text: str = "", counting: bool = False) -> Optional[str]:
    """The span a question asks about: today and yesterday by the IST day, week = the last 7 days,
    month = the last 30 days, total = everything so far; None when it names none. In a question already
    known to ask for a live number (counting), a bare "kal" is yesterday: "kal kitne qualified leads?"."""
    text = f" {text} "
    if q & {"yesterday"} or ("kal" in q and (q & KAL_PAST or (counting and not q & KAL_AHEAD))):
        return "yesterday"
    if q & {"today", "aaj", "tonight", "morning"} and not re.search(r"\baaj\s+tak\b", text):
        return "today"
    if q & {"week", "hafte", "hafta", "weekly"} or _WEEK_RX.search(text):
        return "week"
    if q & {"month", "mahine", "mahina"} or _MONTH_RX.search(text):
        return "month"
    if _TOTAL_RX.search(text):
        return "total"
    return None


# --- Cards ----------------------------------------------------------------------------------

def _fmt(n) -> str:
    return f"{int(n or 0):,}"


def _as_of() -> str:
    return _now().astimezone(IST).strftime("%d %b %Y, %H:%M IST")


WINDOW_WORDS = {"today": ("today", "aaj", "आज"), "yesterday": ("yesterday", "kal", "कल"), "week": ("in the last 7 days", "pichhle 7 din mein", "पिछले 7 दिन में"),
                "month": ("in the last 30 days", "pichhle 30 din mein", "पिछले 30 दिन में"),
                "total": ("in all, so far", "ab tak kul", "अब तक कुल")}
# The numbers a state name cannot narrow here (they are counted for all states together).
BY_ALL_STATES = {"leads", "documents", "applications", "qualified", "replies", "sent", "campaigns", "attention"}


def _place(d: dict, ws: List[str]) -> Optional[dict]:
    """The state or district a scraping question names, with its counts by window."""
    st = state_named(ws)
    if st:
        out = {"kind": "state", "name": st, **dict.fromkeys(("total", "today", "yesterday", "week", "month"), 0)}
        for s, spans in d.get("state_spans", {}).items():
            if (s or "").strip().lower() == st.lower():
                for k in ("total", "today", "yesterday", "week", "month"):
                    out[k] += spans[k]
        return out
    districts = d.get("districts") or {}
    for n in (3, 2, 1):
        for i in range(len(ws) - n + 1):
            gram = " ".join(ws[i:i + n])
            if len(gram) >= 4 and gram in districts and gram not in VOCAB:
                return {"kind": "district", **districts[gram]}
    return None


def live_card(db: Session, metric: str, ws: List[str], lang: str, user, question: str = "") -> Optional[dict]:
    from src.services import disha_chat as dc
    idx = __import__("src.services.disha_chat_index", fromlist=["get"]).get()
    L = dc.L
    tab = METRICS[metric][1]
    link = dc._tab_link(idx, tab)
    if not may_see(user, tab):
        label = link["label"] if link else tab
        return dc._card(lang, L(lang, f"Your account does not open **{label}**, so I cannot show its numbers. Ask the admin for access.",
                                f"Aapka account **{label}** nahi khol sakta, isliye uske numbers nahi dikha sakti. Admin se access maangiye.",
                                f"आपका अकाउंट **{label}** नहीं खोल सकता, इसलिए उसके नंबर नहीं दिखा सकती। एडमिन से access माँगिए।"),
                        intent=f"live_{metric}", live={"metric": metric, "hidden": True})
    data = count(db, metric)
    if data is None:
        return dc._card(lang, L(lang, f"I could not read these numbers just now. They are on **{link['label'] if link else tab}**.",
                                f"Ye numbers abhi nahi padh paayi. Ye **{link['label'] if link else tab}** par hain.",
                                f"ये नंबर अभी नहीं पढ़ पाई। ये **{link['label'] if link else tab}** पर हैं।"),
                        links=[link] if link else [], intent=f"live_{metric}", live={"metric": metric, "error": True})
    q = _stemset(ws)
    win = _window_asked(q, " ".join(ws), counting=True)
    if metric == "scraping":
        data = dict(data, place=_place(data, ws))
    builder = _CARDS[metric]
    text, stat, table, extra_links = builder(data, lang, win, q, question)
    text = text[:1].upper() + text[1:]   # Hinglish answers open with "aaj" / "pichhle 7 din"
    state = state_named(ws) if metric in BY_ALL_STATES else None
    if state:   # "Punjab mein kitne leads": say plainly that the number is not Punjab's own
        text += " " + L(lang, f"(This is for all states together: this answer does not split it by state, so it is not {state}'s own number.)",
                        f"(Ye sab states ka milakar hai: ye jawab state-wise nahi baantta, isliye ye sirf {state} ka number nahi hai.)",
                        f"(यह सभी राज्यों का मिलाकर है: यह जवाब राज्य के हिसाब से नहीं बाँटता, इसलिए यह सिर्फ़ {state} का नंबर नहीं है।)")
    links = [l for l in [link] + [dc._tab_link(idx, t) for t in extra_links] if l]
    links = [l for i, l in enumerate(links) if l["tab"] not in [x["tab"] for x in links[:i]]]
    text += " " + L(lang, f"_(as of {_as_of()})_", f"_({_as_of()} tak)_", f"_({_as_of()} तक)_")
    return dc._card(lang, text, stat=stat, table=table, links=links, intent=f"live_{metric}",
                    sources=[f"live: {metric}"], live={"metric": metric, "window": win, "as_of": _now().isoformat()})


def _windowed(data, lang, win, noun_en, noun_hing, noun_hi):
    from src.services.disha_chat import L
    if win:
        en, hing, hi = WINDOW_WORDS[win]
        n = data.get(win, 0)
        return L(lang, f"**{_fmt(n)} {noun_en}** {en}.", f"{hing} **{_fmt(n)} {noun_hing}**.", f"{hi} **{_fmt(n)} {noun_hi}**।"), n
    return (L(lang, f"**{_fmt(data['today'])} {noun_en}** today, {_fmt(data['week'])} in the last 7 days, {_fmt(data['total'])} in all.",
              f"Aaj **{_fmt(data['today'])} {noun_hing}**, pichhle 7 din mein {_fmt(data['week'])}, kul {_fmt(data['total'])}.",
              f"आज **{_fmt(data['today'])} {noun_hi}**, पिछले 7 दिन में {_fmt(data['week'])}, कुल {_fmt(data['total'])}।"),
            data["today"])


def _window_table(data):
    return {"columns": ["Period", "Count"], "rows": [["Today (IST)", data["today"]], ["Yesterday (IST)", data.get("yesterday", 0)], ["Last 7 days", data["week"]],
                                                     ["Last 30 days", data["month"]], ["All time", data["total"]]]}


def _c_leads(d, lang, win, q, question):
    from src.services.disha_chat import L
    text, n = _windowed(d, lang, win, "leads (documents submitted)", "leads (documents submit kiye)", "लीड (डॉक्यूमेंट जमा किए)")
    return text, {"value": n, "label": "leads" + (f" {win}" if win else " today"), "icon": "how_to_reg"}, _window_table(d), ["whatsapp-insights"]


def _c_documents(d, lang, win, q, question):
    from src.services.disha_chat import L
    p = d["people"] or {"today": 0, "week": 0, "total": 0, "month": 0, "yesterday": 0}
    w = win or "today"
    words = WINDOW_WORDS[w]
    one_p, one_f = p[w] == 1, d[w] == 1   # "1 person" / "1 file", not "1 people" / "1 files"
    text = L(lang, f"**{_fmt(p[w])} {'person' if one_p else 'people'} submitted their documents** {words[0]} "
                   f"({_fmt(d[w])} {'file' if one_f else 'files'} uploaded).",
             f"{words[1]} **{_fmt(p[w])} {'person' if one_p else 'logon'} ne documents submit kiye** "
             f"({_fmt(d[w])} {'file' if one_f else 'files'} upload hui).",
             f"{words[2]} **{_fmt(p[w])} {'व्यक्ति' if one_p else 'लोगों'} ने डॉक्यूमेंट जमा किए** "
             f"({_fmt(d[w])} {'फ़ाइल अपलोड हुई' if one_f else 'फ़ाइलें अपलोड हुईं'})।")
    table = {"columns": ["Period", "People (documents submitted)", "Files uploaded"],
             "rows": [["Today (IST)", p["today"], d["today"]], ["Last 7 days", p["week"], d["week"]],
                      ["Yesterday (IST)", p["yesterday"], d["yesterday"]],
                      ["Last 30 days", p["month"], d["month"]], ["All time", p["total"], d["total"]]]}
    return text, {"value": p[w], "label": f"documents submitted {w}", "icon": "description"}, table, []


def _c_applications(d, lang, win, q, question):
    from src.services.disha_chat import L
    text, n = _windowed(d, lang, win, "applications started in DISHA's chat", "applications DISHA ke chat mein shuru hui",
                        "आवेदन DISHA की चैट में शुरू हुए")
    k = d.get("kiosk")
    if k:
        text += " " + L(lang, f"The Kiosk Application Form has {_fmt(k['ours'])} rows from AutoGMap/DISHA ({_fmt(k['rows'])} in all, as last read).",
                        f"Kiosk Application Form par AutoGMap/DISHA ki {_fmt(k['ours'])} rows hain (kul {_fmt(k['rows'])}, aakhri baar padhne par).",
                        f"Kiosk Application Form पर AutoGMap/DISHA की {_fmt(k['ours'])} पंक्तियाँ हैं (कुल {_fmt(k['rows'])})।")
    else:
        text += " " + L(lang, "The Kiosk form's own rows are counted on Applications.", "Kiosk form ki rows Applications par gini jaati hain.",
                        "Kiosk form की पंक्तियाँ Applications पर गिनी जाती हैं।")
    table = _window_table(d)
    if k:
        table["rows"].append(["Kiosk form rows (AutoGMap/DISHA)", k["ours"]])
    return text, {"value": n, "label": "applications" + (f" {win}" if win else " today"), "icon": "assignment"}, table, []


def _c_qualified(d, lang, win, q, question):
    from src.services.disha_chat import L
    if "strongly" in q:
        s, t = d["strongly"], d["total"]
        text = L(lang, f"**{_fmt(s)} {'lead is' if s == 1 else 'leads are'} strongly qualified**, of {_fmt(t)} qualified in all.",
                 f"**{_fmt(s)} {'lead' if s == 1 else 'leads'} strongly qualified {'hai' if s == 1 else 'hain'}**, kul {_fmt(t)} qualified mein se.",
                 f"**{_fmt(s)} लीड strongly qualified {'है' if s == 1 else 'हैं'}**, कुल {_fmt(t)} क्वालिफाइड में से।")
        return text, {"value": s, "label": "strongly qualified leads", "icon": "verified"}, _window_table(d), []
    text, n = _windowed(d, lang, win, "qualified leads", "qualified leads", "क्वालिफाइड लीड")
    text += " " + L(lang, f"{_fmt(d['strongly'])} of all are strongly qualified.", f"Kul mein se {_fmt(d['strongly'])} strongly qualified hain.",
                    f"कुल में से {_fmt(d['strongly'])} strongly qualified हैं।")
    return text, {"value": n if win else d["total"], "label": "qualified leads" + (f" {win}" if win else ""), "icon": "verified"}, \
        _window_table(d), []


def _c_templates(d, lang, win, q, question):
    from src.services.disha_chat import L
    f = _field(q, TEMPLATE_FIELDS) or "approved"   # the status asked about leads the answer
    words = {"approved": ("approved", "approved", "अप्रूव"), "pending": ("waiting for Meta", "Meta ke paas pending", "Meta के पास बाकी"),
             "rejected": ("rejected", "rejected", "रिजेक्ट")}
    n = d[f]
    head = L(lang, f"**{_fmt(n)} {'template is' if n == 1 else 'templates are'} {words[f][0]}**",
             f"**{_fmt(n)} {'template' if n == 1 else 'templates'} {words[f][1]} {'hai' if n == 1 else 'hain'}**",
             f"**{_fmt(n)} टेम्पलेट {words[f][2]} {'है' if n == 1 else 'हैं'}**")
    i = {"en": 0, "hinglish": 1, "hi": 2}.get(lang, 0)
    rest = ", ".join(f"{_fmt(d[k])} {words[k][i]}" for k in ("approved", "pending", "rejected") if k != f)
    text = head + L(lang, f"; {rest} ({_fmt(d['total'])} in all).", f"; {rest} (kul {_fmt(d['total'])}).", f"; {rest} (कुल {_fmt(d['total'])})।")
    table = {"columns": ["Status", "Templates"], "rows": sorted([[k, v] for k, v in d["by_status"].items()], key=lambda r: -r[1])}
    return text, {"value": n, "label": f"{f} templates", "icon": "fact_check"}, table, ["whatsapp-studio"]


def _c_sent(d, lang, win, q, question):
    from src.services.disha_chat import L
    w = win if win in d else "today"
    words = WINDOW_WORDS[w]
    s, dl, rd, fl = (d[w][k] for k in ("sent", "delivered", "read", "failed"))
    y = d["yesterday"]["sent"]
    one, one_f, one_y = s == 1, fl == 1, y == 1
    f = _field(q, SENT_FIELDS)
    if f is None and q & {"not", "couldn", "couldnt", "cannot", "cant", "nahi", "nahin"} and \
            q & {"sent", "send", "go", "went", "gaye", "gaya", "gayi", "ja", "bheje", "bheja", "bheji", "delivered"} and \
            not q & {"yet", "pending", "queue", "queued", "baki", "bache", "abhi"}:
        f = "failed"   # "messages that could not be sent", "kitne messages nahi gaye"
    if f == "failed":
        en = f"**{_fmt(fl)} campaign {'message' if one_f else 'messages'} could not be sent** {words[0]} ({_fmt(s)} went out)."
        hing = f"{words[1]} **{_fmt(fl)} campaign {'message nahi ja paaya' if one_f else 'messages nahi ja paaye'}** ({_fmt(s)} gaye)."
        hi = f"{words[2]} **{_fmt(fl)} कैंपेन मैसेज नहीं जा {'पाया' if one_f else 'पाए'}** ({_fmt(s)} गए)।"
    elif f in ("read", "delivered") and s:
        n, other = (rd, dl) if f == "read" else (dl, rd)
        en = (f"**{_fmt(n)} of the {_fmt(s)} campaign messages** sent {words[0]} {'were read' if f == 'read' else 'were delivered'} "
              f"({_fmt(other)} {'delivered' if f == 'read' else 'read'} so far).")
        hing = (f"{words[1]} gaye {_fmt(s)} campaign messages mein se **{_fmt(n)} {'read' if f == 'read' else 'deliver'} hue** "
                f"(abhi tak {_fmt(other)} {'delivered' if f == 'read' else 'read'}).")
        hi = (f"{words[2]} गए {_fmt(s)} कैंपेन मैसेज में से **{_fmt(n)} {'पढ़े गए' if f == 'read' else 'पहुँचे'}** "
              f"(अब तक {_fmt(other)} {'पहुँचे' if f == 'read' else 'पढ़े गए'})।")
    if f == "failed" or (f in ("read", "delivered") and s):
        stat = {"value": d[w][f], "label": f"messages {f} " + {"today": "today", "yesterday": "yesterday", "week": "in 7 days",
                                                               "month": "in 30 days", "total": "in all"}[w], "icon": "send"}
        return L(lang, en, hing, hi), stat, _sent_table(d), ["whatsapp-campaign"]
    if s:
        en = f"**{_fmt(s)} campaign {'message' if one else 'messages'} went out** {words[0]}: {_fmt(dl)} delivered, {_fmt(rd)} read so far."
        hing = f"{words[1]} **{_fmt(s)} campaign {'message gaya' if one else 'messages gaye'}**: abhi tak {_fmt(dl)} delivered, {_fmt(rd)} read."
        hi = f"{words[2]} **{_fmt(s)} कैंपेन मैसेज {'गया' if one else 'गए'}**: अब तक {_fmt(dl)} पहुँचे, {_fmt(rd)} पढ़े गए।"
    else:
        en = f"**No campaign messages went out** {words[0]}."
        hing = f"{words[1]} **koi campaign message nahi gaya**."
        hi = f"{words[2]} **कोई कैंपेन मैसेज नहीं गया**।"
    if fl:
        en += f" {_fmt(fl)} could not be sent."
        hing += f" {_fmt(fl)} {'nahi ja paaya' if one_f else 'nahi ja paaye'}."
        hi += f" {_fmt(fl)} नहीं जा {'पाया' if one_f else 'पाए'}।"
    if w == "today":
        en += f" Yesterday: {_fmt(y)} sent."
        hing += f" Kal: {_fmt(y)} {'gaya' if one_y else 'gaye'}."
        hi += f" कल: {_fmt(y)} {'गया' if one_y else 'गए'}।"
    stat_label = {"today": "messages sent today", "yesterday": "messages sent yesterday",
                  "week": "messages sent in 7 days", "month": "messages sent in 30 days", "total": "messages sent in all"}[w]
    return L(lang, en, hing, hi), {"value": s, "label": stat_label, "icon": "send"}, _sent_table(d), ["whatsapp-campaign"]


def _sent_table(d):
    return {"columns": ["Period", "Sent", "Delivered", "Read", "Failed"],
            "rows": [[label, d[k]["sent"], d[k]["delivered"], d[k]["read"], d[k]["failed"]]
                     for k, label in (("today", "Today (IST)"), ("yesterday", "Yesterday"), ("week", "Last 7 days"),
                                      ("month", "Last 30 days"), ("total", "All time")) if k in d]}


def _c_campaigns(d, lang, win, q, question):
    from src.services.disha_chat import L
    last = d.get("last")
    c = d["campaigns"]
    if (q & LIVE_COUNT or {"how", "many"} <= q) and not _asks_last(q):   # "how many campaigns (this month)"
        w = win or "total"
        n = c[w]
        en, hing, hi = WINDOW_WORDS[w]
        text = L(lang, f"**{_fmt(n)} {'campaign' if n == 1 else 'campaigns'}** {en} (counted by when each was created, any status): "
                       f"{_fmt(c['week'])} in the last 7 days, {_fmt(c['month'])} in the last 30 days, {_fmt(c['total'])} in all.",
                 f"{hing} **{_fmt(n)} {'campaign' if n == 1 else 'campaigns'}** (banne ki tareekh se, har status): "
                 f"pichhle 7 din mein {_fmt(c['week'])}, 30 din mein {_fmt(c['month'])}, kul {_fmt(c['total'])}.",
                 f"{hi} **{_fmt(n)} कैंपेन** (बनने की तारीख़ से, हर स्टेटस): पिछले 7 दिन में {_fmt(c['week'])}, 30 दिन में "
                 f"{_fmt(c['month'])}, कुल {_fmt(c['total'])}।")
        return text, {"value": n, "label": "campaigns" + {"total": " in all", "week": " in 7 days", "month": " in 30 days",
                                                         "today": " today", "yesterday": " yesterday"}[w], "icon": "campaign"}, \
            _window_table(c), ["whatsapp-campaign", "whatsapp-insights"]
    if not last:
        return L(lang, "No campaign has been sent yet.", "Abhi tak koi campaign nahi bheja gaya.", "अभी तक कोई कैंपेन नहीं भेजा गया।"), \
            {"value": 0, "label": "campaigns", "icon": "campaign"}, None, ["whatsapp-campaign"]
    text = L(lang,
             f"The last campaign ({last['status']}) reached **{_fmt(last['sent'])} of {_fmt(last['contacts'])}** contacts: "
             f"{_fmt(last['delivered'])} delivered, {_fmt(last['read'])} read, {_fmt(last['failed'])} failed, {_fmt(last['skipped'])} skipped. "
             f"{_fmt(c['week'])} {'campaign' if c['week'] == 1 else 'campaigns'} in the last 7 days sent {_fmt(d['sent_week'])} "
             f"{'message' if d['sent_week'] == 1 else 'messages'} ({_fmt(d['failed_week'])} failed).",
             f"Pichhla campaign ({last['status']}) **{_fmt(last['contacts'])} mein se {_fmt(last['sent'])}** contacts tak pahuncha: "
             f"{_fmt(last['delivered'])} delivered, {_fmt(last['read'])} read, {_fmt(last['failed'])} fail, {_fmt(last['skipped'])} skip. "
             f"Pichhle 7 din mein {_fmt(c['week'])} {'campaign' if c['week'] == 1 else 'campaigns'} ne {_fmt(d['sent_week'])} "
             f"{'message bheja' if d['sent_week'] == 1 else 'messages bheje'} ({_fmt(d['failed_week'])} fail).",
             f"पिछला कैंपेन ({last['status']}) **{_fmt(last['contacts'])} में से {_fmt(last['sent'])}** लोगों तक पहुँचा: "
             f"{_fmt(last['delivered'])} delivered, {_fmt(last['read'])} read, {_fmt(last['failed'])} fail। "
             f"पिछले 7 दिन में {_fmt(c['week'])} कैंपेन ने {_fmt(d['sent_week'])} मैसेज {'भेजा' if d['sent_week'] == 1 else 'भेजे'}।")
    table = {"columns": ["", "Last campaign", "Last 7 days"],
             "rows": [["Campaign", last["name"] or "-", c["week"]], ["Contacts", last["contacts"], d["contacts_week"]],
                      ["Sent", last["sent"], d["sent_week"]], ["Failed", last["failed"], d["failed_week"]],
                      ["Delivered", last["delivered"], "-"], ["Read", last["read"], "-"]]}
    return text, {"value": last["sent"], "label": "sent in the last campaign", "icon": "campaign"}, table, ["whatsapp-insights"]


def _c_replies(d, lang, win, q, question):
    from src.services.disha_chat import L
    w = win if win in WINDOW_WORDS else "today"
    words = WINDOW_WORDS[w]
    n, m = d[f"people_{w}"], d[w]
    one_p, one_m = n == 1, m == 1   # "1 person" / "1 message", not "1 people" / "1 messages"
    # "how many messages did we receive": the messages, not the people who sent them.
    messages = bool(q & {"message", "messages"}) and not q & {"people", "person", "log", "logon", "logo", "log", "users",
                                                             "contacts", "customers", "kaun", "who"}
    if messages:
        text = L(lang, f"**{_fmt(m)} WhatsApp {'message' if one_m else 'messages'} came in** {words[0]} "
                       f"(from {_fmt(n)} {'person' if one_p else 'people'}).",
                 f"{words[1]} **{_fmt(m)} WhatsApp {'message aaya' if one_m else 'messages aaye'}** "
                 f"({_fmt(n)} {'person' if one_p else 'logon'} se).",
                 f"{words[2]} **{_fmt(m)} WhatsApp मैसेज {'आया' if one_m else 'आए'}** ({_fmt(n)} {'व्यक्ति' if one_p else 'लोगों'} से)।")
        return text, {"value": m, "label": f"messages in {w}", "icon": "forum"}, _replies_table(d), ["whatsapp-insights"]
    text = L(lang, f"**{_fmt(n)} {'person' if one_p else 'people'} wrote to us on WhatsApp** {words[0]} "
                   f"({_fmt(m)} {'message' if one_m else 'messages'} in).",
             f"{words[1]} **{_fmt(n)} {'person' if one_p else 'logon'} ne WhatsApp par reply kiya** "
             f"({_fmt(m)} {'message aaya' if one_m else 'messages aaye'}).",
             f"{words[2]} **{_fmt(n)} {'व्यक्ति' if one_p else 'लोगों'} ने WhatsApp पर जवाब दिया** "
             f"({_fmt(m)} {'मैसेज आया' if one_m else 'मैसेज आए'})।")
    return text, {"value": d[f"people_{w}"], "label": f"people replied {w}", "icon": "forum"}, _replies_table(d), ["whatsapp-insights"]


def _replies_table(d):
    return {"columns": ["Period", "People who wrote", "Messages in"],
            "rows": [[label, d[f"people_{k}"], d[k]] for k, label in (("today", "Today (IST)"), ("yesterday", "Yesterday (IST)"),
                                                                      ("week", "Last 7 days"), ("month", "Last 30 days"),
                                                                      ("total", "All time"))
                     if k in d and f"people_{k}" in d]}


def _c_attention(d, lang, win, q, question):
    from src.services.disha_chat import L
    n, h, b = d["needs_attention"], d["with_a_person"], d["bot_paused"]
    text = L(lang, f"**{_fmt(n)} {'chat needs' if n == 1 else 'chats need'} attention**; {_fmt(h)} {'is' if h == 1 else 'are'} "
                   f"with a person (handover), and the bot is paused in {_fmt(b)}.",
             f"**{_fmt(n)} {'chat' if n == 1 else 'chats'} ko attention chahiye**; {_fmt(h)} kisi vyakti ke paas "
             f"{'hai' if h == 1 else 'hain'} (handover), aur {_fmt(b)} mein bot paused hai.",
             f"**{_fmt(n)} चैट को ध्यान चाहिए**; {_fmt(h)} किसी व्यक्ति के पास {'है' if h == 1 else 'हैं'} (handover), "
             f"{_fmt(b)} में बॉट रुका है।")
    table = {"columns": ["", "Chats"], "rows": [["Need attention", d["needs_attention"]], ["With a person", d["with_a_person"]],
                                                ["Bot paused", d["bot_paused"]]]}
    return text, {"value": d["needs_attention"], "label": "chats need attention", "icon": "support_agent"}, table, ["dispositions"]


def _c_scraping(d, lang, win, q, question):
    from src.services.disha_chat import L
    place = d.get("place")
    top = ", ".join(f"{s} {_fmt(n)}" for s, n in d["by_state"][:5]) or "-"
    if place:
        w = win or "total"
        n, name = place[w], place["name"]
        en, hing, hi = ("so far", "ab tak", "अब तक") if w == "total" else WINDOW_WORDS[w]
        if n or w != "total":
            text = L(lang, f"**{_fmt(n)} {'business' if n == 1 else 'businesses'}** found in **{name}** {en} "
                           f"({_fmt(place['total'])} there in all; {_fmt(d['total'])} in all places).",
                     f"**{name}** mein {hing} **{_fmt(n)} businesses** mile (wahan kul {_fmt(place['total'])}; sab jagah kul {_fmt(d['total'])}).",
                     f"**{name}** में {hi} **{_fmt(n)} बिजनेस** मिले (वहाँ कुल {_fmt(place['total'])}; सब जगह कुल {_fmt(d['total'])})।")
        else:
            text = L(lang, f"**No businesses found in {name} yet** ({_fmt(d['total'])} in all places).",
                     f"**{name} mein abhi tak koi business nahi mila** (sab jagah kul {_fmt(d['total'])}).",
                     f"**{name} में अभी तक कोई बिजनेस नहीं मिला** (सब जगह कुल {_fmt(d['total'])})।")
        value = n
    elif win and win != "total":
        n = d[win]
        en, hing, hi = WINDOW_WORDS[win]
        text = L(lang, f"**{_fmt(n)} {'business' if n == 1 else 'businesses'}** found {en} ({_fmt(d['total'])} in all). By state: {top}.",
                 f"{hing} **{_fmt(n)} businesses** mile (kul {_fmt(d['total'])}). State-wise: {top}.",
                 f"{hi} **{_fmt(n)} बिजनेस** मिले (कुल {_fmt(d['total'])})। राज्यवार: {top}।")
        value = n
    else:
        text = L(lang, f"**{_fmt(d['total'])} businesses** found so far ({_fmt(d['today'])} today, {_fmt(d['week'])} in 7 days). By state: {top}.",
                 f"Ab tak **{_fmt(d['total'])} businesses** mile (aaj {_fmt(d['today'])}, 7 din mein {_fmt(d['week'])}). State-wise: {top}.",
                 f"अब तक **{_fmt(d['total'])} बिजनेस** मिले (आज {_fmt(d['today'])}, 7 दिन में {_fmt(d['week'])})। राज्यवार: {top}।")
        value = d["total"]
    jobs = d.get("jobs") or {}
    if jobs:
        text += " " + L(lang, "Jobs: ", "Jobs: ", "Jobs: ") + ", ".join(f"{k} {_fmt(v)}" for k, v in sorted(jobs.items())) + "."
    ap = d.get("autopilot")
    if ap:
        text += " " + L(lang, f"Autopilot's latest round: {ap['state']} ({ap['status']}, {ap['batches_done']} batches).",
                        f"Autopilot ka latest round: {ap['state']} ({ap['status']}, {ap['batches_done']} batches).",
                        f"Autopilot का ताज़ा राउंड: {ap['state']} ({ap['status']}, {ap['batches_done']} बैच)।")
    if q & WHEN_WORDS:
        first, latest = d.get("first_today"), d.get("latest_today")
        running = int((d.get("jobs") or {}).get("RUNNING", 0))
        if first:
            when = L(lang, f"Today's scraping started at **{first} IST** (first job); the latest job ran at **{latest} IST**"
                           f"{f', and {running} running now' if running else ''}.",
                     f"Aaj scraping **{first} IST** par shuru hui (pehla job); latest job **{latest} IST** par chala"
                     f"{f', aur abhi {running} chal rahe hain' if running else ''}.",
                     f"आज स्क्रैपिंग **{first} IST** पर शुरू हुई (पहला job); सबसे ताज़ा job **{latest} IST** पर चला"
                     f"{f', और अभी {running} चल रहे हैं' if running else ''}।")
        else:
            when = L(lang, "No scraping job has run yet today.", "Aaj abhi tak koi scraping job nahi chala.",
                     "आज अभी तक कोई स्क्रैपिंग job नहीं चला।")
        text = when + " " + text
    table = {"columns": ["State", "Businesses"], "rows": d["by_state"][:20]}
    return text, {"value": value, "label": "businesses found", "icon": "travel_explore"}, table, ["businesses", "jobs"]


def _c_workers(d, lang, win, q, question):
    from src.services.disha_chat import L
    inbound = d["inbound"]
    waiting = inbound.get("PENDING", 0) + inbound.get("PROCESSING", 0)
    uncertain = inbound.get("UNCERTAIN", 0)
    queue = d["queue"]
    failed = queue.get("FAILED", 0)
    stuck = d["inbound_stale"] + uncertain
    ok = stuck == 0 and failed == 0
    head = L(lang, "**Workers look healthy.**" if ok else f"**{_fmt(stuck + failed)} items need a look.**",
             "**Workers theek chal rahe hain.**" if ok else f"**{_fmt(stuck + failed)} items dekhne layak hain.**",
             "**वर्कर ठीक चल रहे हैं।**" if ok else f"**{_fmt(stuck + failed)} चीज़ें देखने लायक हैं।**")
    text = head + " " + L(lang,
                          f"WhatsApp inbound: {_fmt(waiting)} waiting, {_fmt(uncertain)} uncertain, {_fmt(d['inbound_stale'])} past their lease. "
                          f"Work queue: {', '.join(f'{k} {_fmt(v)}' for k, v in sorted(queue.items())) or 'empty'}. "
                          f"Agents ON: {d['agents_on']} of {d['agents']}.",
                          f"WhatsApp inbound: {_fmt(waiting)} waiting, {_fmt(uncertain)} uncertain, {_fmt(d['inbound_stale'])} lease se aage. "
                          f"Work queue: {', '.join(f'{k} {_fmt(v)}' for k, v in sorted(queue.items())) or 'khali'}. "
                          f"Agents ON: {d['agents']} mein se {d['agents_on']}.",
                          f"WhatsApp inbound: {_fmt(waiting)} बाकी, {_fmt(uncertain)} अनिश्चित। "
                          f"Work queue: {', '.join(f'{k} {_fmt(v)}' for k, v in sorted(queue.items())) or 'खाली'}। "
                          f"चालू एजेंट: {d['agents']} में से {d['agents_on']}।")
    rows = [[f"Inbound {k}", v] for k, v in sorted(inbound.items())] + [[f"Queue {k}", v] for k, v in sorted(queue.items())] + \
           [[f"Outbound {k}", v] for k, v in sorted(d["outbound"].items())]
    return text, {"value": stuck + failed, "label": "items to look at", "icon": "monitor_heart"}, \
        {"columns": ["Worker queue", "Items"], "rows": rows}, []


def _c_claude(d, lang, win, q, question):
    from src.services.disha_chat import L
    state = L(lang, "available" if d["available"] else "not available", "available hai" if d["available"] else "abhi available nahi",
              "उपलब्ध है" if d["available"] else "अभी उपलब्ध नहीं")
    text = L(lang, f"The chat used **{d['used_today']} of {d['cap_today']}** Claude questions today; {d['left_today']} left. Claude is {state}"
                   f"{'' if d['bridge_alive'] else ' (the server bridge is not running)'}. DISHA's whole Claude budget has room for {d['room_now']} more calls now.",
             f"Chat ne aaj **{d['cap_today']} mein se {d['used_today']}** Claude sawal use kiye; {d['left_today']} bache. Claude {state}"
             f"{'' if d['bridge_alive'] else ' (server bridge nahi chal raha)'}. DISHA ke poore Claude budget mein abhi {d['room_now']} calls ki jagah hai.",
             f"चैट ने आज **{d['cap_today']} में से {d['used_today']}** Claude सवाल इस्तेमाल किए; {d['left_today']} बचे। Claude {state}।")
    table = {"columns": ["", "Value"], "rows": [["Chat questions used today", d["used_today"]], ["Daily cap", d["cap_today"]],
                                                ["Left today", d["left_today"]], ["Bridge running", "yes" if d["bridge_alive"] else "no"],
                                                ["Tokens today (all of DISHA)", d["tokens_today"]], ["Token limit per day", d["tokens_per_day"]]]}
    return text, {"value": d["left_today"], "label": "Claude questions left today", "icon": "psychology"}, table, []


_CARDS = {"leads": _c_leads, "documents": _c_documents, "applications": _c_applications, "qualified": _c_qualified,
          "templates": _c_templates, "campaigns": _c_campaigns, "sent": _c_sent, "replies": _c_replies, "attention": _c_attention,
          "scraping": _c_scraping, "workers": _c_workers, "claude": _c_claude}



# --- What the WhatsApp campaigns have cost (2 Jan 2027) ------------------------------------------
# The owner asked "abhi tak WhatsApp campaigns me kitna amount spend hua" in several ways and got campaign counts
# or the kiosk's set-up cost back every time. Money words beside a campaign / WhatsApp / message word ask what the
# campaigns cost; beside kiosk, SBI, ESAF or HDFC they still ask the set-up cost (the Eko pack answers those).

MONEY = {"amount", "paisa", "paise", "paisaa", "paiso", "kharcha", "kharch", "kharche", "kharcho", "spend", "spent",
         "spending", "spends", "bill", "billing", "billed", "cost", "costs", "costing", "expense", "expenses", "money",
         "rupees", "rupaye", "rupay", "rupee", "inr", "invoice", "charges", "charged", "paid", "payment", "lagat"}
BARE_SPEND = {"spend", "spent", "spending", "bill", "billing", "billed", "invoice", "expense", "expenses"}
SPEND_CONTEXT = {"campaign", "campaigns", "whatsapp", "message", "messages", "msg", "msgs", "broadcast", "broadcasts",
                 "template", "templates", "meta", "marketing", "bheje", "bheja", "sent", "delivered"}
KIOSK_CONTEXT = {"kiosk", "sbi", "esaf", "hdfc", "csp", "csps", "operator", "setup", "set", "investment", "invest",
                 "nivesh", "registration", "register", "matm", "atm", "franchise", "outlet", "bank", "agent", "applicant",
                 "apply", "shuru", "start", "kholne", "kholna", "lagta", "lagega", "lagegi", "hoga", "padega", "deposit",
                 "earning", "earnings", "kamai", "commission", "salary"}
# How a Claude-less (cost-per-campaign) "how do I" question reads: those stay on their screens.
SPEND_HOWTO = {"how", "kaise", "where", "kahan", "kaha"}
VOCAB |= MONEY | SPEND_CONTEXT


def wants_spend(ws: List[str], question: str = "") -> bool:
    """Whether a question asks what our WhatsApp campaigns have cost."""
    q = _stemset(ws)
    if not q & MONEY or q & KIOSK_CONTEXT:
        return False
    if q & SPEND_HOWTO and not ({"how", "much"} <= q) and not q & LIVE_COUNT:
        return False   # "how is the campaign cost worked out", "where do I see the cost" stay with their screens
    return bool(q & SPEND_CONTEXT) or bool(q & BARE_SPEND)


def spend_follow_up(ws: List[str], previous: Optional[str]) -> bool:
    """"I am asking about the amount" after a campaign question: the money that question was about."""
    if not previous:
        return False
    q = _stemset(ws)
    if not q & MONEY or q & KIOSK_CONTEXT or len(ws) > 12:
        return False
    from src.services.disha_chat import words
    before, _, answer = (previous or "").partition("\nA:")
    p = _stemset(fix(words(before or answer), VOCAB))
    return bool(p & SPEND_CONTEXT) and not p & KIOSK_CONTEXT


def _aware_utc(t: Optional[datetime]) -> Optional[datetime]:
    if t is None:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _spend(db):
    """What the campaigns cost, with the same estimate the campaign history shows (routers/whatsapp._with_visits:
    each campaign's billable messages × Meta's rate for its template's category, plus GST), by when each campaign
    was created: today and yesterday (IST), the last 7 and 30 days, and in all; and the costliest campaigns."""
    from src.models.whatsapp import WhatsAppCampaign as K
    from src.routers import whatsapp as wa
    from src.services import pricing
    campaigns = db.query(K).order_by(K.created_at.desc()).all()
    items = wa._with_visits(db, campaigns) if campaigns else []
    w = _windows()
    zero = {"net": 0.0, "gst": 0.0, "total": 0.0, "messages": 0, "campaigns": 0}
    out = {k: dict(zero) for k in ("today", "yesterday", "week", "month", "total")}
    rows = []
    for c, item in zip(campaigns, items):
        at = _aware_utc(c.created_at)
        spans = ["total"]
        if at is not None:
            spans += [k for k in ("today", "week", "month") if at >= w[k]]
            if w["yesterday"] <= at < w["today"]:
                spans.append("yesterday")
        for k in spans:
            o = out[k]
            o["net"] += float(item.cost_net or 0)
            o["gst"] += float(item.cost_gst or 0)
            o["total"] += float(item.cost_total or 0)
            o["messages"] += int(item.billable_messages or 0)
            o["campaigns"] += 1
        rows.append({"name": c.name, "total": float(item.cost_total or 0), "messages": int(item.billable_messages or 0),
                     "category": item.billing_category, "basis": item.cost_basis, "at": at.isoformat() if at else None})
    for o in out.values():
        for k in ("net", "gst", "total"):
            o[k] = round(o[k], 2)
    rows.sort(key=lambda r: -r["total"])
    out["top"] = rows[:3]
    out["rates"] = {k: float(v) for k, v in pricing.RATES_INR.items()}
    out["gst_rate"] = float(pricing.GST_RATE)
    out["sent_basis"] = any(r["basis"] == "sent" for r in rows)
    return out


def _rupees(x: float) -> str:
    """₹1,23,456.78 (Indian grouping, paise kept)."""
    paise = int(round(float(x or 0) * 100))
    return _inr(paise // 100) + f".{paise % 100:02d}"


def _c_whatsapp_spend(d, lang, win, q, question):
    from src.services.disha_chat import L
    w = win or "total"
    o = d[w]
    en, hing, hi = WINDOW_WORDS[w]
    gst = round(d.get("gst_rate", 0.18) * 100)
    mk = d["rates"].get("MARKETING")
    ut = d["rates"].get("UTILITY")
    if not d["total"]["campaigns"]:
        text = L(lang, "No WhatsApp campaign has been sent yet, so nothing has been spent on campaigns.",
                 "Abhi tak koi WhatsApp campaign nahi bheja gaya, isliye campaigns par kuch kharcha nahi hua.",
                 "अभी तक कोई WhatsApp कैंपेन नहीं भेजा गया, इसलिए कैंपेन पर कुछ ख़र्च नहीं हुआ।")
        return text, {"value": 0, "label": "spent on campaigns", "icon": "payments"}, None, ["whatsapp-campaign"]
    head = L(lang,
             f"We have spent about **{_rupees(o['total'])}** on WhatsApp campaigns {en} (incl. {gst}% GST: "
             f"{_rupees(o['net'])} + {_rupees(o['gst'])} GST), for {_fmt(o['messages'])} billable messages in "
             f"{_fmt(o['campaigns'])} {'campaign' if o['campaigns'] == 1 else 'campaigns'}.",
             f"WhatsApp campaigns par {hing} lagbhag **{_rupees(o['total'])}** kharch hue ({gst}% GST milakar: "
             f"{_rupees(o['net'])} + {_rupees(o['gst'])} GST), {_fmt(o['campaigns'])} campaigns ke {_fmt(o['messages'])} billable messages ke liye.",
             f"WhatsApp कैंपेन पर {hi} लगभग **{_rupees(o['total'])}** ख़र्च हुए ({gst}% GST मिलाकर: "
             f"{_rupees(o['net'])} + {_rupees(o['gst'])} GST), {_fmt(o['campaigns'])} कैंपेन के {_fmt(o['messages'])} बिल होने वाले मैसेज के लिए।")
    spans = L(lang, f"Today {_rupees(d['today']['total'])}, last 7 days {_rupees(d['week']['total'])}, last 30 days "
                    f"{_rupees(d['month']['total'])}, in all {_rupees(d['total']['total'])}.",
              f"Aaj {_rupees(d['today']['total'])}, pichhle 7 din {_rupees(d['week']['total'])}, 30 din "
              f"{_rupees(d['month']['total'])}, kul {_rupees(d['total']['total'])}.",
              f"आज {_rupees(d['today']['total'])}, पिछले 7 दिन {_rupees(d['week']['total'])}, 30 दिन "
              f"{_rupees(d['month']['total'])}, कुल {_rupees(d['total']['total'])}।")
    how = L(lang, f"This is an estimate: delivered messages × Meta's rate card (marketing ₹{mk} and utility ₹{ut} a message, "
                  f"plus GST){'; sends Meta never reported on are counted as delivered, the ceiling' if d.get('sent_basis') else ''}. "
                  "Meta's invoice is the final figure.",
            f"Ye andaaza hai: delivered messages × Meta ka rate card (marketing ₹{mk}, utility ₹{ut} prati message, plus GST)"
            f"{'; jin sends ki Meta ne report nahi di unhe delivered gina hai' if d.get('sent_basis') else ''}. Final figure Meta ka invoice hai.",
            f"यह अनुमान है: पहुँचे मैसेज × Meta का रेट कार्ड (मार्केटिंग ₹{mk}, यूटिलिटी ₹{ut} प्रति मैसेज, और GST)"
            f"{'; जिन मैसेज की Meta ने रिपोर्ट नहीं दी उन्हें पहुँचा हुआ गिना है' if d.get('sent_basis') else ''}। अंतिम आँकड़ा Meta का इनवॉइस है।")
    top = [r for r in d.get("top") or [] if r["total"] > 0]
    top_line = ""
    if top:
        names = ", ".join(f"{r['name'] or '-'} {_rupees(r['total'])}" for r in top)
        top_line = " " + L(lang, f"Costliest: {names}.", f"Sabse mehnge: {names}.", f"सबसे महँगे: {names}।")
    text = f"{head} {spans}{top_line} {how}"
    table = {"columns": ["Period", "Spent (incl. GST)", "Billable messages", "Campaigns"],
             "rows": [[label, _rupees(d[k]["total"]), d[k]["messages"], d[k]["campaigns"]]
                      for k, label in (("today", "Today (IST)"), ("yesterday", "Yesterday (IST)"), ("week", "Last 7 days"),
                                       ("month", "Last 30 days"), ("total", "All time"))]}
    label = {"total": "spent on campaigns so far", "week": "spent in 7 days", "month": "spent in 30 days",
             "today": "spent today", "yesterday": "spent yesterday"}[w]
    return text, {"value": round(o["total"]), "prefix": "₹", "label": label + " (≈, incl. GST)", "icon": "payments"}, \
        table, ["whatsapp-insights"]


METRICS["whatsapp_spend"] = (_spend, "whatsapp-history")
_CARDS["whatsapp_spend"] = _c_whatsapp_spend


# --- The compact line for Claude's prompt -----------------------------------------------------

def prompt_summary(db: Session, user=None) -> str:
    """Today's numbers in one compact line for Claude (counts only: no names, numbers or text),
    limited to the screens this account may open."""
    parts = []

    def get(metric):
        return count(db, metric) if may_see(user, METRICS[metric][1]) else None

    d = get("leads")
    if d:
        parts.append(f"leads (documents submitted): today {d['today']}, 7d {d['week']}, 30d {d['month']}, all {d['total']}")
    d = get("qualified")
    if d:
        parts.append(f"qualified leads: 7d {d['week']}, all {d['total']} ({d['strongly']} strongly)")
    d = get("applications")
    if d:
        k = d.get("kiosk")
        parts.append(f"applications started in chat: today {d['today']}, 7d {d['week']}, all {d['total']}"
                     + (f"; Kiosk form rows from AutoGMap/DISHA {k['ours']} of {k['rows']}" if k else ""))
    d = get("replies")
    if d:
        parts.append(f"people who wrote on WhatsApp: today {d['people_today']}, 7d {d['people_week']}")
    d = get("attention")
    if d:
        parts.append(f"chats needing attention {d['needs_attention']}, with a person {d['with_a_person']}")
    d = get("templates")
    if d:
        parts.append(f"templates: approved {d['approved']}, pending {d['pending']}, rejected {d['rejected']}")
    d = get("campaigns")
    if d and d.get("last"):
        l = d["last"]
        parts.append(f"last campaign: {l['status']}, sent {l['sent']} of {l['contacts']}, delivered {l['delivered']}, "
                     f"read {l['read']}, failed {l['failed']}; 7d: {d['campaigns']['week']} campaigns, {d['sent_week']} sent")
    d = get("whatsapp_spend")
    if d and d["total"]["campaigns"]:
        parts.append(f"WhatsApp campaign spend, estimated (billable messages x Meta rate card, incl. GST; Meta's invoice is final): "
                     f"all ₹{d['total']['total']:.2f}, 30d ₹{d['month']['total']:.2f}, 7d ₹{d['week']['total']:.2f}, "
                     f"today ₹{d['today']['total']:.2f}")
    d = get("scraping")
    if d:
        parts.append(f"businesses found: all {d['total']}, today {d['today']}; by state "
                     + ", ".join(f"{s} {n}" for s, n in d["by_state"][:6]))
    d = get("workers")
    if d:
        parts.append(f"agents ON {d['agents_on']} of {d['agents']}; inbound tasks {d['inbound']}; work queue {d['queue']}")
    if not parts:
        return ""
    return f"[live, as of {_as_of()}] " + "; ".join(parts)


# --- The project's own words -----------------------------------------------------------------

GLOSSARY: List[Tuple[str, Set[str], List[str], Dict[str, str]]] = [
    # (term, words that name it, screens, text by language). First match wins.
    ("qualified", {"qualified", "strongly"}, ["applications"], {
        "en": "A **qualified lead** is an applicant who reached *Qualified* (their PIN is in our area and nothing rules them out) "
              "or *Strongly qualified* (PIN in our area, 12th or more, and can invest). They are kept for good in qualified_leads: "
              "a later answer, or taking the application off the tab, does not lose them.",
        "hinglish": "**Qualified lead** woh applicant hai jo *Qualified* tak pahuncha (PIN hamare area mein, aur kuch rule out nahi karta) "
                    "ya *Strongly qualified* (PIN area mein, 12th ya zyada, aur invest kar sakta hai). Ye qualified_leads mein hamesha rehte hain.",
        "hi": "**क्वालिफाइड लीड** वह आवेदक है जो *Qualified* तक पहुँचा (PIN हमारे इलाके में, और कुछ बाधा नहीं) या *Strongly qualified* "
              "(PIN इलाके में, 12वीं या अधिक, और निवेश कर सकता है)। ये qualified_leads में हमेशा रहते हैं।"}),
    ("csp", {"csp", "csps", "kiosk"}, ["dc-data", "applications"], {
        "en": "A **CSP** (Customer Service Point) is a banking kiosk a local shop owner runs as a bank's agent; through Eko, for SBI. "
              "DISHA finds shops on Google Maps and messages them; those who apply and are onboarded become CSPs (TARA runs them). "
              "DC data shows the CSPs near each district coordinator.",
        "hinglish": "**CSP** (Customer Service Point) ek banking kiosk hai jo local dukaandaar bank ke agent ki tarah chalata hai; Eko ke through, SBI ke liye. "
                    "DISHA Google Maps se dukaanein dhoondhti hai aur message karti hai; jo apply karke onboard hote hain woh CSP bante hain (TARA unhe chalata hai).",
        "hi": "**CSP** (Customer Service Point) एक बैंकिंग किओस्क है जिसे स्थानीय दुकानदार बैंक के एजेंट की तरह चलाता है; Eko के ज़रिए, SBI के लिए। "
              "जो आवेदन करके ऑनबोर्ड होते हैं वे CSP बनते हैं (TARA उन्हें चलाता है)।"}),
    ("esaf", {"esaf"}, ["applications"], {
        "en": "**ESAF** is the offer for people who cannot make SBI's investment: become a Banking Agent (BC agent) of ESAF Small Finance Bank "
              "through Eko's partner Aceware Fintech. No shop rent, stock or big investment; the ₹2,100 registration is required for everyone, "
              "and a Micro ATM (₹1,300 + GST) only for those who take one. Only people with 10th or above reach it.",
        "hinglish": "**ESAF** un logon ke liye offer hai jo SBI ka investment nahi kar sakte: ESAF Small Finance Bank ka Banking Agent (BC agent) bano, "
                    "Eko ke partner Aceware Fintech ke through. Koi bada investment nahi; ₹2,100 registration sabke liye zaroori, Micro ATM (₹1,300 + GST) "
                    "sirf lene walon ke liye. Sirf 10th ya usse upar wale yahan tak pahunchte hain.",
        "hi": "**ESAF** उन लोगों के लिए ऑफ़र है जो SBI का निवेश नहीं कर सकते: Eko के पार्टनर Aceware Fintech के ज़रिए ESAF Small Finance Bank का "
              "बैंकिंग एजेंट (BC agent) बनें। कोई बड़ा निवेश नहीं; ₹2,100 रजिस्ट्रेशन सबके लिए ज़रूरी, Micro ATM (₹1,300 + GST) केवल लेने वालों के लिए।"}),
    ("roles", {"role", "roles", "member", "operator", "manager", "demo", "permission", "permissions"}, ["approvals"], {
        "en": "Roles: **member** is view-only (dashboard, business data, templates, campaign history and insights; changes nothing) and is the default. "
              "**operator** and **manager** see every tab except Access Requests and can act; they differ only in the tag. "
              "**admin** approves access and switches agents. **demo** sees everything and saves nothing. An admin can also limit an account to some tabs.",
        "hinglish": "Roles: **member** sirf dekh sakta hai (dashboard, business data, templates, campaign history, insights; kuch badal nahi sakta), ye default hai. "
                    "**operator** aur **manager** Access Requests ke alawa har tab dekhte hain aur kaam kar sakte hain. "
                    "**admin** access approve karti hain aur agents switch karti hain. **demo** sab dekhta hai, kuch save nahi karta.",
        "hi": "रोल: **member** केवल देख सकता है (कुछ बदल नहीं सकता), यह डिफ़ॉल्ट है। **operator** और **manager** Access Requests के अलावा हर टैब देखते "
              "हैं और काम कर सकते हैं। **admin** access approve करते हैं और एजेंट switch करते हैं। **demo** सब देखता है, कुछ save नहीं करता।"}),
    ("disposition", {"disposition", "dispositions"}, ["dispositions"], {
        "en": "A **disposition** is the outcome recorded for a chat, by category, with who recorded it; Dispositions shows the mix and the action items.",
        "hinglish": "**Disposition** kisi chat ka outcome hai, category ke hisaab se, kisne record kiya uske saath; Dispositions tab par mix aur action items hain.",
        "hi": "**डिस्पोज़िशन** किसी चैट का नतीजा है, श्रेणी के हिसाब से, किसने दर्ज किया उसके साथ।"}),
    ("dc", {"dc", "dcs", "coordinator", "coordinators"}, ["dc-data"], {
        "en": "A **DC** is a district coordinator; DC data lists them and the CSPs near each one.",
        "hinglish": "**DC** matlab district coordinator; DC data tab par woh aur unke paas ke CSPs hain.",
        "hi": "**DC** यानी डिस्ट्रिक्ट कोऑर्डिनेटर; DC data टैब पर वे और उनके पास के CSP हैं।"}),
    ("tara", {"tara"}, ["whatsapp-insights"], {
        "en": "**TARA** is Eko's CSP growth platform: it runs the CSPs our leads become once they go live. DISHA reads only TARA's totals "
              "(no CSP's personal details) to set the monthly lead goal and, when the team sets a revenue goal, to see what the network has earned.",
        "hinglish": "**TARA** Eko ka CSP growth platform hai: hamari leads live hokar jo CSP banti hain, unhe TARA chalata hai. DISHA TARA ke sirf "
                    "totals padhti hai (kisi CSP ki personal details nahi), taaki har mahine ka lead goal set kar sake aur revenue goal ka haal dekh sake.",
        "hi": "**TARA** Eko का CSP ग्रोथ प्लेटफ़ॉर्म है: हमारी लीड्स लाइव होकर जो CSP बनती हैं, उन्हें TARA चलाता है। दिशा TARA के सिर्फ़ कुल आँकड़े "
              "पढ़ती है (किसी CSP की निजी जानकारी नहीं), ताकि हर महीने का लीड गोल तय कर सके और रेवेन्यू गोल का हाल देख सके।"}),
    ("goal", {"goal", "goals", "target", "targets"}, ["whatsapp-insights"], {
        "en": "**The goal**: each month DISHA sets its own lead goal from TARA's figures: how many new CSPs usually go live, aiming to add half "
              "as many again through DISHA leads, turned into leads (a lead is a person who submitted documents). The team can also set a "
              "revenue goal, a total to earn between two dates. Campaign Insights shows both.",
        "hinglish": "**Goal**: har mahine DISHA TARA ke figures se apna lead goal set karti hai: kitne naye CSP aam taur par live hote hain, "
                    "usse aadhe aur DISHA leads se jodne ka lakshya, leads mein badal kar (lead matlab jisne documents submit kiye). Team ek "
                    "revenue goal bhi set kar sakti hai: do dates ke beech kamane ka total. Campaign Insights par dono dikhte hain.",
        "hi": "**गोल**: हर महीने दिशा TARA के आँकड़ों से अपना लीड गोल तय करती है: आम तौर पर कितने नए CSP लाइव होते हैं, उसके आधे और दिशा की "
              "लीड्स से जोड़ने का लक्ष्य, लीड्स में बदलकर (लीड यानी जिसने डॉक्यूमेंट जमा किए)। टीम रेवेन्यू गोल भी तय कर सकती है: दो तारीख़ों के "
              "बीच कमाने का कुल। Campaign Insights पर दोनों दिखते हैं।"}),
    ("lead", {"lead", "leads"}, ["applications", "whatsapp-insights"], {
        "en": "A **lead** is a person who **submitted their documents**: the last step of the funnel (messaged, interested, language, PIN, "
              "education, investment, documents ready, documents submitted). Leads are on Applications, and the goal counts them.",
        "hinglish": "**Lead** woh vyakti hai jisne **documents submit kiye**: funnel ka aakhri step. Leads Applications par hain, aur goal inhi ko ginta hai.",
        "hi": "**लीड** वह व्यक्ति है जिसने **डॉक्यूमेंट जमा किए**: फ़नल का आख़िरी कदम। लीड Applications पर हैं, और लक्ष्य इन्हीं को गिनता है।"}),
]


def wants_define(ws: List[str], question: str) -> Optional[Tuple[str, List[str], Dict[str, str]]]:
    q = _stemset(ws)
    text = (question or "").lower()
    cue = bool(q & {"matlab", "meaning", "means", "define", "definition", "samjhao", "farak", "fark", "difference", "differ"}) or \
        bool(re.search(r"\bwhat\s+(is|are|does|do)\s+(an?\s+)?|\bwhat's\b|\bcounts?\s+as\b|\bkya\s+(hai|hain|hota|hoti|hote|kar)|"
                       r"\bkya\s+kya\b|\bwhat\s+can\b|\bkaun\s+sa\s+role\b|क्या\s+(है|हैं|होता|होती)|"
                       r"\bkise\s+(kehte|kahte|kahete|bolte)\b|किसे\s+(कहते|बोलते)|"
                       r"\bhow\s+(is|are)\s+(an?\s+|the\s+)?[a-z]+\s+(counted|calculated|defined|measured)\b", text))
    # "goal kitna hai", "target kya hai", "lead kab count hoti hai" (2 Jan 2027)
    cue = cue or (bool(q & {"goal", "goals", "target", "targets"}) and bool(q & {"kitna", "kitni", "how", "what", "kya"})
                  and not q & (LIVE_COUNT - {"kitna", "kitni"}) - {"total"})
    if not cue and q & {"lead", "leads"} and q & {"kab", "when"} and q & {"count", "counted", "ginti", "gini", "gina", "hoti", "hota"} \
            and not q & TIME:
        return next((t, tabs, texts) for t, n, tabs, texts in GLOSSARY if t == "lead")
    if not cue or q & CODE - {"agent", "agents"}:
        return None
    for term, names, tabs, texts in GLOSSARY:
        if q & names:
            if term == "lead" and not re.search(r"\b(lead|leads)\s+(kya|ka\s+matlab|means?|kise)|what\s+(is|are)\s+(an?\s+)?leads?\b|"
                                                r"counts?\s+as\s+an?\s+lead|how\s+(is|are)\s+(an?\s+|the\s+)?leads?\s+"
                                                r"(counted|calculated|defined|measured)|लीड\s+(क्या|किसे)", text):
                continue
            if term == "csp" and "kiosk" in q and "csp" not in q and not re.search(r"kiosk\s+(kya|ka matlab)|what\s+is\s+an?\s+kiosk", text):
                continue
            if term == "roles" and q & {"switch", "band", "chalu"}:
                continue
            # "how is the goal calculated" wants the detail (Claude, with the growth plan's facts), not the word
            if term == "goal" and re.search(r"\bhow\b|\bkaise\b", text) and not q & {"much", "kitna", "kitni"}:
                continue
            return term, tabs, texts
    return None


def define_card(db: Session, found, lang: str, user) -> dict:
    from src.services import disha_chat as dc
    from src.services import disha_chat_index as dci
    term, tabs, texts = found
    idx = dci.get()
    links = [dc._tab_link(idx, t) for t in tabs if may_see(user, t)]
    text = dc.L(lang, texts["en"], texts["hinglish"], texts["hi"])
    sources = ["glossary"]
    if term == "goal":   # the revenue goal the team set, when there is one (business_context.revenue_goal)
        goal = _safe(db, lambda: __import__("src.services.business_context", fromlist=["x"]).revenue_goal(db))
        if goal:
            amount = _inr(goal["inr"])
            text += " " + dc.L(lang, f"The revenue goal set now: **{amount}** in total, {goal['from']} to {goal['to']}.",
                               f"Abhi set revenue goal: kul **{amount}**, {goal['from']} se {goal['to']} tak.",
                               f"अभी तय रेवेन्यू गोल: कुल **{amount}**, {goal['from']} से {goal['to']} तक।")
            sources.append("live: revenue goal")
    return dc._card(lang, text, links=[l for l in links if l], intent=f"define_{term}", sources=sources)


def _inr(n: int) -> str:
    """₹1,00,00,000 (Indian grouping)."""
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(([head] if head else []) + groups + [tail])


# --- "Why" and "how do I" --------------------------------------------------------------------

WHY_TOPICS: List[Tuple[str, Set[str], Set[str], List[str], Dict[str, str]]] = [
    # (key, the subject's words, words that must also be there (any), screens, text by language)
    ("leads_missing", {"lead", "leads", "application", "applications", "applicant"}, NEG | {"kam", "few", "less", "zero", "nobody"},
     ["applications", "whatsapp-inbox"], {
         "en": "Applications lists people who started applying in the WhatsApp chat: documents submitted, PIN or education answered, or in the "
               "onboarding steps. Someone who only replied or tapped a button is not an application yet (see them in the Inbox). "
               "A row taken off the tab is under Removed, and the Kiosk form's rows are read again every 2 minutes.",
         "hinglish": "Applications par woh log hain jinhone WhatsApp chat mein apply karna shuru kiya: documents submit kiye, PIN ya education bataya, "
                     "ya onboarding steps mein hain. Jisne sirf reply kiya ya button dabaya woh abhi application nahi hai (Inbox mein dekhiye). "
                     "Hataayi gayi row Removed mein hai, aur Kiosk form ki rows har 2 minute mein dobara padhi jaati hain.",
         "hi": "Applications पर वे लोग हैं जिन्होंने WhatsApp चैट में आवेदन शुरू किया: डॉक्यूमेंट जमा किए, PIN या पढ़ाई बताई, या ऑनबोर्डिंग में हैं। "
               "जिसने सिर्फ़ जवाब दिया वह अभी आवेदन नहीं है (Inbox में देखें)। हटाई गई पंक्ति Removed में है।"}),
    ("template_rejected", {"template", "templates"}, {"reject", "rejected", "rejection", "decline", "declined", "fail", "failed"},
     ["whatsapp-templates", "whatsapp-studio"], {
         "en": "Meta gives a reason when it rejects a template, and DISHA keeps it on the template while it is rejected: open it in WhatsApp "
               "Templates. Fix the wording in Template Studio and submit it again (approval gate first).",
         "hinglish": "Meta template reject karte waqt reason deta hai, aur DISHA use template par rakhta hai: WhatsApp Templates mein kholiye. "
                     "Template Studio mein wording theek karke dobara submit kariye (pehle approval gate).",
         "hi": "Meta टेम्पलेट रिजेक्ट करते समय कारण देता है, और DISHA उसे टेम्पलेट पर रखता है: WhatsApp Templates में खोलें। "
               "Template Studio में शब्द ठीक करके फिर से submit करें।"}),
    ("campaign_failed", {"campaign", "campaigns", "message", "messages"}, {"fail", "failed", "failing", "deliver", "delivered", "skipped", "nahi"},
     ["whatsapp-history"], {
         "en": "Each recipient's status and Meta's failure code are kept on the campaign: open it in Campaign History to see who failed or was "
               "skipped, and why.",
         "hinglish": "Har recipient ka status aur Meta ka failure code campaign par rakha jaata hai: Campaign History mein kholkar dekhiye kaun fail ya skip hua, aur kyun.",
         "hi": "हर प्राप्तकर्ता का स्टेटस और Meta का failure code कैंपेन पर रखा जाता है: Campaign History में खोलकर देखें।"}),
    ("scraping_stopped", {"scraping", "scrape", "scraper", "discovery", "autopilot", "job", "jobs"},
     {"stop", "stopped", "band", "ruk", "ruka", "rukha", "rukhi", "ruki", "nahi", "not", "stuck", "fail", "failed", "slow"},
     ["dashboard", "jobs"], {
         "en": "Check the Dashboard's Autopilot panel: it pauses by itself while the network is down and resumes on its own, and stops for "
               "the day once the day's batches are done. Failed or blocked jobs, with their reasons, are on Jobs.",
         "hinglish": "Dashboard ka Autopilot panel dekhiye: network down hone par woh khud ruk jaata hai aur khud phir chalta hai, aur din ke batches "
                     "poore hone par din bhar ke liye ruk jaata hai. Fail ya blocked jobs unke reason ke saath Jobs tab par hain.",
         "hi": "Dashboard का Autopilot panel देखें: नेटवर्क बंद होने पर वह ख़ुद रुकता है और ख़ुद फिर चलता है, और दिन के बैच पूरे होने पर दिन भर रुकता है। "
               "फ़ेल या ब्लॉक हुए jobs Jobs टैब पर हैं।"}),
    ("bot_quiet", {"bot", "reply", "jawab", "replies"}, {"nahi", "not", "no", "stopped", "band", "quiet", "chup"},
     ["whatsapp-inbox", "agent-quality"], {
         "en": "The bot stays quiet in a chat a person has taken over (handover) or where it is paused: open the chat in the Inbox. "
               "Each agent's switch (for example the Reminder Bot or the FAQ Answer Bot) is on Agent quality.",
         "hinglish": "Jis chat ko kisi vyakti ne le liya ho (handover) ya jahan bot paused ho, wahan bot chup rehta hai: Inbox mein chat kholiye. "
                     "Har agent ka switch (jaise Reminder Bot, FAQ Answer Bot) Agent quality par hai.",
         "hi": "जिस चैट को किसी व्यक्ति ने ले लिया हो (handover) या जहाँ बॉट रुका हो, वहाँ बॉट चुप रहता है: Inbox में चैट खोलें। "
               "हर एजेंट का switch Agent quality पर है।"}),
]


def wants_why(ws: List[str]) -> Optional[tuple]:
    q = _stemset(ws)
    # "bot kaam nahi kar raha", "bot reply nahi de raha", "scraping not working" (2 Jan 2027): a complaint asks why too.
    broken = bool(q & {"nahi", "nhi", "nahin", "not"}) and bool(q & {"raha", "rahi", "rahe", "working", "work", "chal", "chalta", "kaam"})
    if not (q & WHY or broken):
        return None
    for key, subject, also, tabs, texts in WHY_TOPICS:
        if q & subject and q & also:
            return key, tabs, texts
    return None


def why_card(db: Session, found, lang: str, user) -> dict:
    from src.services import disha_chat as dc
    from src.services import disha_chat_index as dci
    key, tabs, texts = found
    idx = dci.get()
    links = [dc._tab_link(idx, t) for t in tabs if may_see(user, t)]
    return dc._card(lang, dc.L(lang, texts["en"], texts["hinglish"], texts["hi"]), links=[l for l in links if l],
                    intent="why", sources=["glossary"])


SEE_TOPICS: List[tuple] = [
    # (the subject's words, words that must also be there (any; empty: none needed), screen, text,
    #  optionally: words that rule it out, and words that ask "can I" for it besides "how" and "where")
    ({"plan", "plans"}, {"growth", "goal", "weekly", "week"}, "whatsapp-insights", {
         "en": "The growth plan is on **Campaign Insights**, in its **Plan** tab: the goal, where we stand, what to do next, and \"After AutoGMap\" (the Kiosk form and TARA).",
         "hinglish": "Growth plan **Campaign Insights** ke **Plan** tab mein hai: goal, hum kahan hain, aage kya karna hai, aur \"After AutoGMap\" (Kiosk form aur TARA).",
         "hi": "ग्रोथ प्लान **Campaign Insights** के **Plan** टैब में है: लक्ष्य, हम कहाँ हैं, आगे क्या करना है, और \"After AutoGMap\" (Kiosk फ़ॉर्म और TARA)।"}),
    # Filing a photo or PDF from a chat as one of the person's documents (the Inbox's "File as…", 25 Dec 2026).
    ({"file", "save", "attach", "mark"}, {"photo", "photos", "image", "images", "pdf", "document", "documents", "doc", "docs",
                                          "dastavej", "aadhaar", "pan", "tasveer", "photu", "attachment"}, "whatsapp-inbox", {
         "en": "Open the person's chat in the **Inbox**. Under a photo or PDF they sent, press **File as…** and pick the document "
               "(PAN Card, Aadhaar…): it is filed with their documents, as if the reader had placed it. Rows already on file are "
               "greyed out. This works for campaign contacts' files, and view-only accounts don't see the button.",
         "hinglish": "**Inbox** mein us vyakti ki chat kholiye. Unki bheji photo ya PDF ke neeche **File as…** dabaiye aur document "
                     "chuniye (PAN Card, Aadhaar…): wo unke documents mein file ho jaata hai, jaise reader ne kiya ho. Jo documents "
                     "pehle se file hain wo grey dikhte hain. Ye campaign contacts ki files ke liye hai, aur view-only accounts ko ye "
                     "button nahi dikhta.",
         "hi": "**Inbox** में उस व्यक्ति की चैट खोलें। उनकी भेजी फ़ोटो या PDF के नीचे **File as…** दबाएँ और डॉक्यूमेंट चुनें "
               "(PAN Card, आधार…): वह उनके डॉक्यूमेंट में फ़ाइल हो जाता है, जैसे रीडर ने किया हो। जो डॉक्यूमेंट पहले से फ़ाइल हैं वे "
               "ग्रे दिखते हैं। यह कैंपेन कॉन्टैक्ट की फ़ाइलों के लिए है, और view-only अकाउंट को यह बटन नहीं दिखता।"},
     {"kitne", "kitni", "kitna", "many", "count", "total", "read", "unread", "seen", "campaign", "campaigns", "template",
      "templates", "code", "function", "module", "defined", "handle", "handles", "table", "api", "route"},
     {"can", "sakte", "sakti", "sakta", "possible", "allowed"}),   # "Can I save a WhatsApp photo as their Aadhaar?"
    ({"document", "documents", "docs", "dastavej", "file", "files"}, {"lead", "leads", "applicant", "uska", "unke", "kisi", "someone", "person"},
     "applications", {
         "en": "Open **Applications**, pick the lead and open their documents: the files are kept in DISHA's own database and open view-only.",
         "hinglish": "**Applications** kholiye, lead chuniye aur unke documents kholiye: files DISHA ke apne database mein hain aur view-only khulti hain.",
         "hi": "**Applications** खोलें, लीड चुनें और उनके डॉक्यूमेंट खोलें: फ़ाइलें DISHA के अपने डेटाबेस में हैं।"}),
    # "How do I approve / make a template?" is done in Template Studio; "where do I see which one was approved" is next.
    ({"template", "templates"}, {"approve", "submit", "create", "make", "banao", "banaye", "banana", "bana", "banau", "likho",
                                 "write", "new", "naya", "nayi"}, "whatsapp-studio", {
         "en": "Template drafts are written, approved and submitted to Meta in **Template Studio** (DISHA's approval gate first). "
               "Each template's Meta status then shows on WhatsApp Templates.",
         "hinglish": "Template drafts **Template Studio** mein likhe, approve aur Meta ko submit kiye jaate hain (pehle DISHA ka approval gate). "
                     "Phir har template ka Meta status WhatsApp Templates par dikhta hai.",
         "hi": "टेम्पलेट ड्राफ्ट **Template Studio** में लिखे, approve और Meta को submit किए जाते हैं (पहले DISHA का approval gate)। "
               "फिर हर टेम्पलेट का Meta स्टेटस WhatsApp Templates पर दिखता है।"},
     {"hua", "hue", "hui", "kaunsa", "kaunse", "konsa", "konse", "which", "dekhu", "dekhe", "dekhna", "dekhun", "kahan", "kaha",
      "kahaan", "where", "status", "see", "view", "list", "kidhar"}),
    # Where the chats are read: the Inbox.
    ({"reply", "replies", "jawab", "chat", "chats", "conversation", "conversations"},
     {"where", "kahan", "kaha", "kahaan", "kidhar", "see", "dekhu", "dekhe", "dekhna", "dekhun", "dikhte", "dikhta", "dikhti", "view",
      "read", "padhu", "milte", "milega"}, "whatsapp-inbox", {
         "en": "Replies and every WhatsApp chat are in the **Inbox**: each chat shows what the person wrote and what the bot answered.",
         "hinglish": "Replies aur har WhatsApp chat **Inbox** mein hain: har chat mein vyakti ne kya likha aur bot ne kya jawab diya, dono dikhte hain.",
         "hi": "जवाब और हर WhatsApp चैट **Inbox** में हैं: हर चैट में व्यक्ति ने क्या लिखा और बॉट ने क्या जवाब दिया, दोनों दिखते हैं।"},
     {"code", "function", "module", "defined", "handle", "handles", "table", "api", "route"}),   # "where is the chat code" asks about the code
    # Masking an Aadhaar is done on the applicant's documents.
    ({"aadhaar"}, {"mask", "masking", "masked", "hide", "blur", "chhupao", "chupao", "chhupana", "chupana", "dhako"}, "applications", {
         "en": "Open **Applications**, open the applicant's documents and press **Mask Aadhaar** on their Aadhaar. Admin and manager "
               "accounts see this button.",
         "hinglish": "**Applications** kholiye, applicant ke documents kholiye aur unke Aadhaar par **Mask Aadhaar** dabaiye. Ye button "
                     "admin aur manager accounts ko dikhta hai.",
         "hi": "**Applications** खोलें, आवेदक के डॉक्यूमेंट खोलें और उनके आधार पर **Mask Aadhaar** दबाएँ। यह बटन एडमिन और मैनेजर को दिखता है।"}),
    ({"template", "templates"}, {"approve", "approved", "reject", "rejected", "status"}, "whatsapp-templates", {
         "en": "**WhatsApp Templates** shows every template with its Meta status (approved, pending, rejected) and a preview.",
         "hinglish": "**WhatsApp Templates** par har template uske Meta status (approved, pending, rejected) aur preview ke saath hai.",
         "hi": "**WhatsApp Templates** पर हर टेम्पलेट उसके Meta स्टेटस और प्रीव्यू के साथ है।"}),
    ({"key", "keys", "partner", "partners"}, {"api", "key", "keys"}, "partners", {
         "en": "Partner organisations and their API keys for the leads API are on **Partners**.",
         "hinglish": "Partner organisations aur leads API ke unke keys **Partners** tab par hain.",
         "hi": "पार्टनर संस्थाएँ और उनके API keys **Partners** टैब पर हैं।"}),
    ({"access", "account", "accounts", "login", "signin", "role"}, {"give", "grant", "de", "dena", "dein", "dedo", "approve", "add", "new",
                                                                    "naya", "change", "badle", "badlo", "badalna", "set", "remove"},
     "approvals", {
         "en": "An admin gives access on **Access Requests**: the person asks to sign in, the admin approves them with a role (member by default).",
         "hinglish": "Access admin **Access Requests** par deti hain: vyakti sign-in maangta hai, admin role ke saath approve karti hain (default member).",
         "hi": "एडमिन **Access Requests** पर access देते हैं: व्यक्ति sign-in माँगता है, एडमिन रोल के साथ approve करते हैं।"}),
]


def wants_see(ws: List[str]) -> Optional[tuple]:
    q = _stemset(ws)
    if q & LIVE_COUNT or {"how", "many"} <= q:
        return None
    cued = bool(q & (WHERE | HOW | {"how", "see", "view", "open", "dekh", "check"}))
    for subject, also, tab, texts, *extra in SEE_TOPICS:
        avoid, cues = (list(extra) + [set(), set()])[:2]
        if (cued or q & cues) and q & subject and (not also or q & also) and not q & avoid:
            return tab, texts
    return None


def see_card(db: Session, found, lang: str, user) -> dict:
    from src.services import disha_chat as dc
    from src.services import disha_chat_index as dci
    tab, texts = found
    link = dc._tab_link(dci.get(), tab) if may_see(user, tab) else None
    return dc._card(lang, dc.L(lang, texts["en"], texts["hinglish"], texts["hi"]), links=[link] if link else [],
                    intent="howto", sources=["glossary"])


# --- Where to look, when nothing else answers ----------------------------------------------------

TOPIC_TABS: List[Tuple[Set[str], str]] = [
    ({"lead", "leads", "application", "applications", "applicant", "document", "documents", "qualified", "esaf", "kiosk", "form"}, "applications"),
    ({"campaign", "campaigns", "broadcast", "sent", "delivered"}, "whatsapp-history"),
    ({"insight", "insights", "funnel", "growth", "goal", "plan", "report"}, "whatsapp-insights"),
    ({"template", "templates", "meta"}, "whatsapp-templates"),
    ({"draft", "drafts", "studio", "poster", "image"}, "whatsapp-studio"),
    ({"chat", "chats", "reply", "replies", "message", "messages", "inbox", "bot", "handover", "whatsapp"}, "whatsapp-inbox"),
    ({"disposition", "dispositions", "outcome", "call", "calls"}, "dispositions"),
    ({"scraping", "scrape", "business", "businesses", "dukaan", "shop", "shops", "maps", "state", "district"}, "businesses"),
    ({"autopilot", "discovery", "batch", "batches", "telemetry", "alert", "alerts"}, "dashboard"),
    ({"job", "jobs"}, "jobs"),
    ({"agent", "agents", "worker", "workers", "switch", "claude", "budget", "learning"}, "agent-quality"),
    ({"sbi", "branch", "branches", "config", "setting", "settings", "source", "sources"}, "config"),
    ({"dc", "csp", "csps", "coordinator"}, "dc-data"),
    ({"partner", "partners", "key", "keys"}, "partners"),
]


def where_to_look(ws: List[str], user, k: int = 3) -> List[str]:
    """The screens a question is most likely about, for a fallback that is never a dead end."""
    q = _stemset(fix(ws, VOCAB))
    tabs = [tab for words, tab in TOPIC_TABS if q & words and may_see(user, tab)]
    return list(dict.fromkeys(tabs))[:k] or ["dashboard"]
