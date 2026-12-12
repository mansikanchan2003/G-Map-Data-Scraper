"""
Keeping the WhatsApp number safe (12 Dec 2026).

The number is shared with TARA, EPS nudges and the Customer Support agent
(services/number_usage). If Meta lowers its quality to RED, restricts it, or
it runs into its daily limit, every one of them stops, not just campaigns.
So before every batch of a campaign the sender asks check():

- Meta rates the number RED, or it is FLAGGED or RESTRICTED: pause.
- A send in the last hour came back with one of Meta's spam or policy blocks
  (131048 spam rate limit, 368 temporarily blocked, 131031 account locked):
  pause.
- The people messaged first by the business in the last 24 hours have reached
  90% of the number's daily limit tier: pause until the window rolls on.
- YELLOW: keep sending, but slowly.

A paused campaign is stopped the way the admin's kill switch stops one: its
log says why, and Resume picks up the rest. When Meta cannot be read the
guard says so and lets the campaign go on as before: a monitoring hiccup must
not stop the sending it is there to protect.

Meta's rating is read at most every CHECK_MINUTES and kept in app_settings,
so the page and every campaign worker share one reading.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.models.app_setting import AppSetting
from src.models.whatsapp import NumberActivity, WhatsAppCampaignRecipient

logger = logging.getLogger("gmap_scraper.number_health")

KEY = "number_health"
CHECK_MINUTES = 15
# Stop this far short of the daily limit: the other apps on the number send too.
LIMIT_SHARE = float(os.environ.get("NUMBER_GUARD_LIMIT_SHARE", "0.9"))
NORMAL_DELAY = 0.05
SLOW_DELAY = float(os.environ.get("NUMBER_GUARD_SLOW_SECONDS", "2.0"))
# Meta's answers that mean "stop sending marketing now".
STOP_CODES = {"131048": "Meta's spam rate limit (131048)",
              "368": "Meta blocked the number for a while for a policy breach (368)",
              "131031": "Meta locked the account (131031)"}
STOP_CODE_WINDOW = timedelta(hours=1)

TIER_LIMITS = {"TIER_50": 50, "TIER_250": 250, "TIER_1K": 1000, "TIER_2K": 2000,
               "TIER_10K": 10000, "TIER_100K": 100000, "TIER_UNLIMITED": None}
QUALITY_LABELS = {"GREEN": "High", "YELLOW": "Medium", "RED": "Low"}
BAD_STATUS = {"FLAGGED", "RESTRICTED", "BANNED", "DISCONNECTED"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(at: Optional[datetime]) -> Optional[datetime]:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _enabled() -> bool:
    return os.environ.get("NUMBER_GUARD", "on").lower() not in ("off", "false", "0")


def _load(db: Session) -> Optional[dict]:
    row = db.get(AppSetting, KEY)
    try:
        return json.loads(row.value) if row and row.value else None
    except ValueError:
        return None


def _save(db: Session, reading: dict) -> None:
    row = db.get(AppSetting, KEY)
    value = json.dumps(reading)
    if row is None:
        db.add(AppSetting(key=KEY, value=value))
    else:
        row.value = value
    db.commit()


def reading(db: Session, refresh: bool = False, meta=None) -> dict:
    """Meta's latest rating of the number, read again when older than CHECK_MINUTES (or asked to)."""
    kept = _load(db)
    if kept and not refresh:
        try:
            age = _now() - datetime.fromisoformat(kept["checked_at"])
            if age < timedelta(minutes=CHECK_MINUTES):
                return kept
        except (KeyError, ValueError):
            pass
    if meta is None:
        from src.services.meta_whatsapp_service import MetaWhatsAppService
        meta = MetaWhatsAppService()
    answer = meta.number_status()
    fresh = {"checked_at": _now().isoformat(), "last_event": (kept or {}).get("last_event")}
    if answer.get("status") == "success":
        fresh.update({k: answer.get(k) for k in ("quality_rating", "messaging_limit_tier",
                                                 "number_status", "name_status")})
        fresh["read_ok"] = True
    else:
        # Keep the last good figures, say they could not be read now.
        fresh.update({k: (kept or {}).get(k) for k in ("quality_rating", "messaging_limit_tier",
                                                       "number_status", "name_status")})
        fresh["read_ok"] = False
        fresh["error"] = str(answer.get("error") or "Meta did not answer")[:300]
        logger.warning(f"number_health event=READ_FAILED error={fresh['error'][:120]}")
    try:
        _save(db, fresh)
    except Exception:
        db.rollback()
    return fresh


