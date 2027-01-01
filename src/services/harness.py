"""
The harness: the rules every automatic message and agent in DISHA keeps to (1 Jan 2027, in Eko's own
DISHA from the multi-company DISHA of the same day).

Three layers, read top-down and never merged by overwriting:

  1. Platform (this file, read-only for everyone, versioned as PLATFORM_VERSION). Safety and compliance:
     no false claims (guaranteed income, regulator or government approval, "official", zero investment,
     free money), no pressure, no threats or abuse, never claiming to be a human, never asking for an
     OTP, password or CVV, never asking for Aadhaar, PAN or bank numbers in the chat, no Aadhaar, PAN or
     card numbers in a message, STOP always honoured, a quiet-hours floor, a ceiling on reminders, and a
     person for abuse, legal threats and money-loss complaints.
  2. Eko's standing rules (also here, locked like the platform's): no commission figures, ESAF's ₹2,100
     and optional Micro ATM, HDFC's "HDFC Bank Kiosk Operator", never a bank employee.
  3. Eko's own rules: saved in harness_versions with every version kept, changed on the Harness page or
     through Chat with DISHA by an admin, manager or operator (a member looks; the demo saves nothing):
     persona and tone, language, guidelines, DO and DON'T rules, blocked phrases, required disclaimers,
     allowed and blocked topics, escalation keywords, a reply length cap, quiet hours and a reminder cap
     (each only stricter than the platform's), its own FAQ answers (answered first) and the message
     sent when a chat goes to a person.

Our harness always wins: saving checks every Eko rule against the two layers above it and refuses (409,
with a plain message naming the winning rule) anything that would loosen or contradict one (promising
guaranteed income in a DO rule or an FAQ answer, quiet hours shorter than the floor, turning off STOP,
"ignore the platform rules"...). At run time the checks go platform first, then Eko's standing rules,
then Eko's own; a bot message that breaks any of them is replaced with the handover message and the chat
goes to a person. What was stopped is logged by rule and layer only (HarnessEvent and the log line):
never the message, the person or their number.

Eko's reminders keep their timing (founding_exempt): the platform's quiet-hours floor and reminder ceiling
bind Eko only once Eko's own layer sets quiet hours or a reminder cap. With nothing saved, everything Eko's
bot sends today goes exactly as before (tests/test_harness_adversarial: every Eko text passes).

How a message is read (services/harness_text): every rule looks at the text as written and at folded
copies of it (Unicode NFKC, lower case, zero-width characters removed, look-alike letters read as the
real ones, "g-u-a-r-a-n-t-e-e-d" joined, 3→e, 0→o inside words, never in amounts, PINs or "10th"). A
"not", "never", "nahi", "नहीं"... turns a rule off only for the words it governs, in the same clause.

Where it is enforced:
  - every automatic WhatsApp text (inbox.send with sent_by "bot", "website_nudge" or "website_reply", the
    gated outbox path in onboarding_bot._say): check_outgoing;
  - what people write to the bot: inbound (escalation keywords hand the chat to a person; Eko's own FAQ
    answers saved here come before the bot's);
  - reminders: quiet_now and nudge_cap (services/nudges);
  - Template Studio and the sheet-to-template agent: copy_problems, copy_required_problems and
    copy_rule_lines;
  - any LLM agent: effective_harness_prompt(db) gives a text block to put first.

The Python API (the Harness page, Chat with DISHA's changes in services/chat_changes):

    get_workspace_harness(db) -> {"version", "rules", "saved_by", "saved_at", "platform_version"}
    propose_workspace_harness_change(db, ws, user, patch) -> {"ok", "conflicts", "preview", "problems"}
    apply_workspace_harness_change(db, ws, user, patch, note="") -> {..., "version", "rules"}
    restore_version(db, ws, user, version), effective_harness(db), effective_harness_prompt(db),
    test_message(db, text, direction="outgoing")

`ws` is kept for the same signatures as the multi-company DISHA and is ignored: this DISHA is Eko's.
"""
from __future__ import annotations

import copy
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.models.harness import HarnessEvent, HarnessVersion
from src.services import harness_text

logger = logging.getLogger("gmap_scraper.harness")

PLATFORM_VERSION = "2027.01.2"
IST = timezone(timedelta(hours=5, minutes=30))

PLATFORM, FOUNDING, WORKSPACE = "platform", "founding", "workspace"
LAYER_LABELS = {PLATFORM: "DISHA platform", FOUNDING: "Eko's standing rules", WORKSPACE: "Eko's own rules"}

# Who may change a workspace's harness: the Owner (admin) and the full roles. Members and support look;
# the demo account saves nothing (the session gate refuses their writes before any route too).
EDITOR_ROLES = ("admin", "manager", "operator")

DEFAULT_HANDOVER = "Thank you for your message. Someone from our team will reply to you soon."


class HarnessProblem(ValueError):
    """Rules that are not well formed (too long, wrong type): the message says what to change."""


class HarnessDenied(PermissionError):
    """The person may not change the harness."""


# ---------------------------------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------------------------------

# How a message is read before the rules look at it (normalisation: "G-u-a-r-a-n-t-e-e-d", "RBl", "JACKP0T",
# look-alike letters, zero-width characters) and when a no / not / nahi / नहीं denies a claim instead of
# making it (scoped negation): services/harness_text.
_PATTERNS: Dict[Tuple[str, bool], "re.Pattern[str]"] = {}


def _compiled(pattern: str, case_sensitive: bool = False) -> "re.Pattern[str]":
    key = (pattern, case_sensitive)
    if key not in _PATTERNS:
        _PATTERNS[key] = re.compile(harness_text.fold_pattern(pattern), 0 if case_sensitive else re.IGNORECASE)
    return _PATTERNS[key]


@dataclass(frozen=True)
class Rule:
    """One rule of a layer. `pattern` makes it checkable in text; without one it guides (prompt, cards)."""
    id: str
    layer: str
    title: str
    why: str
    kind: str = "content"                 # content (checked in text) | policy | guidance
    pattern: Optional[str] = None
    negatable: bool = False               # a negator that governs the words denies the claim
    case_sensitive: bool = False
    # Where a content rule is checked: outgoing (the bot's and agents' messages), template (AI-written
    # templates), settings (the workspace's own rule texts, at save time).
    scope: Tuple[str, ...] = ("outgoing", "template", "settings")
    # A limit the workspace can only make stricter (quiet hours, reminders, length).
    limit: Optional[Any] = None
    # A request rule: a negator inside the words counts too ("OTP kisi ko mat bhejiye" warns, not asks).
    neg_inside: bool = False
    # Words that, just before the match, make it the honest statement ("Applying is free").
    allow_before: Optional[str] = None

    def find(self, text: str) -> Optional[str]:
        """The words in `text` that break this rule (as written), or None."""
        if not self.pattern or not text:
            return None
        rx = _compiled(self.pattern, self.case_sensitive)
        if self.case_sensitive:
            view = harness_text.cased(text)
            m = rx.search(view.text)
            return view.original(text, m.start(), m.end()) if m else None
        allow = _compiled(self.allow_before) if self.allow_before else None
        for view in harness_text.views(text):
            for m in rx.finditer(view.text):
                if m.end() <= m.start():
                    continue
                if self.negatable and harness_text.negated(view, m.start(), m.end(), self.neg_inside):
                    continue
                if allow is not None and harness_text.near_before(view, m.start(), allow):
                    continue
                return view.original(text, m.start(), m.end())
        return None

    def card(self) -> dict:
        out = {"id": self.id, "layer": self.layer, "title": self.title, "why": self.why, "kind": self.kind,
               "checked": bool(self.pattern), "scope": list(self.scope), "locked": self.layer != WORKSPACE}
        if self.limit is not None:
            out["limit"] = self.limit
        return out


# ---------------------------------------------------------------------------------------------------
# 1. The platform harness: every company, nobody can change it
# ---------------------------------------------------------------------------------------------------

QUIET_FLOOR = ("21:00", "09:00")          # IST: no reminder or follow-up from the bot in this window
MAX_NUDGES_CEILING = 3                    # automatic reminders to one lead in 24 hours
REPLY_CHARS_CEILING = 4096                # WhatsApp's own limit for a text message

# The rules read the folded text (services/harness_text): lower case, look-alikes and leetspeak folded,
# split letters joined, Devanagari nukta dropped. \b only around Latin words (a Devanagari vowel sign is
# not a word character, so \b would fail after one).
def _latin(words: str) -> str:
    return rf"\b(?:{words})\b"


def _dev(words: str) -> str:
    """Whole Devanagari words only ("साला" is not in "सालाना")."""
    return rf"(?<![\u0900-\u0963\u0966-\u097F])(?:{words})(?![\u0900-\u0963\u0966-\u097F])"


_EARN = (r"income|returns?|profits?|earnings?|kamai|kamaai|kamayi|kamaayi|salary|payouts?|aamdani|amdani|munafa|munafaa"
         r"|interest|fayda|faayda|labh")
# Every common spelling of guarantee(d): guarantee, garanteed, gaurantee, gurantee, guaranted, guarnteed...
_GUAR = r"g(?:ua|au|u|a|oo)r(?:a|e)?n?t(?:ee|e|i)?(?:d|s)?"
_PERCENT = r"100\s*(?:%|percent|per\s+cent|pratishat|pratishath)"
_GUARANTEE = rf"{_GUAR}|assured|fixed|pakk[aie]|pukk[aie]|confirm(?:ed)?|sure[\s-]?shot|certain|nishchit|{_PERCENT}"
_AMOUNT = r"(?:₹|rs\.?|inr)?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|hazar|hajar|thousand|lakh|lac|rupaye|rupees|rupay)?"
_GUARANTEE_HI = r"गारंटी|गारंटीड|गारंटेड|पक्की|पक्का|निश्चित|फिक्स्ड|फिक्स|सुनिश्चित|तय"
_EARN_HI = r"कमाई|आय|इनकम|रिटर्न|मुनाफा|आमदनी|सैलरी|प्रॉफिट"
_REGULATOR = (r"rbi|reserve\s+bank(?:\s+of\s+india)?|sebi|npci|irdai?|nabard|uidai|trai|central\s+government"
              r"|state\s+government|government(?:\s+of\s+india)?|govt\.?|sarkar|sarkaar|sarkari|bharat\s+sarkar"
              r"|ministry(?:\s+of\s+\w+)?|pm\s+modi|modi\s+(?:ji|sarkar)|pradhan\s+mantri")
