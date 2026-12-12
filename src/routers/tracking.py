"""
Click tracking for WhatsApp campaign links.

WhatsApp reports message delivery, never clicks on a link written in the
message body. A URL that is identical for every recipient also cannot say who
opened it. So each recipient is sent their own short link into this router,
which records the visit and forwards to the real destination.

Only requests that actually arrive here are recorded; nothing is inferred.
"""
import hashlib
import logging
import os
import uuid
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.whatsapp import WhatsAppCampaignRecipient, WhatsAppLinkClick
from src.services.click_filter import automated_reason

router = APIRouter(tags=["Link Tracking"])
logger = logging.getLogger("gmap_scraper.link_tracking")

# Where an unknown or expired token goes, so a stale link is never a dead end.
FALLBACK_URL = os.environ.get(
    "CAMPAIGN_LINK_FALLBACK_URL", "https://kiosk.eko.in/signup?utm_source=DISHA"
)


def _hash_ip(request: Request) -> str:
    """
    Hash the caller's address rather than storing it.

    Enough to recognise repeated hits from the same source, without keeping a
    visitor's IP in the database.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (
        request.client.host if request.client else ""
    )
    if not ip:
        return ""
    salt = os.environ.get("CAMPAIGN_LINK_HASH_SALT", "gmap-campaign")
    return hashlib.sha256(f"{salt}:{ip}".encode("utf-8")).hexdigest()


def _is_safe_target(url: str) -> bool:
    """Only ever redirect to an absolute http(s) URL."""
    try:
        parsed = urlparse(url)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def _with_campaign_source(url: str, campaign_name: str = "") -> str:
    """
    Tag the destination so analytics can say the visit came from WhatsApp.

    The parameters go into the query, never the fragment: everything after
    "#" stays in the browser and is not sent to the destination's server, so
    a utm written there would be invisible to analytics and would also break
    the anchor it was appended to.

    A source or medium the configured URL already sets is left alone — a
    target that names its own source means it on purpose. The campaign is
    the exception: the target URL is shared by every campaign, so a
    utm_campaign written into it would give them all the same fixed name and
    the form could never tell them apart (2026-12-12). The campaign's own
    name replaces it; with no campaign known the URL's value stays.
    """
    parts = urlsplit(url)
    existing = dict(parse_qsl(parts.query, keep_blank_values=True))

    defaults = {
        # The kiosk site stores utm_source against the signup, so this is the
        # source the lead is recorded under.
        "utm_source": os.environ.get("CAMPAIGN_UTM_SOURCE", "DISHA"),
        "utm_medium": os.environ.get("CAMPAIGN_UTM_MEDIUM", "whatsapp"),
    }
    for key, value in defaults.items():
        if value and key not in existing:
            existing[key] = value
    # The campaign's own name, so two campaigns to the same page stay apart.
    if campaign_name:
        existing["utm_campaign"] = campaign_name

    # quote_via leaves the fragment untouched, which is what carries #apply-now.
    return urlunsplit((
        parts.scheme, parts.netloc, parts.path,
        urlencode(existing), parts.fragment,
    ))


@router.get("/r/{token}")
def follow_campaign_link(token: str, request: Request, db: Session = Depends(get_db)):
    """
    Records a genuine click, then forwards to the campaign's destination.

    The redirect is issued even when recording fails: a tracking problem must
    never stop someone reaching the page they tapped.
    """
    recipient = (
        db.query(WhatsAppCampaignRecipient)
        .filter(WhatsAppCampaignRecipient.tracking_token == token)
        .first()
    )

    target = os.environ.get("CAMPAIGN_LINK_TARGET_URL") or FALLBACK_URL
    if not _is_safe_target(target):
        target = FALLBACK_URL

    if not recipient:
        # An unknown token still belongs to someone who tapped a campaign
        # button: a deleted recipient, an old link, or the template's own
        # "{{1}}" opened by hand. Sending them to a bare home page loses both
        # the page they were promised and the fact that they came from
        # WhatsApp. Only the campaign name is unknown, so only that is left
        # out.
        logger.warning(f"link_tracking event=UNKNOWN_TOKEN token={token[:8]}...")
        return RedirectResponse(_with_campaign_source(target), status_code=302)

    campaign = recipient.campaign
    # A template made from a messages sheet names its own destination (by
    # default the home page's #apply-now); every other template uses the
    # configured one, as before.
    template = campaign.template if campaign else None
    own = ((template.generation or {}).get("link_target")
           if template is not None and template.origin in ("sheet", "agent") else None)
    if own and _is_safe_target(own):
        target = own
    target = _with_campaign_source(target, campaign.name if campaign else "")

    user_agent = (request.headers.get("user-agent") or "")[:500]
    # Recorded either way, but a preview fetcher or a script is never counted
    # as the recipient tapping the link.
    automated = automated_reason(user_agent, request.method)

    try:
        db.add(WhatsAppLinkClick(
            click_id=uuid.uuid4().hex,
            campaign_id=recipient.campaign_id,
            recipient_id=recipient.recipient_id,
            target_url=target,
            ip_hash=_hash_ip(request),
            user_agent=user_agent,
            automated_reason=automated,
        ))
        db.commit()
        logger.info(
            f"link_tracking event={'AUTOMATED_HIT' if automated else 'LINK_CLICKED'} "
            f"campaign_id={recipient.campaign_id} recipient_id={recipient.recipient_id}"
            + (f" reason={automated}" if automated else "")
        )
    except Exception:
        db.rollback()
        logger.exception("link_tracking event=CLICK_RECORD_FAILED")

    return RedirectResponse(target, status_code=302)
