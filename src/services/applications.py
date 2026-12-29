"""
Applications: the people who started onboarding through the WhatsApp bot.

The bot keeps each person's answers on their conversation (bot_data): the PIN
check, education, franchise background and whether they can invest ₹3–5 lakh,
and the documents they upload are OnboardingDocument rows. An application is
read from those, so it is always as current as the chat itself.

Qualification, as the team defined it:
- PIN qualified: the PIN is within our area.
- Strongly qualified: PIN qualified, at least 12th / Diploma, and Yes to ₹3–5 lakh.
- Not qualified: the PIN is outside our area, education is below 12th, or
  they cannot invest. Someone part-way through is none of these yet.
"""
import os
import re
import time
import uuid
from typing import Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from src.models import Business
from src.models.application import ApplicationComment, ApplicationRemoval
from src.models.inbox import DocumentFile, OnboardingDocument, WhatsAppConversation, WhatsAppMessage
from src.models.location import Location
from src.models.sbi_branch import SbiBranch
from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
from src.services import inbox, pincode_coverage
from src.services.geo_validator import haversine_distance
from src.services import onboarding_bot as bot

# The steps of the onboarding flow.
ONBOARDING_STEPS = {
    bot.AWAIT_PIN, bot.AWAIT_EDUCATION, bot.AWAIT_FRANCHISE, bot.NOT_ELIGIBLE,
    bot.AWAIT_INVEST, bot.AWAIT_DOCS, bot.AWAIT_UPLOAD, bot.SUBMITTED,
    bot.NOT_SERVED, bot.NOT_INVESTING,
    bot.ESAF_OFFERED, bot.ESAF_DETAILS, bot.ESAF_INTERESTED, bot.ESAF_DECLINED, bot.ESAF_REGISTRATION,
}
# "10" is ESAF's 10th or 11th pass (29 Dec 2026).
QUALIFICATION = {"10": "10th / 11th", "12": "12th / Diploma", "grad": "Graduate / Post-Grad", "other": "Below 12th"}
DOC_LABELS = bot.DOCUMENT_LABELS
REQUIRED_KEYS = [d["key"] for d in bot.REQUIRED_DOCUMENTS]


# Asking for personal guidance is a response to a campaign too, and is counted
# as an application (the team's call, 2026-10-15); its stage says which it is.
GUIDANCE_STEPS = {bot.GUIDANCE_QA, bot.AWAIT_WEBINAR, bot.AWAIT_AVAILABILITY, bot.WEBINAR_CONFIRMED, bot.WEBINAR_AVAILABILITY}


def is_application(conv: WhatsAppConversation) -> bool:
    data = conv.bot_data or {}
    if conv.documents_submitted_at or data.get("coverage") or data.get("education"):
        return True
    if conv.bot_step in ONBOARDING_STEPS or conv.bot_step in GUIDANCE_STEPS:
        return True
    if conv.bot_step == bot.CHOOSE_LANG and data.get("next") in (bot.ONBOARD, bot.WEBINAR):
        return True
    # A PIN asked for too many times hands over to a person mid-application.
    return conv.bot_step == bot.HANDOVER and "pin_attempts" in data


# SBI takes people within this distance of one of our SBI branches' PIN codes (the user,
# 19 Nov 2026). Before, "served" meant near any of our scraping locations, all over India.
SBI_RADIUS_KM = 20


def _served(conv: WhatsAppConversation) -> Optional[bool]:
    """
    Whether their PIN is in our SBI area: within SBI_RADIUS_KM of one of our SBI branches, or
    near an SBI-allocated CSP centre (CSPs near DCs). Worked out when Applications loads and kept
    on the chat as sbi_area, for their current PIN; until then, the bot's own check.
    """
    data = conv.bot_data or {}
    coverage = data.get("coverage")
    pin = (coverage or {}).get("pincode") or (data.get("typed_pin") or {}).get("pincode")
    area = data.get("sbi_area") or {}
    if pin and area.get("pin") == pin and "ok" in area:
        return bool(area["ok"])
    if not coverage:
        return None
    if "served" in coverage:
        return bool(coverage["served"])
    # Recorded before the PIN result was kept: only a not-served PIN ends there.
    return conv.bot_step != bot.NOT_SERVED


NOT_SBI = "Not qualified for SBI branch code"


