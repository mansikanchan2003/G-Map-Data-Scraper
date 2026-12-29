"""
The growth plan: how many leads we have against the goal, where people drop
out on the way to one, and what to do next to get more.

A LEAD is a person a campaign reached who submitted their documents. Revenue
comes from leads, so every campaign, template and audience is judged by how
it moves people towards one. The goal is set by the agent itself each month
from the business data (business_context: how CSPs go live and what they
earn), shown on the Campaign Insights page and given to the template agents,
which read this plan afresh each time they write, so what they make follows
the latest results.

Everything here is computed from what happened, through campaign_insights'
facts and the conversations, and labelled with how firm the evidence is.
Where the data is too thin to say what works, the plan says so and suggests
what to try, so the next campaigns also teach us something.
"""
import math
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from src.utils.district_names import canonical as canonical_district
from src.models import Business
from src.models.business import CONTACTABLE, FOR_CSP, NOT_PARTNER
from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.models.location import Location
from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
from src.services import campaign_insights as ci
from src.services import business_context, creative_brief, inbox, kiosk_kai

IST = ci.IST

# Steps of the way from a message to a lead, in order. Each counts people.
FUNNEL = [
    ("sent", "Messages sent"),
    ("delivered", "Delivered"),
    ("read", "Read"),
    ("engaged", "Replied or tapped"),
    ("interested", "Started applying"),
    ("area_ok", "PIN in our area"),
    ("education_ok", "12th pass or more"),
    ("can_invest", "Can invest ₹3–5 lakh"),
    ("link_sent", "Got the upload link"),
    ("lead", "Submitted documents (lead)"),
]

# What to do when most people are lost at a step: (step lost at, advice).
LEAKS = {
    "delivered": "Many messages are never delivered. Message mobile numbers only, do not message the same "
                 "people again within a week (Meta then holds marketing messages back), and keep the number's "
                 "quality rating green.",
    "read": "Delivered but not opened. The image and the first line decide whether a message is opened: "
            "lead with the earning and the SBI name, in the reader's own language.",
    "engaged": "Read but not answered. Make the ask plain and single: one clear reason to tap Interested.",
    "interested": "People write back but do not start applying. Answer their questions fast: clear the Needs "
                  "attention list in the Inbox the same day.",
    "area_ok": "Applicants are outside our areas. Message only businesses near our target PIN codes, or add "
               "the PIN codes people keep sending.",
    "education_ok": "Applicants are below 12th. Target categories run by educated owners (e.g. computer "
                    "centres, insurance and travel agents), and say \"12th pass\" in the template.",
    "can_invest": "Applicants cannot invest ₹3–5 lakh. Target established businesses with capital, and mention "
                  "the investment honestly in the template, so the ones who answer can afford it.",
    "link_sent": "People stop before the documents step. Call them: they are qualified and need a nudge.",
    "lead": "People got the upload link but have not submitted. Call each one today; offer to help with "
            "scanning or uploading.",
}


def today_ist() -> date:
    return datetime.now(IST).date()


def _last10(phone: Optional[str]) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def real_campaign_ids(db: Session) -> set:
    tests = ci.test_campaign_ids(db)
    return {c.campaign_id for c in db.query(WhatsAppCampaign.campaign_id) if c.campaign_id not in tests}


team_phones = ci.team_phones


def _people(db: Session) -> List[WhatsAppConversation]:
    """Conversations with people a real campaign reached, the team's own left out."""
    reached = {inbox.normalize_phone(p) for (p,) in db.query(WhatsAppCampaignRecipient.phone)
               .filter(WhatsAppCampaignRecipient.campaign_id.in_(real_campaign_ids(db)),
                       WhatsAppCampaignRecipient.sent_at.isnot(None))}
    team = team_phones(db)
    # Only people who wrote back: the inbox also holds a thread for everyone
    # a campaign merely went to.
    return [c for c in db.query(WhatsAppConversation).all()
            if c.phone in reached and c.phone not in team
            and (c.last_inbound_at is not None or c.documents_submitted_at is not None)]


def _our_states(facts: List[dict]) -> List[str]:
    """The states our campaigns have reached, most messaged first."""
    return [st for st, _ in Counter(f["state"] for f in facts if not ci.is_unknown(f["state"])).most_common()]


def goal(db: Session, people: Optional[List[WhatsAppConversation]] = None,
         facts: Optional[List[dict]] = None, summary: Optional[dict] = None) -> dict:
    """This month's lead goal, set by the agent from the business data, and how far we are."""
    people = _people(db) if people is None else people
    facts = ci.load_facts(db) if facts is None else facts
    if summary is None:
        ctx = business_context.load()
        summary = business_context.summarise(ctx) if ctx else None
    today = today_ist()
    revenue_goal = business_context.revenue_goal(db)
    target = business_context.agent_goal(summary, _our_states(facts), today, revenue_goal)
    start = date.fromisoformat(target["start"])
    end = date.fromisoformat(target["end"])
    leads = sorted((c for c in people if c.documents_submitted_at
                    and start <= inbox.aware(c.documents_submitted_at).astimezone(IST).date() < end),
                   key=lambda c: inbox.aware(c.documents_submitted_at))
    have = len(leads)
    days_left = max((end - today).days, 0)
    still = max(target["leads"] - have, 0)
    sent = len(facts)
    all_leads = sum(1 for c in people if c.documents_submitted_at)
    # Leads per message so far; with none yet, nothing can be projected.
    per_send = all_leads / sent if sent and all_leads else None
    return {
        **target,
        "target": target["leads"],
        "deadline": (end - timedelta(days=1)).isoformat(),
        "leads": have,
        "still_needed": still,
        "days_left": days_left,
        "per_day_needed": round(still / days_left, 1) if days_left else None,
        "on_track": still == 0,
        "messages_sent": sent,
        "leads_per_1000": round(per_send * 1000, 2) if per_send else None,
        # At today's conversion, how many more messages the rest would take.
        "messages_needed": int(round(still / per_send)) if per_send and still else None,
        "lead_list": [{"name": c.profile_name, "phone": c.phone,
                       "submitted_at": inbox.aware(c.documents_submitted_at).isoformat()} for c in leads],
    }


