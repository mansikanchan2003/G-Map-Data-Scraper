"""
The onboarding bot: what happens after someone taps a campaign's buttons.

    tap "Interested"        -> choose a language: English / Hindi / theirs
      language chosen       -> ask for their PIN code
      PIN within our area   -> "How far have you studied?"
                                 [12th/Diploma] [Graduate/Post-Grad] [Other]
      Other                 -> "Sorry, at least 12th or a Diploma is needed" (ends)
      12th or Graduate      -> "Can you invest 5 lakh to set up a franchise
                               business?" (with what a franchise is) [Yes] [No]
      Yes                   -> the documents needed, "Have them?"   [Yes] [No]
      Yes                   -> a link to the upload page
      documents submitted   -> "Thank you, our team will reach out"

    tap "Personal Guidance Chahiye" (English: "... Needed") -> choose a language
      language chosen       -> "Available for personal guidance tomorrow?" [Yes] [No]
      Yes                   -> "Our team will contact you soon"
      No                    -> "When would suit you?" -> noted, team told

The webinar button is written in the campaign's own language, so every
version of it is recognised (campaign_buttons). Once a language is chosen the
bot speaks only that language (bot_messages), and it is remembered, so the
second flow does not ask again.

Each conversation remembers the step it is on (WhatsAppConversation.bot_step),
because the same reply means different things at different steps. The bot
speaks only to people an AutoGMap campaign reached, stays quiet when switched
off or paused for a conversation, and answers anything it did not expect with
a short, paced reply.

Every message it sends answers one the person just sent, so all of them fall
inside Meta's 24-hour window and none needs a template.
"""
import contextvars
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from src.models.app_setting import AppSetting
from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.services import eko_knowledge
from src.services import bank_partners, bot_messages, campaign_buttons, inbox, pincode_coverage
from src.services.bot_messages import LANGUAGE_NAMES, LANGUAGE_WORDS, MESSAGES, QUESTION_WORDS

logger = logging.getLogger("gmap_scraper.onboarding_bot")

SETTINGS_KEY = "onboarding_bot"
DEFAULT_SETTINGS = {
    "enabled": True,
    # Quick-reply buttons on a campaign that start onboarding. Matched without
    # regard to case, spaces or punctuation, so "Interested?" matches too.
    # The webinar button is fixed per language; see campaign_buttons.
    "triggers": [campaign_buttons.INTERESTED],
}

# Steps.
CHOOSE_LANG = "CHOOSE_LANG"
AWAIT_PIN = "AWAIT_PIN"
AWAIT_EDUCATION = "AWAIT_EDUCATION"
AWAIT_FRANCHISE = "AWAIT_FRANCHISE"
NOT_ELIGIBLE = "NOT_ELIGIBLE"
AWAIT_INVEST = "AWAIT_INVEST"
AWAIT_DOCS = "AWAIT_DOCS"
AWAIT_UPLOAD = "AWAIT_UPLOAD"
SUBMITTED = "SUBMITTED"
NOT_SERVED = "NOT_SERVED"
NOT_INVESTING = "NOT_INVESTING"
HANDOVER = "HANDOVER"
AWAIT_WEBINAR = "AWAIT_WEBINAR"
AWAIT_AVAILABILITY = "AWAIT_AVAILABILITY"
# "Meet the District Coordinator" (CSPs near DCs campaigns, 19 Nov 2026; dc_meet.py).
AWAIT_DC_DAY = "AWAIT_DC_DAY"
DC_BOOKED = "DC_BOOKED"
WEBINAR_CONFIRMED = "WEBINAR_CONFIRMED"
WEBINAR_AVAILABILITY = "WEBINAR_AVAILABILITY"
# Personal guidance since 2026-10-21: the person asks, the bot answers what it
# knows and leaves the rest to a person, until they say they are interested.
GUIDANCE_QA = "GUIDANCE_QA"
# ESAF Small Finance Bank's banking agent, offered to someone who cannot invest
# ₹3–5 lakh for SBI (11 Nov 2026): offered -> details -> interested or declined.
ESAF_OFFERED = "ESAF_OFFERED"
ESAF_DETAILS = "ESAF_DETAILS"
ESAF_INTERESTED = "ESAF_INTERESTED"
ESAF_DECLINED = "ESAF_DECLINED"
# A lead an ESAF campaign brought (29 Dec 2026): after education, the ₹2,100 registration
# (Micro ATM optional) is explained and agreed before the documents.
ESAF_REGISTRATION = "ESAF_REGISTRATION"

STEP_LABELS = {
    CHOOSE_LANG: "Choosing a language",
    AWAIT_PIN: "Waiting for PIN code",
    AWAIT_EDUCATION: "Asked about education",
    AWAIT_FRANCHISE: "Asked about franchise",
    NOT_ELIGIBLE: "Below the education needed — not eligible",
    AWAIT_INVEST: "Asked about investment",
    AWAIT_DOCS: "Asked about documents",
    AWAIT_UPLOAD: "Upload link sent",
    SUBMITTED: "Documents submitted",
    NOT_SERVED: "Outside our area",
    NOT_INVESTING: "Cannot invest",
    HANDOVER: "Needs a person",
    AWAIT_WEBINAR: "Asked about personal guidance",
    AWAIT_AVAILABILITY: "Asked guidance availability",
    AWAIT_DC_DAY: "Asked the day for the DC's visit",
    DC_BOOKED: "DC visit asked for",
    WEBINAR_CONFIRMED: "Personal guidance confirmed",
    WEBINAR_AVAILABILITY: "Guidance time shared",
    GUIDANCE_QA: "Personal guidance: asking questions",
    ESAF_OFFERED: "Cannot invest: ESAF offered",
    ESAF_DETAILS: "ESAF: details sent",
    ESAF_INTERESTED: "ESAF: interested",
    ESAF_DECLINED: "ESAF: declined",
    ESAF_REGISTRATION: "ESAF: asked about the ₹2,100 registration",
}

# Which flow a language choice leads into.
ONBOARD = "onboard"
WEBINAR = "webinar"
DC_MEET = "dc_meet"

# The documents asked for on the upload page and listed in the chat, in the
# order SBI's CSP onboarding lists them. The required ones must be uploaded
# before the page can be submitted; the rest are uploaded if the person has
# them. Keys are kept for documents that existed before, so files already
# uploaded keep their names.
DOCUMENTS = [
    {"key": "pan", "label": "PAN Card (Self Attested)", "hint": None, "required": True},
    {"key": "aadhaar", "label": "Aadhaar Card (Self Attested)", "hint": "Front and back, in one file", "required": True},
    {"key": "photo", "label": "Passport Size Photo", "hint": None, "required": True},
    {"key": "cibil", "label": "Full CIBIL Report", "hint": None, "required": False},
    {"key": "police", "label": "Police Verification Certificate (valid) / Application Receipt (Self Attested)",
     "hint": None, "required": False},
    {"key": "voter_dl", "label": "Voter Card / Driving Licence", "hint": None, "required": False},
    {"key": "iibf", "label": "IIBF Certificate (if available)", "hint": None, "required": False},
    {"key": "edu_12", "label": "Education Certificate — Class XII (Self Attested)", "hint": None, "required": False},
    {"key": "bank", "label": "SBI Savings/Current Account Statement or Passbook copy (Self Attested)",
     "hint": None, "required": False},
    {"key": "edu_higher", "label": "Education Certificate — Above Class XII (Self Attested)",
     "hint": None, "required": False},
]
REQUIRED_DOCUMENTS = [d for d in DOCUMENTS if d["required"]]
# ESAF Small Finance Bank's banking agent (12 Nov 2026), from Aceware's onboarding list. Field
# verification, the agreement and the Rs 2,100 receipt are done with the team, not uploaded.
# Aadhaar and PAN keep their keys, so DigiLocker fills them here too.
ESAF_DOCUMENTS = [
    {"key": "aadhaar", "label": "Aadhaar Card (Self Attested)", "hint": "Front and back, in one file", "required": True},
    {"key": "pan", "label": "PAN Card (Self Attested)", "hint": None, "required": True},
    {"key": "esaf_bank", "label": "Bank proof in your name: passbook, cheque or statement (Self Attested)",
     "hint": None, "required": True},
    {"key": "esaf_shop_photo", "label": "Your photo at your shop", "hint": "Turn on location on the camera, if you can",
     "required": True},
    {"key": "esaf_edu", "label": "Education Certificate, 10th or above (Self Attested)", "hint": None, "required": True},
]
# HDFC Bank's Customer Service Point (29 Dec 2026): SBI's list without what is SBI's own (an SBI
# account, IIBF, CIBIL); the bank statement may be from any bank. The team confirms the rest with HDFC.
HDFC_DOCUMENTS = [
    {"key": "pan", "label": "PAN Card (Self Attested)", "hint": None, "required": True},
    {"key": "aadhaar", "label": "Aadhaar Card (Self Attested)", "hint": "Front and back, in one file", "required": True},
    {"key": "photo", "label": "Passport Size Photo", "hint": None, "required": True},
    {"key": "edu_12", "label": "Education Certificate (Self Attested)", "hint": None, "required": False},
    {"key": "hdfc_bank", "label": "Savings/Current Account Statement or Passbook copy (Self Attested)",
     "hint": None, "required": False},
    {"key": "police", "label": "Police Verification Certificate (valid) / Application Receipt (Self Attested)",
     "hint": None, "required": False},
]


def is_esaf(conv) -> bool:
    """Someone who said yes to ESAF's banking agent: their documents are ESAF's, not SBI's."""
    return bool(conv is not None and (conv.bot_data or {}).get("esaf") is True)


def partner_of(conv) -> str:
    """The bank the lead is for: "sbi", "hdfc" or "esaf" (bank_partners.of_conversation)."""
    return bank_partners.of_conversation(conv)


def documents_for(conv) -> list:
    if is_esaf(conv):
        return ESAF_DOCUMENTS
    return HDFC_DOCUMENTS if partner_of(conv) == bank_partners.HDFC else DOCUMENTS


def required_for(conv) -> list:
    return [d for d in documents_for(conv) if d["required"]]
# Documents fetched from DigiLocker on the upload page (eko_digilocker): each
# filed as its own record that counts for its row, so the person uploads only
# what DigiLocker did not give (the team's call, 30 Oct 2026).
DIGILOCKER_DOCS = [
    {"row": "aadhaar", "key": "aadhaar_digilocker", "eko": "AADHAAR", "label": "Aadhaar — from DigiLocker"},
    {"row": "pan", "key": "pan_digilocker", "eko": "PAN", "label": "PAN — from DigiLocker"},
    {"row": "voter_dl", "key": "dl_digilocker", "eko": "DRIVING_LICENSE", "label": "Driving Licence — from DigiLocker"},
]
DIGILOCKER_AADHAAR = DIGILOCKER_DOCS[0]
DOCUMENT_LABELS = {d["key"]: d["label"] for d in HDFC_DOCUMENTS + ESAF_DOCUMENTS + DOCUMENTS + DIGILOCKER_DOCS}


def rows_done(keys) -> set:
    """The upload page's rows these documents fill: an upload, or the same document from DigiLocker."""
    keys = set(keys)
    return keys | {d["row"] for d in DIGILOCKER_DOCS if d["key"] in keys}

# A PIN asked for this many times without a usable answer goes to a person.
MAX_PIN_ATTEMPTS = 3
UPLOAD_LINK_DAYS = 7

# Typed answers taken as yes or no, in every language the bot speaks, as
# well as the ways people write them in Latin letters.
_YES_TYPED = {"yes", "y", "yeah", "yep", "ok", "okay", "haan", "han", "ha", "haa", "ji", "hanji", "haanji", "ho"}
_NO_TYPED = {"no", "n", "nope", "nahi", "nahin", "na", "nhi", "nai"}
YES_WORDS = _YES_TYPED | {campaign_buttons.key(m["yes"]) for m in MESSAGES.values()}
NO_WORDS = _NO_TYPED | {campaign_buttons.key(m["no"]) for m in MESSAGES.values()}

# English texts, kept by name for code and tests that read them directly.
_EN = MESSAGES["en"]
ASK_PIN = _EN["ask_pin"]
BAD_PIN = _EN["bad_pin"]
UNKNOWN_PIN = _EN["unknown_pin"]
HANDOVER_TEXT = _EN["handover"]
NOT_SERVED_TEXT = _EN["not_served"]
NOT_SERVED_AGAIN = _EN["not_served_again"]
ASK_INVEST = _EN["ask_invest"]
NOT_INVESTING_TEXT = _EN["not_investing"]
ASK_DOCS = _EN["ask_docs"]
DOCS_LATER = _EN["docs_later"]
SEND_LINK = _EN["send_link"]
LINK_BUTTON = _EN["link_button"]
THANKS = _EN["thanks"]
ALREADY_SUBMITTED = _EN["already_submitted"]
ACKNOWLEDGE = _EN["acknowledge"]
REMIND_PIN = _EN["bad_pin"]
REMIND_INVEST = _EN["remind_choice"] + "\n\n" + ASK_INVEST
REMIND_DOCS = _EN["remind_choice"] + "\n\n" + ASK_DOCS
REMIND_UPLOAD = _EN["remind_upload"]
WEBINAR_ASK = _EN["webinar_ask"]
WEBINAR_YES = _EN["webinar_yes"]
WEBINAR_NO = _EN["webinar_no"]
WEBINAR_NOTED = _EN["webinar_noted"]
ASK_EDUCATION = _EN["ask_education"]
NOT_ELIGIBLE_TEXT = _EN["not_eligible"]
ASK_FRANCHISE = _EN["ask_franchise"]

# The education answers. Only 12th/Diploma and above can open an SBI CSP;
# "other" ends the conversation with a polite no.
EDUCATION_LEVELS = ("12", "grad", "other")
_EDU_KEYS = {"12": "edu_12", "grad": "edu_grad", "other": "edu_other"}
# Typed rather than tapped. Checked after the button labels themselves.
_EDU_TYPED = {
    "12": {"12", "12th", "12thpass", "diploma", "intermediate", "inter", "hsc", "12vi"},
    "grad": {"graduate", "graduation", "postgraduate", "pg", "ba", "bsc", "bcom", "ma", "msc", "mcom",
             "mba", "btech", "degree", "graduatepostgrad"},
    "other": {"other", "10th", "10", "below12", "none"},
}
# ESAF's banking agent needs 10th pass (the user, 29 Dec 2026): its buttons are 10th/12th,
# Graduate and Below 10th, and 10th or 11th typed is a pass ("10"). 8th or 9th is "other".
ESAF_EDUCATION_LEVELS = ("10", "grad", "other")
ESAF_PASSES = ("10", "12", "grad")
_ESAF_EDU_KEYS = {"10": "edu_10", "grad": "edu_grad", "other": "edu_below10"}
_ESAF_TYPED_10 = {"10", "10th", "10thpass", "10pass", "matric", "matriculation", "sslc", "dasvi", "11", "11th",
                  "10vi", "10vin", "highschool"}
