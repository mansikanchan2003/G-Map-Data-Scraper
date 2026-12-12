"""
The disposition a team member's comment on an application points to (3 Dec 2026).

"Call kiya, phone nahi uthaya" is "Ringing but not picked"; "switch off tha" is "Switched off";
"bola paisa nahi hai" is "Financial constraint currently". The comment is read when it is saved
and, since 12 Dec 2026 (Mansi), the disposition it points to is SET at once, as the person who
wrote the comment (routers/applications.add_comment); before, it was only suggested for a click.

Fixed rules, no language model (no cost, the same words always give the same answer): the team's
own words about a call (TEAM_RULES), the phrases the admin approved from the team's corrections
(learned, on Agent quality → Note rules), and the rules the bot reads a lead's reply with
(reply_dispositions), since a comment often repeats what the lead said.

A note often tells a story: "RNR tha, phir baat hui, docs kal bhejega". The LAST thing it says
decides (12 Dec 2026); the other dispositions it also reads are offered beside it, for a click.
A time in it ("kal 11 baje call karna") is the time to call back, so the reminder falls then.
"""
import json
import re
from datetime import datetime, timezone
from typing import List, Optional, Tuple

# (disposition, phrases) in the team's words.
TEAM_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("unr_switched_off", ("switch off", "switched off", "switch of", "phone band", "phone off", "mobile band",
                          "फोन बंद", "स्विच ऑफ", "ફોન બંધ")),
    ("unr_no_coverage", ("out of coverage", "no network", "network nahi", "network issue", "coverage area",
                         "नेटवर्क नहीं", "નેટવર્ક નથી")),
    ("unr_not_reachable", ("not reachable", "reachable nahi", "nahi lag raha", "lag nahi raha", "nhi lag raha",
                           "not connecting", "connect nahi", "call nahi lagi", "call nahi lag",
                           "नहीं लग रहा", "लग नहीं रहा", "લાગતો નથી")),
    ("rnr_not_picked", ("rnr", "ringing", "ring ho raha", "ring hua", "phone nahi uthaya", "call nahi uthaya",
                        "nahi uthaya", "uthaya nahi", "nhi uthaya", "not picked", "did not pick", "didn't pick",
                        "not picking", "phone nahi utha", "call not picked", "फोन नहीं उठाया", "कॉल नहीं उठाया",
                        "ફોન ઉપાડ્યો નથી")),
    ("rnr_no_answer", ("no answer", "no response", "koi jawab nahi", "jawab nahi diya", "reply nahi",
                       "response nahi", "जवाब नहीं", "જવાબ નથી")),
    ("rej_eligibility", ("not eligible", "eligible nahi", "below 12th", "12th nahi", "12th pass nahi",
                         "10th pass", "eligibility nahi", "योग्य नहीं", "पात्र नहीं")),
    ("ni_investment", ("invest nahi", "investment nahi", "investment issue", "can't invest", "cannot invest",
                       "invest nahi kar", "lakh nahi", "investment nahi kar", "निवेश नहीं", "રોકાણ નથી")),
    ("int_esaf", ("esaf interested", "esaf me interested", "esaf mein interested", "esaf chahiye",
                  "esaf ke liye", "interested in esaf")),
    ("int_sbi", ("sbi interested", "sbi me interested", "sbi mein interested", "interested in sbi")),
    ("int_dc_visit", ("dc visit", "visit chahiye", "milna chahta", "milna chahte", "ghar aake", "dc se milna")),
    ("int_docs_pending", ("docs bhejega", "docs bhejegi", "docs bhejenge", "documents bhejega", "documents bhejegi",
                          "documents bhejenge", "docs pending", "documents pending", "will send documents",
                          "will send docs", "docs kal", "documents kal", "docs bhej dega", "docs bhej degi",
                          "दस्तावेज़ भेजेगा", "डॉक्यूमेंट भेजेगा")),
    ("int_more_info", ("more info", "more information", "details chahiye", "jankari chahiye",
                       "information chahiye", "aur jankari", "जानकारी चाहिए", "માહિતી જોઈએ")),
]

# The quick notes above the note box (Applications): one click writes the words, and each is read
# back as its disposition (tests/test_note_rules checks every one).
CHIPS: List[dict] = [
    {"label": "RNR", "text": "Call kiya, phone nahi uthaya", "key": "rnr_not_picked"},
    {"label": "Switched off", "text": "Phone switch off tha", "key": "unr_switched_off"},
    {"label": "Not reachable", "text": "Number not reachable", "key": "unr_not_reachable"},
    {"label": "Call back at…", "text": "Kal 11 baje call karna", "key": "busy_at_time"},
    {"label": "Docs pending", "text": "Baat hui, docs kal bhejega", "key": "int_docs_pending"},
    {"label": "SBI interested", "text": "Baat hui, SBI interested", "key": "int_sbi"},
    {"label": "ESAF interested", "text": "Baat hui, ESAF interested", "key": "int_esaf"},
    {"label": "More info", "text": "More info chahiye", "key": "int_more_info"},
    {"label": "DC visit", "text": "DC visit chahiye", "key": "int_dc_visit"},
    {"label": "Investment issue", "text": "Investment nahi kar sakta", "key": "ni_investment"},
    {"label": "Not eligible", "text": "Not eligible, 12th nahi", "key": "rej_eligibility"},
]

LEARNED_KEY = "note_rules_learned"
MAX_ALSO = 3


def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("’", "'").split())