def qualify(conv: WhatsAppConversation) -> Dict:
    data = conv.bot_data or {}
    served = _served(conv)
    education = data.get("education")
    can_invest = data.get("can_invest")
    # Said yes to ESAF's banking agent, which needs no big investment: the investment no
    # longer rules them out, and they are marked as for ESAF (the user, 12 Nov 2026).
    esaf = data.get("esaf") is True
    # The lead's bank (29 Dec 2026): an ESAF campaign's lead is asked no PIN and needs 10th pass and
    # the ₹2,100 registration agreed; an HDFC campaign's lead is asked no investment.
    partner = bot.partner_of(conv)
    from_esaf_campaign = data.get("partner") == "esaf"
    reasons = []
    if served is False:
        reasons.append(NOT_SBI)
    if education == "other" and partner != "hdfc":
        reasons.append("Below 10th" if from_esaf_campaign else "Below 12th")
    if can_invest is False and not esaf:
        reasons.append("Cannot invest ₹3–5 lakh")
    if from_esaf_campaign:
        strong = education in bot.ESAF_PASSES and data.get("registration_ok") is True
    elif partner == "hdfc":
        strong = bool(served) and bool(education)
    else:
        strong = bool(served) and education in (bot.ESAF_PASSES if esaf else ("12", "grad")) and (can_invest is True or esaf)
    tag = {"esaf": " · ESAF", "hdfc": " · HDFC"}.get(partner, "")
    return {
        "pin_qualified": served is True,
        "strongly_qualified": strong,
        "not_qualified": bool(reasons),
        "not_qualified_reasons": reasons,
        # Outside the branch area alone: still going, for another proposal.
        "other_proposal": served is False and education != "other",
        "verdict": "Strongly qualified" + tag if strong else (NOT_SBI if reasons == [NOT_SBI] else "Not qualified" if reasons
                   else ("PIN qualified" + tag if served else "In progress")),
        "esaf": esaf,
        "partner": partner,
    }


def _sources(db: Session, phones: List[str]) -> Dict[str, Dict]:
    """The latest campaign that reached each number, and the business it went to."""
    if not phones:
        return {}
    rows = (
        db.query(WhatsAppCampaignRecipient, WhatsAppCampaign, Business)
        .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == WhatsAppCampaignRecipient.campaign_id)
        .outerjoin(Business, Business.business_id == WhatsAppCampaignRecipient.business_id)
        .filter(WhatsAppCampaignRecipient.phone.in_(phones),
                WhatsAppCampaignRecipient.provider_message_id.isnot(None))
        .order_by(WhatsAppCampaign.created_at)
        .all()
    )
    out = {}
    for r, c, b in rows:  # later campaigns overwrite earlier ones
        sheet = {str(k).strip().lower(): v for k, v in (r.variables or {}).items()} if isinstance(r.variables, dict) else {}
        # The business's Google Maps category, the persona it was found as; for
        # a campaign sent from an uploaded sheet, the sheet's own category column.
        category = (b.category if b else None) or sheet.get("category") or sheet.get("persona")
        out[r.phone] = {"campaign": c.name, "business_name": (b.name if b else None) or r.name,
                        "category": category, "district": b.district if b else None,
                        "state": b.state if b else None,
                        "near_dc": bool(b and getattr(b, "near_dc", False))}
    return out


# The SBI-allocated CSP centres in the DCs' districts (17 Nov 2026), saved as locations of
# their own; a lead whose PIN lies within this distance of one is a "CSP near DC".
CSP_CENTRE_DATASET = "sbi_csp_centre"
CSP_CENTRE_KM = 10


def _csp_centres(db: Session) -> List[Dict]:
    return [{"name": (l.anchor_name or "").split(",")[0], "code": l.pin_basis, "coords": (l.latitude, l.longitude)}
            for l in db.query(Location).filter(Location.source_dataset == CSP_CENTRE_DATASET,
                                               Location.latitude.isnot(None))]


def _near_centre(centres: List[Dict], coords: Optional[List[float]]) -> Optional[Dict]:
    """The CSP centre within CSP_CENTRE_KM of a PIN, nearest first; None if none is."""
    if not coords or not centres:
        return None
    km, best = min(((haversine_distance(coords[0], coords[1], *c["coords"]), c) for c in centres),
                   key=lambda pair: pair[0])
    return {"name": best["name"], "code": best["code"], "distance_km": round(km, 1)} if km <= CSP_CENTRE_KM else None


# PINs looked up per page load, at most, and for how long: India Post can be
# slow, and whatever is left is filled in on the next load.
GEO_LOOKUPS_PER_LOAD = 15
GEO_SECONDS_PER_LOAD = 20
# A PIN the geocoders could not place is not asked about again on every load (24 Dec 2026, the
# latency review): each try waits on OpenStreetMap's one-a-second pacing and India Post, and the
# Qualified leads page spent over a second on one such PIN each time it opened. It is retried
# after GEO_RETRY_SECONDS instead; a PIN that was placed is kept on the conversation as before.
GEO_RETRY_SECONDS = 30 * 60
_geo_misses: Dict[str, float] = {}