_ESAF_WORDS_10 = ("10th", "10 th", "10 pass", "10vi", "10 vi", "10वी", "10वीं", "दसवीं", "matric", "sslc", "dasvi",
                  "high school", "11th", "11 th", "11वीं", "દસમું", "ਦਸਵੀਂ", "10ਵੀਂ", "10મું", "10वी ")

START_INTERESTED = "start:interested"
START_WEBINAR = "start:webinar"

# Not more than one unexpected-message reply in this long, per conversation...
FALLBACK_GAP = timedelta(minutes=5)
# ...the greeting to someone who never started not more than once a day...
GREETING_GAP = timedelta(hours=24)
# ...and none at all after this many in a row that the bot did not
# understand. Many businesses have an auto-reply, and two automatic
# responders answering each other would never stop on their own.
MAX_FALLBACK_STREAK = 3
# A question or a voice note is answered past that limit (it is a person
# asking, not an auto-reply), up to this many in a row...
MAX_QUESTION_STREAK = 10
# ...and a run of either is forgotten after this long without one, so a
# person who comes back later is answered again.
STREAK_RESET = timedelta(hours=1)

# Personal guidance is offered for the same day to someone who taps its
# button before this hour (India time), and for the next day after it.
GUIDANCE_TODAY_UNTIL = 18
IST = timezone(timedelta(hours=5, minutes=30))

# Kept across a restart of either flow: what the person already told us.
_REMEMBERED = ("lang", "lang_campaign", "campaign_lang", "webinar")
# Kept as well when a button starts the questions over: a question already with the team and
# Claude (claude_answers) is not lost by a tap (1 Jan 2027: a restart had wiped one).
_KEPT_ON_RESTART = _REMEMBERED + ("claude_ask",)
# Himachal Pradesh's PIN codes (171xxx to 177xxx), where HDFC's villages are: an HDFC lead there
# is in the area whatever SBI's branch list says (29 Dec 2026).
HDFC_PIN_PREFIXES = ("171", "172", "173", "174", "175", "176", "177")


def YES_NO(prefix: str, lang: str = "en") -> list:
    return [
        {"id": f"{prefix}:yes", "title": bot_messages.text(lang, "yes")},
        {"id": f"{prefix}:no", "title": bot_messages.text(lang, "no")},
    ]


def document_list(lang: str = "en", docs: Optional[list] = None) -> str:
    """The documents as the chat lists them: the required ones first, then the rest."""
    docs = DOCUMENTS if docs is None else docs
    required = [d for d in docs if d["required"]]
    optional = [d for d in docs if not d["required"]]
    lines = [f"*{bot_messages.text(lang, 'docs_required')}*"]
    lines += [f"{i}. {d['label']}" for i, d in enumerate(required, start=1)]
    if optional:
        lines += ["", f"*{bot_messages.text(lang, 'docs_optional')}*"]
        lines += [f"{i}. {d['label']}" for i, d in enumerate(optional, start=len(required) + 1)]
    return "\n".join(lines)


# --- Settings ---------------------------------------------------------------

def get_settings(db: Session) -> dict:
    row = db.query(AppSetting).filter(AppSetting.key == SETTINGS_KEY).first()
    stored = {}
    if row and row.value:
        try:
            stored = json.loads(row.value)
        except ValueError:
            logger.warning("onboarding_bot event=BAD_SETTINGS using defaults")
    return {**DEFAULT_SETTINGS, **stored}


def save_settings(db: Session, enabled: bool, triggers: list) -> dict:
    cleaned = []
    for t in triggers:
        t = (t or "").strip()
        if t and t not in cleaned:
            cleaned.append(t[:25])
    value = {"enabled": bool(enabled), "triggers": cleaned}
    row = db.query(AppSetting).filter(AppSetting.key == SETTINGS_KEY).first()
    if row is None:
        db.add(AppSetting(key=SETTINGS_KEY, value=json.dumps(value)))
    else:
        row.value = json.dumps(value)
    db.commit()
    return value


def is_trigger(text: Optional[str], triggers: list) -> bool:
    key = campaign_buttons.key(text)
    return bool(key) and any(key == campaign_buttons.key(t) for t in triggers)


# --- Language ---------------------------------------------------------------

# The script each regional language is written in, to tell from a campaign's
# text which language it went out in. Odia templates are registered at Meta
# as en_US, so the registered code alone cannot say.
_SCRIPTS = [
    ("pa", "਀", "੿"), ("gu", "઀", "૿"), ("bn", "ঀ", "৿"),
    ("or", "଀", "୿"), ("ta", "஀", "௿"), ("te", "ఀ", "౿"),
    ("kn", "ಀ", "೿"), ("ml", "ഀ", "ൿ"), ("hi", "ऀ", "ॿ"),
]


def language_of_template(template) -> str:
    """The language a campaign's template was written in; English if unknown."""
    if template is None:
        return "en"
    code = (template.language_code or "").split("_")[0].lower()
    # A regional code says it outright. Only en/en_US needs the text read,
    # because that is what Odia, and the team's early Hindi, were registered as.
    if code in MESSAGES and code != "en":
        return code
    # The script most of the text is in. Not any letter at all: a Gujarati
    # template with one stray Punjabi letter in it was taken for Punjabi.
    body = template.body or ""
    counts = {lang: sum(1 for ch in body if lo <= ch <= hi) for lang, lo, hi in _SCRIPTS}
    lang, n = max(counts.items(), key=lambda kv: kv[1])
    if n >= 5:
        return lang
    return code if code in MESSAGES else "en"


def campaign_language(db: Session, phone: str) -> str:
    """The language of the most recent campaign this number was sent."""
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient

    # The newest campaign whose template still exists: a deleted template
    # leaves its campaigns without one, and says nothing about the language.
    row = (db.query(WhatsAppCampaign)
           .join(WhatsAppCampaignRecipient,
                 WhatsAppCampaignRecipient.campaign_id == WhatsAppCampaign.campaign_id)
           .filter(WhatsAppCampaignRecipient.phone == phone,
                   WhatsAppCampaignRecipient.provider_message_id.isnot(None),
                   WhatsAppCampaign.template_id.isnot(None))
           .order_by(WhatsAppCampaignRecipient.created_at.desc())
           .first())
    return language_of_template(row.template if row else None)


def latest_campaign_name(db: Session, phone: str) -> Optional[str]:
    """The name of the newest campaign sent to this number, to tag the website link with."""
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient

    row = (db.query(WhatsAppCampaign.name)
           .join(WhatsAppCampaignRecipient, WhatsAppCampaignRecipient.campaign_id == WhatsAppCampaign.campaign_id)
           .filter(WhatsAppCampaignRecipient.phone == phone)
           .order_by(WhatsAppCampaignRecipient.created_at.desc()).first())
    return row[0] if row else None


def latest_send(db: Session, phone: str):
    """(recipient, template) for the newest campaign message Meta accepted for this number, or None."""
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate

    return (db.query(WhatsAppCampaignRecipient, WhatsAppTemplate)
            .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == WhatsAppCampaignRecipient.campaign_id)
            .outerjoin(WhatsAppTemplate, WhatsAppTemplate.template_id == WhatsAppCampaign.template_id)
            .filter(WhatsAppCampaignRecipient.phone == phone,
                    (WhatsAppCampaignRecipient.provider_message_id.isnot(None))
                    | (WhatsAppCampaignRecipient.status == "PROCESSING"))
            .order_by(WhatsAppCampaignRecipient.sent_at.desc().nullslast(),
                      WhatsAppCampaignRecipient.created_at.desc())
            .first())


def campaign_text(rec, template) -> str:
    """The campaign's words as this person was sent them, placeholders filled."""
    from src.services.whatsapp_service import parameter_value, template_placeholders

    body = template.body or ""
    for placeholder in template_placeholders(template):
        body = body.replace(placeholder, parameter_value(rec, placeholder, template))
    return body.strip()


def _auto_reply(db, conv, msg) -> bool:
    """
    Their business's own bot answered our campaign ("Thank you for reaching
    out… we will get back to you shortly"): the bot's greeting goes to them,
    with Interested and Personal Guidance, so it is what the owner sees when
    they open the chat (the user, 2026-10-26). Once per campaign message, so
    two bots cannot answer each other. True if it was an auto-reply.
    """
    if conv.bot_step or msg.kind != "text":
        return False
    sent = latest_send(db, conv.phone)
    if sent is None:
        return False
    rec, _template = sent
    from src.services import auto_replies
    if not auto_replies.is_automatic(msg.body, inbox.aware(rec.sent_at),
                                     inbox.aware(getattr(msg, "created_at", None)) or inbox.now()):
        return False
    if isinstance(msg, WhatsAppMessage):
        # Not a reply from them: Campaign insights leaves it out of "replied".
        msg.payload = {**(msg.payload or {}), "auto_reply": True}
    data = conv.bot_data or {}
    if data.get("auto_reply_for") == rec.recipient_id:
        # Already greeted for this campaign message: their bot's second word is left be.
        return True
    conv.bot_data = {**data, "auto_reply_for": rec.recipient_id, "auto_reply_at": inbox.now().isoformat()}
    webinar = campaign_buttons.webinar_title(_lang(db, conv))
    _say(db, conv, _t(db, conv, "greeting", webinar=webinar),
         buttons=[{"id": START_INTERESTED, "title": campaign_buttons.INTERESTED},
                  {"id": START_WEBINAR, "title": webinar}])
    logger.info(f"onboarding_bot event=AUTO_REPLY phone=...{conv.phone[-4:]} "
                f"phrase={auto_replies.matched(msg.body)!r}")
    return True


def _campaign_lang(db, conv) -> str:
    """
    The language of the newest campaign this person was sent.

    Read afresh rather than kept: a Gujarati campaign sent after an English
    one must be answered as Gujarati, not as whatever was true earlier.
    """
    lang = campaign_language(db, conv.phone)
    if (conv.bot_data or {}).get("campaign_lang") != lang:
        conv.bot_data = {**(conv.bot_data or {}), "campaign_lang": lang}
    return lang


def _chosen_lang(db, conv) -> Optional[str]:
    """
    The language the person chose, while it still applies.

    A choice is made between English, Hindi and the language of the campaign
    in front of them. Once a campaign in another language arrives, that
    choice no longer covers it, and they are asked again.
    """
    data = conv.bot_data or {}
    if data.get("lang") and data.get("lang_campaign") == _campaign_lang(db, conv):
        return data["lang"]
    return None


def _lang(db, conv) -> str:
    """The language to answer in: the one chosen, else the campaign's."""
    return _chosen_lang(db, conv) or _campaign_lang(db, conv)


def language_options(campaign_lang: str) -> list:
    """English, Hindi, and the campaign's own language when it is another."""
    options = ["en", "hi"]
    if campaign_lang not in options and campaign_lang in MESSAGES:
        options.append(campaign_lang)
    return options


def _language_answer(msg: WhatsAppMessage) -> Optional[str]:
    """The language chosen, by button or typed; None if this is not a choice."""
    if msg.kind == "interactive":
        tapped = (msg.payload or {}).get("id") or ""
        code = tapped.split(":", 1)[1] if tapped.startswith("lang:") else None
        return code if code in MESSAGES else None
    if msg.kind == "text":
        typed = campaign_buttons.key(msg.body)
        for code in MESSAGES:
            if typed == campaign_buttons.key(LANGUAGE_NAMES[code]) or typed in LANGUAGE_WORDS.get(code, []):
                return code
    return None


# --- The flow ---------------------------------------------------------------

def public_base_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/") or "http://localhost:8000"


def upload_url(conv: WhatsAppConversation) -> str:
    return f"{public_base_url()}/onboard/{conv.upload_token}"


def _say(db, conv, body, *, outbox_task_context=None, outbox_effect_key: Optional[str] = None, **kw) -> WhatsAppMessage:
    # With INBOUND_WHATSAPP_OUTBOX_ENABLED on, a reply marked with an effect key
    # is queued in the same transaction as the bot's state (services/outbound_outbox)
    # and sent after it commits. Off (the default), it is sent at once as always.
    if outbox_effect_key is not None:
        from src.services import outbound_outbox
        if outbound_outbox.enabled():
            if outbox_task_context is None:
                raise ValueError("gated onboarding outbox path requires an active inbound task")
            if kw:
                raise ValueError("gated onboarding outbox path supports text only")
            body = inbox.harness_checked(db, conv.phone, body)
            message, _intent = outbound_outbox.prepare(
                db,
                task_sequence_id=outbox_task_context.sequence_id,
                task_message_id=outbox_task_context.message_id,
                task_owner_id=outbox_task_context.owner_id,
                task_fencing_token=outbox_task_context.fencing_token,
                phone=outbox_task_context.phone,
                provider_account_id=outbox_task_context.provider_account_id,
                effect_key=outbox_effect_key,
                body=body,
                sent_by="bot",
                dispatch_kind="text",
            )
            return message
    return inbox.send(db, conv.phone, body, sent_by="bot", **kw)


def _t(db, conv, key, **fields) -> str:
    lang = _lang(db, conv)
    # Hindi to someone who writes it in Latin letters: in the same letters.
    if lang == "hi" and (conv.bot_data or {}).get("script") == "latin" and key in bot_messages.HINGLISH:
        text = bot_messages.HINGLISH[key]
        text = text.format(**fields) if fields else text
    else:
        text = bot_messages.text(lang, key, **fields)
    # A text written for SBI names the lead's own bank when an HDFC or ESAF campaign brought them.
    return bank_partners.for_bank(text, partner_of(conv))