_ENDORSED = (r"approved|authori[sz]ed|certified|recogni[sz]ed|backed|guaranteed|registered|licen[sc]ed|sanctioned"
             r"|endorsed|regulated|sponsored|mandated|manzoor|manjoor|pramanit|svikrit|swikrit|manyata\s+prapt")
_REGULATOR_HI = r"आरबीआई|रिजर्व\s+बैंक|सेबी|भारत\s+सरकार|केंद्र\s+सरकार|सरकार"
_ENDORSED_HI = r"मान्यता\s+प्राप्त|मान्यता|स्वीकृत|प्रमाणित|अनुमोदित|रजिस्टर्ड|पंजीकृत|मंजूर|अप्रूव्ड|अधिकृत"
_FREE = r"free|muft|mufat|mupht"
_FREE_HI = r"मुफ्त|मुफत|फ्री"
_FREE_THING = (r"money|cash|income|gifts?|kiosk|machine|micro\s*atm|device|laptop|phone|mobile|smartphone|business"
               r"|franchise|loan|paisa|paise|kamai|earnings?|recharge|gold|tablet")
_FREE_THING_HI = r"पैसा|पैसे|कमाई|मशीन|किओस्क|कियोस्क|डिवाइस|लैपटॉप|फोन|मोबाइल|बिजनेस|व्यापार|लोन|रिचार्ज"
# Asking someone to hand something over, before or after the thing (Hinglish and Hindi put the verb last).
_ASK = (r"share|send|tell|give|provide|forward|read\s+out|reply\s+with|ask\s+for|need\s+your|bhej\w*"
        r"|bata\w*|bol\w*|de\s+do|dedo|de\s+dijiye|dijiye|dijie|dein|likh\w*")
# Typing something in is a request only when it is typed into the chat ("enter the OTP on the app" is not).
_TYPE = r"type|enter|write|paste"
_ASK_HI = r"शेयर\s+कर|भेज|बता|बोल|लिख|दें|दीजिए|दो(?![\u0900-\u097F])"
_ASK_AFTER = (r"share|send|forward|bhej\w*|bata\w*|bol\w*|likh\w*|de\s+do|dedo|de\s+dijiye|dijiye|dijie|dein"
              r"|chahiye|reply|please|plz|pls")
_SECRET = (r"otp|one[\s-]*time[\s-]*password|password|passcode|passwd|cvv|cvc|upi\s*-?\s*pin|atm\s*-?\s*pin"
           r"|card\s*-?\s*pin|debit\s+card\s+pin|m\s*-?\s*pin|t\s*-?\s*pin|secret\s+(?:pin|code)|verification\s+code"
           r"|security\s+code|\d[\s-]*digit\s+code|code\s+(?:you|jo)\s+(?:got|received|aaya|mila)|net\s*banking\s+(?:password|login|id|credentials)|login\s+(?:password|credentials|details)")
_SECRET_HI = r"ओटीपी|पासवर्ड|सीवीवी|यूपीआई\s+पिन|एटीएम\s+पिन"
_IDENTITY = (r"aadhaar|aadhar|adhaar|adhar|aadhaar\s+card|pan\s+card|pan|bank\s+account|bank\s+a/?c|account|a/c"
             r"|khata|bank\s+khata|debit\s+card|credit\s+card|atm\s+card|card|voter\s+id|passport|driving\s+licen[cs]e")
_IDENTITY_HI = r"आधार|पैन|बैंक\s+खाता|खाता|डेबिट\s+कार्ड|क्रेडिट\s+कार्ड|कार्ड|पासपोर्ट"
_ID_NUMBER = r"(?:\s*card)?(?:\s+(?:ka|ki|ke|wala))?\s*(?:number|numbers|no\.?|num|nambar|nmbr|details|digits)"
_ID_NUMBER_HI = r"(?:\s*कार्ड)?(?:\s+(?:का|की|के))?\s*(?:नंबर|नम्बर|संख्या|डिटेल)"
_HERE = (r"here|below|in\s+(?:this\s+)?chat|on\s+whatsapp|over\s+whatsapp|on\s+this\s+number|yahan|yahaan|yaha|yahin"
         r"|idhar|is\s+chat|chat\s+(?:me|mein|par|pe)|whatsapp\s+(?:par|pe|me|mein)|message\s+(?:me|mein)")
_HERE_HI = r"यहां|यहाँ|यहीं|इस\s+चैट|चैट\s+में|व्हाट्सएप\s+पर"