def _typed_pins(db: Session, convs: List[WhatsAppConversation]) -> Dict[str, str]:
    """
    The PIN each person last typed in the chat, for those the bot holds none for.

    The bot keeps a PIN only once it has placed it on the map; one it could
    not place is asked for again and not kept, though the person did give it.
    """
    missing = [c.phone for c in convs if not ((c.bot_data or {}).get("coverage") or {}).get("pincode")]
    if not missing:
        return {}
    found: Dict[str, str] = {}
    rows = (db.query(WhatsAppMessage.phone, WhatsAppMessage.body)
            .filter(WhatsAppMessage.phone.in_(missing), WhatsAppMessage.direction == "IN",
                    WhatsAppMessage.body.isnot(None))
            .order_by(WhatsAppMessage.created_at.desc()).all())
    for phone, body in rows:
        if phone not in found:
            pin = _standalone_pin(body)
            if pin:
                found[phone] = pin
    return found


# Six digits standing on their own ("363520", "363 520", "pin 363520"), not
# inside a longer code: "1A851679" is a CSP code, not PIN 851679.
_STANDALONE_PIN = re.compile(r"(?<![0-9A-Za-z])([1-9][0-9]{5})(?![0-9A-Za-z])")


def _standalone_pin(text: Optional[str]) -> Optional[str]:
    match = _STANDALONE_PIN.search(re.sub(r"(?<=\d)[\s-](?=\d)", "", text or ""))
    return match.group(1) if match else None


def _pin_coords(db: Session, pin: str) -> Optional[List[float]]:
    """A PIN's coordinates: our own location list first, then the geocoder."""
    loc = db.query(Location).filter(Location.pincode == pin, Location.latitude.isnot(None)).first()
    if loc:
        return [loc.latitude, loc.longitude]
    try:
        lat, lng = pincode_coverage.locate(pin)
    except LookupError:
        return None
    return [lat, lng]


def _fill_geography(db: Session, convs: List[WhatsAppConversation], typed: Dict[str, str]) -> None:
    """
    Gives each application's PIN its state, district, tehsil and coordinates, once.

    The PIN is the one the person gave in the chat. The bot's "place" is the
    nearest of our target PINs, not their own area, so the PIN itself is
    looked up and the answer kept on the conversation (beside the bot's
    check, or under typed_pin for a PIN the bot could not place). The
    coordinates find the nearest SBI branch. Unknown PINs are retried on a
    later load.
    """
    started, looked_up, changed = time.monotonic(), 0, False
    for conv in convs:
        data = conv.bot_data or {}
        coverage = data.get("coverage") or {}
        key, pin = ("coverage", coverage.get("pincode")) if coverage.get("pincode") else ("typed_pin", typed.get(conv.phone))
        held = data.get(key) or {}
        if held.get("pincode") != pin:
            held = {k: v for k, v in held.items() if k not in ("geo", "coords")}
        if not pin or (held.get("geo") and held.get("coords")):
            continue
        missed_at = _geo_misses.get(pin)
        if missed_at is not None and time.monotonic() - missed_at < GEO_RETRY_SECONDS:
            continue
        if looked_up >= GEO_LOOKUPS_PER_LOAD or time.monotonic() - started > GEO_SECONDS_PER_LOAD:
            break
        looked_up += 1
        found = {}
        geo = held.get("geo") or pincode_coverage.geography(db, pin)
        if geo:
            found["geo"] = geo
        coords = held.get("coords") or _pin_coords(db, pin)
        if coords:
            found["coords"] = coords
        if geo and coords:
            _geo_misses.pop(pin, None)
        else:
            _geo_misses[pin] = time.monotonic()
        if found:
            conv.bot_data = {**data, key: {**held, "pincode": pin, **found}}
            flag_modified(conv, "bot_data")
            changed = True
    if changed:
        db.commit()


def _interest(db, conv, said: Optional[int] = None) -> Optional[Dict]:
    from src.services import interest_rules
    return interest_rules.of(db, conv, said)


def _branches(db: Session) -> List[Dict]:
    """The SBI branches with their PIN's coordinates, from our location list."""
    coords = {l.pincode: (l.latitude, l.longitude) for l in db.query(Location)
              .filter(Location.pincode.in_(db.query(SbiBranch.pincode)), Location.latitude.isnot(None))}
    return [{"branch_code": b.branch_code, "branch_name": b.branch_name, "ao": b.module,
             "pincode": b.pincode, "coords": coords[b.pincode]}
            for b in db.query(SbiBranch).all() if b.pincode in coords]


# Only the branches the bank gave us are known (Gujarat and Chandigarh so
# far), so the nearest of them can be states away: a Mohali lead was put at
# Viramgam. Past this distance it is not their branch, and none is given.
BRANCH_MAX_KM = 50


def nearest_any_branch(branches: List[Dict], coords: Optional[List[float]]) -> Optional[Dict]:
    """The nearest of our SBI branches however far, with its distance; None without coordinates."""
    if not coords or not branches:
        return None
    km, best = min(((haversine_distance(coords[0], coords[1], *b["coords"]), b) for b in branches),
                   key=lambda pair: pair[0])
    return {k: v for k, v in best.items() if k != "coords"} | {"distance_km": round(km, 1)}