def _note_script(conv, msg) -> None:
    """
    Remember whether the person writes in Latin letters or in an Indic script.

    A sentence counts, not one word ("Hindi", typed to choose the language,
    says nothing about how they write); a voice note is answered in the
    script of its language.
    """
    kind = getattr(msg, "kind", None)
    if kind == "audio" or getattr(msg, "voice", False):
        script = "indic"
    else:
        said = message_text(msg) if kind == "text" else None
        if not said or len(re.findall(r"\w+", said)) < 2:
            return
        if re.search(r"[ऀ-෿]", said):
            script = "indic"
        elif re.search(r"[A-Za-z]{2,}", said):
            script = "latin"
        else:
            return
    if (conv.bot_data or {}).get("script") != script:
        conv.bot_data = {**(conv.bot_data or {}), "script": script}


def _move(conv, step, **data):
    conv.bot_step = step
    conv.bot_data = {**(conv.bot_data or {}), **data}
    conv.bot_updated_at = inbox.now()


def _answer(msg: WhatsAppMessage, prefix: str) -> Optional[bool]:
    """True for yes, False for no, None for neither — by button id, or typed."""
    if msg.kind == "interactive":
        tapped = (msg.payload or {}).get("id") or ""
        if tapped == f"{prefix}:yes":
            return True
        if tapped == f"{prefix}:no":
            return False
        return None
    if msg.kind == "text":
        word = campaign_buttons.key(msg.body)
        if word in YES_WORDS:
            return True
        if word in NO_WORDS:
            return False
    return None


def education_buttons(lang: str, esaf: bool = False) -> list:
    if esaf:
        return [{"id": f"edu:{level}", "title": bot_messages.text(lang, _ESAF_EDU_KEYS[level])}
                for level in ESAF_EDUCATION_LEVELS]
    return [{"id": f"edu:{level}", "title": bot_messages.text(lang, _EDU_KEYS[level])}
            for level in EDUCATION_LEVELS]


def _esaf_rules(conv) -> bool:
    """Whether the education question is ESAF's (10th or above): an ESAF campaign's lead. Someone about to be
    offered ESAF from SBI's flow still answers SBI's buttons (12th, graduate, other), as before."""
    return partner_of(conv) == bank_partners.ESAF


def _education_answer(msg: WhatsAppMessage, esaf: bool = False) -> Optional[str]:
    """12, grad or other, by button or typed; None if this is not an answer. ESAF's adds 10 (10th or 11th)."""
    if esaf:
        if msg.kind == "interactive":
            tapped = (msg.payload or {}).get("id") or ""
            level = tapped.split(":", 1)[1] if tapped.startswith("edu:") else None
            return level if level in ESAF_EDUCATION_LEVELS + ("12",) else None
        if msg.kind == "text":
            typed = campaign_buttons.key(msg.body)
            labels = {campaign_buttons.key(m[_ESAF_EDU_KEYS[lv]]): lv for m in MESSAGES.values()
                      for lv in ESAF_EDUCATION_LEVELS if _ESAF_EDU_KEYS[lv] in m}
            if typed in labels:
                return labels[typed]
            if typed in _ESAF_TYPED_10:
                return "10"
            said = f" {' '.join((msg.body or '').lower().translate(_DIGITS).replace('.', ' ').split())} "
            found = _education_answer(msg)
            if found in ("12", "grad"):
                return found
            if any(w in said for w in _ESAF_WORDS_10):
                return "10"
            numbers = [int(n) for n in re.findall(r"(?<!\d)(\d{1,2})(?!\d)", said)]
            if found == "other" and numbers and numbers[0] in (10, 11):
                return "10"
            return found
        return None
    if msg.kind == "interactive":
        tapped = (msg.payload or {}).get("id") or ""
        level = tapped.split(":", 1)[1] if tapped.startswith("edu:") else None
        return level if level in EDUCATION_LEVELS else None
    if msg.kind == "text":
        typed = campaign_buttons.key(msg.body)
        for level in EDUCATION_LEVELS:
            labels = {campaign_buttons.key(m[_EDU_KEYS[level]]) for m in MESSAGES.values()}
            if typed in labels or typed in _EDU_TYPED[level]:
                return level
        return education_in_words(msg.body)
    return None


# Indic digits as the ASCII ones: "ધોરણ ૧૨", "१२वीं".
_DIGITS = str.maketrans("०१२३४५६७८९૦૧૨૩૪૫૬૭૮૯੦੧੨੩੪੫੬੭੮੯০১২৩৪৫৬৭৮৯", "0123456789" * 4)
# Words for each level, as people type them in any of the bot's languages.
_EDU_WORDS = {
    "grad": ("graduat", "degree", "bachelor", "postgrad", "master", "bcom", "b com", "bsc", "b sc", "btech", "b tech",
             "mba", "mca", "bca", "llb", "b ed", "bed ", "m com", "mcom", "msc", "college pass", "स्नातक", "ग्रेजुएट",
             "ग्रैजुएट", "ડિગ્રી", "સ્નાતક", "ગ્રેજ્યુએટ", "ਗ੍ਰੈਜੂਏਟ", "ਡਿਗਰੀ", "पदवी", "पदवीधर"),
    # Short words only as whole words: "inter" is in "interested", "iti" in "position".
    "12": ("12th", "12 th", "12 pass", "12vi", "12 vi", "12वी", "12वीं", "class 12", " inter ", "intermediate", " hsc ",
           "diploma", " iti ", "polytechnic", " puc ", "college", "कॉलेज", "કોલેજ", "barvi", "barhvi", "barahvi", "बारहवीं", "बारवीं", "डिप्लोमा", "ધોરણ 12", "બારમું",
           "બાર ", "ડિપ્લોમા", "ਬਾਰ੍ਹਵੀਂ", "ਡਿਪਲੋਮਾ", "बारावी"),
    "other": ("10th", "10 th", "10 pass", "matric", "sslc", "dasvi", "दसवीं", "દસમું", "ਦਸਵੀਂ", "8th", "9th",
              "11th", "not studied", "no study", "padhai nahi", "पढ़ाई नहीं", "अनपढ़", "illiterate"),
}


def education_in_words(text: Optional[str]) -> Optional[str]:
    """
    An education level typed in the person's own words: "13", "12 pass",
    "ધોરણ ૧૨", "BCom", "बारहवीं". A number is years of schooling: up to 11 is
    below 12th; 12 to 14 is 12th and some college; 15 and above a graduate.
    None when it says no level, so the question is asked again.
    """
    if not text:
        return None
    said = f" {' '.join(text.lower().translate(_DIGITS).replace('.', ' ').split())} "
    for level in ("grad", "12", "other"):
        if any(w in said for w in _EDU_WORDS[level]):
            return level
    numbers = [int(n) for n in re.findall(r"(?<!\d)(\d{1,2})(?!\d)", said)]
    years = [n for n in numbers if 1 <= n <= 20]
    if len(said.split()) <= 6 and years:
        n = years[0]
        return "other" if n <= 11 else "12" if n <= 14 else "grad"
    return None


def _ask_language(db, conv, flow: str):
    options = language_options(_campaign_lang(db, conv))
    prompts = []
    for code in options:
        line = bot_messages.text(code, "language_prompt")
        if line not in prompts:
            prompts.append(line)
    _move(conv, CHOOSE_LANG, next=flow)
    _say(db, conv, "\n".join(prompts),
         buttons=[{"id": f"lang:{c}", "title": LANGUAGE_NAMES[c]} for c in options])


def _ask_language_again(db, conv):
    options = language_options(_campaign_lang(db, conv))
    prompts = []
    for code in options:
        line = bot_messages.text(code, "language_prompt")
        if line not in prompts:
            prompts.append(line)
    _fallback(db, conv, "\n".join(prompts),
              buttons=[{"id": f"lang:{c}", "title": LANGUAGE_NAMES[c]} for c in options])


def _begin(db, conv, flow: str, *, outbox_task_context=None, outbox_effect_key: Optional[str] = None):
    """The first question of a flow, in the chosen language."""
    if flow == DC_MEET:
        from src.services import dc_meet
        dc_meet.start(db, conv)
        return
    if flow == WEBINAR:
        # Not a booking: an invitation to ask, and a way to start when ready.
        _move(conv, GUIDANCE_QA)
        _say(db, conv, _t(db, conv, "guidance_open"), buttons=_interested_button())
    elif partner_of(conv) == bank_partners.ESAF:
        # ESAF's banking agent, all over India: no PIN check, education first (29 Dec 2026).
        _move(conv, AWAIT_EDUCATION)
        _say(db, conv, _t(db, conv, "ask_education"), buttons=education_buttons(_lang(db, conv), esaf=True),
             outbox_task_context=outbox_task_context, outbox_effect_key=outbox_effect_key)
    else:
        _move(conv, AWAIT_PIN, pin_attempts=0)
        _say(db, conv, _t(db, conv, "ask_pin"),
             outbox_task_context=outbox_task_context, outbox_effect_key=outbox_effect_key)


def _interested_button() -> list:
    return [{"id": START_INTERESTED, "title": campaign_buttons.INTERESTED}]


# Saying they want to start, in their own words, while asking questions.
_START_WORDS = {"interested", "intrested", "intersted", "interseted", "intrsted", "इंटरेस्टेड", "इच्छुक", "ઇન્ટરેસ્ટેડ",
                "ਇੰਟਰੈਸਟਡ"}
_START_PHRASES = ("judna hai", "judna chahta", "judna chahti", "jodna hai", "shuru karna hai", "shuru karna chahta",
                  "shuru karna chahti", "start karna hai", "apply karna hai", "csp chahiye", "csp lena hai",
                  "kiosk chahiye", "kiosk lena hai", "i want to start", "i want to apply", "i want to join", "main taiyar",
                  "mai taiyar", "main tayar", "mai tayar", "ready hun", "ready hoon", "ready hu", "जुड़ना है", "शुरू करना है",
                  "ਸ਼ੁਰੂ ਕਰਨਾ", "શરૂ કરવું છે")
_NOT_NOW = ("not interested", "interested nahi", "interested nhi", "nahi chahiye", "nhi chahiye", "nahi karna",
            "nhi karna", "abhi nahi", "no thanks", "नहीं चाहिए", "इंटरेस्टेड नहीं")


# Saying they cannot or will not put money in, at any step (20 Nov 2026: "free ma na hoy to mane
# koi contact na karta", "if it is not free, don't contact me", went to a person and was never
# offered ESAF). Each phrase carries its own "no" or "only if free"; "free che?" alone is a
# question for the FAQ, not this.
_CANNOT_AFFORD = (
    "free nahi", "free nhi", "free na ho", "free na hoy", "free ma na", "free me nahi", "free mein nahi",
    "free nathi",
    "paise nahi", "paisa nahi", "paise nhi", "paisa nhi", "paise nahin", "itne paise nahi", "itna paisa nahi",
    "no money", "don't have money", "dont have money", "cannot afford", "can't afford", "cant afford",
    "invest nahi", "invest nhi", "investment nahi", "investment nhi", "nivesh nahi", "lakh nahi", "lakh nhi",
    "budget nahi", "budget nhi", "paisa nathi", "paise nathi", "rokan nathi",
    "पैसे नहीं", "पैसा नहीं", "निवेश नहीं", "फ्री नहीं", "मुफ्त नहीं", "लाख नहीं",
    "પૈસા નથી", "પૈસા ન", "ફ્રી ન", "ફ્રીમાં ન", "મફત ન", "રોકાણ નથી", "રોકાણ ન",
    "ਪੈਸੇ ਨਹੀਂ", "ਪੈਸਾ ਨਹੀਂ", "ਨਿਵੇਸ਼ ਨਹੀਂ", "ਫ੍ਰੀ ਨਹੀਂ", "ਮੁਫ਼ਤ ਨਹੀਂ",
)
# "For now": money short at the moment.
_FOR_NOW = (" abhi ", " abhi,", " filhal ", " fillhal ", " is time ", " is samay ", " अभी ", " फिलहाल ",
            " હમણાં ", " હાલ ", " ਹੁਣੇ ", " ਫ਼ਿਲਹਾਲ ")
# "Only if it is free": a condition, so not when they are asking ("free hai to batao?").
_ONLY_IF_FREE = ("free ho to", "free hoy to", "free hai to", "free hoga to", "free ma hoy to", "free mein ho to",
                 "free me ho to", "फ्री हो तो", "मुफ्त हो तो", "ફ્રી હોય તો", "મફત હોય તો")


def cannot_afford(text: Optional[str]) -> bool:
    """Whether someone says they cannot, or will not unless it is free, put money in."""
    said = " ".join((text or "").lower().split())
    if not said:
        return False
    if "free" not in said and any(w in f" {said} " for w in _FOR_NOW):
        # "Abhi paise nahi hai": short of money for now, a financial hold the team checks back on
        # (the golden set's rd-20), not a lasting "cannot afford".
        return False
    return any(p in said for p in _CANNOT_AFFORD) or ("?" not in said and any(p in said for p in _ONLY_IF_FREE))


def _offer_esaf(db: Session, conv: WhatsAppConversation, lang: str, note: str) -> None:
    """ESAF Small Finance Bank's banking agent, for someone who cannot invest ₹3–5 lakh (11 Nov 2026)."""
    _move(conv, ESAF_OFFERED, can_invest=False, esaf_pending=None)
    said = _say(db, conv, _t(db, conv, "esaf_offer"), buttons=YES_NO("esaf", lang))
    # The sheet's "Investment issue": its reply offers the lower-investment
    # option, and the team hears so a person follows it up.
    from src.services import dc_visit, followups, handover
    handover.record(db, conv, "ni_investment", "bot", note=note, run_now=False)
    followups.mark_sent(db, conv, "lower_investment", said)
    dc_visit.offer_at(db, conv, "cannot_invest")


def _afford_reply(db: Session, conv: WhatsAppConversation, msg) -> bool:
    """
    "Paise nahi hain", "free na hoy to nahi karna", at any step: ESAF Small Finance Bank is
    offered there and then or, when the bot does not know their education yet, that is asked
    first (ESAF needs 10th pass). Not where ESAF is already offered or done with, after
    documents, or for someone below 12th. Not for an HDFC or ESAF campaign's lead either (their
    journeys ask no investment). True if handled.
    """
    if conv.bot_step in (ESAF_OFFERED, ESAF_DETAILS, ESAF_INTERESTED, ESAF_DECLINED, SUBMITTED, NOT_ELIGIBLE,
                         ESAF_REGISTRATION) \
            or (conv.bot_data or {}).get("esaf") or partner_of(conv) != bank_partners.SBI:
        return False
    said = message_text(msg) if msg.kind == "text" or getattr(msg, "voice", False) else ""
    if not cannot_afford(said):
        return False
    _understood(conv)
    lang = _lang(db, conv)
    note = f"Said they cannot invest: “{said[:200]}”"
    logger.info(f"onboarding_bot event=CANNOT_AFFORD phone=...{conv.phone[-4:]} step={conv.bot_step}")
    if (conv.bot_data or {}).get("education") in ESAF_PASSES:
        _offer_esaf(db, conv, lang, note)
    else:
        _move(conv, AWAIT_EDUCATION, esaf_pending=True)
        _say(db, conv, _t(db, conv, "esaf_education_first") + "\n\n" + _t(db, conv, "ask_education"),
             buttons=education_buttons(lang))
    return True