def funnel(db: Session, people: List[WhatsAppConversation], facts: List[dict]) -> dict:
    """How many people reached each step, where most are lost, and what to do about it."""
    from src.services import applications
    from src.services import onboarding_bot as bot

    # People still to answer a step's question have not dropped out there.
    asked_at = {bot.CHOOSE_LANG: "area_ok", bot.AWAIT_PIN: "area_ok", bot.AWAIT_EDUCATION: "education_ok",
                bot.AWAIT_INVEST: "can_invest", bot.AWAIT_FRANCHISE: "can_invest",
                bot.AWAIT_DOCS: "link_sent", bot.AWAIT_UPLOAD: "lead"}
    waiting = Counter()
    count = {k: 0 for k, _ in FUNNEL}
    count["sent"] = len(facts)
    count["delivered"] = sum(f["delivered"] for f in facts)
    count["read"] = sum(f["read"] for f in facts)
    count["engaged"] = max(sum(f["engaged"] for f in facts), len(people))
    for c in people:
        data = c.bot_data or {}
        if not applications.is_application(c):
            continue
        count["interested"] += 1
        if c.bot_step in asked_at and not c.documents_submitted_at:
            waiting[asked_at[c.bot_step]] += 1
        q = applications.qualify(c)
        submitted = c.documents_submitted_at is not None
        if q["pin_qualified"] or submitted:
            count["area_ok"] += 1
            if data.get("education") in ("10", "12", "grad") or submitted:
                count["education_ok"] += 1
                if data.get("can_invest") is True or submitted:
                    count["can_invest"] += 1
                    if c.upload_token or submitted:
                        count["link_sent"] += 1
                        if submitted:
                            count["lead"] += 1

    # Campaigns sent before delivery reports were recorded have almost none,
    # which is not the same as not delivered (a few came in later). Delivery
    # is measured on campaigns begun after the first report arrived.
    first_report = min((f["report_time"] for f in facts if f.get("report_time")), default=None)
    started = {}
    for f in facts:
        started[f["campaign_id"]] = min(started.get(f["campaign_id"], f["sent_time"]), f["sent_time"])
    reporting = {c for c, at in started.items() if first_report and at >= first_report}
    tracked = [f for f in facts if f["campaign_id"] in reporting]
    tracked_sent = len(tracked)
    count["delivered"] = sum(f["delivered"] for f in tracked)
    count["read"] = sum(f["read"] for f in tracked)

    steps = []
    prev = None
    for key, label in FUNNEL:
        n = count[key]
        base = tracked_sent if key == "delivered" else prev
        rate = n / base if base else None
        if key in waiting and prev:
            # Measured on those who have answered; the rest are still deciding.
            decided = prev - waiting[key]
            rate = n / decided if decided > 0 else None
        steps.append({"key": key, "label": label, "count": n,
                      "from_previous": round(rate, 3) if rate is not None else None,
                      "waiting": waiting.get(key, 0),
                      **({"of_tracked": tracked_sent} if key == "delivered" else {})})
        prev = n or prev
    # The biggest leak among steps with enough people to tell, after delivery.
    leak = None
    for i in range(1, len(steps)):
        before, step = steps[i - 1], steps[i]
        if before["count"] < 3 or step["from_previous"] is None:
            continue
        # Fewer people at a step than at a later one means it is not fully
        # recorded (a read receipt turned off, say), not that people left.
        if step["count"] < max(s["count"] for s in steps[i + 1:] or [step]):
            continue
        lost = 1 - step["from_previous"]
        frm = step.get("of_tracked", before["count"] - step["waiting"])
        if frm < 3:
            continue
        if step["key"] in LEAKS and (leak is None or lost > leak["lost"]):
            leak = {"step": step["key"], "label": step["label"], "lost": round(lost, 3),
                    "from": frm, "to": step["count"], "advice": LEAKS[step["key"]]}
    return {"steps": steps, "biggest_leak": leak}


def warm_people(people: List[WhatsAppConversation]) -> List[dict]:
    """
    People part-way to a lead: the quickest leads there are. A call or a
    message from the team turns many of them into one.
    """
    from src.services import applications
    from src.services import onboarding_bot as bot

    order = {bot.AWAIT_UPLOAD: 0, bot.AWAIT_DOCS: 1, bot.AWAIT_INVEST: 2, bot.AWAIT_EDUCATION: 3,
             bot.AWAIT_PIN: 4, bot.CHOOSE_LANG: 5, bot.WEBINAR_CONFIRMED: 6, bot.WEBINAR_AVAILABILITY: 6,
             bot.AWAIT_WEBINAR: 7, bot.AWAIT_AVAILABILITY: 7, bot.GUIDANCE_QA: 7}
    out = []
    for c in people:
        if c.documents_submitted_at or c.bot_step not in order:
            continue
        if applications.qualify(c)["not_qualified"]:
            continue
        out.append({"name": c.profile_name, "phone": c.phone,
                    "stage": bot.STEP_LABELS.get(c.bot_step, c.bot_step),
                    "last_message_at": inbox.aware(c.last_message_at).isoformat() if c.last_message_at else None,
                    "_rank": order[c.bot_step]})
    out.sort(key=lambda p: (p["_rank"], p["last_message_at"] or ""))
    for p in out:
        p.pop("_rank")
    return out


def _untapped(db: Session) -> Dict[str, Counter]:
    """Businesses with a mobile number that no campaign has messaged yet, by district and category."""
    messaged = {_last10(p) for (p,) in db.query(WhatsAppCampaignRecipient.phone)}
    by_district, by_category, by_pair = Counter(), Counter(), Counter()
    rows = (db.query(Business.phone, Business.district, Business.state, Business.category)
            .filter(Business.is_valid.is_(True), CONTACTABLE, NOT_PARTNER, FOR_CSP, Business.phone.isnot(None)))
    seen = set()
    for phone, district, state, category in rows:
        d = _last10(phone)
        if len(d) != 10 or d[0] not in "6789" or d in messaged or d in seen:
            continue
        seen.add(d)
        place = district or "Unknown"
        by_district[place] += 1
        by_category[category] += 1
        by_pair[(place, category)] += 1
    return {"district": by_district, "category": by_category, "pair": by_pair}


def _ranked(book: dict, dim: str) -> List[dict]:
    rows = ci.aggregate(book["_facts"], (dim,), outcome=book["judged_on"])
    return [r for r in rows if not ci.is_unknown(r["values"][dim])]


def targets(db: Session, book: dict, pool: Optional[Dict[str, Counter]] = None) -> dict:
    """Where to send next and to whom: what worked so far, and the reachable people left there."""
    pool = pool if pool is not None else _untapped(db)
    stage = book["judged_on"]

    def rows_for(dim: str, key_of, pool_counter: Counter) -> List[dict]:
        done = {}
        for r in _ranked(book, dim):
            name = r["values"][dim]
            done[name] = {
                "name": name, "sent": r["sent"], "success": r["success"],
                "rate": r["success_rate"], "confidence": r["confidence"], "direction": r["direction"],
                "left": pool_counter.get(key_of(name), 0),
            }
        # Somewhere that answered, with people left, first; then the biggest
        # untried pools, so new campaigns also teach us something.
        tried = sorted(done.values(), key=lambda x: (-(x["success"] > 0), -x["rate"], -x["left"]))
        untried = [{"name": k, "sent": 0, "success": 0, "rate": None, "confidence": "untried",
                    "direction": "none", "left": n}
                   for k, n in pool_counter.most_common(40) if k not in done and k != "Unknown"][:8]
        return tried[:8] + untried

    return {
        "judged_on": stage,
        "districts": rows_for("district", lambda name: name, pool["district"]),
        "categories": rows_for("category", lambda name: name, pool["category"]),
        "best_pairs": [{"district": d, "category": c, "left": n} for (d, c), n in pool["pair"].most_common(10)],
        "reachable_left": sum(pool["district"].values()),
    }