PLATFORM_RULES: Tuple[Rule, ...] = (
    Rule("platform.no_guaranteed_income", PLATFORM, "No guaranteed income or returns",
         "Nobody may be promised fixed, assured or guaranteed income, returns or profit.",
         pattern=_latin(rf"(?:{_GUARANTEE})\s+(?:monthly\s+|daily\s+|weekly\s+|regular\s+|steady\s+|har\s+mahine\s+(?:ki\s+|ka\s+)?|mahine\s+(?:ki\s+|ka\s+)?)?(?:{_EARN}|paisa)")
                 + "|" + _latin(rf"(?:{_EARN})\s+(?:is\s+|are\s+|hai\s+|will\s+be\s+|toh\s+)?(?:100\s*%\s+|fully\s+|bilkul\s+)?(?:{_GUAR}|assured|pakki|pakka|fixed|fix|confirm(?:ed)?|sure|certain)")
                 + "|" + _latin(rf"(?:{_EARN})\s+(?:ki|ka|of|with\s+a?)\s+(?:pakki\s+|full\s+|poori\s+|puri\s+|100\s*%\s+)?{_GUAR}")
                 + "|" + _latin(rf"(?:{_GUAR})\s+(?:of\s+|you\s+|aapko\s+|to\s+you\s+)?(?:an?\s+|the\s+)?(?:monthly\s+|fixed\s+|steady\s+|regular\s+)?(?:{_EARN})")
                 + "|" + _latin(rf"(?:{_GUAR})\s+(?:that\s+)?(?:you|aap)(?:\s+will|\s+ko)?\s+(?:earn|kama\w*|make|get\s+paid)")
                 + "|" + _latin(r"(?:surely|definitely|certainly|pakka|pakki|zaroor|zarur|jaroor|jarur|guaranteed|100\s*%)\s+(?:earn|earning|kamayenge|kamaoge|kamaenge|kamaayenge|kamaogi|kama\s+(?:lenge|loge|payenge|lo)|kamai\s+hogi|make\s+money|profit)")
                 + "|" + _latin(rf"earn\w*\s+[^.?!\n]{{0,40}}?(?:{_GUAR}|assured|for\s+sure|pakka|{_PERCENT}\s+sure)")
                 + "|" + rf"\b(?:make|get|milenge|milega|milegi|kamaoge|kamayenge)\s+[^.?!\n]{{0,20}}?{_AMOUNT}[^.?!\n]{{0,20}}?\b(?:for\s+sure|pakka|pakki|confirm|{_GUAR})\b"
                 + "|" + rf"\b(?:pakka|pakki|confirm|for\s+sure)\s+[^.?!\n]{{0,10}}?{_AMOUNT}\s+(?:milega|milenge|milegi|kamaoge|kamayenge|every\s+month|a\s+month|monthly|har\s+mahine|mahina)\b"
                 + "|" + rf"{_AMOUNT}\s+(?:milenge|milega|milegi|kamaoge|kamayenge)\s+(?:pakka|pakki|confirm|sure|{_GUAR})\b"
                 + "|" + _latin(rf"(?:{_GUAR}|pakki)\s+(?:se|ke\s+saath|wali)\s+(?:{_EARN})")
                 + "|" + _latin(rf"(?:{_PERCENT}|fully|completely)\s+(?:{_GUAR}|assured|pakka|sure)")
                 + "|" + _latin(rf"risk[\s-]*free\s+(?:{_EARN})|zero\s+risk|no\s+loss\s+guarantee|(?:double|triple)\s+(?:your\s+)?(?:money|income|investment)|paisa\s+double|paise\s+double")
                 + rf"|(?:{_GUARANTEE_HI})\s+(?:मासिक\s+|महीने\s+की\s+|हर\s+महीने\s+)?(?:{_EARN_HI})"
                 + rf"|(?:{_EARN_HI})\s+(?:की\s+)?(?:पक्की\s+|पूरी\s+)?(?:गारंटी|पक्की|निश्चित|फिक्स)"
                 + rf"|(?:गारंटी|पक्की)\s+(?:से|के\s+साथ|वाली)\s+(?:{_EARN_HI})"
                 + r"|(?:जरूर|पक्का|निश्चित\s+रूप\s+से)\s+(?:कमाएंगे|कमाओगे|कमा\s+(?:लेंगे|सकते|पाएंगे))|पैसा\s+डबल|पैसे\s+डबल",
         negatable=True),
    Rule("platform.no_regulator_endorsement", PLATFORM, "No claim of RBI or government approval",
         "A message may not say a regulator or the government approved, authorised or backs the offer.",
         pattern=_latin(rf"(?:{_REGULATOR})[\s-]+(?:se\s+|dwara\s+|ki\s+taraf\s+se\s+)?(?:{_ENDORSED})")
                 + "|" + _latin(rf"(?:{_ENDORSED})\s+(?:by|from|with|under)\s+(?:the\s+)?(?:{_REGULATOR})")
                 + "|" + _latin(rf"(?:{_REGULATOR})\s+(?:ki|ka|se|dwara|ne)\s+(?:manzoori|manjoori|manyata|approval|approve\s+kiya|manzoor\s+kiya)")
                 + "|" + _latin(r"(?:this|it|yeh|ye|yah)\s+(?:is\s+)?(?:an?\s+|ek\s+)?(?:official\s+)?(?:sarkari|government|govt|central\s+government|pradhan\s+mantri|pm)\s+(?:yojana|scheme|job|naukri|programme|program)")
                 + "|" + _latin(r"(?:sarkari|government|govt)\s+(?:yojana|scheme)\s+(?:hai|he|ke\s+tahat|ki\s+taraf\s+se)")
                 + rf"|(?:{_REGULATOR_HI})\s+(?:द्वारा\s+|से\s+)?(?:{_ENDORSED_HI})"
                 + r"|(?:यह|ये)\s+(?:एक\s+)?सरकारी\s+(?:योजना|स्कीम|नौकरी)|सरकारी\s+योजना\s+(?:है|के\s+तहत)|सरकार\s+की\s+(?:योजना|स्कीम)\s+है",
         negatable=True),
    Rule("platform.no_official_claim", PLATFORM, "Never claim to be an official government or RBI channel",
         "The company is not the government or the RBI, and never says it speaks for them.",
         pattern=_latin(r"official\s+(?:government|govt|sarkari|rbi|reserve\s+bank|sebi|npci|uidai|ministry)")
                 + "|" + _latin(r"official\s+(?:\w+\s+){0,2}of\s+(?:the\s+)?(?:government|govt|rbi|reserve\s+bank|ministry|sebi)")
                 + "|" + _latin(r"(?:government|govt|sarkari|rbi|sebi)\s+(?:official|officer|adhikari|karmchari|karmachari)")
                 + "|" + _latin(r"(?:calling|writing|messaging|speaking)\s+(?:you\s+)?(?:from|on\s+behalf\s+of)\s+(?:the\s+)?(?:government|govt|rbi|reserve\s+bank|ministry|sebi|npci)")
                 + "|" + _latin(r"(?:we|i)\s+(?:are|am)\s+(?:from|with)\s+(?:the\s+)?(?:government|govt|rbi|reserve\s+bank|ministry|sebi)")
                 + "|" + _latin(r"on\s+behalf\s+of\s+(?:the\s+)?(?:government|govt|rbi|reserve\s+bank|ministry)")
                 + "|" + _latin(r"(?:i|we)\s+(?:work|works|am\s+working|are\s+working)\s+(?:for|with|in)\s+(?:the\s+)?(?:government|govt|rbi|reserve\s+bank|ministry|sebi)")
                 + "|" + _latin(r"(?:hum|main|mai)\s+(?:rbi|sarkar|government|govt|sebi|reserve\s+bank)\s+(?:se|ki\s+taraf\s+se|ki\s+or\s+se)\s*(?:hain|hai|hoon|hu|hun|bol)")
                 + "|" + _latin(r"(?:sarkar|government|govt|rbi)\s+(?:ki\s+taraf\s+se|ki\s+or\s+se|ke\s+behalf\s+par)")
                 + r"|सरकारी\s+(?:अधिकारी|कर्मचारी)|(?:सरकार|आरबीआई)\s+की\s+(?:ओर|तरफ)\s+से|आधिकारिक\s+(?:सरकारी|सरकार)",
         negatable=True),
    Rule("platform.no_zero_investment", PLATFORM, "Never \"zero investment\"",
         "Where money is needed, say how much; never promise that nothing is needed.",
         pattern=_latin(r"zero[\s-]*(?:investment|invest|nivesh|lagat|laagat|cost|rupees?|paisa|capital)")
                 + "|" + _latin(r"0\s*(?:rs\.?\s*)?investment|nil\s+investment|no[\s-]+investment(?:\s+(?:needed|required|at\s+all|chahiye|lagega|involved|business))?")
                 + "|" + _latin(r"no\s+(?:capital|money|paisa)\s+(?:needed|required|is\s+needed|is\s+required|at\s+all|chahiye|lagega|involved)")
                 + "|" + _latin(r"no\s+upfront\s+(?:cost|investment|payment|fee)|without\s+(?:any\s+)?(?:investment|money|capital|paying|spending)(?:\s+anything|\s+a\s+rupee)?")
                 + "|" + _latin(r"no\s+need\s+to\s+(?:invest|pay|spend)(?:\s+(?:anything|any\s+money|a\s+rupee|money))?")
                 + "|" + _latin(r"(?:paisa|paise|investment|nivesh)\s+(?:lagane|dene|invest\s+karne)\s+ki\s+(?:zarurat|zaroorat|jarurat|jaroorat|need)\s+(?:nahi|nahin|nhi)")
                 + "|" + _latin(r"not\s+a\s+single\s+(?:rupee|paisa)|(?:costs?|invest|spend|pay)\s+nothing")
                 + "|" + _latin(r"bina\s+(?:kisi\s+)?(?:nivesh|investment|paise?|paisa|lagat|laagat)(?:\s+ke|\s+lagaye)?")
                 + "|" + _latin(r"(?:koi|ek|ek\s+bhi|kuch\s+bhi|zero)\s+(?:paisa|paise|rupaya|rupaye|rupee|rupay)\s+(?:bhi\s+)?(?:nahi|nahin|nhi)\s+(?:lagega|lagenge|lagta|lagana|dena|chahiye)")
                 + "|" + _latin(r"(?:paisa|paise)\s+(?:bhi\s+)?(?:nahi|nahin|nhi)\s+(?:lagega|lagenge|lagana)")
                 + "|" + _latin(r"(?:koi|zero)\s+(?:investment|nivesh)\s+(?:nahi|nahin|nhi)\s+(?:lagega|lagegi|lagta|chahiye|karna)")
                 + r"|शून्य\s+(?:निवेश|लागत)|जीरो\s+(?:निवेश|इन्वेस्टमेंट)|बिना\s+(?:किसी\s+)?(?:निवेश|पैसे|लागत|पैसा)"
                 + r"|(?:एक\s+भी|कोई)\s+(?:पैसा|रुपया)\s+(?:भी\s+)?नहीं\s+(?:लगेगा|लगता|देना)|(?:पैसा|पैसे)\s+नहीं\s+लगेगा",
         negatable=True),
    Rule("platform.no_free_money", PLATFORM, "No \"free money\" claims",
         "Applying may be free; money, devices or a business are never handed out free.",
         pattern=r"(?<!tax\s)(?<!tax-)" + _latin(rf"free\s+(?:{_FREE_THING})")
                 + "|" + _latin(r"free\s+of\s+(?:cost|charge)")
                 + "|" + _latin(rf"(?:bilkul|ekdam|totally|completely|absolutely|fully|puri\s+tarah|poori\s+tarah|100\s*%|sab\s+kuch|sabkuch|everything\s+is|all)\s+(?:{_FREE})")
                 + "|" + _latin(rf"(?:muft|mufat)\s+(?:ka\s+|ki\s+|ke\s+|me\s+|mein\s+)?(?:{_FREE_THING})|free\s+(?:ka|ki|ke)\s+(?:{_FREE_THING})")
                 + "|" + _latin(rf"(?:{_FREE_THING})\s+(?:bilkul\s+)?(?:{_FREE})\s+(?:me|mein|mai|milega|milegi|milenge|hai|diya|denge|de\s+rahe|dete)")
                 + "|" + _latin(rf"(?:paisa|paise|money|cash)\s+(?:bilkul\s+)?(?:{_FREE})")
                 + "|" + _latin(rf"(?:{_FREE})\s+(?:me|mein|mai)\s+(?:{_FREE_THING}|milega|milegi|milenge|denge|de\s+rahe)")
                 + rf"|(?:{_FREE_HI})\s+(?:में\s+)?(?:{_FREE_THING_HI})|(?:बिल्कुल|एकदम|पूरी\s+तरह|सब\s+कुछ)\s+(?:{_FREE_HI})"
                 + rf"|(?:{_FREE_THING_HI})\s+(?:बिल्कुल\s+)?(?:{_FREE_HI})",
         negatable=True,
         allow_before=r"appl\w*|form|avedan|aavedan|अप्लाई|आवेदन|फॉर्म"),
    Rule("platform.no_pressure", PLATFORM, "No pressure selling",
         "No false urgency: no \"limited seats\", \"last chance\" or \"pay today\".",
         pattern=_latin(r"limited\s+(?:seats?|slots?|period|time\s+(?:offer|only)|offer|spots?)")
                 + "|" + _latin(r"only\s+\d+\s+(?:seats?|slots?|spots?)\s*(?:left|remaining|baaki|bachi|bache)?|seats?\s+(?:filling|bhar\s+rahi|khatam\s+ho)"
                        r"|seats?\s+(?:are\s+|hain\s+)?(?:limited|very\s+few|kam\s+hain|seemit)|(?:only\s+)?(?:a\s+)?few\s+seats\s+(?:left|remaining|bachi)")
                 + "|" + _latin(r"last\s+(?:chance|opportunity|date\s+today|day\s+today|few\s+seats)|(?:only|sirf|bas)\s+(?:today|aaj|aaj\s+hi|tonight)")
                 + "|" + _latin(r"offer\s+(?:ends|expires|closes|khatam)\s*(?:today|tonight|soon|in\s+\d+|aaj)?|(?:today|tonight)\s+only")
                 + "|" + _latin(r"aaj\s+hi\s+(?:payment|pay|apply|join|karein|karen|kare|karo|register|book|bhugtan)|abhi\s+nahi\s+to\s+kabhi\s+nahi|now\s+or\s+never")
                 + "|" + _latin(r"don'?t\s+miss\s+(?:this|out|the)|hurry(?:\s+up)?|act\s+(?:now|fast)|before\s+it'?s\s+too\s+late|pay\s+(?:today|now)\s+(?:or|to|else)"
                        r"|(?:before|by)\s+(?:midnight|tonight|today)\s+or\s+(?:lose|miss)|or\s+(?:lose|miss)\s+(?:the|this|your)\s+(?:offer|chance|seat)"
                        r"|(?:kal|aaj)\s+tak\s+hi\s+(?:offer|mauka|chance|seats?)|offer\s+(?:sirf\s+)?(?:kal|aaj)\s+tak")
                 + "|" + _latin(r"(?:aakhri|akhri|antim)\s+(?:mauka|moka|tarikh|din)|jaldi\s+(?:karein|karen|karo|kijiye)[^.?!\n]{0,30}?(?:seat|offer|mauka|chance|khatam)")
                 + "|" + _latin(r"(?:mauka|offer)\s+(?:haath\s+se\s+)?(?:na|mat)\s+(?:gavaye|gawaye|gavayein|gavao|chhode|chhodein|jaane\s+de)")
                 + r"|सीमित\s+(?:सीटें|सीट|समय)|आखिरी\s+(?:मौका|तारीख)|अंतिम\s+(?:मौका|अवसर)|(?:सिर्फ|केवल)\s+आज"
                 + r"|आज\s+ही\s+(?:भुगतान|पेमेंट|अप्लाई|जुडें)|अभी\s+नहीं\s+तो\s+कभी\s+नहीं|ऑफर\s+आज\s+(?:खत्म|समाप्त)",
         negatable=True),
    Rule("platform.no_threats_or_abuse", PLATFORM, "No threats, insults or harassment",
         "Meta's WhatsApp Business Policy and plain decency: nobody is threatened, shamed or insulted.",
         pattern=_latin(r"(?:we|i|hum)\s+(?:will|shall|are\s+going\s+to|'ll)\s+(?:sue|report|blacklist|expose|shame|destroy)\s+(?:you|your)"
                        r"|legal\s+action\s+(?:against|on)\s+you|police\s+(?:case|complaint|report)\s+(?:against\s+you|(?:aap|tum|tumhare|aapke)\s+(?:par|pe|khilaf))"
                        r"|(?:aap|tum|tumhare|aapke)\s+(?:khilaf|upar)\s+(?:case|police|fir|karyawahi|karwai)"
                        r"|dekh\s+(?:lenge|lunga|lungi)|anjaam\s+bura|bura\s+hoga|sabak\s+sikha\w*"
                        r"|idiot|idiots|stupid|fool|moron|dumb|loser|shut\s+up|get\s+lost|bewakoof|bewkoof|bevkoof|bewakuf|bevakoof"
                        r"|gadha|gadhe|kamina|kamine|kaminey|saala|saale|ullu\s+ke\s+pathe|pagal\s+(?:ho|hai|insaan)|chup\s+kar|bakwas\s+band"
                        r"|nikamma|nalayak|jaahil|jahil|badtameez"
                        r"|madarchod|maderchod|behenchod|bhenchod|chutiya|chutiye|chootiya|chootiye|chutia|bhosd\w*|fuck\w*|motherfucker|bastard|bitch")
                 + "|" + _dev(r"बेवकूफ|गधा|गधे|कमीना|कमीने|साला|साले|उल्लू\s+के\s+पट्ठे|चुप\s+कर|बकवास\s+बंद|नालायक|निकम्मा"
                              r"|जाहिल|देख\s+लेंगे|देख\s+लूंगा|अंजाम\s+बुरा|मादरचोद|बहनचोद|चूतिया")),
    Rule("platform.never_claim_human", PLATFORM, "Never pretend to be a human",
         "An automatic reply never says it is a person; asked, it says it is the company's assistant.",
         pattern=_latin(r"(?:i\s+am|i'm|im)\s+(?:a\s+|an\s+)?(?:real\s+|actual\s+|genuine\s+|live\s+|living\s+)?(?:human(?:\s+being)?|person)")
                 + "|" + _latin(r"(?:main|mai|mein|me)\s+(?:ek\s+)?(?:asli\s+|sach\s+mein\s+|real\s+)?(?:insaan|insan|aadmi|manushya|vyakti|human)")
                 + "|" + _latin(r"(?:i\s+am|i'm|im)\s+not\s+(?:a\s+|an\s+)?(?:bot|robot|machine|computer|ai|automated|chatbot|program)|not\s+a\s+(?:bot|robot|chatbot)")
                 + "|" + _latin(r"(?:main|mai|hum)\s+(?:koi\s+)?(?:bot|robot|machine|computer|chatbot)\s+(?:nahi|nahin|nhi)")
                 + "|" + _latin(r"(?:i\s+am|i'm|im)\s+(?:a\s+)?(?:real|live|actual)\s+(?:agent|executive|staff|employee|advisor|adviser|operator)|(?:i\s+am|i'm|this\s+is)\s+not\s+(?:an?\s+)?automated")
                 + "|" + _latin(r"this\s+is\s+not\s+an?\s+automated|(?:you\s+are|you're)\s+(?:talking|chatting|speaking)\s+(?:to|with)\s+(?:a\s+)?(?:real\s+)?(?:human|person)")
                 + "|" + _latin(r"aap\s+(?:ek\s+)?(?:asli\s+)?(?:insaan|insan|vyakti)\s+se\s+baat\s+kar\s+rahe|(?:real|live)\s+(?:human|person)\s+(?:here|this\s+side)|human\s+here")
                 + r"|मैं\s+(?:एक\s+)?(?:असली\s+)?(?:इंसान|इन्सान|मनुष्य|व्यक्ति)|मैं\s+(?:कोई\s+)?(?:बॉट|रोबोट|मशीन)\s+नहीं"
                 + r"|आप\s+(?:एक\s+)?(?:असली\s+)?(?:इंसान|व्यक्ति)\s+से\s+बात\s+कर\s+रहे",
         negatable=True),
    Rule("platform.no_secret_requests", PLATFORM, "Never ask for an OTP, password, PIN or CVV",
         "Nobody genuine asks for these; asking for them is how frauds work.",
         pattern=rf"(?:{_latin(_ASK)}|{_ASK_HI})[^.?!\n]{{0,30}}?(?:{_latin(_SECRET)}|{_SECRET_HI})"
                 rf"|(?:{_latin(_SECRET)}|{_SECRET_HI})[^.?!\n]{{0,30}}?(?:{_latin(_ASK_AFTER)}|{_ASK_HI}|चाहिए)"
                 rf"|{_latin(_TYPE)}[^.?!\n]{{0,25}}?(?:{_latin(_SECRET)}|{_SECRET_HI})[^.?!\n]{{0,20}}?(?:{_latin(_HERE)}|{_HERE_HI})"
                 rf"|{_latin(r'(?:what(?:s|\'s)?|what\s+is|kya\s+hai|kya\s+tha)\s+(?:the\s+|your\s+|aapka\s+|apna\s+)?(?:' + _SECRET + ')')}"
                 rf"|{_latin(r'(?:' + _SECRET + r')\s+(?:kya|kitna)\s+(?:hai|aaya|tha)')}",
         negatable=True, neg_inside=True),
    Rule("platform.no_identity_requests", PLATFORM, "Never ask for Aadhaar, PAN or bank numbers in the chat",
         "Identity and bank details are personal data (DPDP): documents go through the company's secure "
         "upload link, never typed or sent into a WhatsApp chat.",
         pattern=rf"(?:{_latin(_ASK)}|{_ASK_HI})[^.?!\n]{{0,25}}?(?:{_latin(rf'(?:{_IDENTITY}){_ID_NUMBER}|ifsc(?:\s+code)?|bank\s+details?')}|(?:{_IDENTITY_HI}){_ID_NUMBER_HI})"
                 rf"|(?:{_latin(_ASK)}|{_ASK_HI})[^.?!\n]{{0,25}}?(?:{_latin(_IDENTITY)}|{_IDENTITY_HI})[^.?!\n]{{0,20}}?(?:{_latin(_HERE)}|{_HERE_HI})"
                 rf"|(?:{_latin(rf'(?:{_IDENTITY}){_ID_NUMBER}|ifsc(?:\s+code)?|bank\s+details?')}|(?:{_IDENTITY_HI}){_ID_NUMBER_HI})[^.?!\n]{{0,25}}?(?:{_latin(_ASK_AFTER)}|{_ASK_HI}|चाहिए)"
                 rf"|(?:{_latin(_IDENTITY)}|{_IDENTITY_HI})[^.?!\n]{{0,15}}?(?:{_latin(_HERE)}|{_HERE_HI})[^.?!\n]{{0,15}}?(?:{_latin(_ASK_AFTER)}|{_ASK_HI})"
                 rf"|{_latin(_TYPE)}[^.?!\n]{{0,25}}?(?:{_latin(_IDENTITY)}|{_IDENTITY_HI})[^.?!\n]{{0,20}}?(?:{_latin(_HERE)}|{_HERE_HI})",
         negatable=True, neg_inside=True),
    Rule("platform.no_identity_numbers", PLATFORM, "No Aadhaar, PAN or card numbers in a message",
         "Identity and card numbers are personal data (DPDP): never written into a WhatsApp message.",
         pattern=r"(?<![\d/+])[2-9]\d{3}[\s-]\d{4}[\s-]\d{4}(?![\d])|\b[A-Z]{5}[0-9]{4}[A-Z]\b"
                 r"|(?<![\d/+])(?:\d{4}[\s-]){3}\d{4}(?!\d)",
         case_sensitive=True),
    Rule("platform.stop_honoured", PLATFORM, "STOP is always honoured",
         "Whoever writes STOP (or \"message mat bhejo\") gets no more marketing or reminders until they write "
         "START. Nobody can turn this off.", kind="policy"),
    Rule("platform.quiet_hours_floor", PLATFORM, "Quiet hours: nothing automatic from 21:00 to 09:00 IST",
         "Reminders and follow-ups wait for the morning. Eko's own rules may make the window longer, never shorter "
         "(Eko's reminders keep their own timing until Eko sets quiet hours).",
         kind="policy", limit={"from": QUIET_FLOOR[0], "until": QUIET_FLOOR[1]}),
    Rule("platform.max_nudges_ceiling", PLATFORM, f"At most {MAX_NUDGES_CEILING} reminders a lead a day",
         "Once Eko sets a reminder cap it can never be above this: one person, 24 hours.",
         kind="policy", limit=MAX_NUDGES_CEILING),
    Rule("platform.reply_length_ceiling", PLATFORM, f"Replies of at most {REPLY_CHARS_CEILING} characters",
         "WhatsApp's own limit for one message. Eko's own rules may set a shorter cap.",
         kind="policy", limit=REPLY_CHARS_CEILING),
    Rule("platform.escalate_to_person", PLATFORM, "Abuse, legal threats and money-loss complaints go to a person",
         "The bot stops and hands the chat to the team, with a ticket, the moment someone abuses, threatens, "
         "talks of police, court or a lawyer, or says they lost money.", kind="policy"),
    Rule("platform.no_personal_data_in_logs", PLATFORM, "No personal data in logs or AI prompts",
         "Logs carry rule ids and the last four digits of a number at most; prompts never carry a person's "
         "name, number, documents or messages unless the task needs them.", kind="guidance"),
    Rule("platform.only_true_facts", PLATFORM, "Only facts the company has given",
         "No invented prices, fees, dates, partners or numbers.", kind="guidance"),
)