def wants_to_start(text: Optional[str]) -> bool:
    """Whether someone asking about personal guidance says they want to begin the application."""
    said = " " + " ".join(re.findall(r"[\w\u0900-\u0DFF]+", (text or "").lower())) + " "
    if any(f" {p} " in said for p in _NOT_NOW):
        return False
    if any(f" {w} " in said for w in _START_WORDS):
        return True
    return any(f" {p} " in said for p in _START_PHRASES)


# What a question about us mentions, in the scripts the bot can read for it:
# Eko, the CSP and the bank; money, commission and investment; documents and
# eligibility; the shop, the work and where. Word stems, matched at the start
# of a word. A question in another script is never called unrelated: when in
# doubt, it goes to a person as before (the user, 2 Nov 2026).
_ON_TOPIC = re.compile(
    r"(?<![a-z])(?:eko|sbi|csp|kio?sk|kyosk|bank|branch|kha?ata|account|a/?c\b|aa?dh?aa?r|pan\b|pan ?card|"
    r"doc|kaa?gaz|dasta?ve|commi?ss?ion|kama|earn|income|profit|muna?fa|salary|tankh|inv[ae]st|nivesh|pais[ae]|"
    r"rupa?y|rupee|rs\b|lakh|lac\b|haz[ae]r|franchi|business|vyapa?r|dhandh|duka?a?n|shop|store|cash|withdr|"
    r"nikal|deposit|jama|transfer|atm|micro|device|machine|laptop|print|biometr|train|form|apply|regist|join|"
    r"jud|jod|operator|customer|grahak|locat|area|pin|gaa?on|village|city|shaha?r|district|jila|zila|eligib|"
    r"qualif|12th|10th|graduat|padh|educat|umar|age\b|loan|insur|bima|pension|yojna|yojana|scheme|sarkar|govt|"
    r"government|rbi|licen|police|cibil|verif|interview|visit|office|guidance|process|start|shuru|kaam|chala|"
    r"naam|mobile|phone|baat|call|contact|sampark|bol|hindi|gujarati|english|punjabi|sunday|"
    r"बात|कॉल|संपर्क|વાત|કૉલ|ਗੱਲ|"
    r"मिनी|बैंक|खाता|कमीशन|कमाई|निवेश|पैसा|पैसे|दुकान|व्यापार|बिज़नेस|बिजनेस|आधार|पैन|दस्तावेज|एसबीआई|सीएसपी|"
    r"कियोस्क|ट्रेनिंग|फ्रेंचाइज|लाख|रुपय|ग्राहक|लोन|बीमा|योजना|शुरू|"
    r"બેંક|ખાતું|કમિશન|કમાણી|રોકાણ|પૈસા|દુકાન|વ્યવસાય|બિઝનેસ|આધાર|પાન|દસ્તાવેજ|એસબીઆઈ|સીએસપી|કિઓસ્ક|તાલીમ|લાખ|"
    r"રૂપિયા|ગ્રાહક|લોન|વીમો|યોજના|શરૂ|"
    r"ਬੈਂਕ|ਖਾਤਾ|ਕਮਿਸ਼ਨ|ਕਮਾਈ|ਨਿਵੇਸ਼|ਪੈਸਾ|ਦੁਕਾਨ|ਕਾਰੋਬਾਰ|ਆਧਾਰ|ਲੱਖ|ਰੁਪਏ|ਲੋਨ|ਸ਼ੁਰੂ)",
    re.IGNORECASE)
# Scripts the stems above cover (Latin, Devanagari, Gujarati, Gurmukhi): only there can a question be called unrelated.
_READ_FOR_TOPIC = re.compile(r"^[\sA-Za-z0-9\u0900-\u097F\u0A80-\u0AFF\u0A00-\u0A7F.,!?'\"()/:;&@#%*+\-–—₹…]*$")
# Answered once; asked again soon after, the same answer is not sent twice in a row.
OFF_TOPIC_AGAIN = timedelta(minutes=10)
# FAQ words too general to make a question ours on their own: "Hardik Rajput
# kaun hai?" is not "Eko kaun hai?", nor is "capital of India" an investment.
_GENERIC_FAQ_WORDS = re.compile(
    r"\b(?:kaun hai|kon hai|capital|beta|beti|bhai|pati|patni|wife|family|parivaa?r|sach|sacha|sachcha|real|"
    r"trust|cost|budget|amount|time)\b", re.IGNORECASE)
# "Aap kaun ho?", "Kya ye sach hai?": about us, so the who-is-Eko answer fits.
_ABOUT_US = re.compile(r"\b(?:aap|ap|aapki|aapka|tum|tumhari|you|your|ye|yeh|yah|company|kampani|kaun ho|kon ho)\b",
                       re.IGNORECASE)


# Asking who we are is about us, however it is put.
_WHO_ARE_YOU = re.compile(r"\b(?:aap|ap|tum|you)\s+(?:log\s+)?(?:kaun|kon|who)\b|\b(?:kaun|kon)\s+(?:ho|hain)\b|"
                          r"\bwho are you\b|आप कौन|તમે કોણ|ਤੁਸੀਂ ਕੌਣ", re.IGNORECASE)


def is_off_topic(said: Optional[str]) -> bool:
    """A question that has nothing to do with Eko, the SBI CSP or becoming one; False whenever in doubt."""
    said = (said or "").strip()
    if not said or not looks_like_question(said) or not _READ_FOR_TOPIC.match(said):
        return False
    if _ON_TOPIC.search(said) or eko_knowledge.distrust(said) or _WHO_ARE_YOU.search(said):
        return False
    faq = eko_knowledge.match(said)
    if not faq:
        return True
    if "real" in faq and _ABOUT_US.search(said):
        return False
    # Matched only through a general word: without it, nothing of ours is asked.
    return not eko_knowledge.match(_GENERIC_FAQ_WORDS.sub(" ", said))


def _guidance_reply(db, conv, msg) -> None:
    """
    Personal guidance: answer a question from Eko's FAQ, kindly; leave one it
    does not cover to a person; begin the application when they want to.
    """
    said = message_text(msg)
    if said and wants_to_start(said):
        _understood(conv)
        _start(db, conv, msg, ONBOARD)
        return
    # A PIN code on its own: they are checking whether we serve them, so the
    # application begins with it.
    if _only_a_pin(msg):
        _understood(conv)
        kept = {k: v for k, v in (conv.bot_data or {}).items() if k in _KEPT_ON_RESTART}
        conv.bot_data = {**kept, "trigger": "PIN during personal guidance"}
        _move(conv, AWAIT_PIN, pin_attempts=0)
        _on_pin(db, conv, msg)
        return
    # A question that has nothing to do with us: what we can help with, kindly,
    # and no ticket for the team (the user, 2 Nov 2026).
    if said and getattr(msg, "kind", "text") == "text" and is_off_topic(said):
        _understood(conv)
        last = (conv.bot_data or {}).get("off_topic_at")
        if not last or inbox.now() - datetime.fromisoformat(last) >= OFF_TOPIC_AGAIN:
            conv.bot_data = {**(conv.bot_data or {}), "off_topic_at": inbox.now().isoformat()}
            _say(db, conv, _t(db, conv, "off_topic"), buttons=_interested_button())
        return
    _fallback(db, conv, _t(db, conv, "guidance_more"), buttons=_interested_button(), kind_intro=True)


def _guidance_day(conv) -> str:
    """"today" or "tomorrow": the day personal guidance was offered for."""
    return (conv.bot_data or {}).get("guidance_day") or "tomorrow"


def _guidance_ask(db, conv) -> str:
    key = "webinar_ask_today" if _guidance_day(conv) == "today" else "webinar_ask"
    return _t(db, conv, key)


# --- The investment video, for people a Gujarat campaign reached ------------
#
# For them the ₹3–5 lakh breakdown is a Gujarati video, not the text (the
# user, 30 Oct 2026): before the investment question, and whenever they ask
# about the investment. The file is put on the server by hand (it is not in
# git); WhatsApp takes a video of 16 MB at most. Meta keeps an uploaded video
# for 30 days, so its id is kept and reused for INVEST_VIDEO_DAYS. Without the
# file, or if WhatsApp refuses it, the text breakdown goes as before.
#
# The server uploads to Meta very slowly (a 2.1 MB video took 278 s on 30 Oct
# 2026), so a lead never waits on an upload: it runs in a thread, and the kept
# id is renewed in the background from INVEST_VIDEO_RENEW_DAYS. Until the first
# upload is done the text goes.

INVEST_VIDEO_GU = os.environ.get("BOT_INVEST_VIDEO_GU", os.path.join("data", "bot_media", "investment_gu.mp4"))
# The same breakdown for Haryana and Punjab (the user, 19 Nov 2026): Haryana's for leads a
# Haryana campaign reached, Punjab's for a Punjab campaign's leads and for anyone asking in
# Punjabi (Haryana's leads write Hindi, so only the campaign tells them apart).
# And in Hindi and English for everyone else (the user, 12 Dec 2026), by the language they
# chat in: Hindi (Devanagari or Latin letters) gets Hindi's, English English's.
INVEST_VIDEOS = {
    "gu": INVEST_VIDEO_GU,
    "haryana": os.environ.get("BOT_INVEST_VIDEO_HARYANA", os.path.join("data", "bot_media", "investment_haryana.mp4")),
    "punjab": os.environ.get("BOT_INVEST_VIDEO_PUNJAB", os.path.join("data", "bot_media", "investment_punjab.mp4")),
    "hi": os.environ.get("BOT_INVEST_VIDEO_HI", os.path.join("data", "bot_media", "investment_hi.mp4")),
    "en": os.environ.get("BOT_INVEST_VIDEO_EN", os.path.join("data", "bot_media", "investment_en.mp4")),
}
INVEST_VIDEO_MAX_BYTES = 16 * 1024 * 1024
INVEST_VIDEO_DAYS = 25
INVEST_VIDEO_RENEW_DAYS = 18
INVEST_VIDEO_UPLOAD_TIMEOUT = 900
_invest_upload_locks = {v: threading.Lock() for v in INVEST_VIDEOS}
_invest_upload_lock = _invest_upload_locks["gu"]
INVEST_VIDEO_SETTING = "bot_invest_video_gu"
# Asked again soon after: not sent twice in a row.
INVEST_VIDEO_AGAIN = timedelta(minutes=30)
_GURMUKHI = re.compile(r"[਀-੿]")


def _video_path(video: str) -> str:
    # Gujarat's read at call time, so BOT_INVEST_VIDEO_GU (or a test) can point elsewhere.
    return INVEST_VIDEO_GU if video == "gu" else INVEST_VIDEOS[video]


def _video_setting(video: str) -> str:
    return INVEST_VIDEO_SETTING if video == "gu" else f"bot_invest_video_{video}"


def _video_ready(video: str) -> bool:
    """Whether the video's file is on the server and small enough for WhatsApp."""
    path = _video_path(video)
    return os.path.isfile(path) and os.path.getsize(path) <= INVEST_VIDEO_MAX_BYTES


def _newest_campaign_reach(db: Session, phone: str):
    """(campaign, template, recipient) of the newest template campaign that reached this number, or None."""
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient

    return (db.query(WhatsAppCampaign, WhatsAppCampaignRecipient)
            .join(WhatsAppCampaignRecipient,
                  WhatsAppCampaignRecipient.campaign_id == WhatsAppCampaign.campaign_id)
            .filter(WhatsAppCampaignRecipient.phone == phone,
                    WhatsAppCampaignRecipient.provider_message_id.isnot(None),
                    WhatsAppCampaign.template_id.isnot(None))
            .order_by(WhatsAppCampaignRecipient.created_at.desc())
            .first())


def from_gujarat_campaign(db: Session, phone: str) -> bool:
    """Whether the newest campaign that reached this number was a Gujarat one (written for Gujarat, or in Gujarati)."""
    row = _newest_campaign_reach(db, phone)
    template = row[0].template if row else None
    if template is None:
        return False
    return (template.target_state or "").strip().lower() == "gujarat" or language_of_template(template) == "gu"


def campaign_state(db: Session, phone: str) -> Optional[str]:
    """
    The state the newest campaign that reached them was for, lower case: the template's own
    state, else the state of the shop it went to, else a state in the campaign's name
    ("Gujarat Bodeli Nov 17"). None when nothing says.
    """
    row = _newest_campaign_reach(db, phone)
    if not row:
        return None
    campaign, recipient = row
    template = campaign.template
    if template is not None and (template.target_state or "").strip():
        return template.target_state.strip().lower()
    if recipient.business_id:
        from src.models import Business
        biz = db.get(Business, recipient.business_id)
        if biz is not None and (biz.state or "").strip():
            return biz.state.strip().lower()
    name = (campaign.name or "").lower()
    return next((s for s in ("gujarat", "haryana", "punjab") if s in name), None)


def invest_video_for(db: Session, conv, said: str = "") -> Optional[str]:
    """
    Which breakdown video a lead gets, or None (the text goes): Gujarati for a Gujarat
    campaign's lead; Punjab's for a Punjab campaign's lead or anyone writing or chatting in
    Punjabi; Haryana's for a Haryana campaign's lead; otherwise Hindi's or English's by the
    language they chat in (12 Dec 2026). Without the file, the text goes as before.
    """
    if from_gujarat_campaign(db, conv.phone):
        return "gu"
    state = campaign_state(db, conv.phone)
    if state == "punjab":
        return "punjab"
    if state == "haryana":
        return "haryana"
    lang = _lang(db, conv)
    if _GURMUKHI.search(said or "") or lang == "pa":
        return "punjab"
    if lang in ("hi", "en"):
        return lang
    return None