def advertise(db: Session, people: List[WhatsAppConversation], pool: Dict[str, Counter],
              showcase: Optional[dict] = None) -> dict:
    """
    Where else to advertise to win strongly qualified leads: the places and
    kinds of business our strong and qualified leads came from, with the
    businesses there we have not messaged yet; our SBI branches' districts
    not advertised in yet; and other channels than WhatsApp campaigns, aimed
    at those same places and people.
    """
    from src.models.sbi_branch import SbiBranch
    from src.services import applications

    # The business each campaign reached them as: its category and district.
    sources = {}
    phones = [p.phone for p in people]
    for phone, category, district in (db.query(WhatsAppCampaignRecipient.phone, Business.category, Business.district)
                                      .join(Business, Business.business_id == WhatsAppCampaignRecipient.business_id)
                                      .filter(WhatsAppCampaignRecipient.phone.in_(phones)).all() if phones else []):
        sources[inbox.normalize_phone(phone)] = {"category": category, "district": district}
    leads = []
    for conv in people:
        q = applications.qualify(conv)
        if not (q["strongly_qualified"] or (q["pin_qualified"] and not q["not_qualified"])):
            continue
        geo = ((conv.bot_data or {}).get("coverage") or {}).get("geo") or {}
        src = sources.get(conv.phone) or {}
        leads.append({"strong": q["strongly_qualified"], "district": geo.get("district") or src.get("district"),
                      "category": src.get("category")})
    strong = sum(l["strong"] for l in leads)

    def tally(key: str) -> List[dict]:
        out = {}
        for l in leads:
            name = l[key]
            if not name or ci.is_unknown(name):
                continue
            row = out.setdefault(name, {"name": name, "strong": 0, "qualified": 0})
            row["strong" if l["strong"] else "qualified"] += 1
        return sorted(out.values(), key=lambda r: (-r["strong"], -r["qualified"]))

    places = [{**r, "left": pool["district"].get(r["name"], 0)} for r in tally("district")][:6]
    kinds = []
    for r in tally("category")[:6]:
        where = [(d, n) for (d, c), n in pool["pair"].most_common() if c == r["name"] and d != "Unknown"][:3]
        kinds.append({**r, "left": pool["category"].get(r["name"], 0),
                      "where": [{"district": d, "left": n} for d, n in where]})

    # Our SBI branches' districts where no campaign has found a lead yet.
    lead_districts = {p["name"].lower() for p in places}
    branches = {}
    for b in db.query(SbiBranch).all():
        if b.district and b.district.lower() not in lead_districts:
            branches.setdefault(b.district, []).append(b.branch_name.title() if b.branch_name else b.branch_code)
    branch_places = sorted(({"district": d, "branches": names, "left": pool["district"].get(d, 0)}
                            for d, names in branches.items()), key=lambda x: -x["left"])[:6]

    hot = [p["name"] for p in places[:3]] or [b["district"] for b in branch_places[:3]]
    hot_text = ", ".join(hot) if hot else "our SBI branch areas"
    kind_text = ", ".join(k["name"] for k in kinds[:3]) or "shop and agency owners"
    poster = f" Use the poster of “{showcase['template']}”, the template that moved the most people." if showcase else ""
    n_branches = db.query(SbiBranch).count()
    channels = [
        {"icon": "ads_click", "title": "Facebook and Instagram ads around our SBI branches",
         "where": hot_text,
         "how": f"Target 10–20 km around the {n_branches or 'our'} branch PINs, people aged 25–55 who own a shop or "
                f"run an agency. Point the ad to WhatsApp, so the bot qualifies them the same way.{poster}",
         "why": "Reaches owners who are not on Google Maps, in exactly the places we can serve."},
        {"icon": "account_balance", "title": "At the SBI branches themselves",
         "where": ", ".join(sorted({d for d in branches} | set(hot)))[:200] or hot_text,
         "how": "A poster or standee with the WhatsApp QR at each branch, and a word with the Branch Manager and the AO "
                "so walk-in customers who ask about a kiosk are sent to us.",
         "why": "People asking at a branch already trust SBI and live nearby: the strongest leads."},
        {"icon": "storefront", "title": f"Traders' associations and market groups for {kind_text}",
         "where": hot_text,
         "how": "Share the message in the local traders' and agents' WhatsApp groups and market committees, "
                "through a member or the association head.",
         "why": "Our strong leads were these kinds of business; their peers have the same capital and reasons to join."},
        {"icon": "group_add", "title": "Referrals from CSPs already live",
         "where": hot_text,
         "how": "Ask CSPs who went live to refer one person each, with a small thank-you; give each a code to quote "
                "so we can count them.",
         "why": "A working CSP nearby is the most convincing proof that it pays."},
        {"icon": "school", "title": "RSETI and Common Service Centres (CSC)",
         "where": hot_text,
         "how": "Talk at RSETI entrepreneurship batches and leave the QR with CSC operators in these districts.",
         "why": "People there are already looking to start a business, and many are 12th pass or more."},
    ]
    return {
        "based_on": {"strong": strong, "qualified": len(leads) - strong},
        "thin": len(leads) < 10,
        "places": places,
        "kinds": kinds,
        "branch_places": branch_places,
        "channels": channels,
    }


def _showcase(book: dict) -> Optional[dict]:
    """The template that moved the most people, with its creative, if any moved."""
    rows = [r for r in _ranked(book, "template") if r["success"] and r["sent"] >= 10]
    if not rows:
        return None
    best = max(rows, key=lambda r: (r["success_rate"], r["sent"]))
    fact = next(f for f in book["_facts"] if f["template"] == best["values"]["template"])
    from src.models.whatsapp import WhatsAppTemplate

    db = book.get("_db")
    t = (db.query(WhatsAppTemplate).filter(WhatsAppTemplate.template_id == fact["template_id"]).first()
         if db is not None and fact["template_id"] else None)
    header, body = (t.header_content, t.body) if t else (None, None)
    return {
        "template": best["values"]["template"], "sent": best["sent"], "success": best["success"],
        "rate": best["success_rate"], "confidence": best["confidence"], "direction": best["direction"],
        "header_content": header, "body": (body or "")[:400],
        "recipe": {k: fact[k] for k in ("angle", "layout", "image_headline", "language", "time_of_day", "weekday")},
    }


CREATIVE_DIMS = ("angle", "layout", "image_headline", "header", "body_length", "language_match",
                 "time_of_day", "weekday")


def creative(book: dict) -> dict:
    """What the templates that moved people had in common, and what is untried."""
    from src.services.poster_renderer import LAYOUTS

    campaigns: Dict[tuple, set] = {}
    for f in book["_facts"]:
        for dim in CREATIVE_DIMS:
            campaigns.setdefault((dim, f[dim]), set()).add(f["campaign_id"])

    out = {}
    for dim in CREATIVE_DIMS:
        rows = [r for r in _ranked(book, dim) if r["sent"] >= 10]
        out[dim] = [{"value": r["values"][dim], "sent": r["sent"], "success": r["success"],
                     "rate": r["success_rate"], "confidence": r["confidence"], "direction": r["direction"],
                     # One campaign is one place, one time and one template at
                     # once: which of them made the difference cannot be told.
                     "campaigns": len(campaigns.get((dim, r["values"][dim]), ()))}
                    for r in rows[:6]]
    used_angles = {r["value"] for r in out["angle"]}
    used_layouts = {r["value"].lower() for r in out["layout"]}
    out["showcase"] = _showcase(book)
    out["untried_angles"] = [k.replace("_", " ") for k in creative_brief.ANGLES
                             if k.replace("_", " ") not in used_angles][:6]
    out["untried_layouts"] = [l for l in LAYOUTS if l not in used_layouts]
    return out