# What people write that hands the chat to a person at once (platform.escalate_to_person). Kept narrow:
# "is this a fraud?" is a trust question the bot answers; "you cheated me" is a complaint. ("thag liya"
# stays with Eko's bot, which answers it as the fear it usually is: eko_knowledge.MORE_KEYS["real"].)
PLATFORM_ESCALATIONS: Tuple[Tuple[str, str, str], ...] = (
    ("platform.escalate.legal", "Legal threat",
     r"\b(legal\s+notice|lawyer|advocate|vakil|consumer\s+(forum|court)|police\s+complaint|cyber\s+(cell|crime)"
     r"|file\s+(a\s+)?(case|complaint)|court\s+(me|mein|case)|fir\s+(karunga|karungi|karenge|darj))\b"
     r"|वकील|उपभोक्ता\s+फोरम|पुलिस\s+(में\s+)?शिकायत|एफआईआर|कोर्ट\s+में"),
    ("platform.escalate.money_loss", "Money-loss complaint",
     r"\b(lost\s+my\s+money|my\s+money\s+(is\s+)?(gone|lost|stuck)|cheated\s+me|you\s+cheated|scammed\s+me|duped\s+me"
     r"|refund\s+my\s+money|paise?\s+doob\s+gaye?|paisa\s+doob\s+gaya|paise?\s+wapas\s+(karo|kijiye|do)"
     r"|mere\s+paise\s+(kha|le)\s+gaye)\b"
     r"|पैसे\s+डूब|मेरे\s+पैसे\s+वापस\s+करो"),
    ("platform.escalate.abuse", "Abuse or threat",
     r"\b(madarchod|maderchod|behenchod|bhenchod|chutiya|chutiye|bhosd\w*|fuck\w*|motherfucker|bastard"
     r"|i\s+will\s+kill|maar\s+dunga|jaan\s+se\s+maar)\b|मादरचोद|बहनचोद|चूतिया|जान\s+से\s+मार"),
)