def agent_controls_on_video(db) -> bool:
    from src.services import agent_controls
    return agent_controls.is_on(db, "invest_video")


def _video_stamp(path: str) -> str:
    return f"{os.path.getsize(path)}:{int(os.path.getmtime(path))}"


def upload_invest_video(path: Optional[str] = None, db: Optional[Session] = None, video: str = "gu") -> Optional[str]:
    """
    Upload a breakdown video to Meta and keep its id; the id, or None. Slow (minutes),
    so it runs in a thread or by hand, never while a lead waits; one at a time per video.
    """
    from src.database import SessionLocal

    path = path or _video_path(video)
    lock = _invest_upload_locks[video]
    if not lock.acquire(blocking=False):
        return None  # already uploading
    try:
        started = time.monotonic()
        # Through inbox's own name for the API, so it is one place to stand in for it.
        meta = inbox.MetaWhatsAppService()
        media_id = meta.upload_media(path, "video", timeout=INVEST_VIDEO_UPLOAD_TIMEOUT)
        if not media_id:
            logger.warning(f"bot event=INVEST_VIDEO_UPLOAD_FAILED video={video} seconds={round(time.monotonic() - started)} "
                           f"error={getattr(meta, 'last_media_error', None)}")
            return None
        own = db is None
        db = SessionLocal() if own else db
        try:
            value = json.dumps({"media_id": media_id, "file": _video_stamp(path), "uploaded_at": inbox.now().isoformat()})
            row = db.query(AppSetting).filter(AppSetting.key == _video_setting(video)).first()
            if row:
                row.value = value
            else:
                db.add(AppSetting(key=_video_setting(video), value=value))
            db.commit()
        finally:
            if own:
                db.close()
        logger.info(f"bot event=INVEST_VIDEO_UPLOADED video={video} seconds={round(time.monotonic() - started)}")
        return media_id
    finally:
        lock.release()


def _upload_in_background(path: str, video: str = "gu") -> None:
    if not _invest_upload_locks[video].locked():
        threading.Thread(target=upload_invest_video, args=(path, None, video), daemon=True,
                         name=f"invest-video-upload-{video}").start()


def _invest_video_id(db: Session, path: str, video: str = "gu") -> Optional[str]:
    """Meta's id for the video while the kept one is fresh and the file unchanged; else None, and an upload starts."""
    row = db.query(AppSetting).filter(AppSetting.key == _video_setting(video)).first()
    kept = json.loads(row.value) if row and row.value else {}
    age = (inbox.now() - datetime.fromisoformat(kept["uploaded_at"])) if kept.get("uploaded_at") else None
    if kept.get("media_id") and kept.get("file") == _video_stamp(path) and age is not None \
            and age < timedelta(days=INVEST_VIDEO_DAYS):
        if age >= timedelta(days=INVEST_VIDEO_RENEW_DAYS):
            _upload_in_background(path, video)  # renewed before Meta forgets it
        return kept["media_id"]
    _upload_in_background(path, video)
    return None


def _send_invest_video(db, conv, video: str = "gu") -> bool:
    """A breakdown video, recorded in the thread. False when it could not go (the text goes instead)."""
    from src.models.inbox import WhatsAppMessage

    path = _video_path(video)
    if not os.path.isfile(path) or os.path.getsize(path) > INVEST_VIDEO_MAX_BYTES:
        logger.warning(f"bot event=INVEST_VIDEO_MISSING video={video} path={path} "
                       f"size={os.path.getsize(path) if os.path.isfile(path) else None}")
        return False
    media_id = _invest_video_id(db, path, video)
    if not media_id:
        return False
    caption = _t(db, conv, "invest_video_caption")
    ok, provider_id, _s, error, _c = inbox.MetaWhatsAppService().send_media_message(
        conv.phone, "video", media_id, caption, None)
    if not ok:
        logger.warning(f"bot event=INVEST_VIDEO_NOT_SENT video={video} phone=...{conv.phone[-4:]} error={str(error)[:200]}")
        # A kept id Meta no longer has: uploaded afresh, in the background.
        db.query(AppSetting).filter(AppSetting.key == _video_setting(video)).delete()
        _upload_in_background(path, video)
        return False
    db.add(WhatsAppMessage(
        message_id=uuid.uuid4().hex, phone=conv.phone, direction="OUT", kind="video",
        body=f"[Video] {caption}",
        payload={"stored": path, "mime_type": "video/mp4", "filename": os.path.basename(path),
                 "size": os.path.getsize(path), "bot": "invest_video", "video": video},
        provider_message_id=provider_id, status="SENT", sent_by="bot", created_at=inbox.now(),
    ))
    conv.last_message_at = inbox.now()
    conv.bot_data = {**(conv.bot_data or {}), "invest_video_at": inbox.now().isoformat()}
    db.flush()
    return True


def _invest_breakdown(db, conv, said: str = "") -> bool:
    """The breakdown as a video for the leads that have one (invest_video_for). True when the video went."""
    from src.services import agent_controls
    video = invest_video_for(db, conv, said) if agent_controls.is_on(db, "invest_video") else None
    if not video:
        return False
    last = (conv.bot_data or {}).get("invest_video_at")
    if last and inbox.now() - datetime.fromisoformat(last) < INVEST_VIDEO_AGAIN:
        return True  # just sent: not again
    return _send_invest_video(db, conv, video)


def _ask_invest(db, conv, lang):
    """What the ₹3–5 lakh is for, then the question: the money stays theirs, in an e-wallet."""
    if not _invest_breakdown(db, conv):
        _say(db, conv, _t(db, conv, "invest_explained"))
    _say(db, conv, _t(db, conv, "ask_invest"), buttons=YES_NO("invest", lang))


def _ask_esaf_documents(db, conv, lang, record: bool = True):
    """
    Yes to ESAF: the documents ESAF needs and "Do you have them?" (the SBI flow's own
    question and buttons, so a yes sends the upload link and a no is reminded later),
    and the team is told to call about the Rs 2,100 registration (12 Nov 2026).
    """
    _move(conv, AWAIT_DOCS, esaf=True)
    _say(db, conv, _t(db, conv, "ask_docs", documents=document_list(lang, ESAF_DOCUMENTS)),
         buttons=YES_NO("docs", lang))
    if record:
        from src.services import handover
        handover.record(db, conv, "int_esaf", "bot", note="Wants to register as an ESAF banking agent")


def campaign_partner(db: Session, phone: str) -> str:
    """The bank the newest campaign this number was sent was written for: SBI when it names none."""
    try:
        found = latest_send(db, phone)
    except Exception:  # noqa: BLE001 — a lookup that fails leaves the lead SBI's, as before
        return bank_partners.SBI
    return bank_partners.of_template(found[1]) if found else bank_partners.SBI


def _note_partner(db, conv) -> None:
    """Remember which bank's campaign brought the lead (29 Dec 2026); SBI's chats carry nothing new."""
    partner = campaign_partner(db, conv.phone)
    if partner == bank_partners.SBI:
        return
    data = {**(conv.bot_data or {}), "partner": partner}
    if partner == bank_partners.ESAF:
        data["esaf"] = True
    conv.bot_data = data


def _ask_esaf_registration(db, conv, lang, level: str):
    """An ESAF lead with 10th or above: the ₹2,100 registration and the optional Micro ATM, then "OK?"."""
    _move(conv, ESAF_REGISTRATION, education=level)
    _say(db, conv, _t(db, conv, "esaf_registration"), buttons=YES_NO("esafreg", lang))


def _after_education(db, conv, lang, level: str) -> None:
    """What follows a usable education answer, by the lead's bank."""
    partner = partner_of(conv)
    if partner == bank_partners.ESAF:
        _ask_esaf_registration(db, conv, lang, level)
    elif partner == bank_partners.HDFC:
        # HDFC's journey asks no investment (29 Dec 2026): straight to its documents.
        _move(conv, AWAIT_DOCS, education=level)
        _say(db, conv, _t(db, conv, "ask_docs", documents=document_list(lang, documents_for(conv))),
             buttons=YES_NO("docs", lang))
        # The team hears of it as ESAF's do: a call about HDFC's CSP, then its documents.
        from src.services import handover
        handover.record(db, conv, "int_hdfc", "bot", note="HDFC campaign: answered education, documents asked")
    else:
        # One question now covers the investment and the franchise
        # (the user's choice, 2026-10-14).
        _move(conv, AWAIT_INVEST, education=level)
        _ask_invest(db, conv, lang)


def _start(db, conv, msg, flow: str, *, outbox_task_context=None):
    """A campaign button was tapped: start that flow, asking the language if not known."""
    # Tapping Interested again is asking to hear from us: off the do-not-message list.
    from src.services import opt_out
    if opt_out.is_out(db, conv.phone):
        opt_out.remove(db, conv.phone, "bot", "Tapped a campaign button")
    if flow == ONBOARD and conv.documents_submitted_at:
        _say(db, conv, _t(db, conv, "already_submitted"))
        return
    # Tapping a button again starts over, but what the person already told
    # us (their language, their webinar answer) is kept.
    kept = {k: v for k, v in (conv.bot_data or {}).items() if k in _KEPT_ON_RESTART}
    conv.bot_data = {**kept, "trigger": msg.body}
    _note_partner(db, conv)
    if flow == WEBINAR:
        # Decided once, when the button is tapped, so a reminder or the
        # question asked again later names the same day.
        tapped_at = inbox.aware(getattr(msg, "created_at", None)) or inbox.now()
        today = tapped_at.astimezone(IST).hour < GUIDANCE_TODAY_UNTIL
        conv.bot_data = {**conv.bot_data, "guidance_day": "today" if today else "tomorrow"}
    if _chosen_lang(db, conv):
        _begin(db, conv, flow, outbox_task_context=outbox_task_context,
               outbox_effect_key=("onboarding-initial-pin"
                                  if flow == ONBOARD and outbox_task_context is not None else None))
    else:
        _ask_language(db, conv, flow)


def _send_upload_link(db, conv):
    """Send the upload link, issuing a fresh one if there is none or it lapsed."""
    expires = inbox.aware(conv.upload_token_expires_at)
    if not conv.upload_token or not expires or expires <= inbox.now():
        conv.upload_token = secrets.token_urlsafe(24)
        conv.upload_token_expires_at = inbox.now() + timedelta(days=UPLOAD_LINK_DAYS)
    first = conv.bot_step != AWAIT_UPLOAD
    _move(conv, AWAIT_UPLOAD)
    sent = _say(db, conv, _t(db, conv, "send_link"),
                link={"text": _t(db, conv, "link_button"), "url": upload_url(conv)})
    if first and not conv.documents_submitted_at:
        # The sheet's "Documents pending" (owner DCs/Bot): follow up until they upload.
        # This message is its notification; a reminder follows in 2 days (2026-10-22).
        from src.services import followups, handover
        handover.record(db, conv, "int_docs_pending", "bot", note="Upload link sent", run_now=False)
        followups.mark_sent(db, conv, "docs_reminder", sent)


def _pin_failed(db, conv, reply: str):
    attempts = (conv.bot_data or {}).get("pin_attempts", 0) + 1
    if attempts >= MAX_PIN_ATTEMPTS:
        _move(conv, HANDOVER, pin_attempts=attempts)
        flag(conv, "Could not give a usable PIN code after three tries")
        _say(db, conv, _t(db, conv, "handover"))
    else:
        _move(conv, AWAIT_PIN, pin_attempts=attempts)
        _say(db, conv, reply)


def _on_pin(db, conv, msg):
    pin = pincode_coverage.extract_pincode(msg.body) if msg.kind == "text" else None
    if not pin:
        _pin_failed(db, conv, _t(db, conv, "bad_pin"))
        return

    result = pincode_coverage.check(db, pin)
    logger.info(f"onboarding_bot event=PIN_CHECKED pin={pin} result={result['status']} "
                f"km={result.get('distance_km')}")
    hdfc_area = partner_of(conv) == bank_partners.HDFC and pin.startswith(HDFC_PIN_PREFIXES)
    if result["status"] == "unknown" and not hdfc_area:
        _pin_failed(db, conv, _t(db, conv, "unknown_pin", pin=pin))
        return

    coverage = {k: result.get(k) for k in ("pincode", "nearest_pincode", "distance_km", "place")}
    coverage["served"] = result["status"] == "served"
    if partner_of(conv) == bank_partners.HDFC and pin.startswith(HDFC_PIN_PREFIXES):
        coverage["served"] = True
    # A real PIN outside our SBI branch area no longer ends the journey (the
    # user, 2026-10-23): they carry on, and are kept with the qualified leads as
    # "Not qualified for SBI branch code", for another proposal (BT, HDFC...).
    # A PIN that cannot be found anywhere is still asked for again, above.
    _move(conv, AWAIT_EDUCATION, coverage=coverage)
    _say(db, conv, _t(db, conv, "ask_education"), buttons=education_buttons(_lang(db, conv)))
    from src.services import dc_visit
    dc_visit.offer_at(db, conv, "after_pin")


def _only_a_pin(msg: WhatsAppMessage) -> Optional[str]:
    """A PIN when the message is nothing but one; "500000" mid-sentence may be an amount."""
    body = re.sub(r"[\s-]", "", msg.body or "")
    return body if msg.kind == "text" and re.fullmatch(r"[1-9]\d{5}", body) else None


# The message being answered, so that _fallback can tell a question from an
# unclear answer without every caller passing it along.
_CURRENT = contextvars.ContextVar("onboarding_bot_message", default=None)


def message_text(msg) -> Optional[str]:
    """What someone said: their text, or what their voice note was transcribed as."""
    if msg is None:
        return None
    if msg.kind == "text":
        return msg.body
    if msg.kind == "audio":
        return (msg.payload or {}).get("transcript")
    return None


def looks_like_question(text: Optional[str]) -> bool:
    """
    Whether a message asks something the bot cannot answer itself.

    A question mark, a question word in any of the bot's languages, or a
    message long enough to be more than a one-word reply. "ok", "thanks" and
    "hello" are none of these.
    """
    text = (text or "").strip()
    if not text:
        return False
    if "?" in text or "？" in text:
        return True
    words = re.findall(r"[\w'\u0900-\u0DFF]+", text.lower())
    if any(w in QUESTION_WORDS for w in words):
        return True
    return len(words) >= 8