def _nearest_branch(branches: List[Dict], coords: Optional[List[float]]) -> Optional[Dict]:
    """The SBI branch nearest a PIN, and how far it is; None if none of ours is within BRANCH_MAX_KM."""
    if not coords or not branches:
        return None
    km, best = min(((haversine_distance(coords[0], coords[1], *b["coords"]), b) for b in branches),
                   key=lambda pair: pair[0])
    if km > BRANCH_MAX_KM:
        return None
    return {k: v for k, v in best.items() if k != "coords"} | {"distance_km": round(km, 1)}


def _iso(value) -> Optional[str]:
    value = inbox.aware(value)
    return value.isoformat() if value else None


def list_applications(db: Session, removed: bool = False, with_kiosk: bool = False) -> Dict:
    """Every application with its qualification, stage, documents and comments, and the totals.
    with_kiosk (the Applications tab) adds the Kiosk form's leads; other callers get DISHA's rows only."""
    removals = {r.phone: r for r in db.query(ApplicationRemoval).all()}
    candidates = [c for c in db.query(WhatsAppConversation)
                  .filter((WhatsAppConversation.bot_step.isnot(None)) | (WhatsAppConversation.documents_submitted_at.isnot(None)))
                  .all() if is_application(c)]
    # Only people an AutoGMap campaign reached, as the bot itself now answers
    # only them: the business number is shared, and before that rule the bot
    # also took in other teams' contacts (an existing CSP asking about his
    # balance showed up as an application).
    ours = inbox.campaign_phones(db, [c.phone for c in candidates])
    convs = [c for c in candidates if c.phone in ours and ((c.phone in removals) == removed)]
    phones = [c.phone for c in convs]
    typed = _typed_pins(db, convs)
    _fill_geography(db, convs, typed)

    docs: Dict[str, List] = {}
    for d in (db.query(OnboardingDocument).filter(OnboardingDocument.phone.in_(phones))
              .order_by(OnboardingDocument.uploaded_at).all() if phones else []):
        docs.setdefault(d.phone, []).append(d)
    # Which still have their file: in DISHA's database (document_files), or an older one on disk.
    all_docs = [d for ds in docs.values() for d in ds]
    stored = {i for (i,) in db.query(DocumentFile.document_id).filter(
        DocumentFile.document_id.in_([d.document_id for d in all_docs]))} if all_docs else set()
    stored |= {d.document_id for d in all_docs if d.stored_path and not d.stored_path.startswith("db:")
               and os.path.isfile(d.stored_path)}
    comments: Dict[str, List] = {}
    for c in (db.query(ApplicationComment).filter(ApplicationComment.phone.in_(phones))
              .order_by(ApplicationComment.created_at).all() if phones else []):
        comments.setdefault(c.phone, []).append(c)
    sources = _sources(db, phones)
    branches = _branches(db)
    centres = _csp_centres(db)
    # When the lead came in: their first message or button tap to us.
    # And how many messages they sent us (for the interest rules), in the same query.
    first_in, said = {}, {}
    for phone, first, count in (db.query(WhatsAppMessage.phone, func.min(WhatsAppMessage.created_at),
                                         func.count(WhatsAppMessage.message_id))
                                .filter(WhatsAppMessage.phone.in_(phones), WhatsAppMessage.direction == "IN")
                                .group_by(WhatsAppMessage.phone).all() if phones else []):
        first_in[phone], said[phone] = first, count

    items = []
    area_changed = False
    for conv in convs:
        data = conv.bot_data or {}
        coverage = data.get("coverage") or {}
        # The PIN as given in the chat: the one the bot checked, else the
        # last one they typed.
        typed_pin = typed.get(conv.phone)
        pin_info = coverage if coverage.get("pincode") else (data.get("typed_pin") or {})
        current = pin_info.get("pincode") in (coverage.get("pincode"), typed_pin)
        geo = (pin_info.get("geo") if current else None) or {}
        coords = pin_info.get("coords") if current else None
        near_branch = _nearest_branch(branches, coords)
        near_centre = _near_centre(centres, coords)
        if coords and pin_info.get("pincode") and (branches or centres):
            ok = bool(near_branch and near_branch["distance_km"] <= SBI_RADIUS_KM) or near_centre is not None
            area = {"pin": pin_info["pincode"], "ok": ok,
                    "km": near_branch["distance_km"] if near_branch else None}
            if data.get("sbi_area") != area:
                conv.bot_data = {**data, "sbi_area": area}
                flag_modified(conv, "bot_data")
                area_changed = True
        q = qualify(conv)
        mine = docs.get(conv.phone, [])
        # A document from DigiLocker fills its row as an upload does.
        have = bot.rows_done(d.doc_type for d in mine)
        items.append({
            "phone": conv.phone,
            "name": conv.profile_name,
            "pincode": coverage.get("pincode") or typed_pin,
            # True when the bot never placed it (it asked again); shown as given.
            "pincode_unchecked": not coverage.get("pincode") and bool(typed_pin),
            "state": geo.get("state"),
            "district": geo.get("district"),
            "tehsil": geo.get("tehsil"),
            # The nearest of our target PINs and how far it is, from the bot's check.
            "place": coverage.get("place"),
            "distance_km": coverage.get("distance_km"),
            # The SBI branch nearest their PIN: its code, name, AO and how far.
            "sbi_branch": near_branch,
            # Within SBI_RADIUS_KM of that branch (or near a CSP centre): in our SBI area.
            "sbi_area_km": SBI_RADIUS_KM,
            # The nearest of our SBI branches however far (for the Summary page): code, AO, km.
            "nearest_sbi": nearest_any_branch(branches, coords),
            # "CSPs near DCs" (17 Nov 2026): the campaign reached them as one, or their PIN
            # is within CSP_CENTRE_KM of an SBI-allocated CSP centre in a DC's district.
            "csp_centre": near_centre,
            "near_dc": bool((sources.get(conv.phone) or {}).get("near_dc")) or near_centre is not None,
            "category": (sources.get(conv.phone) or {}).get("category"),
            "qualification": QUALIFICATION.get(data.get("education")),
            "franchise_background": data.get("franchise"),
            "can_invest": data.get("can_invest"),
            "language": data.get("lang"),
            "stage": bot.STEP_LABELS.get(conv.bot_step, conv.bot_step or "—"),
            "bot_step": conv.bot_step,
            **q,
            "documents": [{"document_id": d.document_id, "type": d.doc_type,
                           "label": DOC_LABELS.get(d.doc_type, d.doc_type), "name": d.original_name,
                           "content_type": d.content_type, "size_bytes": d.size_bytes,
                           "available": d.document_id in stored,
                           "drive_url": d.drive_url, "uploaded_at": _iso(d.uploaded_at),
                           # An Aadhaar not masked yet (as document_store.needs_mask, 12 Dec 2026).
                           "needs_mask": "aadhaar" in (d.doc_type or "") and d.masked_at is None,
                           "masked_at": _iso(d.masked_at),
                           # "auto": masked by aadhaar_mask, for a person to check.
                           "masked_by_auto": d.masked_by == "auto"} for d in mine],
            "documents_count": len(have & {d["key"] for d in bot.documents_for(conv)}),
            "documents_total": len(bot.documents_for(conv)),
            "required_documents_done": all(d["key"] in have for d in bot.required_for(conv)),
            "drive_folder_url": conv.drive_folder_url,
            # Which programme the lead is for (19 Nov 2026): "sbi" ("For SBI") unless they chose ESAF.
            # HDFC's since 29 Dec 2026, from its campaign or "Interested in HDFC".
            "programme": "esaf" if (q.get("esaf") or conv.disposition == "int_esaf")
                         else "hdfc" if (q.get("partner") == "hdfc" or conv.disposition == "int_hdfc") else "sbi",
            "disposition": conv.disposition,
            # How interested they are: by rules from what they did (interest_rules, 20 Nov 2026).
            "interest": _interest(db, conv, said.get(conv.phone, 0)),
            "submitted": conv.documents_submitted_at is not None,
            "submitted_at": _iso(conv.documents_submitted_at),
            "started_at": _iso(conv.created_at),
            "lead_at": _iso(first_in.get(conv.phone) or conv.created_at),
            "last_message_at": _iso(conv.last_message_at),
            "source": sources.get(conv.phone),
            "comments": _comments(comments.get(conv.phone, []), conv),
            # When the disposition last changed: a comment's suggestion shows only after it.
            "disposition_at": _iso(conv.disposition_at),
            "removed": conv.phone in removals,
            "removed_by": removals[conv.phone].removed_by if conv.phone in removals else None,
        })
    if area_changed:
        db.commit()
    # The Kiosk form's leads (11 Dec 2026): joined to these rows by mobile, the rest as rows of
    # their own; none on the Removed list, which is DISHA's.
    from src.services import kiosk_form_leads
    if with_kiosk:
        kiosk = kiosk_form_leads.merge(items, include_form_only=not removed)
        # Notes on the form-only rows, written through the partner API (30 Dec 2026).
        only = [a for a in items if a["origin"] == "kiosk" and (a.get("kiosk") or {}).get("id") is not None]
        notes = kiosk_comments(db, [str(a["kiosk"]["id"]) for a in only])
        for a in only:
            a["comments"] = notes.get(str(a["kiosk"]["id"]), [])
    else:
        kiosk = None
        for a in items:
            a["origin"], a["kiosk"] = "disha", None
    items.sort(key=lambda a: a["last_message_at"] or "", reverse=True)

    ours = [a for a in items if a["origin"] == "disha"]
    stats = {
        "total": len(ours),
        "pin_qualified": sum(a["pin_qualified"] for a in ours),
        "strongly_qualified": sum(a["strongly_qualified"] for a in ours),
        "not_qualified": sum(a["not_qualified"] for a in ours),
        "submitted": sum(a["submitted"] for a in ours),
        "esaf": sum(a["programme"] == "esaf" for a in ours),
        "removed": len(removals) if not removed else len(ours),
        # The form's own counts; the totals above are DISHA's WhatsApp applications only.
        "kiosk": kiosk,
    }
    return {"stats": stats, "items": items}