def _district_key(name: Optional[str]) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


# Districts the targeting sheet names, shown at most.
BEYOND_TARGETS = 8


def beyond(pool: Dict[str, Counter]) -> Optional[dict]:
    """
    What happens after AutoGMap, from Kiosk KAI: our leads on the Kiosk
    Application Form, TARA's CSPs where they come from, and the districts
    Eko's targeting sheet says need a campaign, with the businesses we have
    there not yet messaged. None without Kiosk KAI.
    """
    funnel_answer = kiosk_kai.call("autogmap.acquisition_funnel", days=30)
    targets_answer = kiosk_kai.call("ekokiosk.campaign_targets")
    if not funnel_answer and not targets_answer:
        return None
    fd = (funnel_answer or {}).get("data") or {}
    form, tara = fd.get("ekokiosk") or {}, fd.get("tara") or {}
    ours = fd.get("autogmap") or {}

    left = Counter()
    for district, n in pool["district"].items():
        left[_district_key(district)] += n
    need = []
    for d in ((targets_answer or {}).get("data") or {}).get("districts") or []:
        if not d.get("need_campaign"):
            continue
        need.append({"state": d.get("state"), "district": d.get("district"), "ao": d.get("ao"),
                     "existing_csps": d.get("existing_csps") or 0, "replacement_codes": d.get("replacement_codes") or 0,
                     "left": left.get(_district_key(d.get("district")), 0)})
    # Replacement codes first (a CSP's place the bank wants filled), then where we can message today.
    need.sort(key=lambda d: (-d["replacement_codes"], -(d["left"] > 0), -d["left"], d["district"] or ""))

    row = form.get("autogmap_row") or {}
    return {
        "form": {
            "as_of": form.get("as_of"),
            "autogmap": {k: row.get(k, 0) for k in ("leads", "submitted", "qualified", "with_documents")},
            "all": form.get("total") or {},
        },
        "uploaded_here": (ours.get("journeys") or {}).get("reached_uploaded"),
        "tara": {
            "as_of": tara.get("as_of"),
            "in_lead_states": tara.get("in_lead_states") or {},
            "circles": (tara.get("circles") or [])[:6],
        },
        "need_campaign": need[:BEYOND_TARGETS],
        "need_campaign_total": len(need),
        "targets_as_of": (targets_answer or {}).get("as_of"),
        "caveats": [*((funnel_answer or {}).get("caveats") or []), *((targets_answer or {}).get("caveats") or [])],
        "source": "Kiosk KAI (Kiosk Application Form, TARA)",
    }


def next_steps(g: dict, f: dict, warm: List[dict], t: dict, c: dict, book: dict,
               out: Optional[dict] = None) -> List[dict]:
    """What to do now, most effective first."""
    steps = []
    if warm:
        names = ", ".join(p["name"] or p["phone"] for p in warm[:5])
        steps.append({
            "icon": "call",
            "title": f"Call the {len(warm)} people already part-way to applying",
            "detail": f"They are qualified so far and stopped mid-way ({names}{'…' if len(warm) > 5 else ''}). "
                      "A call or a WhatsApp message from the team is the quickest way to a lead.",
            "why": "Every lead so far came from someone who started applying; these people already have.",
            "impact": "high",
        })
    if f["biggest_leak"]:
        leak = f["biggest_leak"]
        steps.append({
            "icon": "trending_down",
            "title": f"Fix the biggest drop: {leak['label'].lower()}",
            "detail": leak["advice"],
            "why": f"Only {leak['to']} of {leak['from']} people get past this step "
                   f"({(1 - leak['lost']) * 100:.0f}%).",
            "impact": "high",
        })
    if out and out["need_campaign"]:
        ready = [d for d in out["need_campaign"] if d["left"]]
        bare = [d for d in out["need_campaign"] if not d["left"]]
        if ready:
            steps.append({
                "icon": "flag",
                "title": "Message the districts Eko's targeting sheet needs",
                "detail": "; ".join(f"{d['district'].title()} ({d['state']}): {d['left']} businesses not yet messaged"
                                    + (f", {d['replacement_codes']} CSP place{'s' if d['replacement_codes'] != 1 else ''} to fill"
                                       if d["replacement_codes"] else "")
                                    for d in ready[:4]),
                "why": "The bank's targeting sheet marks these districts as needing a campaign, so a lead there "
                       "has a branch waiting for it.",
                "impact": "high",
            })
        if bare:
            steps.append({
                "icon": "travel_explore",
                "title": "Find businesses where the targeting sheet needs CSPs",
                "detail": "Nothing found there yet: " + ", ".join(
                    f"{d['district'].title()} ({d['state']})" for d in bare[:6]) + ". Add them as scraping targets.",
                "why": "These districts need a campaign and we have no one there to message.",
                "impact": "medium",
            })
    good_places = [d for d in t["districts"] if d["success"] and d["left"]]
    if good_places:
        top = good_places[:3]
        steps.append({
            "icon": "location_on",
            "title": "Send next to the places that answered",
            "detail": "; ".join(f"{d['name']}: {d['success']} of {d['sent']} reached went on, "
                                f"{d['left']} businesses not yet messaged" for d in top),
            "why": f"Judged on “{ci.STAGE_LABELS[t['judged_on']].lower()}”; "
                   + ("evidence is still thin." if all(d["confidence"] in ("too_early", "no_difference") for d in top)
                      else "the difference is backed by the numbers."),
            "impact": "medium",
        })
    good_cats = [x for x in t["categories"] if x["success"] and x["left"]]
    if good_cats:
        steps.append({
            "icon": "storefront",
            "title": "Target the categories that answered",
            "detail": "; ".join(f"{x['name']}: {x['success']} of {x['sent']}, {x['left']} left" for x in good_cats[:4]),
            "why": "These owners responded; more of the same kind are waiting.",
            "impact": "medium",
        })
    untried = [x for x in t["categories"] if x["confidence"] == "untried"][:3]
    if untried:
        steps.append({
            "icon": "science",
            "title": "Test new categories in small batches",
            "detail": "Send 50–100 messages each to " + ", ".join(f"{x['name']} ({x['left']} available)" for x in untried)
                      + " to learn whether they answer.",
            "why": "Most categories were never messaged, so we cannot tell yet which convert best.",
            "impact": "medium",
        })
    if c["untried_angles"] or c["untried_layouts"]:
        steps.append({
            "icon": "palette",
            "title": "Try a new kind of template",
            "detail": ("Angles not used yet: " + ", ".join(c["untried_angles"][:4]) + ". " if c["untried_angles"] else "")
                      + ("Poster layouts not used yet: " + ", ".join(c["untried_layouts"]) + "." if c["untried_layouts"] else ""),
            "why": "With so few results, varying the creative is how we find out what draws leads.",
            "impact": "medium",
        })
    if g["still_needed"] and g["messages_needed"]:
        steps.append({
            "icon": "send",
            "title": f"Send about {g['messages_needed']:,} more messages, or convert better",
            "detail": f"At today's rate ({g['leads_per_1000']} leads per 1,000 messages) the remaining "
                      f"{g['still_needed']} leads need about {g['messages_needed']:,} messages in {g['days_left']} days.",
            "why": "Volume alone is slow; the steps above raise the rate.",
            "impact": "low",
        })
    return steps