def flag(conv, reason: str) -> None:
    """
    Mark the conversation for a person. Only ever cleared by someone pressing
    "Question resolved"; asked again, the latest question is what shows.
    """
    conv.needs_attention = True
    conv.attention_reason = (reason or "").strip()[:500] or None
    conv.attention_at = inbox.now()
    conv.attention_resolved_by = None
    conv.attention_resolved_at = None


def _resolve_faq_worker(conv, current, said: str):
    """Resolve approved FAQ IDs with the existing deterministic knowledge service."""
    from src.services import template_workers

    message_id = getattr(current, "message_id", None) or "fallback-context"
    task = template_workers.WorkerTask(
        parent_id=f"faq:{message_id}",
        parent_agent="faq_answer_bot",
        worker_type=template_workers.WorkerType.FAQ_RESOLUTION,
        input={"phone": conv.phone, "message_id": message_id,
               "bot_step": conv.bot_step, "text": said},
    )

    def resolve(data):
        if (data.phone != conv.phone or data.message_id != message_id
                or data.bot_step != conv.bot_step):
            raise ValueError("FAQ context changed before resolution")
        from src.services import eko_knowledge
        return {"phone": data.phone, "message_id": data.message_id,
                "faq_ids": eko_knowledge.match(data.text),
                "distrust": eko_knowledge.distrust(data.text)}

    return template_workers.execute(task, resolve).output


def _fallback(db, conv, body, gap=FALLBACK_GAP, kind_intro=False, **kw):
    """
    Answer a message the bot did not understand, if it has not just done so.

    Paced, and stopped after a few in a row, so that a person typing several
    lines gets one answer and an auto-reply cannot start an endless exchange.

    A question of their own, or a voice note, marks the conversation for a
    person and is thanked first, inside the pause and past the few-in-a-row
    limit (up to MAX_QUESTION_STREAK): a question deserves an answer. A run
    is forgotten after STREAK_RESET.
    """
    data = conv.bot_data or {}
    streak = data.get("fallback_streak", 0)
    last = data.get("fallback_at")
    current = _CURRENT.get()
    said = message_text(current)
    # A voice note the bot could not act on is always left for a person: a
    # machine transcript of a short note can be wrong, and only someone
    # listening can tell what was asked.
    voice = getattr(current, "voice", False) or getattr(current, "kind", None) == "audio"
    # A question Eko's confirmed FAQ answers is answered here and now; the
    # question it was asked at, if any, follows. Anything else, and any voice
    # note (a transcript can be wrong), is left for a person.
    faq_result = _resolve_faq_worker(conv, current, said) if said else None
    faq = faq_result.faq_ids if faq_result else []
    invest_video, rest = False, None
    # Fearing Eko is a fraud: always the answer about who Eko is, with the website.
    doubts = faq_result.distrust if faq_result else False
    from src.services import agent_controls
    if not agent_controls.is_on(db, "bot_faq"):
        # Turned off by the admin: no answer from the bot; the question goes to a person.
        faq, doubts = [], []
    if doubts and "real" not in faq:
        faq = ["real"] + list(faq)
    asked = looks_like_question(said) or voice or bool(faq)
    # The answer for the programme they chose (the owner, 31 Dec 2026): an ESAF or HDFC lead never
    # gets an SBI-only answer, and no answer breaking the word rules goes out. None: the next tier
    # (a learned answer, then the team) takes the question.
    from src.services import website_replies
    bank = partner_of(conv)
    answer = website_replies.bot_answer(faq, bank, _lang(db, conv), said,
                                        campaign=latest_campaign_name(db, conv.phone)) if faq else None
    if answer:
        if kind_intro:
            answer = f"{_t(db, conv, 'guidance_intro')} {answer}"
        if "investment" in faq and bank == bank_partners.SBI:
            # How much, then what the money is for: it stays theirs. A Gujarat
            # campaign's lead gets the video after the answer instead of the text.
            video = agent_controls_on_video(db) and invest_video_for(db, conv, said)
            if video and _video_ready(video):
                invest_video = True
            else:
                answer += "\n\n" + _t(db, conv, "invest_explained")
        # The run, with the FAQ entries it answered from (agent_telemetry).
        from src.services import agent_telemetry
        agent_telemetry.log(db, "bot_faq", "chat", conv.phone, answer, prompt=said, context=[
            agent_telemetry.chunk("faq", f"{eko_knowledge._BY_ID[i]['question']} → "
                                         f"{eko_knowledge.answer(i, _lang(db, conv), said)}", i) for i in faq
            if i in eko_knowledge._BY_ID] + ([agent_telemetry.chunk("trust_rule", "They doubt Eko is genuine")]
                                             if doubts else []))
        conv.bot_data = {**(conv.bot_data or {}), "faq_answered": (data.get("faq_answered") or []) + faq}
        data = conv.bot_data
        if doubts:
            # Answered, and a person calls them too: trust is won on a call, not by a bot.
            step = STEP_LABELS.get(conv.bot_step, conv.bot_step or "not started")
            near_end = " (the last step before their documents)" if conv.bot_step in (AWAIT_UPLOAD, AWAIT_DOCS) else ""
            # Recorded as "Trust concern": the team gets a ticket and an email two hours on,
            # an hour after the bot's reminder, unless the documents come in first
            # (the user, 2026-10-23).
            from src.services import dispositions as dz, handover
            from src.services import dc_visit
            if dc_visit.offer_at(db, conv, "trust"):
                data = conv.bot_data   # kept when the pacing below writes bot_data again
            if dz.normalise(conv.disposition) != "int_trust":
                handover.record(db, conv, "int_trust", "bot", run_now=False,
                                note=f"They worry Eko may be fake. At: {step}{near_end}. They wrote: "
                                     f"“{(said or '')[:200]}”. The bot sent who Eko is, the website and our "
                                     f"number to call.")
            if conv.bot_step == AWAIT_DOCS:
                # At the documents question the trust answer ends, as it does once the link is
                # out, with the upload line and its link (the user, 2026-10-22); they stay at the
                # question, so their Yes or No still counts.
                if not conv.upload_token or not inbox.aware(conv.upload_token_expires_at) or \
                        inbox.aware(conv.upload_token_expires_at) <= inbox.now():
                    conv.upload_token = secrets.token_urlsafe(24)
                    conv.upload_token_expires_at = inbox.now() + timedelta(days=UPLOAD_LINK_DAYS)
                body = _t(db, conv, "remind_upload")
                kw = {"link": {"text": _t(db, conv, "link_button"), "url": upload_url(conv)}}
        elif voice:
            # A transcript can be wrong: answered, and still left for a person to check.
            flag(conv, f"Voice note: {said} (answered from the FAQ: {', '.join(faq)})")
        else:
            # The bot answered it itself: a ticket solved by the bot, with its answer.
            from src.services import tickets
            tickets.answered_by_bot(db, conv, said, answer)
        if invest_video:
            # The answer, the video, then the question they were at: in that order.
            rest = None if body == _t(db, conv, "acknowledge") else body
            body = answer
        else:
            body = answer if body == _t(db, conv, "acknowledge") else f"{answer}\n\n{body}"
    elif asked:
        # Not in Eko's FAQ. Claude CLI may have answered the same question before (claude_answers,
        # 19 Nov 2026): then the bot sends that answer itself. Otherwise it goes to the team as a
        # ticket, and to Claude CLI, which answers within a few minutes if it can.
        from src.services import claude_answers
        learned = claude_answers.match(db, said) if said and not voice and claude_answers.on(db) else None
        # Only an answer learned for the same programme, and only if it keeps the word rules.
        reused = website_replies.learned_for(learned, bank, _lang(db, conv), said)
        if learned and (learned.get("programme") or bank_partners.SBI) != bank:
            learned = None   # another programme's answer: Claude is asked afresh, not added to it
        if reused:
            from src.services import learning_loop, tickets
            tickets.answered_by_bot(db, conv, said, reused, by=claude_answers.BY)
            learning_loop.note_use(db, learned["id"])
            claude_answers.remember_wording(db, learned["id"], said)
            body = reused if body == _t(db, conv, "acknowledge") else f"{reused}\n\n{body}"
        else:
            flag(conv, f"Voice note: {said}" if voice and said else ("Voice note" if voice else said))
            if said and not voice:
                claude_answers.ask(db, conv, said, _lang(db, conv), learned_id=learned["id"] if learned else None)
                data = conv.bot_data   # kept when the pacing below writes bot_data again
            ack = _t(db, conv, "question_ack")
            body = ack if body == _t(db, conv, "acknowledge") else f"{ack}\n\n{body}"
    if last and inbox.now() - datetime.fromisoformat(last) >= STREAK_RESET:
        streak = 0
    if streak >= (MAX_QUESTION_STREAK if asked else MAX_FALLBACK_STREAK):
        return
    if not asked and last and inbox.now() - datetime.fromisoformat(last) < gap:
        return
    conv.bot_data = {**data, "fallback_streak": streak + 1, "fallback_at": inbox.now().isoformat()}
    if not invest_video:
        _say(db, conv, body, **kw)
        return
    _say(db, conv, body)
    if not _invest_breakdown(db, conv, said):
        _say(db, conv, _t(db, conv, "invest_explained"))
    if rest:
        _say(db, conv, rest, **kw)


def _understood(conv):
    """The person said something the bot could act on; any pacing starts afresh."""
    data = conv.bot_data or {}
    if data.get("fallback_streak") or data.get("fallback_at"):
        conv.bot_data = {k: v for k, v in data.items() if k not in ("fallback_streak", "fallback_at")}


class _Spoken:
    """A voice note read as the text it was transcribed to, for the bot's purposes only."""

    voice = True

    def __init__(self, msg, text):
        self.message_id, self.direction, self.phone = msg.message_id, msg.direction, msg.phone
        self.kind, self.body, self.payload = "text", text, msg.payload


def handle(db: Session, conv: WhatsAppConversation, msg: WhatsAppMessage, *, outbox_task_context=None) -> None:
    """Answer one inbound message. Every message gets a fitting reply, paced."""
    if msg.direction != "IN":
        return
    # Blocked by the team (services/opt_out): the bot says nothing, raises nothing.
    from src.services import opt_out as _opt_out
    if _opt_out.is_blocked(db, conv.phone):
        return
    # A Kiosk-website lead we nudged: its Stop / Need help buttons and replies (services/website_nudges).
    from src.services import website_nudges
    if website_nudges.handle_reply(db, conv, msg, message_text(msg)):
        return
    # The number is shared with other teams, who talk to people of their
    # own. The bot speaks only to people an AutoGMap campaign reached, and
    # only their questions are marked for attention; every other
    # conversation is still shown in the inbox, and left to a person.
    if not (inbox.from_campaign(db, conv.phone) or inbox.being_sent(db, conv.phone)):
        _not_from_a_campaign(db, conv, msg)
        return
    if not (conv.bot_data or {}).get("campaign"):
        # Remembered, so the chat is never shown as an enquiry of their own (handover.bot_disposition).
        conv.bot_data = {**(conv.bot_data or {}), "campaign": True}
        if not conv.bot_step and "partner" not in (conv.bot_data or {}):
            # Their bank, from the campaign, so even the greeting names it (29 Dec 2026).
            _note_partner(db, conv)

    # A file that can carry malware (a .zip, a program...) is blocked, not
    # answered: the chat goes to a person with a ticket, so the team knows.
    blocked = inbox.unsafe_reason(msg.payload) if msg.kind in inbox.MEDIA_KINDS else None
    if blocked:
        name = (msg.payload or {}).get("filename") or "a file"
        flag(conv, f"Unsafe file blocked: {name} ({blocked}). Do not ask for it again; treat it as suspicious.")
        from src.services import tickets
        tickets.raise_or_update(db, conv)
        email_attention(db, conv)
        return

    # A photo or a PDF is usually a document, sent in the chat instead of on the upload
    # page: chat_documents reads and files it, and thanks them once everything is in.
    # The bot does not answer it with its next question (15 Nov 2026).
    if msg.kind in ("image", "document"):
        return

    # A voice note is answered as what it says, in the language it was said in.
    if msg.kind == "audio" and message_text(msg):
        spoken = (msg.payload or {}).get("language")
        if spoken in MESSAGES:
            conv.bot_data = {**(conv.bot_data or {}), "lang": spoken,
                             "lang_campaign": _campaign_lang(db, conv)}
        msg = _Spoken(msg, message_text(msg))
    elif msg.kind == "text" and conv.bot_step != CHOOSE_LANG and len(re.findall(r"[^\W\d_]+", msg.body or "")) >= 2:
        # A sentence is answered in the language it was written in, not the campaign's (19 Nov
        # 2026: "who are you?" got a Gujarati answer because the campaign was Gujarati). As with
        # a voice note, the chat carries on in that language.
        from src.services import reply_language
        found = reply_language.of_text(msg.body, _lang(db, conv))
        if found and found[0] in MESSAGES and found[0] != _lang(db, conv):
            conv.bot_data = {**(conv.bot_data or {}), "lang": found[0],
                             "lang_campaign": _campaign_lang(db, conv)}

    _note_script(conv, msg)
    # Asked not to be messaged (DPDP): on the list, told so once, nothing more.
    # Even with the bot paused: it is their right, not a conversation.
    from src.services import opt_out
    said = message_text(msg)
    if opt_out.says_stop(said):
        if not opt_out.is_out(db, conv.phone):
            opt_out.record(db, conv.phone, opt_out.SAID_STOP, "bot", reason=f"They wrote: “{said[:120]}”")
            _say(db, conv, _t(db, conv, "opted_out"))
        return
    if opt_out.says_start(said) and opt_out.is_out(db, conv.phone):
        opt_out.remove(db, conv.phone, "bot", "They wrote START")
        _say(db, conv, _t(db, conv, "opted_in"))
        return
    flagged_before = inbox.aware(conv.attention_at) if conv.needs_attention else None
    token = _CURRENT.set(msg)
    try:
        cfg = get_settings(db)
        if conv.bot_paused or not cfg["enabled"]:
            # Nobody automatic will answer, so a question or a voice note is
            # left for a person.
            voice = getattr(msg, "voice", False) or msg.kind == "audio"
            if voice or looks_like_question(message_text(msg)):
                flag(conv, message_text(msg) or "Voice note")
                # And Claude drafts an answer for the person who takes it (1 Jan 2027): until
                # now a paused chat's question never reached Claude. A draft only, never sent.
                from src.services import claude_answers
                claude_answers.ask_if_question(db, conv, message_text(msg), _lang(db, conv),
                                               voice=voice, source="bot_paused")
        else:
            from src.services import dc_visit
            if msg.kind == "text" and _last_out_was_dc_offer(db, conv) and dc_visit.answer(db, conv, said):
                pass      # a yes to the District Coordinator's visit: Biswajit Sir arranges it
            else:
                _handle(db, conv, msg, cfg, outbox_task_context=outbox_task_context)
    finally:
        _CURRENT.reset(token)
    # Newly left for a person (or for a new reason): a ticket, and an email to the admin.
    if conv.needs_attention and inbox.aware(conv.attention_at) != flagged_before:
        from src.services import tickets
        tickets.raise_or_update(db, conv)
        email_attention(db, conv)


