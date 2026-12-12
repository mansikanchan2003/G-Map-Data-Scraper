"""
The demo account (12 Dec 2026): one sign-in for showing DISHA to clients.

Signed in as a user with the role "demo", the app shows only the demo setup:
  - a dashboard with the messages sent and an *estimated* leads number worked
    out from them (DEMO_LEAD_RATE, about 3%), never presented as a result;
  - campaigns that can reach one number only, DEMO_NUMBER, and nobody else;
  - that number's chat in the Inbox, so the replies, the bot's qualification
    and the handover can be shown live.

Everything else is refused on the server, not only hidden on the page: the
account sees no businesses, no other campaign, no other chat. Other accounts
and the real data are untouched; a demo campaign has one recipient, so the
insights already leave it out as a test (campaign_insights.TEST_CAMPAIGN_MAX).

The number is kept in the server's .env (DEMO_NUMBER), not in the code. Without
it a demo account can look but cannot send.
"""
import os
import re
from typing import Optional

from sqlalchemy.orm import Session

DEMO_ROLE = "demo"

# A rule of thumb for WhatsApp outreach to small businesses (2-5%); not measured
# from DISHA's own data, which is why the page always calls it "Estimated".
DEFAULT_LEAD_RATE = 0.03


def demo_number() -> Optional[str]:
    """The one number a demo campaign may reach, as campaigns store it (+91...), or None."""
    from src.services.whatsapp_normalizer import WhatsAppNormalizer

    # Spaces and dashes as people type them ("+91 87006 57226") are fine here.
    raw = re.sub(r"[\s\-()]", "", os.environ.get("DEMO_NUMBER") or "")
    if not raw:
        return None
    canonical, error = WhatsAppNormalizer.normalize_phone(raw)
    return None if error else canonical


def _digits(phone: Optional[str]) -> str:
    return re.sub(r"\D", "", phone or "")


def same_number(a: Optional[str], b: Optional[str]) -> bool:
    """Two spellings of one Indian mobile number (+91 98..., 9198..., 98...)."""
    da, db_ = _digits(a), _digits(b)
    return bool(da) and bool(db_) and da[-10:] == db_[-10:] and len(da) >= 10 and len(db_) >= 10


def lead_rate() -> float:
    try:
        rate = float(os.environ.get("DEMO_LEAD_RATE") or DEFAULT_LEAD_RATE)
    except ValueError:
        return DEFAULT_LEAD_RATE
    return rate if 0 < rate < 1 else DEFAULT_LEAD_RATE


def estimated_leads(messages_sent: int, rate: Optional[float] = None) -> int:
    """Leads to expect from this many messages: 50,000 at 3% is 1,500."""
    return int(round(max(0, messages_sent or 0) * (lead_rate() if rate is None else rate)))


# Campaigns to fewer people than this are the team's tests, left out of the count;
# the same line Campaign Insights draws (campaign_insights.TEST_CAMPAIGN_MAX, pinned
# by a test). A demo campaign has one recipient, so it never counts either.
TEST_CAMPAIGN_MAX = 10


def messages_sent(db: Session) -> int:
    """Campaign messages Meta accepted, counted as Campaign Insights counts them."""
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient

    return (db.query(WhatsAppCampaignRecipient)
            .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == WhatsAppCampaignRecipient.campaign_id)
            .filter(WhatsAppCampaignRecipient.sent_at.isnot(None),
                    WhatsAppCampaign.total_contacts >= TEST_CAMPAIGN_MAX)
            .count())


def summary(db: Session) -> dict:
    sent = messages_sent(db)
    rate = lead_rate()
    number = demo_number()
    return {
        "messages_sent": sent,
        "estimated_leads": estimated_leads(sent, rate),
        "lead_rate": rate,
        "label": "Estimated",
        "basis": (f"About {rate:.0%} of messages sent: a common rule of thumb for WhatsApp outreach to "
                  "small businesses (2-5%), not a measured result."),
        "demo_number": number,
        "can_send": bool(number),
    }


# --- What the demo account may call ---------------------------------------------------
#
# A list of what is allowed, not of what is refused: a route added later stays
# closed to the demo account until it is put here. As asked (12 Dec 2026): the
# dashboard's real scraping figures, Business Data (people's details masked on
# the way out, mask below), the one-number campaigns and the demo number's chat.

_CHAT = r"/api/v1/inbox/conversations/(?P<digits>\d+)"
_ALLOWED_GETS = [re.compile(p) for p in (
    r"/api/v1/demo/summary",
    r"/api/v1/stats",
    r"/api/v1/discovery/status",
    r"/api/v1/businesses(/[^/]+)?",
    r"/api/v1/whatsapp/accounts",
    r"/api/v1/whatsapp/templates",
    r"/api/v1/whatsapp/templates/[^/]+",
    r"/api/v1/whatsapp/campaigns",
    r"/api/v1/whatsapp/campaigns/[^/]+",
    r"/api/v1/whatsapp/campaigns/[^/]+/(recipients|logs)",
    r"/api/v1/inbox/conversations",
    r"/api/v1/inbox/summary",
    r"/api/v1/inbox/attention-alerts",
    r"/api/v1/inbox/dispositions",
    r"/api/v1/inbox/bot-settings",
    _CHAT + r"(/(summary|activity|journey))?",
)]
_ALLOWED_POSTS = [re.compile(p) for p in (
    r"/api/v1/whatsapp/campaigns",
    # Its own demo campaigns only (routers/whatsapp refuses any other).
    r"/api/v1/whatsapp/campaigns/[^/]+/cancel",
    r"/api/v1/whatsapp/contacts/validate",
    r"/api/v1/inbox/demo/reset",
    _CHAT + r"/(messages|read|bot|handover|disposition|attention|claude-draft/send|claude-draft/discard)",
)]


