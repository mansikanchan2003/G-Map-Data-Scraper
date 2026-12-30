"""
The WhatsApp nudges for Kiosk-website leads, as Meta templates (30 Dec 2026).

People who started an application on the Kiosk Application Form (kiosk.eko.in) and stopped,
have one step left, or have just submitted get a short Utility message about their own
application. Pranjal's plan (WhatsApp_Nudge_Templates.pdf) is the source for the Google Ads
set; the owner asked for a separate, "similar and better" set for each other source:

    5 sources (googleads, instagram, facebook, direct, chatgpt)
  x 3 banks   (sbi, esaf, hdfc)
  x 3 steps   (incomplete, pending_step, received)
  x 2 languages (English; Hinglish, registered at Meta as English with a _hinglish name)
  = 90 templates.

The text never names Google, Instagram, Facebook or ChatGPT (their marks, and it reads like
tracking); the sets differ by audience and tone. No offers, figures or earnings (Utility),
none of the banned words, no personal data in the text: the first name, the link and the
pending step come as variables. Every message carries two quick-reply buttons (help, stop)
and a typed opt-out line as well. HDFC is the "HDFC Bank Kiosk Operator", never a "Banking
Touch Point" (ESAF's term); ESAF is the "ESAF Banking Agent"; SBI the "SBI Kiosk Operator".

Placeholders are named as DISHA's own templates name them: {{name}} (first name), {{link}}
(the application link) and {{pending_item}} (the step still to do). At Meta they become {{1}},
{{2}}, {{3}} in the order they appear, which is the order the engine fills them in.
"""
import re
from typing import Dict, List, Optional

SOURCES = ("googleads", "instagram", "facebook", "direct", "chatgpt")
SOURCE_LABELS = {"googleads": "Google Ads", "instagram": "Instagram", "facebook": "Facebook",
                 "direct": "Direct", "chatgpt": "ChatGPT"}
BANKS = ("sbi", "esaf", "hdfc")
BANK_LABELS = {"sbi": "SBI", "esaf": "ESAF", "hdfc": "HDFC"}
STEPS = ("incomplete", "pending_step", "received")
STEP_LABELS = {"incomplete": "Application not finished", "pending_step": "One step pending",
               "received": "Application received"}
EN, HINGLISH = "en", "hinglish"
LANGUAGES = (EN, HINGLISH)
LANGUAGE_LABELS = {EN: "English", HINGLISH: "Hinglish"}

CATEGORY = "UTILITY"
# Meta has no code for Hindi in Latin letters: like the bot's own nudges (nudge_templates),
# the Hinglish template is registered as English under its own name.
META_LANGUAGE = "en"

# What each bank's offer is called (the owner, 30 Dec 2026).
PRODUCT = {"sbi": "SBI Kiosk Operator", "esaf": "ESAF Banking Agent", "hdfc": "HDFC Bank Kiosk Operator"}

# The quick-reply buttons, the same on every template of a language. The bot reads a tap by its label.
HELP_BUTTON = {EN: "Need help", HINGLISH: "Help chahiye"}
STOP_BUTTON = {EN: "Stop messages", HINGLISH: "Messages band karein"}

# What fills {{pending_item}}, by the step the form says is left.
PENDING_ITEMS = {
    "documents": {EN: "document upload", HINGLISH: "documents upload"},
    "submit": {EN: "final submission", HINGLISH: "final submit"},
}
# What fills {{name}} when the form has no usable first name.
NAME_FALLBACK = {EN: "there", HINGLISH: "ji"}

# Pranjal's rules: the words no template may use.
BANNED = ("free", "zero investment", "guaranteed", "rbi approved", "official", "no investment")
# Never in the text: the sources' own names, and ESAF's term for HDFC.
NOT_NAMED = ("google", "instagram", "facebook", "chatgpt", "meta", "openai", "banking touch point")

# Meta's limits for a template.
BODY_LIMIT = 1024
BUTTON_LIMIT = 25
MAX_QUICK_REPLIES = 10
TOKEN = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
VARIABLES = ("name", "link", "pending_item")

# Sample values Meta's reviewer is shown (Meta needs one per variable).
SAMPLES = {
    EN: {"name": "Ravi", "link": "https://kiosk.eko.in/apply?bank={bank}", "pending_item": "document upload"},
    HINGLISH: {"name": "Ravi", "link": "https://kiosk.eko.in/apply?bank={bank}", "pending_item": "documents upload"},
}

_STOP_EN = "To stop these messages, tap *Stop messages* or reply STOP."
_STOP_HI = "Ye messages band karne ke liye *Messages band karein* dabayein ya STOP likhein."

