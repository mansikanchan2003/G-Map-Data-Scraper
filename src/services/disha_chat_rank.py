"""
Chat with DISHA: "which template / campaign brought the most leads?" (25 Dec 2026).

The team asks which template, campaign, campaign's template, state, district, business category,
time of day, weekday or message language did best: by leads (documents submitted), qualified leads,
people who started applying, replies, or messages sent, delivered, read or failed. "सबसे ज़्यादा लीड्स
किस टेम्पलेट से आई हैं" used to wait for Claude, which could not answer it; now it is answered at once
from the database.

The numbers are Campaign Insights' own (campaign_insights.load_facts): one row per message sent; test
campaigns and the team's own numbers are left out; someone who wrote back is credited to the last
campaign sent to them before their first reply. They are kept warm in memory (insights_cache, part
"chat_rankings"), so an answer takes milliseconds. "Which state has the most businesses" is counted
from the businesses found (the same counts as the scraping answer).

Counts and template, campaign and place names only: never a person's name, number or message.
"""
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from src.services import disha_chat_live as dcl
from src.services import insights_cache

IST = dcl.IST

# --- Words ----------------------------------------------------------------------------------

# Which thing is ranked, checked in this order (a question naming a campaign and a template asks for
# the campaign's template: both are shown).
DIMENSIONS: List[Tuple[str, Set[str]]] = [
    ("template", {"template", "templates", "creative", "creatives"}),
    ("campaign", {"campaign", "campaigns", "broadcast", "broadcasts", "abhiyan"}),
    ("district", {"district", "districts", "city", "cities", "shehar", "sheher", "shahar", "jila", "zila", "jile",
                  "zile", "jilon", "zilon"}),
    ("state", {"state", "states", "rajya", "rajyon"}),
    ("category", {"category", "categories", "niche", "niches", "industry", "industries", "sector", "sectors"}),
    ("language", {"language", "languages", "bhasha", "bhashaa", "lang"}),
    ("time_of_day", {"timing", "timings", "samay", "waqt", "hour", "hours", "baje", "slot", "slots"}),
    ("weekday", {"weekday", "weekdays"}),
]
DIM = dict(DIMENSIONS)
TIME_WORDS = DIM["time_of_day"]
ALL_DIM_WORDS = set().union(*DIM.values()) | {"time", "day", "din"}
SHOP = {"business", "businesses", "shop", "shops", "dukaan", "dukan", "dukane"}
KIND_OF = {"type", "types", "kind", "kinds", "prakar", "tarah"}          # "which kind of shop" is the category
DAY = {"day", "days", "din"}
DAY_NAMES = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "somvar", "mangalvar",
             "budhvar", "guruvar", "shukravar", "shanivar", "ravivar"}
PART_OF_DAY = {"morning", "evening", "afternoon", "night", "subah", "shaam", "sham", "dopahar", "raat"}

# What it is ranked by, checked in this order ("qualified leads" are not "leads").
MEASURES: List[Tuple[str, Set[str]]] = [
    ("qualified", {"qualified", "qualify", "strongly", "eligible"}),
    ("lead", {"lead", "leads", "document", "documents", "docs", "submitted", "submit", "jama", "dastavej"}),
    ("interested", {"applying", "applied", "apply", "application", "applications", "applicant", "applicants",
                    "aavedan", "form", "forms", "interested", "interest", "signup", "signups"}),
    ("engaged", {"reply", "replies", "replied", "jawab", "response", "responses", "responded", "respond", "engaged",
                 "engagement", "tap", "taps", "tapped", "click", "clicks", "clicked"}),
    ("read", {"read", "opened", "padhe", "padha"}),
    ("delivered", {"delivered", "delivery", "deliver"}),
    ("failed", {"failed", "fail", "failure", "failures", "undelivered"}),
    ("sent", {"sent", "bheje", "bheja", "bheji", "messaged", "contacted", "reached", "message", "messages", "used",
              "use", "istemal"}),
    ("found", SHOP | {"found", "scraped", "discovered"}),
]
OUTCOMES = ("lead", "qualified", "interested", "engaged")           # nearest the goal first
MOST = {"most", "top", "best", "highest", "max", "maximum", "biggest", "largest", "leading", "winner", "winning",
        "strongest", "sabse", "sbse", "zyada", "jyada", "zyaada", "jyaada", "jada", "jaada", "zada", "jayada", "adhik",
        "rank", "ranking", "rankings", "ranked", "compare", "comparison", "versus", "vs", "better", "behtar", "worked"}