def _conversation(db: Session, phone: str) -> WhatsAppConversation:
    conv = db.get(WhatsAppConversation, phone)
    if conv is None or not is_application(conv):
        raise LookupError("No such application")
    return conv


def _comments(rows: list, conv) -> list:
    """The team's comments, oldest first; the newest carries the disposition it points to (3 Dec 2026),
    when it is not the one the lead already has and nobody changed the disposition after it."""
    from src.services import comment_dispositions
    from src.services import dispositions as dz
    out = [{"comment_id": c.comment_id, "body": c.body, "author": c.author, "created_at": _iso(c.created_at),
            "suggestion": None,
            # What the note's words set (12 Dec 2026), and whether Undo can still put back what was there.
            "applied": ({"key": c.applied_disposition, "label": dz.label(c.applied_disposition),
                         "phrase": c.applied_phrase} if c.applied_disposition else None),
            "undone": c.undone_at is not None,
            "can_undo": bool(c.applied_disposition and c.undone_at is None
                             and dz.normalise(conv.disposition) == c.applied_disposition)} for c in rows]
    if rows:
        last = rows[-1]
        changed = inbox.aware(conv.disposition_at)
        if not changed or changed < inbox.aware(last.created_at):
            out[-1]["suggestion"] = comment_dispositions.suggest(last.body, conv.disposition)
    return out