def may_request(method: str, path: str) -> bool:
    """Whether a demo account may make this request at all."""
    method = method.upper()
    if method in ("GET", "HEAD", "OPTIONS"):
        rules = _ALLOWED_GETS
    elif method == "POST":
        rules = _ALLOWED_POSTS
    else:
        return False
    for rule in rules:
        m = rule.fullmatch(path)
        if m:
            # A chat route only for the demo number's own chat.
            digits = m.groupdict().get("digits")
            return digits is None or same_number(digits, demo_number())
    return False


# --- People's details, masked on the way out -------------------------------------------
#
# The demo is shown to clients, so the names, numbers and emails of real people
# (applicants, shop owners' mobiles, coordinators, the team) never reach the
# demo account's screen. Shop names stay: they are public on Google Maps.

# Answers left as they are: the account's own, the demo's, and the demo number's chat.
_UNMASKED = re.compile(
    r"/api/v1/(auth/.*|demo/.*|inbox/demo/.*|inbox/conversations(/.*)?|inbox/attention-alerts|inbox/summary"
    r"|whatsapp/campaigns(/.*)?)")

_PHONE_KEYS = {"phone", "phones", "mobile", "mobile_number", "phone_number", "whatsapp", "whatsapp_number",
               "msisdn", "contact", "contact_number", "alt_phone", "digits"}
_PERSON_KEYS = {"full_name", "profile_name", "applicant_name", "contact_name", "owner_name", "person_name",
                "customer_name", "father_name", "dc_name", "csp_name", "agent_name", "sender_name"}
# Free text written by or about a person: hidden whole.
_TEXT_KEYS = {"last_message", "transcript", "note", "notes", "disposition_note", "attention_reason", "bot_answer",
              "question", "said", "message_body", "reply_text", "review_note", "rejection_reason"}
# Links to someone's documents or recordings.
_LINK_KEYS = {"drive_url", "drive_folder_url", "upload_url", "document_url", "recording_url", "audio_url"}
# A business record: its "name" is the shop's, public on Google Maps.
_BUSINESS_MARKS = {"business_id", "place_id", "google_place_id"}

_MOBILE = re.compile(r"(?<![\w+])(\+?91[\s-]?)?([6-9]\d{4}[\s-]?\d{5})(?!\w)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
HIDDEN = "Hidden in the demo"


def mask_phone(value) -> str:
    d = re.sub(r"\D", "", str(value or ""))
    if len(d) < 6:
        return "•" * len(d)
    return f"+91 ••••• •••{d[-2:]}"


def mask_name(value) -> str:
    words = str(value or "").split()
    return " ".join(w[0] + "***" for w in words) if words else ""


def mask_text(value: str) -> str:
    """Numbers and emails inside any text."""
    value = _MOBILE.sub(lambda m: mask_phone(m.group(0)), value)
    return _EMAIL.sub(lambda m: m.group(0)[0] + "***@" + m.group(0).split("@", 1)[1], value)


def _is_phone_key(key: str) -> bool:
    k = key.lower()
    return k in _PHONE_KEYS or k.endswith("_phone") or k.endswith("_mobile")


def mask(value, key: str = "", parent: Optional[dict] = None, shops: bool = False):
    """
    A JSON value with people's details masked; see the sets above. With `shops`
    (Business Data, where every record is a shop) a record's "name" is kept.
    """
    k = (key or "").lower()
    if isinstance(value, dict):
        return {kk: mask(v, kk, value, shops) for kk, v in value.items()}
    if isinstance(value, list):
        return [mask(v, key, parent, shops) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if _is_phone_key(k):
        return mask_phone(value)
    if k in _LINK_KEYS or k in _TEXT_KEYS:
        return HIDDEN if value != "" else value
    if k in _PERSON_KEYS:
        return mask_name(value)
    if k == "name" and not shops and parent is not None and not (_BUSINESS_MARKS & set(parent)) \
            and any(_is_phone_key(pk) for pk in parent):
        # A person's record (an applicant, a coordinator), not a shop's.
        return mask_name(value)
    if k == "body" and parent is not None and "comment_id" in parent:
        return HIDDEN
    if isinstance(value, str):
        return mask_text(value)
    return value


def should_mask(path: str) -> bool:
    return not _UNMASKED.fullmatch(path)


def shop_records(path: str) -> bool:
    """Business Data: every record is a shop, its name public on Google Maps."""
    return re.fullmatch(r"/api/v1/businesses(/.*)?", path) is not None


def is_demo_campaign(campaign) -> bool:
    return bool(getattr(campaign, "locked_to_phone", None))