GOOD = {"accha", "achha", "acha", "achcha", "achchha", "achi", "acchi", "achhi", "badhiya"}   # not as the first word ("accha, ...")
ADVICE = {"should", "chahiye", "recommend", "suggest", "suggestion"}
WORST = {"worst", "least", "lowest", "fewest", "poorest", "weakest", "kharab", "bekar", "bura", "buri", "kamzor"}
JUDGE = {"best", "better", "behtar", "perform", "performed", "performing", "performance", "worked", "conversion",
         "conversions", "convert",
         "converted", "worst", "kharab", "bekar", "bura", "buri", "kamzor", "weakest", "strongest", "poorest",
         "top", "rank", "ranking", "rankings", "ranked", "compare", "comparison", "leading", "winner", "winning"}
RATE = {"rate", "rates", "percent", "percentage", "ratio", "conversion", "conversions"}
WHICH = {"which", "kis", "kisne", "kisse", "kisme", "kiske", "kaunsa", "kaunsi", "kaunse", "kaun", "konsa", "konsi",
         "konse", "kon"}
EACH = {"by", "per", "each", "every", "har"}
WHERE = {"kahan", "kaha", "kahaan", "where", "kidhar"}
SEE = {"dekhu", "dekhe", "dekhna", "dekhein", "dekhun", "dekh", "see", "find", "milega", "milegi", "check"}
CODE = dcl.CODE - {"model"}

RATE_WORD = {"engaged": "reply", "interested": "applying", "qualified": "qualified", "lead": "lead", "read": "read",
             "delivered": "delivery", "failed": "failure"}
MIN_SENT = 30        # compared by rate only with at least this many sent (campaign_insights.MIN_SENT)
ROWS = 25


def _adjacent(ws: List[str], first: Set[str], then: Set[str]) -> bool:
    return any(a in first and b in then for a, b in zip(ws, ws[1:]))


def wants_rank(ws: List[str], question: str = "") -> Optional[dict]:
    """{"dim", "measure", "worst", "rate"} for a question that asks which thing did best (or worst),
    else None. measure None: "best" with no measure named, judged on the stage nearest a lead that
    has data."""
    q = dcl._stemset(ws)
    text = " ".join(ws)
    if q & CODE or q & dcl.WHY:
        return None                                   # "which table has the most rows", "why did X get most"
    if q & WHERE and q & SEE:
        return None                                   # "where can I see which template did best": a screen
    if q & ({"how"} | dcl.HOW - {"kaisa", "kaisi"}) and not (
            {"how", "many"} <= q or {"how", "much"} <= q or q & {"kitne", "kitni", "kitna", "did", "doing", "going"}
            or q & {"perform", "performed", "performing", "performance"}):
        return None                                   # "how do I send a campaign to the best state": a how-to
    good = bool(set(ws[1:]) & GOOD)
    most, which = bool(q & MOST) or good, bool(q & WHICH)
    worst = bool(q & WORST) or bool(re.search(r"\b(sabse|sbse)\s+kam\b", text))
    dims = [d for d, names in DIMENSIONS if q & names and d not in ("category", "time_of_day")]
    if q & DIM["category"] or (q & KIND_OF and q & SHOP):
        dims.append("category")
    # "which time / best time / kis time / time of day", not "of all time" or "this time".
    if q & TIME_WORDS or _adjacent(ws, WHICH | MOST, {"time"}) or "time of day" in text:
        dims.append("time_of_day")
    if _adjacent(ws, WHICH | MOST, DAY) or (q & DAY_NAMES and (most or worst)):
        dims.append("weekday")
    if not dims and (q & PART_OF_DAY or q & {"kab", "when"}) and (most or worst):
        dims.append("time_of_day")                    # "subah ya shaam, kab bhejna better hai"
    measure = next((m for m, names in MEASURES if q & names), None)
    each = _adjacent(ws, EACH, ALL_DIM_WORDS) or bool(q & {"wise", "hisab", "hisaab", "breakdown"})
    if not dims:
        if q & WHERE and (most or which) and measure in OUTCOMES:
            dims = ["state"]                          # "where do most leads come from"
        elif q & {"message", "messages"} and (most or worst) and measure in OUTCOMES:
            dims = ["template"]                       # "which message got the most replies"
        else:
            return None
    dim = "pair" if "campaign" in dims and "template" in dims else next(d for d, _ in DIMENSIONS if d in dims)
    if measure == "sent" and q & ADVICE:
        measure = None                                # "which template should I use": the best one
    if measure is None and not (q & JUDGE or good or worst or q & RATE or q & ADVICE):
        return None
    if not (most or worst or which or each):
        return None
    if each and not (most or worst or which) and measure == "found":
        return None                                   # "state wise businesses": the scraping answer
    if measure == "found" and dim not in ("state", "district", "category"):
        measure = "sent"                              # "which campaign reached the most shops"
    return {"dim": dim, "measure": measure, "worst": worst, "rate": bool(q & RATE)}