def add_comment(db: Session, phone: str, body: str, author: str) -> ApplicationComment:
    _conversation(db, phone)
    # Stamped here to the microsecond, so comments added in quick succession
    # keep their order.
    comment = ApplicationComment(comment_id=uuid.uuid4().hex, phone=phone, body=body.strip(), author=author,
                                 created_at=inbox.now())
    db.add(comment)
    db.commit()
    return comment


def comment(db: Session, phone: str, body: str, author: str, by: str) -> dict:
    """
    A note on an application, as the Applications tab adds it (and the partner API, routers/partner_leads):
    the disposition its words point to is set at once, as the person who wrote it (12 Dec 2026, Mansi;
    before, it was only suggested for a click). Changed like any other if wrong. The last thing the
    note says decides; the other readings come back as "also" (comment_dispositions).
    """
    from src.services import comment_dispositions
    c = add_comment(db, phone, body, author)
    conv = _conversation(db, phone)
    found = comment_dispositions.suggest(c.body, conv.disposition, taught=comment_dispositions.learned(db))
    applied = None
    if found:
        apply_note(db, phone, c, found, by)
        applied = found
    return {"comment_id": c.comment_id, "body": c.body, "author": c.author,
            "created_at": _iso(c.created_at), "suggestion": None, "applied": applied,
            "can_undo": bool(applied)}


def kiosk_comments(db: Session, lead_ids: List[str]) -> Dict[str, List[Dict]]:
    """lead id -> the notes on a Kiosk form lead with no DISHA application (KioskLeadComment), oldest
    first, in the shape of an application's comments. None of them sets a disposition: such a lead
    has no DISHA chat to set one on."""
    from src.models.application import KioskLeadComment
    out: Dict[str, List[Dict]] = {}
    if not lead_ids:
        return out
    for c in (db.query(KioskLeadComment).filter(KioskLeadComment.lead_id.in_(lead_ids))
              .order_by(KioskLeadComment.created_at).all()):
        out.setdefault(c.lead_id, []).append(
            {"comment_id": c.comment_id, "body": c.body, "author": c.author, "created_at": _iso(c.created_at),
             "suggestion": None, "applied": None, "undone": False, "can_undo": False})
    return out


def add_kiosk_comment(db: Session, lead_id: str, body: str, author: str):
    from src.models.application import KioskLeadComment
    c = KioskLeadComment(comment_id=uuid.uuid4().hex, lead_id=str(lead_id), body=body.strip(), author=author,
                         created_at=inbox.now())
    db.add(c)
    db.commit()
    return c