def started_last_24h(db: Session) -> Dict[str, int]:
    """
    People the number messaged first in the last 24 hours, the count Meta's
    daily limit is about: ours (campaign sends, one per person) and the other
    apps' business-started messages seen in Meta's delivery updates.
    """
    since = _now() - timedelta(hours=24)
    ours = (db.query(func.count(func.distinct(WhatsAppCampaignRecipient.phone)))
            .filter(WhatsAppCampaignRecipient.sent_at >= since).scalar() or 0)
    ours_ids = db.query(WhatsAppCampaignRecipient.provider_message_id).filter(
        WhatsAppCampaignRecipient.sent_at >= since, WhatsAppCampaignRecipient.provider_message_id.isnot(None))
    others = (db.query(func.count(NumberActivity.message_id))
              .filter(NumberActivity.first_seen_at >= since,
                      NumberActivity.origin.in_(("business_initiated", "marketing", "utility", "authentication")),
                      ~NumberActivity.message_id.in_(ours_ids.scalar_subquery()))
              .scalar() or 0)
    return {"ours": int(ours), "others": int(others), "total": int(ours) + int(others)}


def _recent_block(db: Session) -> Optional[str]:
    since = _now() - STOP_CODE_WINDOW
    code = (db.query(WhatsAppCampaignRecipient.failure_code)
            .filter(WhatsAppCampaignRecipient.failed_at >= since,
                    WhatsAppCampaignRecipient.failure_code.in_(list(STOP_CODES)))
            .order_by(WhatsAppCampaignRecipient.failed_at.desc()).first())
    return STOP_CODES[code[0]] if code else None


def check(db: Session, refresh: bool = False, meta=None) -> dict:
    """
    Whether a campaign may send its next batch:
    {"go": bool, "delay": seconds between messages, "level": ok|slow|stop|unknown,
     "reason": plain words, plus the figures the page shows}.
    """
    r = reading(db, refresh=refresh, meta=meta)
    used = started_last_24h(db)
    tier = r.get("messaging_limit_tier")
    limit = TIER_LIMITS.get(tier) if tier else None
    quality = (r.get("quality_rating") or "").upper() or None
    status = (r.get("number_status") or "").upper() or None
    out = {
        "enabled": _enabled(),
        "quality": quality,
        "quality_label": QUALITY_LABELS.get(quality or "", "Not known"),
        "tier": tier,
        "daily_limit": limit,
        "stop_at": int(limit * LIMIT_SHARE) if limit else None,
        "used_24h": used,
        "number_status": status,
        "checked_at": r.get("checked_at"),
        "read_ok": bool(r.get("read_ok")),
        "read_error": r.get("error"),
        "last_event": r.get("last_event"),
    }

    reasons = []
    if quality == "RED":
        reasons.append("Meta rates the number's quality Low (red). Sending more marketing now could get it "
                       "restricted for every app on it. Campaigns wait until it is Medium or High again.")
    if status in BAD_STATUS:
        reasons.append(f"Meta reports the number as {status.lower()}. Campaigns wait until that clears.")
    block = _recent_block(db)
    if block:
        reasons.append(f"A message in the last hour was refused with {block}. Campaigns wait an hour.")
    if limit and used["total"] >= int(limit * LIMIT_SHARE):
        reasons.append(f"{used['total']} people were messaged first in the last 24 hours, against a daily limit "
                       f"of {limit} ({tier}). Campaigns wait so the number never hits it; the count drops as the "
                       f"24 hours roll on.")

    if not out["enabled"]:
        out.update(go=True, delay=NORMAL_DELAY, level="off",
                   reason="The number guard is turned off (NUMBER_GUARD=off).")
    elif reasons:
        out.update(go=False, delay=NORMAL_DELAY, level="stop", reason=" ".join(reasons))
    elif quality == "YELLOW":
        out.update(go=True, delay=SLOW_DELAY, level="slow",
                   reason=f"Meta rates the quality Medium (yellow): campaigns send one message every "
                          f"{SLOW_DELAY:g} seconds until it is High again.")
    elif not r.get("read_ok") and not quality:
        out.update(go=True, delay=NORMAL_DELAY, level="unknown",
                   reason="Meta's rating of the number could not be read; campaigns send as before.")
    else:
        out.update(go=True, delay=NORMAL_DELAY, level="ok", reason="The number is in good standing.")
    return out


def on_webhook(db: Session, value: dict) -> None:
    """
    Meta's phone_number_quality_update (FLAGGED, UNFLAGGED, DOWNGRADE,
    UPGRADE): note it, with the limit it names, and make the next check read
    Meta again rather than trust a reading from before the change.
    """
    try:
        kept = _load(db) or {}
        kept["last_event"] = {"event": str(value.get("event") or "")[:30],
                              "current_limit": str(value.get("current_limit") or "")[:30] or None,
                              "at": _now().isoformat()}
        if value.get("current_limit"):
            kept["messaging_limit_tier"] = str(value["current_limit"])[:30]
        kept["checked_at"] = "2000-01-01T00:00:00+00:00"
        _save(db, kept)
        logger.warning(f"number_health event=META_UPDATE kind={kept['last_event']['event']}")
    except Exception:
        db.rollback()
