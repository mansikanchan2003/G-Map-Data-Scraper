"""
The disposition a team member's comment on an application points to (3 Dec 2026).

"Call kiya, phone nahi uthaya" is "Ringing but not picked"; "switch off tha" is "Switched off";
"bola paisa nahi hai" is "Financial constraint currently". The comment is read when it is saved
and, since 12 Dec 2026 (Mansi), the disposition it points to is SET at once, as the person who
wrote the comment (routers/applications.add_comment); before, it was only suggested for a click.

Fixed rules, no language model (no cost, the same words always give the same answer): first the
team's own words about a call, then the rules the bot reads a lead's reply with
(reply_dispositions), since a comment often repeats what the lead said.
"""
from datetime import datetime, timezone
from typing import List, Optional, Tuple

# (disposition, phrases) in the team's words, checked in this order; the first that matches wins.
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


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def suggest(text: Optional[str], current: Optional[str] = None,
            now: Optional[datetime] = None) -> Optional[dict]:
    """
    {key, label, at, phrase} for the disposition the comment points to, or None when it points
    to none, or to the one the lead already has.
    """
    from src.services import dispositions as dz, reply_dispositions
    t = _norm(text or "")
    if not t:
        return None
    now = now or datetime.now(timezone.utc)
    key, at, phrase = None, None, None
    for k, phrases in TEAM_RULES:
        hit = next((p for p in phrases if reply_dispositions._has(t, p)), None)
        if hit:
            key, phrase = k, hit
            break
    if key is None:
        found = reply_dispositions.detect(t, now)
        if found:
            key, at = found
            phrase = reply_dispositions.matched_phrase(t, key)
    if key is None or key == dz.normalise(current) or dz.sub(key) is None:
        return None
    return {"key": key, "label": dz.label(key), "at": at.isoformat() if at else None, "phrase": phrase}