def apply_note(db: Session, phone: str, comment: ApplicationComment, found: dict, by: str) -> dict:
    """
    Set the disposition a note's words point to, as the person who wrote it, and remember what
    the lead had before, so Undo can put it back exactly (12 Dec 2026).
    """
    from datetime import datetime as _dt
    from src.services import handover
    conv = _conversation(db, phone)
    comment.previous_disposition = conv.disposition
    comment.previous_by, comment.previous_at = conv.disposition_by, conv.disposition_at
    comment.previous_note = conv.disposition_note
    at = _dt.fromisoformat(found["at"]) if found.get("at") else None
    note = f"From a comment by {comment.author}: {comment.body}"[:500]
    handover.record(db, conv, found["key"], by, note, at=at, from_note=True)
    comment.applied_disposition, comment.applied_phrase = found["key"], (found.get("phrase") or "")[:200] or None
    comment.applied_at = inbox.now()
    db.commit()
    return handover.current(conv)


UNDO_WINDOW_SECONDS = 120


def undo_note(db: Session, comment_id: str, by: str) -> dict:
    """
    Put back the disposition the lead had before a note set one: its follow-ups not yet done are
    cancelled, the ones it replaced come back, and a do-not-contact it added is lifted. A message
    it already sent cannot be taken back. Refused once the disposition has changed again.
    """
    from datetime import timedelta
    from src.models.inbox import FollowUp
    from src.services import dispositions as dz, handover
    comment = db.get(ApplicationComment, comment_id)
    if comment is None:
        raise LookupError("No such comment")
    conv = _conversation(db, comment.phone)
    if not comment.applied_disposition or comment.undone_at is not None:
        raise ValueError("This note did not set a disposition, or it was already undone.")
    if dz.normalise(conv.disposition) != comment.applied_disposition:
        raise ValueError("The disposition has changed since this note; change it from the chat instead.")
    applied_at = inbox.aware(comment.applied_at)
    now = inbox.now()
    pending = ("scheduled", "waiting")
    for f in db.query(FollowUp).filter(FollowUp.phone == conv.phone, FollowUp.status.in_(pending),
                                       FollowUp.disposition == comment.applied_disposition).all():
        if inbox.aware(f.created_at) >= applied_at - timedelta(seconds=5):
            f.status, f.note, f.done_at = "cancelled", f"Undone by {by}: the note was read wrongly", now
    replaced = f"Replaced by a new disposition: {dz.label(comment.applied_disposition)}"
    for f in db.query(FollowUp).filter(FollowUp.phone == conv.phone, FollowUp.status == "cancelled",
                                       FollowUp.note == replaced).all():
        done = inbox.aware(f.done_at)
        if done and abs((done - applied_at).total_seconds()) <= UNDO_WINDOW_SECONDS:
            f.status, f.note, f.done_at = "scheduled", None, None
    handover.lift_opt_out(db, conv.phone, comment.applied_disposition, comment.previous_disposition, by)
    conv.disposition, conv.disposition_by = comment.previous_disposition, comment.previous_by
    conv.disposition_at, conv.disposition_note = comment.previous_at, comment.previous_note
    handover._log(db, conv, "disposition", by, comment.previous_disposition,
                  f"Undone: “{dz.label(comment.applied_disposition)}” from a note was wrong")
    comment.undone_at, comment.undone_by = now, by
    db.commit()
    return handover.current(conv)


CORRECTION_WINDOW_HOURS = 24


def note_corrected(db: Session, phone: str, key: str, by: str) -> None:
    """
    A person set a disposition by hand soon after a note set another: the note was read wrongly,
    and the note rules learn from it (Agent quality → Note rules). The caller commits.
    """
    from datetime import timedelta
    since = inbox.now() - timedelta(hours=CORRECTION_WINDOW_HOURS)
    last = (db.query(ApplicationComment)
            .filter(ApplicationComment.phone == phone, ApplicationComment.applied_disposition.isnot(None),
                    ApplicationComment.applied_at >= since, ApplicationComment.corrected_to.is_(None))
            .order_by(ApplicationComment.applied_at.desc()).first())
    if last is not None and last.applied_disposition != key:
        last.corrected_to = key


def note_rules(db: Session, days: int = 30) -> dict:
    """
    For Agent quality → Note rules: notes read wrongly (undone, or changed by hand soon after),
    notes no rule could read (the last 7 days), the phrases the admin approved, and the quick notes.
    """
    from datetime import timedelta
    from src.services import comment_dispositions as cd, dispositions as dz
    now = inbox.now()
    since = now - timedelta(days=days)
    rows = (db.query(ApplicationComment).filter(ApplicationComment.created_at >= since)
            .order_by(ApplicationComment.created_at.desc()).all())
    taught = cd.learned(db)
    corrections, unread = [], []
    for c in rows:
        if c.applied_disposition and (c.undone_at or c.corrected_to):
            corrections.append({"comment_id": c.comment_id, "body": c.body, "author": c.author,
                                "at": _iso(c.created_at), "read_as": dz.label(c.applied_disposition),
                                "read_as_key": c.applied_disposition, "phrase": c.applied_phrase,
                                "corrected_to": c.corrected_to,
                                "corrected_label": dz.label(c.corrected_to) if c.corrected_to else None,
                                "undone": c.undone_at is not None})
        elif (not c.applied_disposition and inbox.aware(c.created_at) >= now - timedelta(days=7)
              and len((c.body or "").strip()) >= 3 and not cd.readings(c.body, now, taught)):
            unread.append({"comment_id": c.comment_id, "body": c.body, "author": c.author, "at": _iso(c.created_at)})
    applied = sum(1 for c in rows if c.applied_disposition)
    return {
        "days": days,
        "notes": len(rows), "applied": applied, "corrected": len(corrections),
        "corrections": corrections[:50], "unread": unread[:50],
        "learned": [{**r, "label": dz.label(r["key"])} for r in taught],
        "chips": cd.CHIPS,
        "dispositions": [{"key": s.key, "label": s.label} for c in dz.CATEGORIES for s in c.subs if s.pickable],
    }