# {P} is the bank's product. Each body ends with its opt-out line.
TEXTS: Dict[str, Dict[str, Dict[str, str]]] = {
    # Pranjal's wording, polished lightly: high intent, concise.
    "googleads": {
        "incomplete": {
            EN: "Hello {{name}}, you started your {P} application on Eko Kiosk but did not finish it. "
                "You can continue from where you stopped: {{link}}\n\n"
                "Need help? Tap *Need help* below. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, aapne Eko Kiosk par {P} ka application shuru kiya tha, lekin woh "
                      "poora nahi hua. Jahan ruke the, wahin se aage badhein: {{link}}\n\n"
                      "Madad chahiye to *Help chahiye* dabayein. " + _STOP_HI,
        },
        "pending_step": {
            EN: "Hello {{name}}, your {P} application on Eko Kiosk is waiting for one step: {{pending_item}}. "
                "You can complete it here: {{link}}\n\n"
                "Need help? Tap *Need help* below. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, aapke {P} application mein ek step baaki hai: {{pending_item}}. "
                      "Ise yahan poora karein: {{link}}\n\n"
                      "Madad chahiye to *Help chahiye* dabayein. " + _STOP_HI,
        },
        "received": {
            EN: "Hello {{name}}, we have received your {P} application on Eko Kiosk. Our team will review it "
                "and contact you if anything more is needed. You can check your application here: {{link}}\n\n"
                + _STOP_EN,
            HINGLISH: "Namaste {{name}}, humein aapka {P} ka application mil gaya hai. Hamari team ise check "
                      "karegi aur zarurat padne par aapse sampark karegi. Apna application yahan dekhein: {{link}}\n\n"
                      + _STOP_HI,
        },
    },
    # Younger, friendly, short.
    "instagram": {
        "incomplete": {
            EN: "Hi {{name}}! Your {P} application on Eko Kiosk is half done. "
                "Pick up right where you left off: {{link}}\n\n"
                "Stuck somewhere? Tap *Need help*. " + _STOP_EN,
            HINGLISH: "Hi {{name}}! Eko Kiosk par aapka {P} application aadha ho chuka hai. "
                      "Jahan chhoda tha, wahin se continue karein: {{link}}\n\n"
                      "Kahin atke? *Help chahiye* dabayein. " + _STOP_HI,
        },
        "pending_step": {
            EN: "Hi {{name}}! Just one step left on your {P} application: {{pending_item}}. "
                "Finish it here: {{link}}\n\n"
                "Stuck somewhere? Tap *Need help*. " + _STOP_EN,
            HINGLISH: "Hi {{name}}! Aapke {P} application mein bas ek step baaki hai: {{pending_item}}. "
                      "Yahan poora karein: {{link}}\n\n"
                      "Kahin atke? *Help chahiye* dabayein. " + _STOP_HI,
        },
        "received": {
            EN: "Hi {{name}}! Your {P} application on Eko Kiosk is in. Our team will review it and reach out "
                "if anything else is needed. See your application anytime: {{link}}\n\n" + _STOP_EN,
            HINGLISH: "Hi {{name}}! Aapka {P} application humein mil gaya hai. Hamari team ise dekhegi aur kuch "
                      "aur chahiye hoga to aapse baat karegi. Apna application kabhi bhi yahan dekhein: {{link}}\n\n"
                      + _STOP_HI,
        },
    },
    # Trust, family, reassuring.
    "facebook": {
        "incomplete": {
            EN: "Hello {{name}}, this is Eko Kiosk. Your {P} application is saved, and you can continue from "
                "the same step whenever it suits you and your family: {{link}}\n\n"
                "If you have any doubt, tap *Need help* and our team will guide you. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk se. Aapka {P} application save hai. Parivaar se salah karke, "
                      "jab suvidha ho, usi step se aage badhein: {{link}}\n\n"
                      "Koi bhi sawaal ho to *Help chahiye* dabayein, hamari team aapki madad karegi. " + _STOP_HI,
        },
        "pending_step": {
            EN: "Hello {{name}}, this is Eko Kiosk. Your {P} application is nearly complete. Only one step is "
                "pending: {{pending_item}}. You can complete it here at your convenience: {{link}}\n\n"
                "If you have any doubt, tap *Need help* and our team will guide you. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk se. Aapka {P} application lagbhag poora hai. Bas ek step "
                      "baaki hai: {{pending_item}}. Apni suvidha se ise yahan poora karein: {{link}}\n\n"
                      "Koi bhi sawaal ho to *Help chahiye* dabayein, hamari team aapki madad karegi. " + _STOP_HI,
        },
        "received": {
            EN: "Hello {{name}}, this is Eko Kiosk. Thank you, we have received your {P} application. Our team "
                "will review it carefully and contact you if anything more is needed. You can view your "
                "application here: {{link}}\n\n"
                "If you have any doubt, tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk se. Dhanyavaad, humein aapka {P} ka application mil gaya hai. "
                      "Hamari team ise dhyan se check karegi aur zarurat padne par aapse sampark karegi. "
                      "Apna application yahan dekhein: {{link}}\n\n"
                      "Koi sawaal ho to *Help chahiye* dabayein. " + _STOP_HI,
        },
    },
    # Warm: they came to us on their own.
    "direct": {
        "incomplete": {
            EN: "Hello {{name}}, thank you for visiting Eko Kiosk and starting your {P} application. It is "
                "waiting for you, and you can continue from where you stopped: {{link}}\n\n"
                "Questions? Tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk par aane aur {P} ka application shuru karne ke liye "
                      "dhanyavaad. Aapka application aapka intezaar kar raha hai, jahan ruke the wahin se aage "
                      "badhein: {{link}}\n\n"
                      "Sawaal ho to *Help chahiye* dabayein. " + _STOP_HI,
        },
        "pending_step": {
            EN: "Hello {{name}}, thank you for applying with Eko Kiosk. Your {P} application needs just one "
                "more step: {{pending_item}}. You can finish it here: {{link}}\n\n"
                "Questions? Tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk ke saath apply karne ke liye dhanyavaad. Aapke {P} application "
                      "mein bas ek step aur baaki hai: {{pending_item}}. Ise yahan poora karein: {{link}}\n\n"
                      "Sawaal ho to *Help chahiye* dabayein. " + _STOP_HI,
        },
        "received": {
            EN: "Hello {{name}}, thank you for applying with Eko Kiosk. We have received your {P} application. "
                "Our team will go through it and contact you if anything more is needed. You can check it "
                "here: {{link}}\n\n"
                "Questions? Tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk ke saath apply karne ke liye dhanyavaad. Humein aapka {P} ka "
                      "application mil gaya hai. Hamari team ise dekhegi aur zarurat padne par aapse sampark "
                      "karegi. Apna application yahan dekhein: {{link}}\n\n"
                      "Sawaal ho to *Help chahiye* dabayein. " + _STOP_HI,
        },
    },
    # They researched before coming: a clear next step, and questions are welcome.
    "chatgpt": {
        "incomplete": {
            EN: "Hello {{name}}, your {P} application on Eko Kiosk is saved. Next step: open your application "
                "and continue from where you stopped: {{link}}\n\n"
                "Questions about the steps or documents? Just reply here or tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk par aapka {P} application save hai. Agla step: apna "
                      "application kholiye aur jahan ruke the wahin se aage badhiye: {{link}}\n\n"
                      "Steps ya documents ke baare mein sawaal hai? Yahin reply karein ya *Help chahiye* "
                      "dabayein. " + _STOP_HI,
        },
        "pending_step": {
            EN: "Hello {{name}}, your {P} application on Eko Kiosk has one step left. Next step: "
                "{{pending_item}}. Complete it here: {{link}}\n\n"
                "Questions? Just reply here or tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk par aapke {P} application mein ek step baaki hai. Agla step: "
                      "{{pending_item}}. Ise yahan poora karein: {{link}}\n\n"
                      "Sawaal hai? Yahin reply karein ya *Help chahiye* dabayein. " + _STOP_HI,
        },
        "received": {
            EN: "Hello {{name}}, your {P} application on Eko Kiosk has been received. What happens next: our "
                "team reviews it and contacts you if anything more is needed. Track your application here: "
                "{{link}}\n\n"
                "Questions? Just reply here or tap *Need help*. " + _STOP_EN,
            HINGLISH: "Namaste {{name}}, Eko Kiosk par aapka {P} application mil gaya hai. Aage kya hoga: hamari "
                      "team ise check karegi aur zarurat padne par aapse sampark karegi. Apna application yahan "
                      "dekhein: {{link}}\n\n"
                      "Sawaal hai? Yahin reply karein ya *Help chahiye* dabayein. " + _STOP_HI,
        },
    },
}