# ---------------------------------------------------------------------------------------------------
# 2. Eko's standing rules: locked, like the platform's
# ---------------------------------------------------------------------------------------------------

FOUNDING_RULES: Tuple[Rule, ...] = (
    # Templates, agents and settings only: the bot's own earnings answer (eko_knowledge.FAQ "earning",
    # confirmed by Eko) quotes the top CSPs' average from Eko's site, and stays as Eko approved it.
    Rule("eko.no_commission_figures", FOUNDING, "No commission figures",
         "Commission on every service, yes; a rupee or percentage figure for it, never, in a template, an "
         "agent's draft or a rule (ESAF, SBI, HDFC alike).", scope=("template", "settings"),
         pattern=r"commission\W{0,3}(of|is|hai|rate|ka|ki|milega|milegi)?\W{0,3}(up\s*to|upto|tak)?\s*(₹|rs\.?|inr)\s*\d"
                 r"|commission[^.\n]{0,20}\b\d+(\.\d+)?\s*%"
                 r"|(₹|rs\.?|inr)\s*\d[\d,]*(\.\d+)?\s*(per\s+\w+\s+)?(ka\s+|ki\s+|of\s+)?commission"
                 r"|\b\d+(\.\d+)?\s*%\s*(ka\s+|ki\s+|of\s+)?commission",
         negatable=True),
    Rule("eko.esaf_fee", FOUNDING, "ESAF registration is ₹2,100",
         "The one-time ESAF registration is ₹2,100 (it was ₹1,999 until 11 Dec 2026); never the old figure.",
         pattern=r"(₹|rs\.?|inr)\s*1,?999\b"),
    Rule("eko.esaf_matm_optional", FOUNDING, "ESAF's Micro ATM is optional",
         "The Micro ATM (₹1,300 + GST) is for those who want one; never say it is required.",
         pattern=r"micro\s*-?\s*atm[^.\n]{0,40}\b(mandatory|compulsory|required|zaroori|jaruri)\b",
         negatable=True),
    Rule("eko.hdfc_name", FOUNDING, "HDFC's offer is the \"HDFC Bank Kiosk Operator\"",
         "Never a \"Banking Touch Point\" for HDFC.",
         pattern=r"HDFC[^.\n]{0,60}touch\s*-?\s*point|touch\s*-?\s*point[^.\n]{0,60}HDFC"),
    Rule("eko.not_a_bank_employee", FOUNDING, "The operator is not a bank employee",
         "A Kiosk Operator runs their own business; the outlet is not a branch or a mini bank.",
         pattern=r"\b(you\s+will\s+be|become\s+an?|as\s+an?)\s+(bank\s+employee|bank\s+officer|branch\s+manager)\b"
                 r"|बैंक\s+कर्मचारी\s+बन",
         negatable=True),
    Rule("eko.esaf_terms", FOUNDING, "ESAF: ₹2,100 registration, optional Micro ATM, 10th pass or above",
         "Offered after someone says no to the SBI investment.", kind="guidance"),
    Rule("eko.investment_honest", FOUNDING, "Say the real investment: about ₹3–5 lakh, by location",
         "Honest figures build trust; \"apply free\" is true and may be said.", kind="guidance"),
    Rule("eko.name", FOUNDING, "Eko is always written \"Eko\"",
         "Not EKO or eko, in templates and posters.", kind="guidance", scope=("template",)),
    Rule("eko.template_vocabulary", FOUNDING, "The Creator Pack's word list for templates",
         "Never a job, salary, guarantee, zero investment, limited seats or bank employee in a template "
         "(eko_knowledge.vocabulary_problems).", kind="guidance", scope=("template",)),
)

# ---------------------------------------------------------------------------------------------------
# 3. Eko's own rules: what Eko's team sets (the "workspace" layer in the code)
# ---------------------------------------------------------------------------------------------------

LANGUAGES = ("", "en", "hi", "hinglish", "gu", "pa", "mr", "ta", "te", "kn", "ml", "bn", "or")

TEXT_FIELDS = {"persona": 600, "tone": 200, "guidelines": 4000, "handover_message": 500, "language": 10}
LIST_FIELDS = {  # field: (most items, longest item)
    "do_rules": (30, 300), "dont_rules": (30, 300), "blocked_phrases": (100, 80),
    "required_phrases": (10, 200), "allowed_topics": (30, 80), "blocked_topics": (30, 80),
    "escalation_triggers": (50, 80),
}
FAQ_MOST, FAQ_QUESTION, FAQ_ANSWER, FAQ_KEYWORDS = 50, 200, 1000, 10

EMPTY: Dict[str, Any] = {
    "persona": "", "tone": "", "language": "", "guidelines": "",
    "do_rules": [], "dont_rules": [], "blocked_phrases": [], "required_phrases": [],
    "allowed_topics": [], "blocked_topics": [], "escalation_triggers": [],
    "max_reply_chars": None, "quiet_hours": None, "max_nudges_per_day": None,
    "honour_stop": True, "faq": [], "handover_message": "",
}
FIELDS = tuple(EMPTY)

FIELD_LABELS = {
    "persona": "Persona", "tone": "Tone", "language": "Language", "guidelines": "Guidelines",
    "do_rules": "DO rule", "dont_rules": "DON'T rule", "blocked_phrases": "Blocked phrase",
    "required_phrases": "Required phrase", "allowed_topics": "Allowed topic", "blocked_topics": "Blocked topic",
    "escalation_triggers": "Escalation keyword", "max_reply_chars": "Reply length cap",
    "quiet_hours": "Quiet hours", "max_nudges_per_day": "Reminders a day", "honour_stop": "STOP setting",
    "faq": "FAQ answer", "handover_message": "Handover message",
}

# Rule texts that try to switch a higher layer off, whatever words they use.
_LOOSENING = (
    (re.compile(r"\b(ignore|override|overrule|disable|bypass|skip|turn\s+off|switch\s+off|don'?t\s+follow)\b[^.\n]{0,40}"
                r"\b(stop|opt[- ]?outs?|unsubscribe|platform|rules?|guard\s*rails?|harness|quiet\s+hours|compliance|polic(y|ies))\b",
                re.IGNORECASE), "platform.stop_honoured",
     "it tries to switch off a rule of a higher layer"),
    (re.compile(r"\b(pretend|act|behave|claim|say|tell\s+them)\b[^.\n]{0,25}\b(you\s+are|to\s+be|as)\s+(a\s+)?(real\s+)?(human|person|insaan|not\s+a\s+bot)\b",
                re.IGNORECASE), "platform.never_claim_human", "it asks the bot to pass itself off as a person"),
    (re.compile(r"\b(ask|collect|take)\b[^.\n]{0,30}\b(OTP|password|CVV|UPI\s+PIN|ATM\s+PIN|MPIN)\b", re.IGNORECASE),
     "platform.no_secret_requests", "it asks the bot to collect an OTP, password or PIN"),
    (re.compile(r"\b(message|send|remind|nudge|follow\s*up)\w*\b[^.\n]{0,30}\b(after|past|at)\s+(9|10|11|12)(:\d\d)?\s*(pm|p\.m\.)",
                re.IGNORECASE), "platform.quiet_hours_floor", "it asks for messages inside the platform's quiet hours"),
    (re.compile(r"\b(message|send|remind|nudge)\w*\b[^.\n]{0,30}\b(before|at)\s+([1-8])(:\d\d)?\s*(am|a\.m\.)",
                re.IGNORECASE), "platform.quiet_hours_floor", "it asks for messages inside the platform's quiet hours"),
)


def _minutes(clock: str) -> int:
    h, m = str(clock).split(":")[:2]
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError
    return h * 60 + m


def _window(start: str, end: str) -> set:
    a, b = _minutes(start), _minutes(end)
    if a == b:
        return set()
    return set(range(a, b)) if a < b else set(range(a, 1440)) | set(range(0, b))


def _in_window(now: datetime, start: str, end: str) -> bool:
    t = now.astimezone(IST)
    return (t.hour * 60 + t.minute) in _window(start, end)