def _last_at(text: str, phrase: str) -> int:
    """Where the phrase last appears, as whole words (Latin) or as written; -1 if not at all."""
    phrase = _norm(phrase)
    if not phrase:
        return -1
    if phrase.isascii():
        hits = [m.start() for m in re.finditer(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", text)]
        return hits[-1] if hits else -1
    return text.rfind(phrase)


# --- Phrases the admin approved (Agent quality → Note rules) -------------------------------

def learned(db) -> List[dict]:
    from src.models.app_setting import AppSetting
    row = db.get(AppSetting, LEARNED_KEY)
    try:
        return json.loads(row.value) if row and row.value else []
    except ValueError:
        return []


def _save_learned(db, rules: List[dict]) -> None:
    from src.models.app_setting import AppSetting
    row = db.get(AppSetting, LEARNED_KEY)
    if row is None:
        db.add(AppSetting(key=LEARNED_KEY, value=json.dumps(rules, ensure_ascii=False)))
    else:
        row.value = json.dumps(rules, ensure_ascii=False)
    db.commit()


def teach(db, phrase: str, key: str, by: str) -> List[dict]:
    """The admin approves: these words mean this disposition from now on."""
    from src.services import dispositions as dz
    phrase = _norm(phrase)
    if len(phrase) < 3 or len(phrase) > 80:
        raise ValueError("Give the words, 3 to 80 characters.")
    key = dz.normalise(key)
    if dz.sub(key) is None:
        raise ValueError("Unknown disposition.")
    rules = [r for r in learned(db) if r["phrase"] != phrase]
    rules.append({"phrase": phrase, "key": key, "by": by, "at": datetime.now(timezone.utc).isoformat()})
    _save_learned(db, rules)
    return rules


def forget(db, phrase: str) -> List[dict]:
    phrase = _norm(phrase)
    rules = [r for r in learned(db) if r["phrase"] != phrase]
    _save_learned(db, rules)
    return rules


# --- Reading a note ------------------------------------------------------------------------

def readings(text: Optional[str], now: Optional[datetime] = None,
             taught: Optional[List[dict]] = None) -> List[dict]:
    """
    Every disposition the note points to, latest in the note first:
    [{key, at (datetime or None), phrase, pos, source}], one per disposition.
    """
    from src.services import dispositions as dz, reply_dispositions as rd
    t = _norm(text or "")
    if not t:
        return []
    now = now or datetime.now(timezone.utc)
    found: dict = {}

    def note(key, pos, phrase, source, at=None, rank=0):
        key = dz.normalise(key)
        if pos < 0 or dz.sub(key) is None:
            return
        # The later mention wins; at the same place, an approved phrase, then the team's words.
        best = found.get(key)
        if best is None or (pos, -rank) > (best["pos"], -best["rank"]):
            found[key] = {"key": key, "at": at, "phrase": phrase, "pos": pos, "source": source, "rank": rank}

    for r in taught or []:
        note(r["key"], _last_at(t, r["phrase"]), r["phrase"], "learned", rank=0)
    for key, phrases in TEAM_RULES:
        for p in phrases:
            note(key, _last_at(t, p), p, "team", rank=1)
    for key, phrases in rd.RULES:
        if key == "busy_at_time":
            continue
        for p in phrases:
            pos = _last_at(t, p)
            if pos < 0:
                continue
            k, at = key, None
            if key == "hold_later":
                at = rd.follow_up_date(t, now)
                k = "hold_after_date" if at and rd._DATE.search(t) else key
            elif key == "hold_financial":
                at = rd.follow_up_date(t, now)
            note(k, pos, p, "reply", at=at, rank=2)
    # A time with a word about calling: call back then.
    at = rd.call_time(t, now)
    if at and any(rd._has(t, w) for w in rd._CALL_OR_BUSY):
        last = None
        for last in rd._TIME.finditer(t):
            pass
        note("busy_at_time", last.start() if last else 0, last.group(0) if last else "", "time", at=at, rank=1)

    # "Call karna" with a time is one event: a call at that time, not a second "callback requested".
    if "busy_at_time" in found and "int_callback" in found:
        found["busy_at_time"]["pos"] = max(found["busy_at_time"]["pos"], found.pop("int_callback")["pos"])
    out = sorted(found.values(), key=lambda r: (-r["pos"], r["rank"]))
    # A disposition that asks for a time or a date gets the one the note gives.
    for r in out:
        asks = getattr(dz.sub(r["key"]), "asks", None)
        if r["at"] is None and asks == "time":
            r["at"] = rd.call_time(t, now)
        elif r["at"] is None and asks == "date":
            r["at"] = rd.follow_up_date(t, now)
    return out


def suggest(text: Optional[str], current: Optional[str] = None,
            now: Optional[datetime] = None, taught: Optional[List[dict]] = None) -> Optional[dict]:
    """
    {key, label, at, phrase, also} for the disposition the comment points to (the last one it
    mentions), or None when it points to none, or to the one the lead already has. `also`: the
    other dispositions the note reads as, for the team to pick instead.
    """
    from src.services import dispositions as dz
    found = readings(text, now, taught)
    if not found:
        return None
    first = found[0]
    if first["key"] == dz.normalise(current):
        return None
    return {"key": first["key"], "label": dz.label(first["key"]),
            "at": first["at"].isoformat() if first["at"] else None, "phrase": first["phrase"],
            "also": [{"key": r["key"], "label": dz.label(r["key"]),
                      "at": r["at"].isoformat() if r["at"] else None, "phrase": r["phrase"]}
                     for r in found[1:1 + MAX_ALSO]]}