def meta_name(source: str, bank: str, step: str, language: str) -> str:
    """kiosk_<source>_<bank>_<step>, with _hinglish for the Hinglish one (both registered as "en")."""
    return f"kiosk_{source}_{bank}_{step}" + ("_hinglish" if language == HINGLISH else "")


def body(source: str, bank: str, step: str, language: str) -> str:
    return TEXTS[source][step][language].replace("{P}", PRODUCT[bank])


def buttons(language: str) -> List[dict]:
    return [{"type": "QUICK_REPLY", "text": HELP_BUTTON[language]},
            {"type": "QUICK_REPLY", "text": STOP_BUTTON[language]}]


def variables(text: str) -> List[str]:
    """The placeholders of a body in the order they appear (Meta's {{1}}, {{2}}, ...)."""
    out: List[str] = []
    for key in TOKEN.findall(text or ""):
        if key not in out:
            out.append(key)
    return out


def samples(bank: str, language: str, names: List[str]) -> Dict[str, str]:
    return {k: SAMPLES[language][k].format(bank=bank) for k in names}


def entry(source: str, bank: str, step: str, language: str) -> dict:
    text = body(source, bank, step, language)
    names = variables(text)
    return {
        "source": source, "bank": bank, "step": step, "language": language,
        "meta_name": meta_name(source, bank, step, language), "meta_language": META_LANGUAGE,
        "category": CATEGORY, "body": text, "buttons": buttons(language),
        "variables": names, "samples": samples(bank, language, names),
    }