def _not_from_a_campaign(db: Session, conv: WhatsAppConversation, msg) -> None:
    """
    A chat no DISHA campaign brought: the number is shared, so the bot says nothing and does not
    mark it (other teams' chats are theirs). But one already left with DISHA's team (marked
    before, while it was a campaign's) that asks a typed question gets a Claude draft for the
    team too (1 Jan 2027), with its ticket, and no message to them. Claude is told the
    programme is not known.
    """
    if msg.direction != "IN" or msg.kind != "text" or not conv.needs_attention:
        return
    said = message_text(msg)
    if not looks_like_question(said):
        return
    from src.services import claude_answers, reply_language, tickets
    flag(conv, said)
    tickets.raise_or_update(db, conv)
    # Their language from their own words: no campaign to take it from.
    found = reply_language.of_text(said, "en")
    lang = ("hinglish" if found[1] else found[0]) if found else "en"
    claude_answers.ask_if_question(db, conv, said, lang if lang in claude_answers.LANGS else "en",
                                   source="not_campaign", programme=claude_answers.UNKNOWN)


def _last_out_was_dc_offer(db, conv) -> bool:
    """Whether our latest message was the District Coordinator visit offer (dc_visit)."""
    from src.models.inbox import WhatsAppMessage
    if not (conv.bot_data or {}).get("dc_offer"):
        return False
    from src.services import nudge_messages
    offers = set(nudge_messages.TEXT["dc_visit"].values())
    # Among our last three: the bot's own answer may follow the offer (a trust worry).
    recent = (db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == conv.phone, WhatsAppMessage.direction == "OUT")
              .order_by(WhatsAppMessage.created_at.desc()).limit(3).all())
    return any((isinstance(m.payload, dict) and m.payload.get("bot") == "dc_visit") or (m.body or "") in offers
               for m in recent)


def _answers_the_step(conv, msg) -> bool:
    """Whether the message answers the question the bot is waiting on (a No to "can you invest?" is one)."""
    step = conv.bot_step
    if _only_a_pin(msg):
        return True
    if step == CHOOSE_LANG:
        return _language_answer(msg) is not None
    if step == AWAIT_PIN:
        return msg.kind == "text" and pincode_coverage.extract_pincode(msg.body) is not None
    if step in (AWAIT_EDUCATION, NOT_ELIGIBLE):
        return _education_answer(msg, _esaf_rules(conv)) is not None
    prefix = {AWAIT_FRANCHISE: "franchise", AWAIT_INVEST: "invest", AWAIT_DOCS: "docs", AWAIT_UPLOAD: "docs",
              ESAF_REGISTRATION: "esafreg"}.get(step)
    return bool(prefix) and _answer(msg, prefix) is not None


def _classify_reply_worker(db, conv, msg, said: str):
    """Evaluate existing disposition rules without mutating state or sending."""
    from src.services import template_workers

    task = template_workers.WorkerTask(
        parent_id=f"inbound:{msg.message_id}",
        parent_agent="reply_reader",
        worker_type=template_workers.WorkerType.REPLY_DISPOSITION,
        input={"phone": conv.phone, "message_id": msg.message_id,
               "bot_step": conv.bot_step, "text": said},
    )

    def classify(data):
        if data.phone != conv.phone or data.message_id != msg.message_id or data.bot_step != conv.bot_step:
            raise ValueError("reply classification context changed before execution")
        from src.services import inbox, learning_loop, reply_dispositions
        learned = learning_loop.learned_reading(db, data.text)
        if learned:
            when = (reply_dispositions.call_time(data.text, inbox.now())
                    if learned in ("busy_at_time", "int_callback")
                    else reply_dispositions.follow_up_date(data.text, inbox.now())
                    if learned.startswith("hold_") else None)
            hit = learned, when
            readings = []
        else:
            hit = reply_dispositions.detect(data.text)
            readings = reply_dispositions.ambiguous(data.text) if hit else []
        return {"phone": data.phone, "message_id": data.message_id, "found": bool(hit),
                "disposition": hit[0] if hit else None, "scheduled_at": hit[1] if hit else None,
                "learned": bool(learned), "ambiguous": readings}

    return template_workers.execute(task, classify).output


def _reply_disposition(db, conv, msg) -> bool:
    """
    A reply that says where they stand ("abhi busy hoon, 5 baje call karna",
    "galti se apply ho gaya", "wrong number") is recorded as its disposition by
    the bot, by fixed rules (reply_dispositions.py; the user's sheet,
    2026-10-23), and the disposition's message is the reply. Not for an answer
    to the bot's question, a question of their own (the FAQ and the team take
    those), or a voice note, whose transcript can be wrong. True if recorded.
    """
    from src.services import agent_controls
    if not agent_controls.is_on(db, "bot_reply_disposition"):
        return False
    if msg.kind != "text" or getattr(msg, "voice", False) or _answers_the_step(conv, msg):
        return False
    said = (msg.body or "").strip()
    # A question goes to the FAQ and the team; a statement that happens to name an FAQ
    # subject ("meri cibil kharab hai") still says where they stand (the golden set, 2026-10-26).
    if (not said or "?" in said or eko_knowledge.distrust(said)
            or (eko_knowledge.asks(said) and eko_knowledge.match(said))):
        return False
    # One typed logical worker evaluates accepted and built-in deterministic rules
    # (a rule the admin accepted from the team's corrections comes first: learning_loop).
    classified = _classify_reply_worker(db, conv, msg, said)
    if not classified.found:
        return False
    from src.services import reply_dispositions
    learned = classified.learned
    key, when = classified.disposition, classified.scheduled_at
    from src.services import agent_telemetry, dispositions as dz, handover, nudge_messages, reply_language
    _understood(conv)
    guards = [
        {"name": "Not an answer to the bot's own question", "passed": True, "detail": f"Step {conv.bot_step or 'none'}"},
        {"name": "Not a question of theirs (left for the FAQ)", "passed": True, "detail": "No “?”, not asking an FAQ"},
        {"name": "Not a voice note (a transcript can be wrong)", "passed": True, "detail": "Typed text"},
    ]
    # Read two ways ("busy hoon, not interested"): the bot does not guess. A person
    # clarifies, with a ticket; they hear their message reached the team (2026-10-26).
    readings = classified.ambiguous
    if readings:
        labels = " or ".join(dz.label(k) for k in readings)
        flag(conv, f"Clarify: “{said[:200]}” could mean {labels}. Record the right disposition.")
        _say(db, conv, _t(db, conv, "acknowledge"))
        agent_telemetry.log(db, "bot_reply_disposition", "chat", conv.phone, "clarify", prompt=said, context=[
            agent_telemetry.chunk("rule", reply_dispositions.matched_phrase(said, k) or "", k) for k in readings],
            evaluation={"checks": guards + [{"name": "One meaning only", "passed": False,
                                             "detail": f"Could be {labels}: left for a person"}],
                        "ambiguous": readings})
        logger.info(f"onboarding_bot event=REPLY_AMBIGUOUS phone=...{conv.phone[-4:]} readings={readings}")
        return True
    sure = 0.95 if learned else reply_dispositions.confidence(said, key)
    logger.info(f"onboarding_bot event=REPLY_DISPOSITION phone=...{conv.phone[-4:]} key={key}")
    before = db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == conv.phone,
                                              WhatsAppMessage.direction == "OUT").count()
    handover.record(db, conv, key, "bot", note=f"They wrote: “{said[:200]}”", at=when)
    phrase = (said.strip().lower() if learned else reply_dispositions.matched_phrase(said, key)) or ""
    # Which accepted rule read it, for "used N times since" on the learning timeline.
    from src.services import learning_loop
    rule_id = learning_loop.learned_rule(db, said) if learned else None
    agent_telemetry.log(db, "bot_reply_disposition", "chat", conv.phone, key, prompt=said, context=[
        agent_telemetry.chunk("rule", phrase, key, score=sure),
        *([agent_telemetry.chunk("when", when.isoformat())] if when else [])], evaluation={
            "checks": guards + [{"name": "Confidence", "passed": sure >= reply_dispositions.CONFIDENT,
                                 "detail": f"{round(sure * 100)}% · read from “{phrase}”"
                                           + ("" if sure >= reply_dispositions.CONFIDENT else ": a single common word, worth a look")}],
            "confidence": sure, "learning": [rule_id] if rule_id else []})
    db.flush()
    sent = db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == conv.phone,
                                            WhatsAppMessage.direction == "OUT").count() > before
    if not sent and not dz.sub(key).closes:
        # Nothing goes out now (a check-back on a date): they still hear that it is noted.
        lang, latin = reply_language.last_reply(db, conv)
        _say(db, conv, nudge_messages.text("callback_confirm", nudge_messages.variant_for(lang, latin)))
    return True


def _harness_took(db, conv, msg) -> bool:
    """
    The harness first (services/harness, 1 Jan 2027): abuse, a legal threat or a money-loss complaint
    (the platform's), or one of Eko's own escalation keywords, hands the chat to a person with the bot
    paused and the handover message; a question in Eko's own harness FAQ gets its answer. Anything else
    goes on to the bot as before.
    """
    from src.services import harness
    said = message_text(msg) if msg.kind == "text" else ""
    if not (said or "").strip():
        return False
    act = harness.inbound(db, said)
    if not act:
        return False
    if act["action"] == "escalate":
        flag(conv, act["reason"])
        conv.bot_paused = True
        _say(db, conv, harness.handover_message(db))
        return True
    _say(db, conv, act["answer"])
    return True


