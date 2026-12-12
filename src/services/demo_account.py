"""
The demo account (12 Dec 2026): one sign-in for showing DISHA to clients.

As confirmed with the person who asked: the demo account sees the app exactly as
everyone does, with the real data, and works like an operator. Two things differ:
  - its campaigns reach one number only, DEMO_NUMBER, and nobody else (checked
    when one is made and again before each message is sent; routers/whatsapp,
    services/whatsapp_service), and it cannot approve, resume or stop anyone
    else's campaign;
  - its Applications page shows the campaign messages delivered and the leads
    estimated from them (DEMO_LEAD_RATE), labelled Estimated.

The number is kept in the server's .env (DEMO_NUMBER), not in the code. Without
it a demo account cannot send a campaign.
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
    """
    Campaign messages WhatsApp reported delivered (a read message was delivered too),
    test campaigns left out as Campaign Insights leaves them out.
    """
    from sqlalchemy import or_

    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient

    return (db.query(WhatsAppCampaignRecipient)
            .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == WhatsAppCampaignRecipient.campaign_id)
            .filter(or_(WhatsAppCampaignRecipient.delivered_at.isnot(None),
                        WhatsAppCampaignRecipient.read_at.isnot(None)),
                    WhatsAppCampaign.total_contacts >= TEST_CAMPAIGN_MAX)
            .count())


def summary(db: Session) -> dict:
    """What the demo account's Applications page shows."""
    sent = messages_sent(db)
    return {"messages_sent": sent, "estimated_leads": estimated_leads(sent)}