# --- Counting ---------------------------------------------------------------------------------

FIELDS = ("campaign_id", "template", "state", "district", "category", "time_of_day", "weekday", "language")
STAGES = ("sent", "delivered", "read", "failed", "engaged", "interested", "qualified", "lead")
AT = {k: i for i, k in enumerate(STAGES)}


def _summary(db: Session) -> dict:
    """Every message sent, added up by what the chat may rank it by and the IST day it went out."""
    from src.services import campaign_insights as ci
    rows: Dict[tuple, List[int]] = {}
    for f in ci.load_facts(db):
        day = datetime.fromisoformat(f["sent_time"]).astimezone(IST).date().isoformat()
        key = tuple(str(f.get(k) or "Unknown") for k in FIELDS) + (day,)
        acc = rows.setdefault(key, [0] * len(STAGES))
        for i, k in enumerate(STAGES):
            acc[i] += int(f.get(k) or 0)
    return {"rows": list(rows.items()), "campaigns": ci.campaign_labels(db, {k[0] for k in rows}),
            "at": dcl._now().isoformat()}


insights_cache.register("chat_rankings", _summary)


def _since(win: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """The IST days a window covers, as (first, last) ISO dates (None: open)."""
    if win in (None, "total"):
        return None, None
    today = dcl._now().astimezone(IST).date()
    if win == "today":
        return today.isoformat(), None
    if win == "yesterday":
        y = (today - timedelta(days=1)).isoformat()
        return y, y
    return (today - timedelta(days=7 if win == "week" else 30)).isoformat(), None


def _value_of(dim: str, key: tuple, labels: Dict[str, str]) -> str:
    rec = dict(zip(FIELDS, key))
    if dim == "campaign":
        return labels.get(rec["campaign_id"], rec["campaign_id"])
    if dim == "pair":
        return f"{labels.get(rec['campaign_id'], rec['campaign_id'])} · {rec['template']}"
    if dim == "district":
        d, s = rec["district"], rec["state"]
        return d if d.startswith("Unknown") or s.startswith("Unknown") else f"{d}, {s}"
    return rec[dim]


def aggregate(summary: dict, dim: str, win: Optional[str] = None, state: Optional[str] = None) -> Dict[str, List[int]]:
    first, last = _since(win)
    out: Dict[str, List[int]] = {}
    for key, counts in summary["rows"]:
        day = key[-1]
        if (first and day < first) or (last and day > last):
            continue
        if state and key[FIELDS.index("state")].lower() != state.lower():
            continue
        acc = out.setdefault(_value_of(dim, key, summary["campaigns"]), [0] * len(STAGES))
        for i, n in enumerate(counts):
            acc[i] += n
    return out


def _unknown(name: str) -> bool:
    from src.services import campaign_insights as ci
    return ci.is_unknown(name) or name.startswith("Unknown")


def _rate(n: int, sent: int) -> Optional[float]:
    return (100.0 * n / sent) if sent else None


def _pct(r: Optional[float]) -> str:
    if r is None:
        return "–"
    return f"{r:.1f}%" if r >= 1 or r == 0 else f"{r:.2f}%"


def order(agg: Dict[str, List[int]], measure: str, worst: bool = False, by_rate: bool = False) -> List[Tuple[str, List[int]]]:
    """Rows best first (worst first when asked), places and things not on record last. By rate (and
    for the worst) only rows with at least MIN_SENT sent are compared, when there are any."""
    i = AT[measure]
    known = [(k, v) for k, v in agg.items() if not _unknown(k)]
    unknown = [(k, v) for k, v in agg.items() if _unknown(k)]
    tiebreak = lambda kv: tuple(-kv[1][AT[m]] for m in OUTCOMES) + (-kv[1][AT["sent"]], kv[0].lower())
    if worst or by_rate:
        pool = [kv for kv in known if kv[1][AT["sent"]] >= MIN_SENT] or known
        rest = [kv for kv in known if kv not in pool]
        sign = 1 if worst else -1
        pool.sort(key=lambda kv: (sign * (_rate(kv[1][i], kv[1][AT["sent"]]) or 0), -kv[1][AT["sent"]], kv[0].lower()))
        rest.sort(key=lambda kv: (-kv[1][i],) + tiebreak(kv))
        known = pool + rest
    else:
        known.sort(key=lambda kv: (-kv[1][i],) + tiebreak(kv))
    unknown.sort(key=lambda kv: (-kv[1][i],) + tiebreak(kv))
    return known + unknown


# --- The answer -----------------------------------------------------------------------------

DIM_WORDS = {   # en, Hinglish, Hindi, column
    "template": ("template", "template", "टेम्पलेट", "Template"),
    "campaign": ("campaign", "campaign", "कैंपेन", "Campaign"),
    "pair": ("campaign's template", "campaign ka template", "कैंपेन का टेम्पलेट", "Campaign · template"),
    "state": ("state", "state", "राज्य", "State"),
    "district": ("district", "district", "ज़िला", "District"),
    "category": ("business category", "business category", "बिज़नेस कैटेगरी", "Category"),
    "language": ("message language", "message ki bhasha", "मैसेज की भाषा", "Language"),
    "time_of_day": ("time of day", "time", "समय", "Time sent (IST)"),
    "weekday": ("day of the week", "din", "दिन", "Day sent"),
}
MEASURE_WORDS = {   # en, Hinglish, Hindi, column, none (en, Hinglish, Hindi)
    "lead": ("leads", "leads", "लीड्स", "Leads", ("a lead", "koi lead", "कोई लीड")),
    "qualified": ("qualified leads", "qualified leads", "क्वालिफाइड लीड्स", "Qualified",
                  ("a qualified lead", "koi qualified lead", "कोई क्वालिफाइड लीड")),
    "interested": ("people who started applying", "apply shuru karne wale", "आवेदन शुरू करने वाले", "Applying",
                   ("anyone who started applying", "koi applicant", "कोई आवेदक")),
    "engaged": ("replies (people who replied or tapped)", "replies (reply ya tap karne wale)",
                "जवाब (जवाब या टैप करने वाले)", "Replied", ("a reply", "koi reply", "कोई जवाब")),
    "read": ("messages read", "read hue messages", "पढ़े गए मैसेज", "Read", ("a read message", "koi read", "कोई पढ़ा गया मैसेज")),
    "delivered": ("messages delivered", "deliver hue messages", "डिलीवर हुए मैसेज", "Delivered",
                  ("a delivered message", "koi delivered message", "कोई डिलीवर हुआ मैसेज")),
    "failed": ("failed messages", "fail hue messages", "फ़ेल हुए मैसेज", "Failed",
               ("a failed message", "koi failed message", "कोई फ़ेल मैसेज")),
    "sent": ("messages sent", "bheje gaye messages", "भेजे गए मैसेज", "Sent",
             ("a message sent", "koi message", "कोई भेजा गया मैसेज")),
    "found": ("businesses found", "businesses", "बिज़नेस", "Businesses", ("a business", "koi business", "कोई बिज़नेस")),
}
WHEN = {  # en (after the sentence), Hinglish and Hindi (opening it)
    "today": (" today", "Aaj", "आज"), "yesterday": (" yesterday", "Kal", "कल"),
    "week": (" in the last 7 days", "Pichhle 7 din mein", "पिछले 7 दिन में"),
    "month": (" in the last 30 days", "Pichhle 30 din mein", "पिछले 30 दिन में"),
    None: (" so far", "Ab tak", "अब तक"),
}
WINDOW_LABEL = {"today": "Today", "yesterday": "Yesterday", "week": "Last 7 days", "month": "Last 30 days", None: "All time"}


def _found(db: Session, dim: str, win: Optional[str]) -> Dict[str, List[int]]:
    """Businesses found by state, district or category (the scraping answer's counts), carried in
    the "sent" slot; the card shows them as businesses."""
    span = win if win in ("today", "yesterday", "week", "month") else "total"
    if dim == "category":
        counts = dcl.business_categories(db, span)
    else:
        data = dcl.count(db, "scraping") or {}
        counts = {}
        if dim == "state":
            for name, spans in (data.get("state_spans") or {}).items():
                counts[name or "Unknown"] = counts.get(name or "Unknown", 0) + int(spans.get(span, 0) or 0)
        else:
            for d in (data.get("districts") or {}).values():
                name = d.get("name") or "Unknown"
                counts[name] = counts.get(name, 0) + int(d.get(span, 0) or 0)
    out: Dict[str, List[int]] = {}
    for name, n in counts.items():
        row = [0] * len(STAGES)
        row[AT["sent"]] = n
        out[name] = row
    return out


def rank_card(db: Session, found: dict, ws: List[str], lang: str, user, question: str = "") -> Optional[dict]:
    from src.services import disha_chat as dc
    idx = __import__("src.services.disha_chat_index", fromlist=["get"]).get()
    L = dc.L
    dim, measure, worst, by_rate = found["dim"], found["measure"], found["worst"], found["rate"]
    tab = "dashboard" if measure == "found" else "whatsapp-insights"
    link = dc._tab_link(idx, tab)
    if not dcl.may_see(user, tab):
        label = link["label"] if link else tab
        return dc._card(lang, L(lang, f"Your account does not open **{label}**, so I cannot show these numbers. Ask the admin for access.",
                                f"Aapka account **{label}** nahi khol sakta, isliye ye numbers nahi dikha sakti. Admin se access maangiye.",
                                f"आपका अकाउंट **{label}** नहीं खोल सकता, इसलिए ये नंबर नहीं दिखा सकती। एडमिन से access माँगिए।"),
                        intent=f"rank_{dim}", live={"metric": "rank", "hidden": True})
    q = dcl._stemset(ws)
    text_ws = " ".join(ws)
    win = dcl._window_asked(q - PART_OF_DAY if dim == "time_of_day" else q, text_ws)
    win = None if win == "total" else win
    state = dcl.state_named(ws) if dim not in ("state", "district") and measure != "found" else None
    try:
        if measure == "found":
            agg = _found(db, dim, win)
        else:
            summary = insights_cache.get("chat_rankings", db)
            agg = aggregate(summary, dim, win, state)
    except Exception:
        db.rollback()
        return dc._card(lang, L(lang, f"I could not read these numbers just now. They are on **{link['label'] if link else tab}**.",
                                f"Ye numbers abhi nahi padh paayi. Ye **{link['label'] if link else tab}** par hain.",
                                f"ये नंबर अभी नहीं पढ़ पाई। ये **{link['label'] if link else tab}** पर हैं।"),
                        links=[link] if link else [], intent=f"rank_{dim}", live={"metric": "rank", "error": True})
    d_en, d_hing, d_hi, d_col = DIM_WORDS[dim]
    asked = measure
    if measure is None:   # "which template did best": judged on the stage nearest a lead with enough data
        totals = {m: sum(v[AT[m]] for v in agg.values()) for m in OUTCOMES}
        measure = next((m for m in OUTCOMES if totals[m] >= 10), None) or next((m for m in OUTCOMES if totals[m]), "engaged")
    slot = "sent" if measure == "found" else measure
    total = sum(v[AT[slot]] for v in agg.values())
    fallback = None
    if total == 0 and measure in OUTCOMES and not worst:
        fallback = next((m for m in OUTCOMES if sum(v[AT[m]] for v in agg.values())), None)
    ranked = order(agg, fallback or slot, worst, by_rate and measure != "found")
    m_en, m_hing, m_hi, m_col, none = MEASURE_WORDS[measure]
    w_en, w_hing, w_hi = WHEN[win]
    where_en = f" in {state}" if state else ""
    where_hing = f" ({state} mein)" if state else ""
    where_hi = f" ({state} में)" if state else ""
    f = dcl._fmt
    if not ranked or not sum(v[AT["sent"]] for _, v in ranked):
        text = L(lang, f"No campaign message has gone out{where_en}{w_en}, so there is nothing to rank yet." if measure != "found"
                 else f"No business was found{w_en}.",
                 f"{w_hing}{where_hing} koi campaign message nahi gaya, isliye abhi rank karne ko kuch nahi hai." if measure != "found"
                 else f"{w_hing} koi business nahi mila.",
                 f"{w_hi}{where_hi} कोई कैंपेन मैसेज नहीं गया, इसलिए अभी रैंक करने को कुछ नहीं है।" if measure != "found"
                 else f"{w_hi} कोई बिज़नेस नहीं मिला।")
        return dc._card(lang, text + " " + L(lang, f"_(as of {dcl._as_of()})_", f"_({dcl._as_of()} tak)_", f"_({dcl._as_of()} तक)_"),
                        links=[link] if link else [], intent=f"rank_{dim}", sources=["live: campaign results"],
                        live={"metric": "rank", "dim": dim, "measure": measure, "window": win, "as_of": dcl._now().isoformat()})
    top_name, top = ranked[0]
    use = fallback or slot
    n, sent = top[AT[use]], top[AT["sent"]]
    second = ranked[1] if len(ranked) > 1 else None
    outcome = measure in OUTCOMES
    if fallback:
        fb_en, fb_hing, fb_hi = MEASURE_WORDS[fallback][:3]
        text = L(lang, f"No {d_en} has brought {none[0]}{where_en}{w_en}. The furthest so far: **{top_name}**, with **{f(n)}** {fb_en} "
                       f"from {f(sent)} messages sent ({_pct(_rate(n, sent))}).",
                 f"{w_hing} kisi bhi {d_hing} ke khaate mein {none[1]} nahi hai{where_hing}. Sabse aage abhi: **{top_name}**, "
                 f"**{f(n)}** {fb_hing} ke saath, {f(sent)} bheje gaye messages mein se ({_pct(_rate(n, sent))}).",
                 f"{w_hi} किसी भी {d_hi} के खाते में {none[2]} नहीं है{where_hi}। अभी सबसे आगे: **{top_name}**, **{f(n)}** {fb_hi} के साथ, "
                 f"{f(sent)} भेजे गए मैसेज में से ({_pct(_rate(n, sent))})।")
    elif worst:
        text = L(lang, f"**{top_name}** did worst on {m_en}{where_en}{w_en}: {_pct(_rate(n, sent))} of {f(sent)} messages sent ({f(n)}).",
                 f"{w_hing} {m_hing} mein sabse kamzor **{top_name}** raha{where_hing}: {f(sent)} mein se {_pct(_rate(n, sent))} ({f(n)}).",
                 f"{w_hi} {m_hi} में सबसे कमज़ोर **{top_name}** रहा{where_hi}: {f(sent)} में से {_pct(_rate(n, sent))} ({f(n)})।")
        if any(v[AT["sent"]] >= MIN_SENT for _, v in ranked):
            text += " " + L(lang, f"Only those with at least {MIN_SENT} messages sent are compared.",
                            f"Sirf woh compare kiye jinke kam se kam {MIN_SENT} messages gaye.",
                            f"सिर्फ़ वे तुलना में हैं जिनके कम से कम {MIN_SENT} मैसेज गए।")
    elif by_rate and measure != "found":
        text = L(lang, f"**{top_name}** has the best {RATE_WORD.get(measure, m_col.lower())} rate{where_en}{w_en}: {_pct(_rate(n, sent))} "
                       f"({f(n)} of {f(sent)} messages sent).",
                 f"{w_hing} {m_hing} ka rate **{top_name}** ka sabse accha hai{where_hing}: {_pct(_rate(n, sent))} ({f(sent)} mein se {f(n)}).",
                 f"{w_hi} {m_hi} की दर **{top_name}** की सबसे अच्छी है{where_hi}: {_pct(_rate(n, sent))} ({f(sent)} में से {f(n)})।")
    elif second and second[1][AT[use]] == n and n > 0:
        b = second[0]
        text = L(lang, f"**{top_name}** and **{b}** tie for the most {m_en}{where_en}{w_en}: **{f(n)}** each.",
                 f"{w_hing} **{top_name}** aur **{b}** barabar hain{where_hing}: dono se **{f(n)}** {m_hing}.",
                 f"{w_hi} **{top_name}** और **{b}** बराबर हैं{where_hi}: दोनों से **{f(n)}** {m_hi}।")
    elif measure == "found":
        text = L(lang, f"**{top_name}** has the most businesses found{w_en}: **{f(n)}**.",
                 f"{w_hing} sabse zyada businesses **{top_name}** mein mile: **{f(n)}**.",
                 f"{w_hi} सबसे ज़्यादा बिज़नेस **{top_name}** में मिले: **{f(n)}**।")
    elif outcome:
        text = L(lang, f"**{top_name}** brought the most {m_en}{where_en}{w_en}: **{f(n)}** from {f(sent)} messages sent "
                       f"({_pct(_rate(n, sent))}).",
                 f"{w_hing} sabse zyada {m_hing} **{top_name}** se aaye{where_hing}: **{f(n)}**, {f(sent)} bheje gaye messages mein se "
                 f"({_pct(_rate(n, sent))}).",
                 f"{w_hi} {m_hi} में **{top_name}** सबसे आगे है{where_hi}: **{f(n)}**, {f(sent)} भेजे गए मैसेज में से "
                 f"({_pct(_rate(n, sent))})।")
    else:
        rate_part = (f" ({_pct(_rate(n, sent))} of {f(sent)} sent)", f" ({f(sent)} mein se {_pct(_rate(n, sent))})",
                     f" ({f(sent)} में से {_pct(_rate(n, sent))})") if measure != "sent" else ("", "", "")
        text = L(lang, f"**{top_name}** has the most {m_en}{where_en}{w_en}: **{f(n)}**{rate_part[0]}.",
                 f"{w_hing} sabse zyada {m_hing} **{top_name}** ke hain{where_hing}: **{f(n)}**{rate_part[1]}.",
                 f"{w_hi} {m_hi} में **{top_name}** सबसे आगे है{where_hi}: **{f(n)}**{rate_part[2]}।")
    if second and not worst and not by_rate and not (second[1][AT[use]] == n and n > 0) and second[1][AT[use]] > 0:
        text += " " + L(lang, f"Next: **{second[0]}** ({f(second[1][AT[use]])}).", f"Uske baad: **{second[0]}** ({f(second[1][AT[use]])}).",
                        f"उसके बाद: **{second[0]}** ({f(second[1][AT[use]])})।")
    if outcome and not worst and not by_rate and not fallback:
        best = max((kv for kv in ranked if kv[1][AT["sent"]] >= MIN_SENT and not _unknown(kv[0])),
                   key=lambda kv: (_rate(kv[1][AT[use]], kv[1][AT["sent"]]) or 0), default=None)
        if best and best[0] != top_name and (_rate(best[1][AT[use]], best[1][AT["sent"]]) or 0) > (_rate(n, sent) or 0):
            r = _pct(_rate(best[1][AT[use]], best[1][AT["sent"]]))
            text += " " + L(lang, f"By rate, **{best[0]}** does best: {r} of {f(best[1][AT['sent']])} sent.",
                            f"Rate mein **{best[0]}** sabse aage hai: {f(best[1][AT['sent']])} mein se {r}.",
                            f"दर में **{best[0]}** सबसे आगे है: {f(best[1][AT['sent']])} में से {r}।")
    if asked is None and not fallback:
        text += " " + L(lang, f"(Judged on {m_en}, the stage nearest a lead with enough numbers.)",
                        f"({m_hing} par parkha: lead ke sabse paas wala stage jismein kaafi numbers hain.)",
                        f"({m_hi} पर परखा: लीड के सबसे पास वाला स्टेज जिसमें काफ़ी नंबर हैं।)")
    if measure == "lead" and win is None and not state:
        leads = dcl.count(db, "leads")
        in_c = sum(v[AT["lead"]] for v in agg.values())
        if leads and leads.get("total", 0) > in_c:
            text += " " + L(lang, f"{f(in_c)} of all {f(leads['total'])} leads came through campaigns; the rest came another way.",
                            f"Kul {f(leads['total'])} leads mein se {f(in_c)} campaigns se aaye; baaki dusre raste se.",
                            f"कुल {f(leads['total'])} लीड्स में से {f(in_c)} कैंपेन से आईं; बाकी दूसरे रास्ते से।")
    if measure != "found":
        text += " " + L(lang, "_Credit goes to the last campaign a person got before they first wrote back; test campaigns and the "
                              "team's own numbers are left out._",
                        "_Credit us aakhri campaign ko jaata hai jo pehle reply se pehle gaya tha; test campaigns aur team ke numbers "
                        "shamil nahi._",
                        "_क्रेडिट उस आख़िरी कैंपेन को जाता है जो पहले जवाब से पहले गया था; टेस्ट कैंपेन और टीम के नंबर शामिल नहीं।_")
    text += " " + L(lang, f"_(as of {dcl._as_of()})_", f"_({dcl._as_of()} tak)_", f"_({dcl._as_of()} तक)_")

    label_as = "found" if measure == "found" else use     # found counts sit in the "sent" slot
    shown = MEASURE_WORDS[label_as][3]
    rows = []
    for name, v in ranked[:ROWS]:
        row = {"name": name, "value": v[AT[use]]}
        if measure != "found":
            row.update(sent=v[AT["sent"]], rate=round(_rate(v[AT[use]], v[AT["sent"]]) or 0, 2))
        rows.append(row)
    if (worst or by_rate) and measure != "found" and use in RATE_WORD:     # "Reply rate", not "Replied rate"
        shown = RATE_WORD[use].capitalize()
    rank = {"dim": d_col, "measure": shown, "window": WINDOW_LABEL[win] + (f" · {state}" if state else ""),
            "order": "worst" if worst else ("rate" if by_rate and measure != "found" else "most"), "rows": rows}
    if measure != "found":
        steps = ("sent", "engaged", "interested", "qualified", "lead")
        rank["funnel"] = {"name": top_name, "labels": [MEASURE_WORDS[s][3] for s in steps], "values": [top[AT[s]] for s in steps]}
    extra = ["whatsapp-campaign", "whatsapp-templates"] if dim in ("template", "pair", "campaign") else []
    links = [l for l in [link] + [dc._tab_link(idx, t) for t in extra] if l]
    stat_label = {"lead": "leads", "qualified": "qualified", "interested": "applying", "engaged": "replied"}.get(use, MEASURE_WORDS[label_as][3].lower())
    return dc._card(lang, text, stat={"value": n, "label": f"{stat_label} · {top_name}"[:60], "icon": "trending_down" if worst else "emoji_events"},
                    rank=rank, links=links[:3], intent=f"rank_{dim}", sources=["live: campaign results"],
                    live={"metric": "rank", "dim": dim, "measure": measure, "shown": use, "window": win,
                          "as_of": dcl._now().isoformat()})


def prompt_line(db: Session, user=None) -> str:
    """The campaign results in one compact line for Claude: the top templates, campaigns and states by
    how far people got (counts and names only)."""
    if not dcl.may_see(user, "whatsapp-insights"):
        return ""
    summary = insights_cache.get("chat_rankings", db)
    parts = []
    for dim, label in (("template", "templates"), ("campaign", "campaigns"), ("state", "states")):
        agg = aggregate(summary, dim)
        if not agg:
            continue
        top = order(agg, "lead")[:3]
        parts.append(f"{label}: " + "; ".join(
            f"{name} leads {v[AT['lead']]}, qualified {v[AT['qualified']]}, applying {v[AT['interested']]}, "
            f"replied {v[AT['engaged']]}, sent {v[AT['sent']]}" for name, v in top))
    if not parts:
        return ""
    return ("[campaign results, all time; a person counts for the last campaign sent before their first reply; the team's "
            "own numbers and trial runs left out] " + " | ".join(parts))