def _handle(db: Session, conv: WhatsAppConversation, msg, cfg: dict, *, outbox_task_context=None) -> None:
    # A reaction is not a message to answer.
    if msg.kind == "reaction":
        return
    if _harness_took(db, conv, msg):
        return

    tapped = (msg.payload or {}).get("id") if msg.kind == "interactive" else None
    if (msg.kind == "button" and is_trigger(msg.body, cfg["triggers"])) or tapped == START_INTERESTED:
        _understood(conv)
        _start(db, conv, msg, ONBOARD, outbox_task_context=outbox_task_context)
        return
    if (msg.kind == "button" and campaign_buttons.is_webinar(msg.body)) or tapped == START_WEBINAR:
        _understood(conv)
        _start(db, conv, msg, WEBINAR)
        return
    if msg.kind == "button" and campaign_buttons.is_dc_meet(msg.body):
        _understood(conv)
        _start(db, conv, msg, DC_MEET)
        return

    # Their own bot answered the campaign, not a person: the bot greets them.
    if _auto_reply(db, conv, msg):
        return

    # "Cannot afford it" at any step gets ESAF Small Finance Bank's offer (21 Nov 2026).
    if _afford_reply(db, conv, msg):
        return

    if _reply_disposition(db, conv, msg):
        return

    step = conv.bot_step

    if step == CHOOSE_LANG:
        code = _language_answer(msg)
        if code:
            _understood(conv)
            conv.bot_data = {**(conv.bot_data or {}), "lang": code,
                             "lang_campaign": _campaign_lang(db, conv)}
            _begin(db, conv, (conv.bot_data or {}).get("next") or ONBOARD)
        else:
            _ask_language_again(db, conv)
        return

    # The day for the District Coordinator's visit: their answer goes to Biswajit Sir.
    if step == AWAIT_DC_DAY:
        said = message_text(msg) if msg.kind == "text" or getattr(msg, "voice", False) else ""
        if said and not looks_like_question(said):
            from src.services import dc_meet
            _understood(conv)
            dc_meet.got_day(db, conv, said)
            return
        # A question first: answered as in personal guidance; the day is asked again after.
        _move(conv, GUIDANCE_QA)
        _guidance_reply(db, conv, msg)
        _move(conv, AWAIT_DC_DAY)
        return
    if step == DC_BOOKED:
        _move(conv, GUIDANCE_QA)
        _guidance_reply(db, conv, msg)
        _move(conv, DC_BOOKED)
        return

    # Personal guidance (and anyone still at the old availability questions):
    # their questions answered, until they want to start.
    if step in (GUIDANCE_QA, AWAIT_WEBINAR, AWAIT_AVAILABILITY):
        if step != GUIDANCE_QA:
            _move(conv, GUIDANCE_QA)
        _guidance_reply(db, conv, msg)
        return

    # A PIN code is checked whenever one is sent, not only when asked for:
    # someone told "not in your area" may well try another. Mid-question
    # only a message that is nothing but a PIN counts, so "yes, 500000"
    # is not read as one; once the upload link is out, the PIN is settled.
    if step not in (AWAIT_UPLOAD, SUBMITTED):
        pin = (_only_a_pin(msg) if step in (AWAIT_EDUCATION, AWAIT_FRANCHISE, AWAIT_INVEST,
                                             AWAIT_DOCS, AWAIT_WEBINAR)
               else pincode_coverage.extract_pincode(msg.body) if msg.kind == "text" else None)
        if pin:
            _understood(conv)
            _on_pin(db, conv, msg)
            return

    lang = _lang(db, conv)

    if step == AWAIT_PIN:
        # _on_pin counts the failed attempts and hands over after a few. A
        # question ("what is a PIN code?") is not a failed attempt: it is
        # thanked, left for a person, and the PIN asked for again.
        if msg.kind == "text" and looks_like_question(msg.body):
            _fallback(db, conv, _t(db, conv, "bad_pin"))
        elif msg.kind == "text":
            _on_pin(db, conv, msg)
        else:
            _fallback(db, conv, _t(db, conv, "bad_pin"))

    elif step == AWAIT_EDUCATION:
        esaf = _esaf_rules(conv)
        level = _education_answer(msg, esaf)
        if level == "other" and partner_of(conv) == bank_partners.HDFC:
            # HDFC's education rule is not confirmed yet (29 Dec 2026): recorded, and they carry on.
            _understood(conv)
            _after_education(db, conv, lang, level)
        elif level == "other":
            _understood(conv)
            _move(conv, NOT_ELIGIBLE, education=level)
            _say(db, conv, _t(db, conv, "esaf_not_eligible" if esaf else "not_eligible"))
        elif level and (conv.bot_data or {}).get("esaf_pending"):
            # They already said they cannot afford SBI's kiosk: ESAF straight away.
            _understood(conv)
            _move(conv, AWAIT_EDUCATION, education=level)
            _offer_esaf(db, conv, lang, "Said they cannot invest, before the education question")
        elif level:
            _understood(conv)
            _after_education(db, conv, lang, level)
        else:
            _fallback(db, conv, _t(db, conv, "ask_education"), buttons=education_buttons(lang, esaf))

    elif step == AWAIT_FRANCHISE:
        # No longer asked on its own; kept for anyone left at this step
        # before the two questions became one. Either answer goes on.
        answer = _answer(msg, "franchise")
        if answer is not None:
            _understood(conv)
            _move(conv, AWAIT_INVEST, franchise=answer)
            _ask_invest(db, conv, lang)
        else:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n" + _t(db, conv, "ask_franchise"),
                      buttons=YES_NO("franchise", lang))

    elif step == AWAIT_INVEST:
        answer = _answer(msg, "invest")
        if answer is True:
            _understood(conv)
            _move(conv, AWAIT_DOCS, can_invest=True)
            _say(db, conv, _t(db, conv, "ask_docs", documents=document_list(lang, documents_for(conv))), buttons=YES_NO("docs", lang))
        elif answer is False:
            _understood(conv)
            # ESAF's banking agent needs no big investment: offered at once (11 Nov 2026).
            _offer_esaf(db, conv, lang, "Said they cannot invest ₹3–5 lakh")
        else:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n" + _t(db, conv, "ask_invest"),
                      buttons=YES_NO("invest", lang))

    elif step in (AWAIT_DOCS, AWAIT_UPLOAD):
        # At AWAIT_UPLOAD a second "Yes" means the link was lost; send it again.
        answer = _answer(msg, "docs")
        if answer is True:
            _understood(conv)
            _send_upload_link(db, conv)
        elif answer is False and step == AWAIT_DOCS:
            _understood(conv)
            _move(conv, AWAIT_DOCS, has_documents=False)
            _say(db, conv, _t(db, conv, "docs_later"))
            from src.services import dc_visit
            dc_visit.offer_at(db, conv, "docs_not_ready")
        elif step == AWAIT_DOCS:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n"
                      + _t(db, conv, "ask_docs", documents=document_list(lang, documents_for(conv))), buttons=YES_NO("docs", lang))
        else:
            _fallback(db, conv, _t(db, conv, "remind_upload"),
                      link={"text": _t(db, conv, "link_button"), "url": upload_url(conv)})

    elif step == SUBMITTED:
        _fallback(db, conv, _t(db, conv, "already_submitted"))

    elif step == NOT_SERVED:
        # Told earlier that we are not near them: writing again, they now carry on
        # with the education question like anyone else (2026-10-23).
        _move(conv, AWAIT_EDUCATION)
        _say(db, conv, _t(db, conv, "ask_education"), buttons=education_buttons(_lang(db, conv), _esaf_rules(conv)))

    elif step == NOT_ELIGIBLE:
        # Someone who tapped "Other" by mistake, or wrote "10" and then
        # their real level, can still answer again: a 12th/Diploma or a
        # degree carries on to the next question.
        esaf = _esaf_rules(conv)
        level = _education_answer(msg, esaf)
        if level and level != "other" and (conv.bot_data or {}).get("esaf_pending"):
            _understood(conv)
            _move(conv, AWAIT_EDUCATION, education=level)
            _offer_esaf(db, conv, lang, "Said they cannot invest, before the education question")
        elif level and level != "other":
            _understood(conv)
            _after_education(db, conv, lang, level)
        else:
            _fallback(db, conv, _t(db, conv, "esaf_not_eligible" if esaf else "not_eligible"))

    elif step == ESAF_REGISTRATION:
        answer = _answer(msg, "esafreg")
        if answer is True:
            _understood(conv)
            _move(conv, ESAF_REGISTRATION, registration_ok=True)
            _ask_esaf_documents(db, conv, lang)
        elif answer is False:
            _understood(conv)
            # Still ESAF's lead (their documents and journey stay ESAF's); the team may call.
            _move(conv, ESAF_DECLINED, registration_ok=False)
            _say(db, conv, _t(db, conv, "esaf_no"))
        else:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n" + _t(db, conv, "esaf_registration"),
                      buttons=YES_NO("esafreg", lang))

    elif step == ESAF_OFFERED:
        answer = _answer(msg, "esaf")
        if answer is True:
            _understood(conv)
            _move(conv, ESAF_DETAILS)
            _say(db, conv, _t(db, conv, "esaf_details"), buttons=YES_NO("esafgo", lang))
        elif answer is False:
            _understood(conv)
            _move(conv, ESAF_DECLINED, esaf=False)
            _say(db, conv, _t(db, conv, "esaf_no"))
        else:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n" + _t(db, conv, "esaf_offer"),
                      buttons=YES_NO("esaf", lang))

    elif step == ESAF_DETAILS:
        answer = _answer(msg, "esafgo")
        if answer is True:
            _understood(conv)
            _ask_esaf_documents(db, conv, lang)
        elif answer is False:
            _understood(conv)
            _move(conv, ESAF_DECLINED, esaf=False)
            _say(db, conv, _t(db, conv, "esaf_no"))
        else:
            _fallback(db, conv, _t(db, conv, "remind_choice") + "\n\n" + _t(db, conv, "esaf_details"),
                      buttons=YES_NO("esafgo", lang))

    elif step == ESAF_INTERESTED:
        # Said yes to ESAF before the documents question existed (11-12 Nov 2026): their next
        # message gets it, so they are not left with nothing to do.
        _ask_esaf_documents(db, conv, lang, record=False)

    elif step in (NOT_INVESTING, HANDOVER, WEBINAR_CONFIRMED, WEBINAR_AVAILABILITY, ESAF_DECLINED):
        _fallback(db, conv, _t(db, conv, "acknowledge"))

    else:
        # Never started: someone writing to the number of their own accord,
        # or answering a campaign with a button other than the two above.
        if msg.kind == "button":
            _fallback(db, conv, _t(db, conv, "acknowledge"))
        else:
            webinar = campaign_buttons.webinar_title(lang)
            _fallback(db, conv, _t(db, conv, "greeting", webinar=webinar), gap=GREETING_GAP,
                      buttons=[{"id": START_INTERESTED, "title": campaign_buttons.INTERESTED},
                               {"id": START_WEBINAR, "title": webinar}])


# Steps where the bot is waiting for an answer; someone who goes quiet at one
# of these is nudged (see nudges.py).
NUDGE_STEPS = (CHOOSE_LANG, AWAIT_PIN, AWAIT_EDUCATION, AWAIT_FRANCHISE, AWAIT_INVEST,
               AWAIT_DOCS, AWAIT_UPLOAD, ESAF_REGISTRATION)


def pending_question(db: Session, conv: WhatsAppConversation):
    """
    What the bot is waiting for an answer to: (text, send options), or None.

    The question as it was asked, with its buttons, so a reminder takes the
    person straight back to where they left off.
    """
    step, lang = conv.bot_step, _lang(db, conv)
    if step == CHOOSE_LANG:
        options = language_options(_campaign_lang(db, conv))
        lines = []
        for code in options:
            line = bot_messages.text(code, "language_prompt")
            if line not in lines:
                lines.append(line)
        return "\n".join(lines), {"buttons": [{"id": f"lang:{c}", "title": LANGUAGE_NAMES[c]} for c in options]}
    if step == AWAIT_PIN:
        return _t(db, conv, "bad_pin"), {}
    if step == AWAIT_EDUCATION:
        return _t(db, conv, "ask_education"), {"buttons": education_buttons(lang, _esaf_rules(conv))}
    if step == ESAF_REGISTRATION:
        return _t(db, conv, "esaf_registration"), {"buttons": YES_NO("esafreg", lang)}
    if step == AWAIT_FRANCHISE:
        return _t(db, conv, "ask_franchise"), {"buttons": YES_NO("franchise", lang)}
    if step == AWAIT_INVEST:
        return _t(db, conv, "ask_invest"), {"buttons": YES_NO("invest", lang)}
    if step == AWAIT_DOCS:
        return _t(db, conv, "ask_docs", documents=document_list(lang, documents_for(conv))), {"buttons": YES_NO("docs", lang)}
    if step == AWAIT_UPLOAD and conv.upload_token:
        return _t(db, conv, "remind_upload"), {"link": {"text": _t(db, conv, "link_button"), "url": upload_url(conv)}}
    if step in (GUIDANCE_QA, AWAIT_WEBINAR, AWAIT_AVAILABILITY):
        return _t(db, conv, "guidance_open"), {"buttons": _interested_button()}
    return None


def documents_submitted(db: Session, conv: WhatsAppConversation) -> WhatsAppMessage:
    """The upload page was submitted: thank the person in the chat."""
    from src.services import followups

    conv.documents_submitted_at = inbox.now()
    _move(conv, SUBMITTED)
    if is_esaf(conv):
        # ESAF's banking agent: the team takes the Rs 2,100 registration and arranges Aceware's visit.
        from src.services import handover
        handover.record(db, conv, "int_esaf", "bot", note="ESAF documents submitted")
    else:
        # AutoGMap's part is done: the lead goes to Eko Acquisition (Physical visit required).
        followups.hand_over(db, conv, "bot")
    # A ticket for the team too (18 Nov 2026): documents to check and a call to make, kept
    # open until someone presses "Question resolved".
    from src.services import tickets
    programme = {bank_partners.ESAF: "ESAF", bank_partners.HDFC: "HDFC"}.get(partner_of(conv), "SBI")
    flag(conv, f"Documents uploaded ({programme}). Check them, then follow the next step in the documents email.")
    tickets.raise_or_update(db, conv)
    return _say(db, conv, _t(db, conv, "thanks"))


def transcribe_voice(db: Session, conv: WhatsAppConversation, msg: WhatsAppMessage) -> None:
    """
    Write a voice note out as text, once, into its payload.

    Done for every voice note, whoever sent it, so the inbox can show what
    was said; the bot then answers campaign people from the text. A failure
    is recorded rather than raised: the note is still there to listen to.
    """
    payload = dict(msg.payload or {})
    if msg.kind != "audio" or payload.get("transcript") or payload.get("transcript_error"):
        return
    try:
        if not payload.get("stored"):
            inbox.fetch_media(msg)
            payload = dict(msg.payload or {})
        path = payload.get("stored")
        if not path:
            raise RuntimeError(payload.get("fetch_error") or "the voice note could not be downloaded")
        from src.services import transcribe

        heard = transcribe.transcribe(path, fallback_language=_lang(db, conv))
        payload.update(transcript=heard["text"] or None, language=heard["language"],
                       language_probability=heard["probability"])
        if not heard["text"]:
            payload["transcript_error"] = "Nothing could be made out"
    except Exception as exc:
        logger.exception(f"onboarding_bot event=TRANSCRIBE_FAILED message_id={msg.message_id}")
        payload["transcript_error"] = str(exc)[:300]
    msg.payload = payload
    db.commit()


# One email per conversation in this long, unless the reason changes: someone
# sending three questions in a row is one email, not three.
ATTENTION_EMAIL_GAP = timedelta(minutes=10)


def email_attention(db: Session, conv: WhatsAppConversation) -> bool:
    """Email the admin that the bot left this conversation for a person, with its summary."""
    from src.services import auth_service, chat_summary, notifier

    data = conv.bot_data or {}
    last = data.get("attention_emailed") or {}
    if (last.get("reason") == conv.attention_reason and last.get("at")
            and inbox.now() - datetime.fromisoformat(last["at"]) < ATTENTION_EMAIL_GAP):
        return False
    try:
        summary = chat_summary.summarise(db, conv)
        base = (os.environ.get("APP_PUBLIC_URL") or os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
        sent = notifier.notify_attention(auth_service.BOOTSTRAP_ADMIN, summary, chat_summary.as_text(summary),
                                         f"{base}/#inbox/{conv.phone.lstrip('+')}" if base else "the Inbox in AutoGMap")
    except Exception:
        logger.exception(f"onboarding_bot event=ATTENTION_EMAIL_FAILED phone={conv.phone}")
        return False
    if sent:
        conv.bot_data = {**(conv.bot_data or {}),
                         "attention_emailed": {"reason": conv.attention_reason, "at": inbox.now().isoformat()}}
        db.commit()
    logger.info(f"onboarding_bot event=ATTENTION_EMAIL sent={sent} phone={conv.phone}")
    return sent


def process_inbound_message(
    db: Session,
    message_id: str,
    *,
    expected_phone: Optional[str] = None,
    outbox_task_context=None,
) -> bool:
    """Answer one stored inbound message in the caller's session (services/inbound_tasks)."""
    msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == message_id).first()
    if msg is None:
        raise ValueError("inbound message is missing")
    if expected_phone is not None and msg.phone != expected_phone:
        raise ValueError("inbound message phone association is invalid")
    conv = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == msg.phone).first()
    if conv is None:
        raise ValueError("inbound conversation is missing")
    transcribe_voice(db, conv, msg)
    handle(db, conv, msg, outbox_task_context=outbox_task_context)
    db.commit()
    return True


def run(message_ids: list) -> None:
    """
    Answer newly recorded inbound messages. The webhook now hands them to
    services/inbound_tasks instead; this stays for callers that run it directly.

    In its own session, because the request's is closed by then, and outside
    the request because each answer is a call to Meta: a slow one must not
    delay the 200 Meta waits for, or it redelivers the event.
    """
    from src.database import SessionLocal

    db = SessionLocal()
    try:
        for message_id in message_ids:
            msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == message_id).first()
            if msg is None:
                continue
            try:
                process_inbound_message(db, message_id, expected_phone=msg.phone)
            except Exception:
                db.rollback()
                logger.exception(f"onboarding_bot event=HANDLE_FAILED message_id={message_id}")
    finally:
        db.close()