def apply_suggestion(db: Session, phone: str, comment_id: str, key: str, by: str, at=None) -> dict:
    """Records the disposition a comment pointed to, as the person who clicked Apply."""
    from src.services import handover
    conv = _conversation(db, phone)
    comment = db.get(ApplicationComment, comment_id)
    if comment is None or comment.phone != phone:
        raise LookupError("No such comment")
    note = f"From a comment by {comment.author}: {comment.body}"[:500]
    now = handover.record(db, conv, key, by, note, at=at)
    db.commit()
    return now


def delete_comment(db: Session, comment_id: str) -> None:
    comment = db.get(ApplicationComment, comment_id)
    if comment is None:
        raise LookupError("No such comment")
    db.delete(comment)
    db.commit()


def remove(db: Session, phone: str, by: str) -> None:
    """Takes the application off the tab; the chat and documents stay."""
    _conversation(db, phone)
    if db.get(ApplicationRemoval, phone) is None:
        db.add(ApplicationRemoval(phone=phone, removed_by=by))
        db.commit()


def restore(db: Session, phone: str) -> None:
    removal = db.get(ApplicationRemoval, phone)
    if removal is not None:
        db.delete(removal)
        db.commit()


def _place(conv: WhatsAppConversation) -> Optional[str]:
    """"District, State" from the PIN they gave the bot, when it was placed."""
    data = conv.bot_data or {}
    geo = ((data.get("coverage") or {}).get("geo") or (data.get("typed_pin") or {}).get("geo") or {})
    parts = [str(geo[k]).title() for k in ("district", "state") if geo.get(k)]
    return ", ".join(parts) or None


def test_locals() -> List[str]:
    """
    The team's own phones the call-recorder app may test with (CALL_RECORDER_TEST_NUMBERS,
    comma-separated, any +91/0 form), as their last 10 digits. Empty after testing.
    """
    out = []
    for raw in (os.environ.get("CALL_RECORDER_TEST_NUMBERS") or "").split(","):
        digits = re.sub(r"\D", "", raw)
        if len(digits) >= 10 and digits[-10:] not in out:
            out.append(digits[-10:])
    return out


def recorder_contacts(db: Session, with_place: bool = False, with_tests: bool = True) -> List[Dict]:
    """
    The numbers whose calls the team's call-recorder app may keep (11 Nov 2026):
    everyone on the Applications tab (removed ones left out), with their WhatsApp
    name. Nothing else about them: the app only needs to know which calls to keep.
    with_place adds "District, State" for the team's own Excel copy (not the API).
    The team's test numbers come last, marked "test": true (with_tests=False leaves them out).
    """
    removals = {r.phone for r in db.query(ApplicationRemoval.phone)}
    candidates = [c for c in db.query(WhatsAppConversation)
                  .filter((WhatsAppConversation.bot_step.isnot(None)) | (WhatsAppConversation.documents_submitted_at.isnot(None)))
                  .all() if is_application(c) and c.phone not in removals]
    ours = inbox.campaign_phones(db, [c.phone for c in candidates])
    out = []
    for c in candidates:
        if c.phone not in ours:
            continue
        digits = re.sub(r"\D", "", c.phone)
        row = {"phone": c.phone, "local": digits[-10:], "name": c.profile_name, "since": _iso(c.created_at),
               "test": False}
        if with_place:
            row["place"] = _place(c)
        out.append(row)
    out.sort(key=lambda x: x["since"] or "")
    if with_tests:
        real = {r["local"] for r in out}
        out += [{"phone": "+91" + n, "local": n, "name": "Test number", "since": None, "test": True}
                for n in test_locals() if n not in real]
    return out


def document_for_viewing(db: Session, document_id: str, viewable: set) -> Optional[dict]:
    """An applicant's document for a view-only link to an outside system (services/partner_leads)."""
    from src.services import inbox
    return inbox.document_for_viewing(db, document_id, viewable)