def entries() -> List[dict]:
    """Every template: source, bank, step, language."""
    return [entry(s, b, st, lang) for s in SOURCES for b in BANKS for st in STEPS for lang in LANGUAGES]


def find(meta: str) -> Optional[dict]:
    return next((e for e in entries() if e["meta_name"] == meta), None)


def problems(e: dict) -> List[str]:
    """Everything Meta or the plan's rules would refuse in one template; empty when it is fine."""
    out: List[str] = []
    text = e["body"]
    low = text.lower()
    if len(text) > BODY_LIMIT:
        out.append(f"body is {len(text)} characters (Meta allows {BODY_LIMIT})")
    stray = TOKEN.sub("", text)
    if "{" in stray or "}" in stray:
        out.append("body has a malformed placeholder")
    unknown = [v for v in e["variables"] if v not in VARIABLES]
    if unknown:
        out.append(f"unknown placeholders {unknown}")
    if TOKEN.match(text.strip()):
        out.append("body starts with a placeholder")
    if re.search(r"\{\{[a-z_]+\}\}[\s.!?:]*$", text.strip()):
        out.append("body ends with a placeholder")
    if re.search(r"\}\}\s*\{\{", text):
        out.append("two placeholders side by side")
    if "name" not in e["variables"] or "link" not in e["variables"]:
        out.append("body must carry {{name}} and {{link}}")
    if (e["step"] == "pending_step") != ("pending_item" in e["variables"]):
        out.append("{{pending_item}} belongs in the pending-step template only")
    if any(not e["samples"].get(v) for v in e["variables"]):
        out.append("a placeholder has no sample value")
    # Meta refuses templates with too many placeholders for their length.
    words = len(re.findall(r"[A-Za-z]+", stray))
    if words < 3 * len(e["variables"]) + 6:
        out.append("too few words for its placeholders")
    for w in BANNED:
        if re.search(rf"\b{re.escape(w)}\b", low):
            out.append(f"uses the banned word “{w}”")
    for w in NOT_NAMED:
        if re.search(rf"\b{re.escape(w)}\b", low):
            out.append(f"names “{w}”")
    if "₹" in text or re.search(r"\brs\.?\s*\d|\d+\s*(rupees|lakh|crore)", low):
        out.append("carries a rupee figure")
    if re.search(r"\b(earn|earning|earnings|income|commission|kamai|kamaai)\b", low):
        out.append("talks about earnings")
    if "stop" not in low.split("\n")[-1].lower():
        out.append("does not end with an opt-out line")
    if PRODUCT[e["bank"]] not in text:
        out.append(f"does not name the offer “{PRODUCT[e['bank']]}”")
    if "**" in text:
        out.append("uses **double asterisks**")
    if not re.fullmatch(r"[a-z0-9_]{1,512}", e["meta_name"]):
        out.append("name is not lower case letters, digits and underscores")
    quick = [b for b in e["buttons"] if b["type"] == "QUICK_REPLY"]
    if len(quick) > MAX_QUICK_REPLIES:
        out.append("too many quick replies")
    for b in e["buttons"]:
        if not 0 < len(b["text"]) <= BUTTON_LIMIT:
            out.append(f"button “{b['text']}” is over {BUTTON_LIMIT} characters")
    return out


# --- The same text without buttons --------------------------------------------
#
# A template uploaded as a sheet (Template Studio's "From a messages sheet") can carry no
# quick replies, so its text asks for a typed HELP or STOP instead of naming buttons. The
# engine accepts an approved template in either wording.

_TYPED = [
    (re.escape(_STOP_EN), "To stop these messages, reply STOP."),
    (re.escape(_STOP_HI), "Ye messages band karne ke liye STOP likhein."),
    (r"Tap \*Need help\*( below)?", "Reply HELP"),
    (r"tap \*Need help\*( below)?", "reply HELP"),
    (r"\*Help chahiye\* dabayein", "HELP likhein"),
]


def typed_body(text: str) -> str:
    """A body with its button mentions turned into typed HELP / STOP."""
    for pattern, typed in _TYPED:
        text = re.sub(pattern, typed, text)
    return text


def wordings(e: dict) -> List[str]:
    """Every wording of a template the engine will send under: with buttons, and typed."""
    return [e["body"], typed_body(e["body"])]