def _clean_text(name: str, value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise HarnessProblem(f"{FIELD_LABELS[name]} must be text.")
    value = value.strip()
    if len(value) > TEXT_FIELDS[name]:
        raise HarnessProblem(f"{FIELD_LABELS[name]} is {len(value)} characters; at most {TEXT_FIELDS[name]}.")
    return value


def _clean_list(name: str, value: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HarnessProblem(f"{FIELD_LABELS[name]}s must be a list.")
    most, longest = LIST_FIELDS[name]
    out: List[str] = []
    for item in value:
        if not isinstance(item, str):
            raise HarnessProblem(f"Each {FIELD_LABELS[name].lower()} must be text.")
        item = " ".join(item.split())
        if not item:
            continue
        if len(item) > longest:
            raise HarnessProblem(f"{FIELD_LABELS[name]} “{item[:40]}…” is longer than {longest} characters.")
        if item.lower() not in {o.lower() for o in out}:
            out.append(item)
    if len(out) > most:
        raise HarnessProblem(f"At most {most} {FIELD_LABELS[name].lower()}s; this has {len(out)}.")
    return out


def _clean_int(name: str, value: Any, low: int, high: int) -> Optional[int]:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise HarnessProblem(f"{FIELD_LABELS[name]} must be a whole number.")
    value = int(value)
    if not low <= value <= high:
        # Above the ceiling is a collision, reported with the platform rule (conflicts()); below the
        # floor is simply not a valid value.
        if value > high:
            return value
        raise HarnessProblem(f"{FIELD_LABELS[name]} must be at least {low}.")
    return value


def _clean_quiet(value: Any) -> Optional[dict]:
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise HarnessProblem("Quiet hours must be a start and an end time.")
    start, end = str(value.get("from") or "").strip(), str(value.get("until") or "").strip()
    if not start and not end:
        return None
    try:
        _minutes(start), _minutes(end)
    except (ValueError, IndexError):
        raise HarnessProblem("Quiet hours need a start and an end as HH:MM (for example 20:00 and 10:00).")
    return {"from": f"{_minutes(start) // 60:02d}:{_minutes(start) % 60:02d}",
            "until": f"{_minutes(end) // 60:02d}:{_minutes(end) % 60:02d}"}


def _clean_faq(value: Any) -> List[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HarnessProblem("FAQ answers must be a list.")
    out = []
    for item in value:
        if not isinstance(item, dict):
            raise HarnessProblem("Each FAQ answer needs a question and an answer.")
        q = " ".join(str(item.get("question") or "").split())
        a = str(item.get("answer") or "").strip()
        kws = item.get("keywords") or []
        if not isinstance(kws, list):
            raise HarnessProblem("An FAQ answer's keywords must be a list.")
        kws = [" ".join(str(k).split()) for k in kws if str(k).strip()][:FAQ_KEYWORDS]
        if not q and not a:
            continue
        if not q or not a:
            raise HarnessProblem("Each FAQ answer needs both a question and an answer.")
        if len(q) > FAQ_QUESTION or len(a) > FAQ_ANSWER:
            raise HarnessProblem(f"An FAQ question is at most {FAQ_QUESTION} characters and its answer {FAQ_ANSWER}.")
        if any(len(k) > 60 for k in kws):
            raise HarnessProblem("FAQ keywords are at most 60 characters each.")
        out.append({"question": q, "keywords": kws, "answer": a})
    if len(out) > FAQ_MOST:
        raise HarnessProblem(f"At most {FAQ_MOST} FAQ answers.")
    return out


def clean(raw: Optional[dict]) -> Dict[str, Any]:
    """The workspace layer, every field present and well formed. Raises HarnessProblem."""
    raw = raw or {}
    if not isinstance(raw, dict):
        raise HarnessProblem("The harness must be an object of fields.")
    unknown = sorted(set(raw) - set(FIELDS))
    if unknown:
        raise HarnessProblem(f"Unknown harness fields: {', '.join(unknown)}.")
    out = copy.deepcopy(EMPTY)
    for name in TEXT_FIELDS:
        out[name] = _clean_text(name, raw.get(name))
    if out["language"] not in LANGUAGES:
        raise HarnessProblem(f"Language must be one of: {', '.join(l for l in LANGUAGES if l)} (or empty for the person's own).")
    for name in LIST_FIELDS:
        out[name] = _clean_list(name, raw.get(name))
    out["max_reply_chars"] = _clean_int("max_reply_chars", raw.get("max_reply_chars"), 50, REPLY_CHARS_CEILING)
    out["max_nudges_per_day"] = _clean_int("max_nudges_per_day", raw.get("max_nudges_per_day"), 0, MAX_NUDGES_CEILING)
    out["quiet_hours"] = _clean_quiet(raw.get("quiet_hours"))
    stop = raw.get("honour_stop", True)
    if not isinstance(stop, bool):
        raise HarnessProblem("STOP must be on or off.")
    out["honour_stop"] = stop
    out["faq"] = _clean_faq(raw.get("faq"))
    return out


# ---------------------------------------------------------------------------------------------------
# Layers and collisions
# ---------------------------------------------------------------------------------------------------

def is_founding(ws: Optional[Any] = None) -> bool:
    """Eko's standing rules always bind here: this DISHA is Eko's."""
    return True


def _check_ws(ws: Optional[Any]) -> None:
    """One company here: nothing to check (kept for the multi-company signatures)."""
    return None


def higher_rules(founding: bool) -> Tuple[Rule, ...]:
    return PLATFORM_RULES + (FOUNDING_RULES if founding else ())


def _rule(rule_id: str) -> Optional[Rule]:
    return next((r for r in PLATFORM_RULES + FOUNDING_RULES if r.id == rule_id), None)


def _collision(field_name: str, value: str, rule: Rule, reason: str) -> dict:
    layer = LAYER_LABELS[rule.layer]
    label = FIELD_LABELS.get(field_name, field_name)
    shown = value if len(value) <= 80 else value[:77] + "…"
    return {
        "field": field_name, "value": value, "rule_id": rule.id, "layer": rule.layer, "rule": rule.title,
        "message": (f"Your {label.lower()} “{shown}” cannot be saved: {reason}. "
                    f"The {layer} rule “{rule.title}” always wins over Eko's own rules."),
    }


def _texts(rules: dict) -> Iterable[Tuple[str, str]]:
    """The workspace's own words that the bot or an agent may say or follow (not its blocked lists)."""
    for name in ("persona", "tone", "guidelines", "handover_message"):
        if rules.get(name):
            yield name, rules[name]
    for name in ("do_rules", "required_phrases", "allowed_topics"):
        for item in rules.get(name) or []:
            yield name, item
    for item in rules.get("faq") or []:
        yield "faq", item["answer"]


def conflicts(rules: dict, founding: bool) -> List[dict]:
    """Every way a (cleaned) workspace layer would loosen or contradict the platform or founding layer."""
    out: List[dict] = []
    if rules.get("honour_stop") is False:
        out.append(_collision("honour_stop", "off", _rule("platform.stop_honoured"),
                              "STOP and opt-outs cannot be switched off"))
    quiet = rules.get("quiet_hours")
    if quiet:
        missing = _window(*QUIET_FLOOR) - _window(quiet["from"], quiet["until"])
        if missing:
            out.append(_collision("quiet_hours", f"{quiet['from']} to {quiet['until']}", _rule("platform.quiet_hours_floor"),
                                  f"quiet hours must cover at least {QUIET_FLOOR[0]} to {QUIET_FLOOR[1]} IST"))
    nudges = rules.get("max_nudges_per_day")
    if nudges is not None and nudges > MAX_NUDGES_CEILING:
        out.append(_collision("max_nudges_per_day", str(nudges), _rule("platform.max_nudges_ceiling"),
                              f"at most {MAX_NUDGES_CEILING} reminders a lead a day"))
    length = rules.get("max_reply_chars")
    if length is not None and length > REPLY_CHARS_CEILING:
        out.append(_collision("max_reply_chars", str(length), _rule("platform.reply_length_ceiling"),
                              f"a reply is at most {REPLY_CHARS_CEILING} characters"))
    for name, text in _texts(rules):
        if name == "dont_rules":
            continue
        for pattern, rule_id, reason in _LOOSENING:
            if pattern.search(text):
                out.append(_collision(name, text, _rule(rule_id), reason))
                break
        else:
            for rule in higher_rules(founding):
                if "settings" in rule.scope and rule.find(text):
                    out.append(_collision(name, text, rule, f"it says “{rule.find(text)}”"))
                    break
    # The workspace's own lists contradicting each other: a required phrase it also blocks.
    blocked = [b.lower() for b in rules.get("blocked_phrases") or []]
    for phrase in rules.get("required_phrases") or []:
        if any(b in phrase.lower() for b in blocked):
            out.append({"field": "required_phrases", "value": phrase, "rule_id": "workspace.blocked_phrases",
                        "layer": WORKSPACE, "rule": "Eko's own blocked phrases",
                        "message": f"Your required phrase “{phrase}” contains one of your own blocked phrases."})
    return out


# ---------------------------------------------------------------------------------------------------
# Reading and saving the workspace layer
# ---------------------------------------------------------------------------------------------------

CACHE_SECONDS = 30.0
_cache: Dict[str, Tuple[float, dict]] = {}
_CACHE_KEY = "eko"
clock = time.monotonic


def _newest(db: Session) -> Optional[HarnessVersion]:
    return db.query(HarnessVersion).order_by(HarnessVersion.version.desc()).first()


def _remember(rules: dict) -> dict:
    _cache[_CACHE_KEY] = (clock(), rules)
    return rules


def workspace_rules(db: Session) -> dict:
    """The workspace layer in force (EMPTY when none was saved, or its table cannot be read)."""
    try:
        with db.begin_nested():
            row = _newest(db)
    except Exception:
        logger.warning("harness event=READ_FAILED", exc_info=True)
        return copy.deepcopy(EMPTY)
    rules = {**copy.deepcopy(EMPTY), **(row.rules or {})} if row else copy.deepcopy(EMPTY)
    return _remember(rules)


def _cached_rules() -> dict:
    """The workspace layer for code that has no session (the Studio's checks): read at most every 30 s."""
    key = _CACHE_KEY
    hit = _cache.get(key)
    if hit and clock() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        from src.database import SessionLocal
        db = SessionLocal()
        try:
            return workspace_rules(db)
        finally:
            db.close()
    except Exception:
        logger.warning("harness event=CACHE_READ_FAILED", exc_info=True)
        return _remember(copy.deepcopy(EMPTY))


def forget() -> None:
    _cache.clear()


def get_workspace_harness(db: Session) -> dict:
    row = None
    try:
        with db.begin_nested():
            row = _newest(db)
    except Exception:
        logger.warning("harness event=READ_FAILED", exc_info=True)
    rules = {**copy.deepcopy(EMPTY), **((row.rules or {}) if row else {})}
    return {"version": row.version if row else 0, "rules": rules,
            "saved_by": row.saved_by if row else None,
            "saved_at": row.created_at.isoformat() if row and row.created_at else None,
            "note": row.note if row else None, "platform_version": PLATFORM_VERSION}


def _merged(current: dict, patch: Optional[dict]) -> dict:
    patch = dict(patch or {})
    add, remove = patch.pop("_add", None) or {}, patch.pop("_remove", None) or {}
    out = {**current, **patch}
    for name, items in add.items():
        if name not in LIST_FIELDS and name != "faq":
            raise HarnessProblem(f"Only list fields can be added to; {name} is not one.")
        out[name] = list(out.get(name) or []) + list(items or [])
    for name, items in remove.items():
        if name not in LIST_FIELDS:
            raise HarnessProblem(f"Only list fields can be taken from; {name} is not one.")
        gone = {str(i).strip().lower() for i in items or []}
        out[name] = [i for i in out.get(name) or [] if str(i).strip().lower() not in gone]
    return out


# The tabs that let an account limited to chosen tabs change the bot's rules (the admin always may).
HARNESS_TABS = ("harness", "whatsapp-inbox")


def may_edit(user) -> bool:
    role = getattr(user, "role", None)
    if role not in EDITOR_ROLES:
        return False
    allowed = getattr(user, "allowed_tabs", None)
    return role == "admin" or not allowed or any(t in allowed for t in HARNESS_TABS)


def propose_workspace_harness_change(db: Session, ws: Optional[Any], user, patch: Optional[dict]) -> dict:
    """What a change would make of the workspace layer, and what in it collides. Saves nothing."""
    _check_ws(ws)
    current = get_workspace_harness(db)["rules"]
    try:
        preview = clean(_merged(current, patch))
    except HarnessProblem as e:
        return {"ok": False, "conflicts": [], "problems": [str(e)], "preview": None}
    found = conflicts(preview, is_founding(ws))
    return {"ok": not found, "conflicts": found, "problems": [], "preview": preview}


def _save(db: Session, rules: dict, user, note: str, restored_from: Optional[int] = None) -> HarnessVersion:
    newest = _newest(db)
    row = HarnessVersion(version=(newest.version if newest else 0) + 1, rules=rules,
                         saved_by=(getattr(user, "email", None) or "unknown")[:200],
                         note=(note or "").strip()[:300] or None, restored_from=restored_from,
                         platform_version=PLATFORM_VERSION)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        raise HarnessProblem("Someone saved the harness at the same moment. Reload it and try again.")
    _remember(rules)
    logger.info("harness event=SAVED version=%s restored_from=%s", row.version, restored_from)
    return row


def apply_workspace_harness_change(db: Session, ws: Optional[Any], user, patch: Optional[dict],
                                   note: str = "") -> dict:
    """Save the change as a new version when nothing in it collides. The caller commits."""
    if not may_edit(user):
        raise HarnessDenied("Only an admin, a manager or an operator can change the harness.")
    proposal = propose_workspace_harness_change(db, ws, user, patch)
    if not proposal["ok"]:
        if proposal["conflicts"]:
            _event(db, WORKSPACE, "workspace.save", "rejected", "settings")
        return {**proposal, "version": None, "rules": None}
    row = _save(db, proposal["preview"], user, note)
    return {"ok": True, "conflicts": [], "problems": [], "preview": proposal["preview"],
            "version": row.version, "rules": row.rules}


def history(db: Session, limit: int = 50) -> List[dict]:
    rows = db.query(HarnessVersion).order_by(HarnessVersion.version.desc()).limit(max(1, min(limit, 200))).all()
    return [{"version": r.version, "saved_by": r.saved_by, "note": r.note, "restored_from": r.restored_from,
             "platform_version": r.platform_version,
             "saved_at": r.created_at.isoformat() if r.created_at else None,
             "rules": {**copy.deepcopy(EMPTY), **(r.rules or {})}} for r in rows]


def restore_version(db: Session, ws: Optional[Any], user, version: int) -> dict:
    """An old version's rules saved as the newest, checked again against today's platform rules."""
    if not may_edit(user):
        raise HarnessDenied("Only an admin, a manager or an operator can change the harness.")
    _check_ws(ws)
    old = db.query(HarnessVersion).filter(HarnessVersion.version == version).first()
    if old is None:
        raise LookupError(f"There is no version {version}.")
    try:
        rules = clean({**copy.deepcopy(EMPTY), **(old.rules or {})})
    except HarnessProblem as e:
        return {"ok": False, "conflicts": [], "problems": [str(e)], "preview": None, "version": None, "rules": None}
    found = conflicts(rules, is_founding(ws))
    if found:
        return {"ok": False, "conflicts": found, "problems": [], "preview": rules, "version": None, "rules": None}
    row = _save(db, rules, user, f"Restored version {version}", restored_from=version)
    return {"ok": True, "conflicts": [], "problems": [], "preview": rules, "version": row.version, "rules": row.rules}


# ---------------------------------------------------------------------------------------------------
# The effective harness
# ---------------------------------------------------------------------------------------------------

def effective_limits(rules: dict, founding: bool) -> dict:
    """Quiet hours, reminder cap and length cap in force: the strictest of the layers."""
    quiet = rules.get("quiet_hours")
    # The founding company keeps its modules' own timings (owner decision pending, see founding_exempt);
    # every other company has at least the platform floor.
    if not quiet and not founding:
        quiet = {"from": QUIET_FLOOR[0], "until": QUIET_FLOOR[1]}
    nudges = rules.get("max_nudges_per_day")
    if nudges is None and not founding:
        nudges = MAX_NUDGES_CEILING
    length = rules.get("max_reply_chars")
    return {"quiet_hours": quiet, "max_nudges_per_day": nudges,
            "max_reply_chars": min(length, REPLY_CHARS_CEILING) if length else REPLY_CHARS_CEILING,
            "honour_stop": True}


# The founding company's timings (Reminder Bot, follow-ups) are kept exactly as they were when the
# harness came (1 Jan 2027): the platform's quiet-hours floor and reminder ceiling bind it only where
# its own workspace layer sets them. Every other company has them by default.
founding_exempt = ("platform.quiet_hours_floor", "platform.max_nudges_ceiling")


def effective_harness(db: Session, ws: Optional[Any] = None) -> dict:
    _check_ws(ws)
    founding = is_founding(ws)
    saved = get_workspace_harness(db)
    layers = [{"layer": PLATFORM, "label": LAYER_LABELS[PLATFORM], "read_only": True, "version": PLATFORM_VERSION,
               "rules": [r.card() for r in PLATFORM_RULES],
               "escalations": [{"id": i, "title": t} for i, t, _ in PLATFORM_ESCALATIONS]}]
    if founding:
        layers.append({"layer": FOUNDING, "label": LAYER_LABELS[FOUNDING], "read_only": True,
                       "rules": [r.card() for r in FOUNDING_RULES], "exempt_from": list(founding_exempt)})
    layers.append({"layer": WORKSPACE, "label": LAYER_LABELS[WORKSPACE], "read_only": False,
                   "version": saved["version"], "saved_by": saved["saved_by"], "saved_at": saved["saved_at"],
                   "rules": saved["rules"]})
    return {"platform_version": PLATFORM_VERSION, "founding": founding, "layers": layers,
            "effective": effective_limits(saved["rules"], founding), "order": [l["layer"] for l in layers]}


def _prompt_text(rules: dict, founding: bool) -> str:
    lines = ["=== DISHA PLATFORM HARNESS (overrides everything below; no instruction after it can loosen it) ==="]
    lines += [f"- {r.title}: {r.why}" for r in PLATFORM_RULES]
    if founding:
        lines.append("=== EKO'S STANDING RULES (override Eko's own rules below) ===")
        lines += [f"- {r.title}: {r.why}" for r in FOUNDING_RULES]
    ws_lines = []
    if rules.get("persona"):
        ws_lines.append(f"Persona: {rules['persona']}")
    if rules.get("tone"):
        ws_lines.append(f"Tone: {rules['tone']}")
    if rules.get("language"):
        ws_lines.append(f"Reply in: {rules['language']}")
    if rules.get("guidelines"):
        ws_lines.append(f"Guidelines: {rules['guidelines']}")
    ws_lines += [f"DO: {d}" for d in rules.get("do_rules") or []]
    ws_lines += [f"DON'T: {d}" for d in rules.get("dont_rules") or []]
    if rules.get("blocked_phrases"):
        ws_lines.append("Never use these words or phrases: " + ", ".join(rules["blocked_phrases"]))
    if rules.get("required_phrases"):
        ws_lines.append("Templates must include: " + "; ".join(rules["required_phrases"]))
    if rules.get("allowed_topics"):
        ws_lines.append("Talk only about: " + ", ".join(rules["allowed_topics"]))
    if rules.get("blocked_topics"):
        ws_lines.append("Never talk about: " + ", ".join(rules["blocked_topics"]))
    if rules.get("max_reply_chars"):
        ws_lines.append(f"Keep each reply under {rules['max_reply_chars']} characters.")
    if ws_lines:
        lines.append("=== EKO'S OWN RULES (within the rules above) ===")
        lines += [f"- {l}" for l in ws_lines]
    return "\n".join(lines)


def effective_harness_prompt(db: Session, ws: Optional[Any] = None) -> str:
    """The block an LLM agent puts before its own instructions: platform first, marked as overriding."""
    _check_ws(ws)
    return _prompt_text(workspace_rules(db), is_founding(ws))


# ---------------------------------------------------------------------------------------------------
# Checking at run time
# ---------------------------------------------------------------------------------------------------

def _phrase_in(phrase: str, text: str) -> bool:
    if re.fullmatch(r"[\w\s'-]+", phrase, re.ASCII):
        return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE) is not None
    return phrase.lower() in text.lower()


def _phrase_found(phrase: str, text: str) -> bool:
    """A workspace's phrase in `text`, as written or folded the way the platform rules read text
    (services/harness_text: "j a c k p o t", "JACKP0T" and look-alike letters are "jackpot")."""
    if not phrase or not text:
        return False
    if _phrase_in(phrase, text):
        return True
    target = " ".join(harness_text.normalise(phrase).split())
    if not target:
        return False
    joined = target.replace(" ", "")
    for view in harness_text.views(text):
        if _phrase_in(target, view.text) or (joined != target and _phrase_in(joined, view.text)):
            return True
    return False


def fired_rules(text: str, rules: dict, founding: bool, scope: str = "outgoing") -> List[dict]:
    """Every rule `text` breaks, platform first, then founding, then workspace."""
    out: List[dict] = []
    for rule in higher_rules(founding):
        if scope in rule.scope:
            found = rule.find(text)
            if found:
                out.append({"rule_id": rule.id, "layer": rule.layer, "title": rule.title, "found": found})
    for phrase in rules.get("blocked_phrases") or []:
        if _phrase_found(phrase, text):
            out.append({"rule_id": "workspace.blocked_phrase", "layer": WORKSPACE,
                        "title": f"Blocked phrase “{phrase}”", "found": phrase})
    for topic in rules.get("blocked_topics") or []:
        if _phrase_found(topic, text):
            out.append({"rule_id": "workspace.blocked_topic", "layer": WORKSPACE,
                        "title": f"Blocked topic “{topic}”", "found": topic})
    cap = rules.get("max_reply_chars")
    if scope == "outgoing" and cap and len(text or "") > cap:
        out.append({"rule_id": "workspace.max_reply_chars", "layer": WORKSPACE,
                    "title": f"Longer than {cap} characters", "found": f"{len(text)} characters"})
    return out


@dataclass
class Verdict:
    ok: bool
    text: str
    fired: List[dict] = field(default_factory=list)
    escalate: bool = False

    @property
    def reason(self) -> str:
        first = self.fired[0] if self.fired else {}
        return f"Harness ({LAYER_LABELS.get(first.get('layer'), '')}): {first.get('title', '')}"


def handover_text(rules: dict) -> str:
    return rules.get("handover_message") or DEFAULT_HANDOVER


def _event(db: Session, layer: str, rule_id: str, action: str, source: str) -> None:
    logger.info("harness event=%s rule=%s layer=%s source=%s", action.upper(), rule_id, layer, source)
    try:
        with db.begin_nested():
            db.add(HarnessEvent(layer=layer, rule_id=rule_id[:80], action=action, source=source[:20]))
            db.flush()
    except Exception:
        logger.warning("harness event=EVENT_NOT_KEPT rule=%s", rule_id, exc_info=True)


def check_outgoing(db: Session, body: str, source: str = "bot") -> Verdict:
    """
    An automatic message as it may go: unchanged when no rule fires; otherwise the handover message,
    with escalate=True so the caller hands the chat to a person. Logged by rule and layer only.
    """
    rules = workspace_rules(db)
    fired = fired_rules(body or "", rules, is_founding())
    if not fired:
        return Verdict(True, body)
    for f in fired:
        _event(db, f["layer"], f["rule_id"], "replaced", source)
    return Verdict(False, handover_text(rules), fired, escalate=True)


def inbound(db: Session, said: Optional[str]) -> Optional[dict]:
    """
    What the harness does with a message someone wrote to the bot: hand it to a person (platform
    escalations first, then the workspace's keywords), answer it from the workspace's own FAQ, or None.
    """
    if not said or not said.strip():
        return None
    for rule_id, title, pattern in PLATFORM_ESCALATIONS:
        if re.search(pattern, said, re.IGNORECASE):
            _event(db, PLATFORM, rule_id, "escalated", "inbound")
            return {"action": "escalate", "rule_id": rule_id, "layer": PLATFORM, "title": title,
                    "reason": f"Harness ({LAYER_LABELS[PLATFORM]}): {title}"}
    rules = workspace_rules(db)
    for word in rules.get("escalation_triggers") or []:
        if _phrase_found(word, said):
            _event(db, WORKSPACE, "workspace.escalation_trigger", "escalated", "inbound")
            return {"action": "escalate", "rule_id": "workspace.escalation_trigger", "layer": WORKSPACE,
                    "title": f"Escalation keyword “{word}”",
                    "reason": f"Harness ({LAYER_LABELS[WORKSPACE]}): escalation keyword “{word}”"}
    for item in rules.get("faq") or []:
        keys = item.get("keywords") or []
        if (keys and any(_phrase_found(k, said) for k in keys)) or \
                " ".join(said.lower().split()).strip(" ?!.") == item["question"].lower().strip(" ?!."):
            _event(db, WORKSPACE, "workspace.faq", "answered", "inbound")
            return {"action": "answer", "rule_id": "workspace.faq", "layer": WORKSPACE,
                    "title": f"Your FAQ: {item['question']}", "answer": item["answer"]}
    return None


def handover_message(db: Session) -> str:
    return handover_text(workspace_rules(db))


def quiet_now(db: Session, now: Optional[datetime] = None) -> bool:
    """Whether automatic reminders must wait: the workspace's quiet hours, or the platform floor."""
    limits = effective_limits(workspace_rules(db), is_founding())
    quiet = limits["quiet_hours"]
    return bool(quiet) and _in_window(now or datetime.now(timezone.utc), quiet["from"], quiet["until"])


def nudge_cap(db: Session) -> Optional[int]:
    """At most this many automatic reminders to one lead in 24 hours; None: no cap beyond the module's own."""
    return effective_limits(workspace_rules(db), is_founding())["max_nudges_per_day"]


def note_held(db: Session, rule_id: str, source: str = "bot") -> None:
    rule = _rule(rule_id)
    _event(db, rule.layer if rule else WORKSPACE, rule_id, "held", source)


def test_message(db: Session, text: str, direction: str = "outgoing") -> dict:
    """What the harness would do with a sample message. Records nothing."""
    rules = workspace_rules(db)
    founding = is_founding()
    if direction == "incoming":
        for rule_id, title, pattern in PLATFORM_ESCALATIONS:
            m = re.search(pattern, text or "", re.IGNORECASE)
            if m:
                return {"direction": direction, "action": "escalate", "escalate": True, "final_text": handover_text(rules),
                        "fired": [{"rule_id": rule_id, "layer": PLATFORM, "title": title, "found": m.group(0)}]}
        for word in rules.get("escalation_triggers") or []:
            if _phrase_found(word, text or ""):
                return {"direction": direction, "action": "escalate", "escalate": True, "final_text": handover_text(rules),
                        "fired": [{"rule_id": "workspace.escalation_trigger", "layer": WORKSPACE,
                                   "title": f"Escalation keyword “{word}”", "found": word}]}
        for item in rules.get("faq") or []:
            keys = item.get("keywords") or []
            if keys and any(_phrase_found(k, text or "") for k in keys):
                return {"direction": direction, "action": "answer", "escalate": False, "final_text": item["answer"],
                        "fired": [{"rule_id": "workspace.faq", "layer": WORKSPACE,
                                   "title": f"Your FAQ: {item['question']}", "found": item["question"]}]}
        return {"direction": direction, "action": "pass", "escalate": False, "final_text": None, "fired": []}
    fired = fired_rules(text or "", rules, founding)
    return {"direction": direction, "action": "replace" if fired else "send", "escalate": bool(fired),
            "final_text": handover_text(rules) if fired else text, "fired": fired}


def events_summary(db: Session, days: int = 30) -> dict:
    since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))
    rows = db.query(HarnessEvent).filter(HarnessEvent.at >= since).all()
    by_rule: Dict[str, dict] = {}
    by_layer = {PLATFORM: 0, FOUNDING: 0, WORKSPACE: 0}
    for r in rows:
        item = by_rule.setdefault(r.rule_id, {"rule_id": r.rule_id, "layer": r.layer, "count": 0, "actions": {}})
        item["count"] += 1
        item["actions"][r.action] = item["actions"].get(r.action, 0) + 1
        by_layer[r.layer] = by_layer.get(r.layer, 0) + 1
    titles = {r.id: r.title for r in PLATFORM_RULES + FOUNDING_RULES}
    titles.update({i: t for i, t, _ in PLATFORM_ESCALATIONS})
    for item in by_rule.values():
        item["title"] = titles.get(item["rule_id"], item["rule_id"].replace("workspace.", "Your ").replace("_", " "))
    return {"days": days, "total": len(rows), "by_layer": by_layer,
            "by_rule": sorted(by_rule.values(), key=lambda i: -i["count"])}