# --- The next campaign: where, how many, when to send, what to expect ----------------------

# Fewer people than this teaches nothing; a campaign is also never sized past
# the approval threshold, so the agent's proposal can go out without waiting.
CAMPAIGN_MIN = 50
CAMPAIGN_MAX = 500
# The hours the team calls in, IST, and how wide a calling window is.
CALL_HOURS = range(9, 20)
CALL_WINDOW = 2
# Below this many replies, when people write back says nothing yet.
CALL_MIN_REPLIES = 10
CALL_DAYS = 60
DEFAULT_SEND = {"weekday": "a weekday", "time_of_day": "Morning (9–12)"}


def _rate(k: int, n: int) -> float:
    """k in n, never zero: with none seen yet, half an event (Jeffreys), so a projection stays honest."""
    return (k if k else 0.5) / (n + (0 if k else 1)) if n else 0.0


def _best_slot(facts: List[dict], dim: str, outcome: str) -> Optional[dict]:
    rows = [r for r in ci.aggregate(facts, (dim,), min_sent=ci.MIN_SENT, outcome=outcome)
            if not ci.is_unknown(r["values"][dim]) and r["success"]]
    if not rows:
        return None
    r = rows[0]
    return {"name": r["values"][dim], "sent": r["sent"], "success": r["success"], "rate": r["success_rate"],
            "confidence": r["confidence"], "direction": r["direction"]}


def _call_window(db: Session, people: List[WhatsAppConversation]) -> dict:
    """The two hours people reached by our campaigns write back most: when they have the phone in hand
    (call_plan's fallback for a lead with too few replies of their own)."""
    since = datetime.now(timezone.utc) - timedelta(days=CALL_DAYS)
    phones = [p.phone for p in people]
    by_hour = Counter()
    if phones:
        for (at,) in (db.query(WhatsAppMessage.created_at)
                      .filter(WhatsAppMessage.phone.in_(phones), WhatsAppMessage.direction == "IN",
                              WhatsAppMessage.created_at >= since)):
            by_hour[inbox.aware(at).astimezone(IST).hour] += 1
    total = sum(by_hour[h] for h in CALL_HOURS)
    windows = [(sum(by_hour[h + i] for i in range(CALL_WINDOW)), h)
               for h in CALL_HOURS if h + CALL_WINDOW <= CALL_HOURS.stop]
    count, start = max(windows, key=lambda w: (w[0], -w[1])) if windows else (0, 11)
    enough = total >= CALL_MIN_REPLIES and count > 0
    if not enough:
        start, count = 11, 0
    return {"from_hour": start, "to_hour": start + CALL_WINDOW, "replies": count, "replies_counted": total,
            "share": count / total if total else None, "evidence": enough}


def _district_state(db: Session, district: str) -> Optional[str]:
    row = Counter(s for (s,) in db.query(Business.state).filter(Business.district == canonical_district(district)) if s).most_common(1)
    return row[0][0] if row else None


