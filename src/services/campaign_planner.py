"""
Campaign Planner (24 Dec 2026): what to send next, with the evidence. It only proposes.

From what DISHA already holds:
- the businesses found but never messaged (valid, contactable, for CSP, not a
  partner, not opted out), by state, district and category;
- how past campaigns did there: replies and documents per district and per
  category, blended with the overall rate so a handful of sends cannot dominate;
- our SBI branches in each district (a lead near one can be served);
- the number guard: what is left of today's sending before it stops (90% of
  Meta's daily limit), so no plan asks for more than the number can take;
- the hours past campaigns got replies in, once there are enough sends to say.

Each proposal says district + category, when, how many messages and why. A
person creates the campaign (and picks an approved template) on the Campaigns
tab; this agent never creates a campaign and never submits a template to Meta.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from src.models.business import CONTACTABLE, FOR_CSP, NOT_PARTNER, Business
from src.models.inbox import WhatsAppConversation
from src.models.sbi_branch import SbiBranch
from src.models.whatsapp import WhatsAppCampaignRecipient

DEFAULT_CAPACITY = 250          # when Meta's tier is not known: the lowest tier new numbers get
PLAN_SHARE = 0.8                # a campaign takes at most 80% of what is left, leaving room for replies
MIN_POOL = 20                   # fewer businesses than this left is not worth a campaign
BLEND = 20                      # sends' worth of the overall rate mixed into each place's rate
MIN_SENDS_FOR_HOURS = 30
DEFAULT_WINDOW = (10, 12)


def _last10(phone: Optional[str]) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def _norm(s: Optional[str]) -> str:
    return (s or "").strip().lower()


def capacity(db: Session) -> dict:
    """What the number guard leaves for a campaign today."""
    from src.services import number_health
    try:
        g = number_health.check(db)
    except Exception:
        g = {"go": True, "level": "unknown", "stop_at": None, "used_24h": {"total": 0}}
    used = int((g.get("used_24h") or {}).get("total") or 0)
    stop_at = g.get("stop_at")
    known = stop_at is not None
    left = max(0, (stop_at if known else DEFAULT_CAPACITY) - used)
    if not g.get("go", True):
        left = 0
    return {"level": g.get("level") or "unknown", "go": bool(g.get("go", True)), "stop_at": stop_at,
            "daily_limit": g.get("daily_limit"), "used_24h": used, "left_today": left,
            "per_campaign": int(left * PLAN_SHARE) if left else int((stop_at or DEFAULT_CAPACITY) * PLAN_SHARE),
            "tier_known": known, "reason": g.get("reason")}


def _pool(db: Session) -> Counter:
    from src.services import opt_out
    messaged = {_last10(p) for (p,) in db.query(WhatsAppCampaignRecipient.phone)}
    stopped = {_last10(p) for p in opt_out.phones(db)}
    pool, seen = Counter(), set()
    rows = (db.query(Business.phone, Business.state, Business.district, Business.category)
            .filter(Business.is_valid.is_(True), CONTACTABLE, NOT_PARTNER, FOR_CSP, Business.phone.isnot(None)))
    for phone, state, district, category in rows:
        d = _last10(phone)
        if len(d) != 10 or d[0] not in "6789" or d in messaged or d in stopped or d in seen:
            continue
        seen.add(d)
        if not district:
            continue
        pool[(state or "Unknown", district, category or "Other")] += 1
    return pool


def _history(db: Session):
    """Sends, replies and leads per district and per category, and replies by hour sent (IST)."""
    from src.services.agent_desk import IST, aware
    convs = {_last10(p): (bool(li), bool(ds)) for p, li, ds in db.query(
        WhatsAppConversation.phone, WhatsAppConversation.last_inbound_at, WhatsAppConversation.documents_submitted_at)}
    by_d, by_c = defaultdict(lambda: [0, 0, 0]), defaultdict(lambda: [0, 0, 0])
    hours = defaultdict(lambda: [0, 0])
    total = [0, 0, 0]
    rows = (db.query(WhatsAppCampaignRecipient.phone, WhatsAppCampaignRecipient.sent_at, Business.district,
                     Business.category)
            .outerjoin(Business, Business.business_id == WhatsAppCampaignRecipient.business_id)
            .filter(WhatsAppCampaignRecipient.sent_at.isnot(None)))
    for phone, sent_at, district, category in rows:
        replied, lead = convs.get(_last10(phone), (False, False))
        for book, key in ((by_d, _norm(district)), (by_c, _norm(category))):
            if key:
                book[key][0] += 1
                book[key][1] += replied
                book[key][2] += lead
        total[0] += 1
        total[1] += replied
        total[2] += lead
        h = aware(sent_at).astimezone(IST).hour
        hours[h][0] += 1
        hours[h][1] += replied
    return by_d, by_c, hours, total


def _window(hours, total_sent: int):
    """The best two-hour window by reply rate, with the evidence, or the default."""
    if total_sent < MIN_SENDS_FOR_HOURS:
        return DEFAULT_WINDOW, f"Default 10:00–12:00 IST: fewer than {MIN_SENDS_FOR_HOURS} sends to judge hours by"
    best, best_rate = None, -1.0
    for h in range(9, 19):
        sent = hours[h][0] + hours[h + 1][0]
        if sent < 10:
            continue
        rate = (hours[h][1] + hours[h + 1][1]) / sent
        if rate > best_rate:
            best, best_rate = h, rate
    if best is None:
        return DEFAULT_WINDOW, "Default 10:00–12:00 IST: no two-hour window has 10 sends yet"
    return (best, best + 2), f"{best:02d}:00–{best + 2:02d}:00 IST got the most replies ({round(best_rate * 100)}%)"


def build(db: Session, at: datetime, limit: int = 3) -> dict:
    """{"proposals", "capacity", "evidence"}: the worker's output."""
    from src.services.agent_desk import IST, aware
    at = aware(at)
    cap = capacity(db)
    pool = _pool(db)
    by_d, by_c, hours, total = _history(db)
    base = (total[1] / total[0]) if total[0] else 0.05
    lead_base = (total[2] / total[0]) if total[0] else 0.005
    branches = Counter(_norm(d) for (d,) in db.query(SbiBranch.district) if d)
    (h1, h2), window_why = _window(hours, total[0])

    def blended(book, key, idx, prior):
        s = book.get(key, [0, 0, 0])
        return (s[idx] + BLEND * prior) / (s[0] + BLEND), s

    scored = []
    for (state, district, category), left in pool.items():
        if left < MIN_POOL:
            continue
        d_rate, d_stats = blended(by_d, _norm(district), 1, base)
        c_rate, c_stats = blended(by_c, _norm(category), 1, base)
        rate = (d_rate + c_rate) / 2
        lead_rate = (blended(by_d, _norm(district), 2, lead_base)[0] + blended(by_c, _norm(category), 2, lead_base)[0]) / 2
        n_branch = branches.get(_norm(district), 0)
        msgs = min(left, cap["per_campaign"]) if cap["per_campaign"] else 0
        value = rate * msgs * (1.25 if n_branch else 1.0) * (1.1 if d_stats[0] == 0 else 1.0)
        scored.append({"state": state, "district": district, "category": category, "left": left,
                       "rate": rate, "lead_rate": lead_rate, "branches": n_branch, "messages": msgs,
                       "d_stats": d_stats, "c_stats": c_stats, "value": value})
    scored.sort(key=lambda s: (-s["value"], -s["left"]))

    proposals, used_pairs = [], set()
    day0 = at.astimezone(IST).date()
    first_day = day0 if at.astimezone(IST).hour < h1 - 1 and cap["left_today"] else day0 + timedelta(days=1)
    for s in scored:
        if len(proposals) >= limit:
            break
        if (s["district"], s["category"]) in used_pairs:
            continue
        used_pairs.add((s["district"], s["category"]))
        day = first_day + timedelta(days=len(proposals))
        evidence = [
            f"{s['left']:,} {s['category']} businesses in {s['district']} found but never messaged",
            (f"{s['district']}: {s['d_stats'][0]} sent before, {s['d_stats'][1]} replied, {s['d_stats'][2]} sent documents"
             if s["d_stats"][0] else f"{s['district']} has never been messaged: new ground, and it teaches us"),
            (f"{s['category']}: {s['c_stats'][0]} sent, {s['c_stats'][1]} replied, {s['c_stats'][2]} sent documents"
             if s["c_stats"][0] else f"{s['category']} has never been messaged"),
            (f"{s['branches']} SBI branch{'es' if s['branches'] != 1 else ''} of ours in {s['district']}"
             if s["branches"] else f"No SBI branch of ours in {s['district']}: leads there may not be servable"),
            (f"Number guard: {cap['left_today']} of today's sends left (stops at {cap['stop_at']})"
             if cap["tier_known"] else f"Number guard: Meta's tier not read, planned on {DEFAULT_CAPACITY} a day"),
            window_why,
        ]
        expected = round(s["messages"] * s["rate"])
        pid = re.sub(r"[^a-z0-9]+", "-", f"{s['state']}-{s['district']}-{s['category']}".lower()).strip("-")[:64]
        proposals.append({
            "id": pid, "rank": len(proposals) + 1, "state": s["state"], "district": s["district"],
            "category": s["category"], "messages": s["messages"], "left": s["left"],
            "when": f"{day.isoformat()} {h1:02d}:00–{h2:02d}:00 IST", "send_date": day.isoformat(),
            "expected_replies": expected, "expected_leads": round(s["messages"] * s["lead_rate"], 1),
            "reply_rate": round(s["rate"], 3), "branches": s["branches"], "evidence": evidence,
            "wait": not cap["go"],
            "summary": f"{s['category']} in {s['district']} ({s['state']}): {s['messages']} messages, "
                       f"~{expected} replies expected",
        })
    unmessaged_by_state = Counter()
    for (state, _, _), n in pool.items():
        unmessaged_by_state[state] += n
    return {"proposals": proposals, "capacity": cap,
            "evidence": {"sent_before": total[0], "replied_before": total[1], "documents_before": total[2],
                         "overall_reply_rate": round(base, 3), "unmessaged": sum(pool.values()),
                         "unmessaged_by_state": dict(unmessaged_by_state.most_common(6)),
                         "send_window": f"{h1:02d}:00–{h2:02d}:00 IST", "send_window_why": window_why}}


from src.services import agent_desk as _desk  # noqa: E402  (the platform desk runs it)
_desk.register("campaign_planner", build)