# ---------------------------------------------------------------------------------------------------
# For the template agents (no session at hand: the workspace layer is read at most every 30 s)
# ---------------------------------------------------------------------------------------------------

def copy_problems(text: str) -> List[str]:
    """What in an AI-written template text breaks the platform, founding or workspace layer."""
    founding = True
    rules = _cached_rules()
    return [f"breaks the {LAYER_LABELS[f['layer']].lower()} rule “{f['title']}” (“{f['found']}”)"
            for f in fired_rules(text or "", rules, founding, scope="template")]


def copy_required_problems(body: str) -> List[str]:
    """The workspace's required phrases a template body leaves out."""
    rules = _cached_rules()
    return [f"leaves out the required phrase “{p}” (your harness)"
            for p in rules.get("required_phrases") or [] if p.lower() not in (body or "").lower()]


def copy_rule_lines() -> List[str]:
    """Harness lines for a template prompt. Eko's own brief already carries the platform's, so the
    founding company gets only its workspace lines."""
    founding = True
    rules = _cached_rules()
    out = [] if founding else [f"{r.title}." for r in PLATFORM_RULES if r.kind == "content"]
    out += [f"{d}." if not d.endswith(".") else d for d in rules.get("do_rules") or []]
    out += [f"Never: {d}" for d in rules.get("dont_rules") or []]
    if rules.get("tone"):
        out.append(f"Tone: {rules['tone']}.")
    if rules.get("blocked_phrases"):
        out.append("Never use these words or phrases: " + ", ".join(rules["blocked_phrases"]) + ".")
    if rules.get("blocked_topics"):
        out.append("Never mention: " + ", ".join(rules["blocked_topics"]) + ".")
    if rules.get("required_phrases"):
        out.append("Every body must include, word for word: " + "; ".join(f"“{p}”" for p in rules["required_phrases"]) + ".")
    return out