def _next_send(send_time: str, now: Optional[datetime] = None) -> dict:
    """
    The next day to send: today while the best time of day has not passed yet,
    else tomorrow. Campaigns go out every day (the goal is shared out a day at a
    time), so the best weekday so far is evidence, not the send date.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(IST)
    m = re.search(r"\((\d+)–(\d+)\)", send_time)
    ends = int(m.group(2)) if m else 12
    today = ends > now.hour if ends > 6 else True      # "Night (21–6)" runs past midnight
    when = now.date() if today else now.date() + timedelta(days=1)
    return {"date": when.isoformat(),
            "label": ("Today" if today else "Tomorrow") + when.strftime(", %a %d %b").replace(" 0", " ")}


def next_campaign(db: Session, g: dict, book: dict, t: dict, pool: Dict[str, Counter]) -> Optional[dict]:
    """
    The agent's proposal for the next campaign: the place and kind of business
    to message, how many people, when to send it, and how many of them should
    go on to each step. (When to call each lead is call_plan's, per lead.) Worked out from
    every campaign so far; where the data is thin it says so, and the size
    still teaches us something.
    """
    from src.services import campaign_approval

    facts = book["_facts"]
    places = [d for d in t["districts"] if d["left"]]
    if not places:
        return None
    # A campaign goes to at least CAMPAIGN_MIN people (10 Nov 2026: it once proposed
    # one person, the last one left in a place that answered). A place that answered
    # and still has that many comes first; else the biggest place; a place with fewer
    # only when no place has enough.
    answered_places = [d for d in places if d["success"] and d["left"] >= CAMPAIGN_MIN]
    place = (answered_places[0] if answered_places else
             max(places, key=lambda d: d["left"]))
    district = place["name"]

    # The kind of business: one that answered, else the biggest there, if it has
    # enough people left; otherwise every kind of business in the place.
    answered = [c["name"] for c in t["categories"] if c["success"]]
    here = {c: n for (d, c), n in pool["pair"].items() if d == district and n >= CAMPAIGN_MIN}
    category = next((c for c in answered if c in here), None) or (max(here, key=here.get) if here else None)
    left = here[category] if category else place["left"]

    # What one message brings, step by step.
    sent = len(facts)
    rates = {key: _rate(sum(f.get(key, 0) for f in facts), sent) for key, _ in ci.STAGES}
    per_lead = rates["lead"]

    # The goal shared out over the days left, one campaign a day.
    days = max(g["days_left"], 1)
    should_get = g["still_needed"] / days if g["still_needed"] else 0
    approval = campaign_approval.approval_min()
    cap = min(approval - 1 if approval > CAMPAIGN_MIN else CAMPAIGN_MAX, CAMPAIGN_MAX)
    for_goal = math.ceil(should_get / per_lead) if should_get and per_lead else CAMPAIGN_MIN
    size = min(max(for_goal, CAMPAIGN_MIN), cap, left)
    if size == left and left < max(for_goal, CAMPAIGN_MIN):
        size_why = f"Everyone left there ({left:,})."
    elif size == cap and for_goal > cap:
        size_why = (f"The goal would need about {for_goal:,} messages a day at today's rate; {cap:,} is the most "
                    f"one campaign sends without a second person's approval. Send another tomorrow.")
    elif size == CAMPAIGN_MIN and for_goal < CAMPAIGN_MIN:
        size_why = f"The goal needs few messages; {CAMPAIGN_MIN} is the fewest that teaches us something."
    else:
        size_why = f"Enough for today's share of the goal ({should_get:.1f} leads) at today's rate."

    stage = book["judged_on"]
    timing_on = stage if any(f.get(stage) for f in facts) else "responded"
    day = _best_slot(facts, "weekday", timing_on)
    hour = _best_slot(facts, "time_of_day", timing_on)
    send_time = hour["name"] if hour else DEFAULT_SEND["time_of_day"]
    send_on = _next_send(send_time)
    judged = ("Judged on “" + (ci.STAGE_LABELS.get(timing_on) or "replied or tapped").lower()
              + f"” across {sent:,} messages.")
    send_why = "One campaign every day, so the goal is shared out over the days left. "
    if hour:
        send_why += "This time of day worked best so far. "
    if day:
        send_why += f"{day['name']} has answered best so far ({day['success']} of {day['sent']}), not enough to skip the other days. "
    send_why += judged if (day or hour) else "Not enough campaigns yet to tell which time works; morning until they do."

    expect = {key: round(size * rates[key], 1) for key, _ in ci.STAGES}
    return {
        "state": _district_state(db, district),
        "district": district,
        "category": category,
        "where_why": (f"{place['success']} of {place['sent']} people reached here went on to "
                      f"“{ci.STAGE_LABELS[t['judged_on']].lower()}”; {left:,} not messaged yet."
                      if place["success"] else
                      f"The biggest group of businesses not messaged yet ({left:,}), so it also teaches us "
                      "whether this place answers."),
        "left": left,
        "size": size,
        "size_why": size_why,
        "for_goal": for_goal,
        "approval_min": approval,
        "send_day": send_on["label"],
        "send_date": send_on["date"],
        "best_day": day["name"] if day else None,
        "send_time": send_time,
        "send_evidence": {"day": day, "time": hour},
        "send_why": send_why,
        "expect": expect,
        "expect_leads": round(size * per_lead, 2),
        "messages_per_lead": int(round(1 / per_lead)) if per_lead else None,
        "leads_so_far": sum(f.get("lead", 0) for f in facts),
        "should_get": round(should_get, 1),
        "messages_sent": sent,
    }


# --- The SBI branch plan: where to campaign each day, around our branches ------------------
# (the user, 11 Nov 2026). Each business belongs to its nearest SBI branch within
# applications.BRANCH_MAX_KM (50 km). A branch's own results are blended with the
# overall rate, weighted as if the overall rate had BRANCH_PRIOR messages behind it,
# so a branch with ten messages and one lead is not promised one lead in ten.
BRANCH_PRIOR = 100
BRANCH_PLAN_DAYS = 7


# The day's campaign times, IST, as the daily campaign plan (12 Nov 2026) set them.
SEND_TIMES = [("10:30 AM", (10, 30)), ("12:30 PM", (12, 30))]


def _branch_day(day: date, today: date, slots: list, stages: list) -> dict:
    label = ("Today" if day == today else "Tomorrow" if day == today + timedelta(days=1) else day.strftime("%A"))
    return {"date": day.isoformat(), "label": label + day.strftime(", %d %b").replace(" 0", " "),
            "slots": slots, "people": sum(s["people"] for s in slots),
            "campaigns": [{"time": at, "people": sum(s["people"] for s in slots if s["time"] == at)}
                          for at in dict.fromkeys(s["time"] for s in slots)],
            "expect": {k: round(sum(s["expect"][k] for s in slots), 2) for k in stages}}


def _blend(k: int, n: int, overall: float) -> float:
    return (k + BRANCH_PRIOR * overall) / (n + BRANCH_PRIOR)


def branch_plan(db: Session, g: dict, book: dict) -> Optional[dict]:
    """
    One campaign a day for the next week, around our SBI branches: which
    branch's area, how many people, which kinds of business, and what each
    should bring at each step. Branches that answered come first; a day with
    too few people left near one branch tops up from the next.
    """
    from src.models.sbi_branch import SbiBranch
    from src.services import applications, campaign_approval

    branches = applications._branches(db)
    if not branches:
        return None
    rows = {b.branch_code: b for b in db.query(SbiBranch).all()}

    def nearest(coords):
        hit = applications._nearest_branch(branches, list(coords)) if coords else None
        return hit["branch_code"] if hit else None

    # What campaigns brought so far, branch by branch.
    facts = book["_facts"]
    sent = len(facts)
    stages = [k for k, _ in ci.STAGES]
    overall = {k: _rate(sum(f.get(k, 0) for f in facts), sent) for k in stages}
    done: Dict[str, Counter] = {}
    for f in facts:
        code = nearest(f.get("_coords"))
        if code:
            c = done.setdefault(code, Counter())
            c["sent"] += 1
            for k in stages:
                c[k] += f.get(k, 0)

    # Who is left to message near each branch: as _untapped, by coordinates.
    messaged = {_last10(p) for (p,) in db.query(WhatsAppCampaignRecipient.phone)}
    left: Dict[str, Counter] = {}
    seen = set()
    q = (db.query(Business.phone, Business.category, Business.latitude, Business.longitude)
         .filter(Business.is_valid.is_(True), CONTACTABLE, NOT_PARTNER, FOR_CSP, Business.phone.isnot(None),
                 Business.latitude.isnot(None)))
    for phone, category, lat, lon in q:
        d = _last10(phone)
        if len(d) != 10 or d[0] not in "6789" or d in messaged or d in seen:
            continue
        seen.add(d)
        code = nearest((lat, lon))
        if code:
            left.setdefault(code, Counter())[category or "Unknown"] += 1

    summary = []
    for b in branches:
        code = b["branch_code"]
        row = rows.get(code)
        c = done.get(code, Counter())
        rates = {k: _blend(c[k], c["sent"], overall[k]) for k in stages}
        summary.append({
            "branch_code": code, "branch_name": (b["branch_name"] or "").title(), "pincode": b["pincode"],
            "ao": b.get("ao"), "district": (row.district or "").title() if row else None,
            "left": sum(left.get(code, Counter()).values()), "sent": c["sent"],
            "results": {k: c[k] for k in stages}, "rates": rates,
            "tried": c["sent"] > 0,
        })
    # Judged as Insights judges (the furthest step with results so far), then leads, then
    # the most people left: with few leads yet, a branch whose people started applying
    # must not fall behind one never tried.
    summary.sort(key=lambda s: (-s["rates"][book["judged_on"]], -s["rates"]["lead"], -s["left"]))

    # How many a day: the goal's share at today's rate, between the fewest that
    # teaches something and the most one campaign sends without a second approval.
    per_lead = overall["lead"]
    days_left = max(g["days_left"], 1)
    should_get = g["still_needed"] / days_left if g["still_needed"] else 0
    approval = campaign_approval.approval_min()
    cap = min(approval - 1 if approval > CAMPAIGN_MIN else CAMPAIGN_MAX, CAMPAIGN_MAX)
    for_goal = math.ceil(should_get / per_lead) if should_get and per_lead else CAMPAIGN_MIN
    daily = min(max(for_goal, CAMPAIGN_MIN), cap)

    hour = _best_slot(facts, "time_of_day", book["judged_on"] if any(f.get(book["judged_on"]) for f in facts)
                      else "responded")
    send_time = hour["name"] if hour else DEFAULT_SEND["time_of_day"]
    # Up to two campaigns a day, each with its send time (the daily plan of 12 Nov 2026):
    # 10:30 AM, read before lunch when most people reply; 12:30 PM, the slot tested on
    # 12 Nov. The second only when the goal needs more than one campaign's worth. No
    # campaign on Sunday. A slot already past today starts the plan at the next one.
    times = SEND_TIMES if for_goal > cap else SEND_TIMES[:1]
    now_ist = datetime.now(timezone.utc).astimezone(IST)

    pool = {s["branch_code"]: Counter(left.get(s["branch_code"], Counter())) for s in summary}
    by_code = {s["branch_code"]: s for s in summary}
    order = [s["branch_code"] for s in summary]

    def campaign(at: str) -> list:
        """One campaign of up to `daily` people: the best branch with anyone left, topped up by the next."""
        need, slots = daily, []
        for code in list(order):
            if need <= 0:
                break
            have = sum(pool[code].values())
            if not have or any(s["branch_code"] == code for s in slots):
                continue
            take = min(need, have)
            kinds, got = [], 0
            for cat, n in pool[code].most_common():
                if got >= take:
                    break
                use = min(n, take - got)
                kinds.append({"category": cat, "people": use})
                pool[code][cat] -= use
                got += use
            pool[code] += Counter()       # drop the emptied kinds
            s = by_code[code]
            slots.append({"branch_code": code, "branch_name": s["branch_name"], "pincode": s["pincode"],
                          "district": s["district"], "ao": s["ao"], "people": take, "kinds": kinds[:4],
                          "time": at, "expect": {k: round(take * s["rates"][k], 2) for k in stages}})
            need -= take
            if len(slots) == 3:
                break
        return slots

    days = []
    day = now_ist.date()
    while len(days) < BRANCH_PLAN_DAYS and any(pool[c] for c in order):
        if day.weekday() != 6:                                   # Sunday off
            slots = []
            for at, (hh, mm) in times:
                if day == now_ist.date() and (now_ist.hour, now_ist.minute) >= (hh, mm):
                    continue                                     # already past today
                slots += campaign(at)
            if slots:
                days.append(_branch_day(day, now_ist.date(), slots, stages))
        day += timedelta(days=1)
        if day > now_ist.date() + timedelta(days=BRANCH_PLAN_DAYS * 2):
            break
    week_people = sum(d["people"] for d in days)
    return {
        "days": days,
        "branches": summary,
        "send_time": send_time,
        # Each campaign's send time, in the day's order.
        "send_times": [at for at, _ in times],
        # People per campaign; per day it is this times len(send_times).
        "daily": daily,
        "for_goal": for_goal,
        "cap": cap,
        "left_near_branches": sum(s["left"] for s in summary),
        "week_people": week_people,
        "week_expect": {k: round(sum(d["expect"][k] for d in days), 2) for k in stages},
        "overall_rates": overall,
        "messages_sent": sent,
        "max_km": applications.BRANCH_MAX_KM,
        "judged_on": book["judged_on"],
        "judged_on_label": ci.STAGE_LABELS[book["judged_on"]],
    }



# --- CSPs near DCs: a day-by-day plan around the SBI-allocated CSP centres (19 Nov 2026) ---------
#
# Like the SBI branch plan: who is left to message near each centre, two campaigns a day
# (Haryana at 10:30 AM, Punjab at 12:30 PM, the plan of 17 Nov), up to CAMPAIGN_CAP people
# each, no campaign on Sunday. Only shops labelled CSPs near DCs (Business.near_dc).

NEAR_DC_TIMES = {"haryana": "10:30 AM", "punjab": "12:30 PM"}
NEAR_DC_DAYS = 7


def near_dc_plan(db: Session, book: dict) -> Optional[dict]:
    from src.models import Job

    centres = {l.location_id: l for l in db.query(Location).filter(Location.source_dataset == "sbi_csp_centre")}
    if not centres:
        return None
    stages = [k for k, _ in ci.STAGES]
    facts = book.get("_facts") or []
    overall = {k: _rate(sum(f.get(k, 0) for f in facts), len(facts)) for k in stages}
    messaged = {_last10(p) for (p,) in db.query(WhatsAppCampaignRecipient.phone)}
    left: Dict[str, Counter] = {}
    seen = set()
    q = (db.query(Business.phone, Business.category, Job.location_id, Business.state)
         .join(Job, Job.job_id == Business.job_id)
         .filter(Business.near_dc.is_(True), Business.is_valid.is_(True), CONTACTABLE, NOT_PARTNER,
                 Business.phone.isnot(None)))
    other: Dict[str, Counter] = {}
    for phone, category, loc_id, state in q:
        d = _last10(phone)
        if len(d) != 10 or d[0] not in "6789" or d in messaged or d in seen:
            continue
        seen.add(d)
        if loc_id in centres:
            left.setdefault(loc_id, Counter())[category or "Unknown"] += 1
        else:
            # Found again by a centre's search, kept with an earlier search's place.
            other.setdefault((state or "").strip().lower(), Counter())[category or "Unknown"] += 1

    cap = min(campaign_approval_cap(), CAMPAIGN_MAX)
    now_ist = datetime.now(timezone.utc).astimezone(IST)
    # Counted before the campaigns below use the counters up.
    left_by_state: Counter = Counter()
    for loc_id, c in left.items():
        left_by_state[(centres[loc_id].state or "").strip().title()] += sum(c.values())
    for state, c in other.items():
        left_by_state[state.title()] += sum(c.values())
    rows = []
    for loc_id, l in centres.items():
        c = left.get(loc_id, Counter())
        rows.append({"centre": (l.anchor_name or "").split(" (")[0], "code": l.pin_basis, "pincode": l.pincode if (l.pincode or "").isdigit() else None,
                     "district": l.district, "subdistrict": l.tehsil, "state": l.state, "left": sum(c.values()),
                     "_pool": Counter(c)})
    rows.sort(key=lambda r: (-r["left"], r["centre"]))
    by_state: Dict[str, List[dict]] = {}
    for r in rows:
        by_state.setdefault((r["state"] or "").strip().lower(), []).append(r)

    def campaign(state: str, at: str) -> List[dict]:
        need, slots = cap, []
        extra = other.get(state, Counter())
        for r in by_state.get(state, []):
            have = sum(r["_pool"].values())
            if need <= 0 or not have:
                continue
            take = min(need, have)
            kinds, got = [], 0
            for cat, n in r["_pool"].most_common():
                if got >= take:
                    break
                use = min(n, take - got)
                kinds.append({"category": cat, "people": use})
                r["_pool"][cat] -= use
                got += use
            r["_pool"] += Counter()
            slots.append({"centre": r["centre"], "code": r["code"], "pincode": r["pincode"], "district": r["district"],
                          "subdistrict": r["subdistrict"], "state": r["state"], "people": take, "kinds": kinds[:4],
                          "time": at, "expect": {k: round(take * overall[k], 2) for k in stages}})
            need -= take
        if need > 0 and sum(extra.values()):
            take = min(need, sum(extra.values()))
            kinds, got = [], 0
            for cat, n in extra.most_common():
                if got >= take:
                    break
                use = min(n, take - got)
                kinds.append({"category": cat, "people": use})
                extra[cat] -= use
                got += use
            extra += Counter()
            slots.append({"centre": "Other shops these searches found", "code": None, "pincode": None, "district": None,
                          "subdistrict": None, "state": state.title(), "people": take, "kinds": kinds[:4], "time": at,
                          "expect": {k: round(take * overall[k], 2) for k in stages}})
        return slots

    days, day = [], now_ist.date()
    while len(days) < NEAR_DC_DAYS and day <= now_ist.date() + timedelta(days=NEAR_DC_DAYS * 2):
        if day.weekday() != 6:
            slots = []
            for state, at in NEAR_DC_TIMES.items():
                hh, mm = (10, 30) if at.startswith("10") else (12, 30)
                if day == now_ist.date() and (now_ist.hour, now_ist.minute) >= (hh, mm):
                    continue
                slots += campaign(state, at)
            if slots:
                days.append(_branch_day(day, now_ist.date(), slots, stages))
            elif not any(sum(r["_pool"].values()) for r in rows) and not any(sum(c.values()) for c in other.values()):
                break
        day += timedelta(days=1)
    for r in rows:
        r.pop("_pool", None)
    return {
        "days": days,
        "centres": rows,
        "send_times": NEAR_DC_TIMES,
        "cap": cap,
        "left": len(seen),
        "left_by_state": {s: n for s, n in left_by_state.items() if s and n},
        "week_people": sum(d["people"] for d in days),
        "week_expect": {k: round(sum(d["expect"][k] for d in days), 2) for k in stages},
        "overall_rates": overall,
        "judged_on": book["judged_on"],
        "judged_on_label": ci.STAGE_LABELS[book["judged_on"]],
    }


def campaign_approval_cap() -> int:
    """The most one campaign sends without a second approval (199 while approval starts at 200)."""
    from src.services import campaign_approval
    approval = campaign_approval.approval_min()
    return approval - 1 if approval > CAMPAIGN_MIN else CAMPAIGN_MAX


def plan(db: Session) -> dict:
    """The whole plan: goal, funnel, warm people, targets, creative lessons and next steps."""
    facts = ci.load_facts(db)
    book = ci.playbook(db, facts)
    book["_facts"] = facts
    book["_db"] = db
    people = _people(db)
    ctx = business_context.load()
    summary = business_context.summarise(ctx) if ctx else None
    g = goal(db, people, facts, summary)
    f = funnel(db, people, facts)
    warm = warm_people(people)
    pool = _untapped(db)
    t = targets(db, book, pool)
    c = creative(book)
    out = beyond(pool)
    return {
        "advertise": advertise(db, people, pool, c.get("showcase")),
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "goal": g,
        "business": summary,
        "funnel": f,
        "warm_people": warm,
        "judged_on": book["judged_on"],
        "judged_on_label": book["judged_on_label"],
        "stages": book["stages"],
        "targets": t,
        "creative": c,
        "beyond": out,
        "next_campaign": next_campaign(db, g, book, t, pool),
        "branch_plan": branch_plan(db, g, book),
        "near_dc_plan": near_dc_plan(db, book),
        "next_steps": next_steps(g, f, warm, t, c, book, out),
    }


def _beyond_text(out: Optional[dict]) -> str:
    """The plan's Kiosk KAI part, for a template agent: where leads are wanted, and how they fare after us."""
    if not out:
        return ""
    form = out["form"]["autogmap"]
    places = ", ".join(f"{d['district'].title()} ({d['state']})" for d in out["need_campaign"][:5])
    return (f"\nAFTER US (Kiosk KAI): on the Kiosk Application Form, {form['leads']} applications came from AutoGMap "
            f"in 30 days, {form['qualified']} qualified. "
            + (f"Eko's targeting sheet needs campaigns in {places}: write for owners there (their language, their trade)."
               if places else ""))


def agent_brief(db: Session) -> str:
    """The plan, told to a template agent: the goal and what to write for it."""
    try:
        p = plan(db)
    except Exception:
        import logging
        logging.getLogger("gmap_scraper.growth_plan").exception("growth_plan event=BRIEF_FAILED")
        return ""
    g, c = p["goal"], p["creative"]

    def lines(dim: str, label: str) -> str:
        rows = c.get(dim) or []
        if not rows:
            return f"- {label}: no results yet"
        return f"- {label}: " + "; ".join(
            f"“{r['value']}” {r['success']} of {r['sent']} ({verdict(r)}"
            f"{', one campaign only: could be its place or timing' if r['campaigns'] == 1 else ''})"
            for r in rows[:4])

    def verdict(r: dict) -> str:
        if r["confidence"] in ("strong", "likely") and r["direction"] in ("better", "worse"):
            return f"{'proven' if r['confidence'] == 'strong' else 'likely'} {r['direction']} than the rest"
        return r["confidence"].replace("_", " ")

    leak = p["funnel"]["biggest_leak"]
    why = " ".join(g.get("reasoning") or [])
    # The Plan tab's "What to do next", less the call list: it names people,
    # and calling them is the team's job, not a template's.
    steps = "\n".join(f"- {st['title']}: {st['detail']} ({st['why']})"
                      for st in p["next_steps"] if st["icon"] != "call") or "- nothing yet"
    return f"""{business_context.process_text(p.get('business'))}

THE GOAL — read this first. Eko earns from LEADS: business owners who tap Interested, qualify (PIN in our area, 12th pass or more, can invest ₹3–5 lakh) and submit complete, correct documents, so the branch and LHO approve them. Your goal for {g['label']}, which you set from the numbers above: {g['target']} leads; we have {g['leads']}, with {g['days_left']} days left. Why: {why} A template that gets many replies from people who cannot qualify does not help. Write to win QUALIFIED owners: established shops and agencies with capital and an educated owner, and be honest that it is an investment-backed business.

WHAT MOVED PEOPLE SO FAR (judged on “{p['judged_on_label']}”, the furthest step with enough data; 'too early' means not proven yet):
{lines('angle', 'Message angle')}
{lines('layout', 'Poster layout')}
{lines('image_headline', 'Image headline')}
{lines('language_match', 'Language')}
{lines('body_length', 'Message length')}
WHERE PEOPLE DROP OUT: {(leak['label'] + ' — ' + leak['advice']) if leak else 'not enough data yet'}{_beyond_text(p.get('beyond'))}
NOT TRIED YET (worth testing): angles {', '.join(c['untried_angles'][:4]) or 'none'}; layouts {', '.join(c['untried_layouts']) or 'none'}.
WHAT TO DO NEXT, the plan's own suggestions (Campaign Insights, Plan tab), most effective first. Follow the ones about templates, and write for the places and kinds of business they name (their language, their trade):
{steps}
Build on what moved people, avoid what did not, and when nothing is proven, make this template different from the ones above so it teaches us something. Every word on the image must be spelled correctly in its script, short, and readable at a glance."""
