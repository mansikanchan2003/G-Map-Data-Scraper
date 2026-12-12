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
# closed to the demo account until it is put here.

_CHAT = r"/api/v1/inbox/conversations/(?P<digits>\d+)"
_ALLOWED_GETS = [re.compile(p) for p in (
    r"/api/v1/demo/summary",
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


def is_demo_campaign(campaign) -> bool:
    return bool(getattr(campaign, "locked_to_phone", None))
