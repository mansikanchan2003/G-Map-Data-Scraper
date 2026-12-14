"""
Campaign audience selection.

Picking who a WhatsApp campaign goes to is a decision about geography and
history: which state / district / tehsil, how many, and whether people already
contacted should be reached again. Those questions are answered here so the
campaign builder receives a finished contact list rather than a raw export.
"""
import logging
import os
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from src.utils.district_names import canonical as canonical_district
from src.database import get_db
from src.models import Business, Job, Location, SbiBranch
from src.models.business import HIRING_FOR, NOT_PARTNER, audience_flag
from src.models.whatsapp import WhatsAppCampaignRecipient
from src.services.whatsapp_normalizer import WhatsAppNormalizer

router = APIRouter(prefix="/api/v1/whatsapp/audience", tags=["Campaign Audience"])
logger = logging.getLogger("gmap_scraper.audience")

ALL = "All"

# Recipient statuses that mean a message reached Meta and was not refused.
CONTACTED_STATUSES = ("SENT", "DELIVERED", "READ")


class Place(BaseModel):
    """A district or tehsil, named with the levels above it: names repeat across states."""
    state: Optional[str] = None
    district: Optional[str] = None
    tehsil: Optional[str] = None


class AudienceFilters(BaseModel):
    # Any number of each. A district narrows only its own state, and a tehsil
    # only its own district: Gujarat and Punjab with Rajkot picked is Rajkot
    # and the whole of Punjab, not Rajkot alone.
    states: List[str] = Field(default_factory=list)
    districts: List[Place] = Field(default_factory=list)
    tehsils: List[Place] = Field(default_factory=list)
    # SBI branch codes. Only businesses scraped at those branches' PIN codes;
    # combined with the places above, both must hold.
    branches: List[str] = Field(default_factory=list)
    # Kinds of business (Google Maps categories, 17 Nov 2026); none picked is every kind.
    categories: List[str] = Field(default_factory=list)
    # Who to message (17 Nov 2026): CSP, CSP_NEAR_DC, DC or STATE_HEAD. Only businesses
    # carrying that label are used; "CSP" leaves out the CSPs near DCs.
    hiring_for: str = Field("CSP", pattern="^(CSP|CSP_NEAR_DC|DC|STATE_HEAD|OTHER)$")
    # One of each, as the picker sent before it took several. Still read, so
    # a page loaded before the change keeps working.
    state: Optional[str] = ALL
    district: Optional[str] = ALL
    tehsil: Optional[str] = ALL
    # How many contacts to take. None means every match.
    limit: Optional[int] = Field(default=None, ge=1, le=100000)
    # Whether people who already received a campaign message may be included.
    include_already_contacted: bool = False


class GeoOption(BaseModel):
    value: str
    businesses: int
    # The levels above, so the same district name in two states stays two options.
    state: Optional[str] = None
    district: Optional[str] = None


class BranchOption(BaseModel):
    """An SBI branch whose PIN code was scraped, and how many businesses it gave."""
    value: str            # the branch code
    name: str
    pincode: str
    town: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    businesses: int


class AudienceOptions(BaseModel):
    states: List[GeoOption]
    districts: List[GeoOption]
    tehsils: List[GeoOption]
    branches: List[BranchOption] = []
    # Kinds of business in the picked places, most first.
    categories: List[GeoOption] = []


class AudienceSummary(BaseModel):
    """What the chosen filters actually add up to."""
    total_businesses: int
    with_phone: int
    already_contacted: int
    never_contacted: int
    sendable: int          # after the contacted rule and the limit
    limit_applied: Optional[int] = None
    # Asked not to be messaged (services/opt_out): never in the audience.
    opted_out: int = 0


class AudiencePreview(AudienceSummary):
    contacts: List[dict] = []


def _picked(value: Optional[str]) -> Optional[str]:
    return value if value and value != ALL else None


def _selection(f: AudienceFilters):
    """The picked states, (state, district) pairs and (state, district, tehsil) triples."""
    states = {s for s in f.states if _picked(s)}
    districts = {(p.state, p.district) for p in f.districts if _picked(p.district)}
    tehsils = {(p.state, p.district, p.tehsil) for p in f.tehsils if _picked(p.tehsil)}
    state, district, tehsil = _picked(f.state), _picked(f.district), _picked(f.tehsil)
    if state:
        states.add(state)
    if district:
        districts.add((state, district))
    if tehsil:
        tehsils.add((state, district, tehsil))
    return states, districts, tehsils


def _place(state: Optional[str], district: Optional[str] = None, tehsil: Optional[str] = None):
    parts = [Business.state == state] if state else []
    if district:
        parts.append(Business.district == canonical_district(district))
    if tehsil:
        parts.append(Business.tehsil == tehsil)
    return and_(*parts)


def _geo_filtered(query, f: AudienceFilters):
    """
    Narrow a business query to the selected geography.

    Each pick at a lower level replaces its parent with itself: a state with
    districts picked in it means just those districts, a district with
    tehsils picked means just those tehsils. A parent with nothing picked
    under it is taken whole. Nothing picked at all is everywhere.
    """
    states, districts, tehsils = _selection(f)
    narrowed_districts = {(s, d) for s, d, _ in tehsils}
    narrowed_states = {s for s, _ in districts} | {s for s, _, _ in tehsils}

    conditions = [_place(s, d, t) for s, d, t in tehsils]
    conditions += [_place(s, d) for s, d in districts if (s, d) not in narrowed_districts]
    conditions += [_place(s) for s in states if s not in narrowed_states]
    if not conditions:
        return query
    return query.filter(or_(*conditions))


def _at_pincodes(pins):
    """Businesses scraped at these PIN codes' locations."""
    jobs = (Job.__table__.select().with_only_columns(Job.job_id)
            .join(Location.__table__, Location.location_id == Job.location_id)
            .where(Location.pincode.in_(list(pins))))
    return Business.job_id.in_(jobs)


def _branch_filtered(query, db: Session, f: AudienceFilters):
    """Narrow to the picked SBI branches' PIN codes; untouched when none is picked."""
    codes = [c for c in f.branches if c]
    if not codes:
        return query
    pins = {p for (p,) in db.query(SbiBranch.pincode).filter(SbiBranch.branch_code.in_(codes)).all()}
    # A pick that matches no branch must give nobody, not everybody.
    return query.filter(_at_pincodes(pins)) if pins else query.filter(False)


def _contacted_phones(db: Session) -> set:
    """
    Phone numbers a campaign has already reached.

    Every stage a sent message can reach counts. The webhook moves a
    recipient on from SENT to DELIVERED and READ, and a filter on "SENT"
    alone let exactly the people who certainly received a message back into
    the next audience. A recipient that was skipped, or that Meta reported
    as failed, never received anything, so excluding them would quietly
    shrink the audience.
    """
    rows = db.query(WhatsAppCampaignRecipient.phone).filter(
        WhatsAppCampaignRecipient.status.in_(CONTACTED_STATUSES)
    ).distinct().all()
    return {r[0] for r in rows if r[0]}


@router.get("/options", response_model=AudienceOptions)
def audience_options(
    states: List[str] = Query(default=[]),
    districts: List[str] = Query(default=[], description='Picked districts as "state|district"'),
    state: Optional[str] = ALL,
    district: Optional[str] = ALL,
    hiring_for: str = "CSP",
    db: Session = Depends(get_db),
):
    """
    Geography available to choose from, with business counts.

    Districts are those of the picked states (every one when none is
    picked), and tehsils those of the picked districts, or else of the
    picked states. Each option names the levels above it.
    """
    picked_states = {s for s in states if _picked(s)}
    if _picked(state):
        picked_states.add(state)
    picked_districts = set()
    for key in districts:
        s, _, d = key.partition("|")
        if d:
            picked_districts.add((s or None, d))
    if _picked(district):
        picked_districts.add((_picked(state), district))

    who = audience_flag(hiring_for if hiring_for in HIRING_FOR else "CSP")

    def counts(columns, where):
        q = db.query(*columns, func.count(Business.business_id)).filter(columns[-1].isnot(None), NOT_PARTNER, who)
        if where is not None:
            q = q.filter(where)
        return q.group_by(*columns).order_by(func.count(Business.business_id).desc()).all()

    in_states = or_(*[Business.state == s for s in picked_states]) if picked_states else None
    in_districts = (or_(*[_place(s, d) for s, d in picked_districts]) if picked_districts else in_states)

    # Every branch with businesses at its PIN, most first; branches share a
    # PIN only rarely, and each is listed with the PIN's count.
    per_pin = dict(
        db.query(Location.pincode, func.count(Business.business_id))
        .join(Job, Job.location_id == Location.location_id)
        .join(Business, Business.job_id == Job.job_id)
        .filter(Location.pincode.in_(db.query(SbiBranch.pincode)), NOT_PARTNER, who)
        .group_by(Location.pincode).all()
    )
    branches = sorted(
        (BranchOption(value=b.branch_code, name=b.branch_name, pincode=b.pincode, town=b.town,
                      district=b.district, state=b.state, businesses=per_pin.get(b.pincode, 0))
         for b in db.query(SbiBranch).all()),
        key=lambda o: (-o.businesses, o.name),
    )

    return AudienceOptions(
        branches=branches,
        categories=[GeoOption(value=v, businesses=c) for v, c in counts([Business.category], in_districts) if v],
        states=[GeoOption(value=v, businesses=c) for v, c in counts([Business.state], None) if v],
        districts=[GeoOption(value=d, businesses=c, state=s)
                   for s, d, c in counts([Business.state, Business.district], in_states) if d],
        tehsils=[GeoOption(value=t, businesses=c, state=s, district=d)
                 for s, d, t, c in counts([Business.state, Business.district, Business.tehsil], in_districts) if t],
    )


def _build(db: Session, f: AudienceFilters, with_contacts: bool):
    # Only the chosen type's businesses (CSP by default, which leaves out the CSPs near DCs).
    base = _branch_filtered(_geo_filtered(db.query(Business).filter(NOT_PARTNER, audience_flag(f.hiring_for)), f), db, f)
    picked = [c for c in f.categories if c]
    if picked:
        base = base.filter(Business.category.in_(picked))

    total = base.count()
    with_phone_q = base.filter(Business.phone.isnot(None), Business.phone != "")
    rows = with_phone_q.order_by(Business.discovered_at.desc()).all()

    contacted = _contacted_phones(db)
    from src.services import opt_out
    out = opt_out.phones(db)

    # Normalise before comparing: a business row may hold "09876543210" while
    # the campaign recorded "+919876543210" for the same person.
    seen = set()
    never, already = [], []
    for b in rows:
        canonical, error = WhatsAppNormalizer.normalize_phone(b.phone)
        if error or not canonical or canonical in seen:
            continue
        seen.add(canonical)
        if canonical in out:
            continue
        # Where the business is and what it does travel with it: the template
        # agent reads them to pick the audience's language and to write to
        # the kind of business, and they fill the template's blanks.
        entry = {"name": b.name, "phone": canonical, "business_id": b.business_id,
                 "state": b.state, "district": b.district, "category": b.category}
        (already if canonical in contacted else never).append(entry)

    pool = (never + already) if f.include_already_contacted else never
    limited = pool[: f.limit] if f.limit else pool

    summary = dict(
        total_businesses=total,
        with_phone=len(seen),
        already_contacted=len(already),
        never_contacted=len(never),
        sendable=len(limited),
        limit_applied=f.limit,
        opted_out=len(seen & out),
    )
    return summary, limited


@router.post("/summary", response_model=AudienceSummary)
def audience_summary(filters: AudienceFilters, request: Request, db: Session = Depends(get_db)):
    """Counts for the current selection, without building the contact list."""
    if _is_demo(request):
        # The demo account's campaign reaches the demo number alone, whatever is
        # picked, so its count is 1 at once: no counting through every business,
        # which on a slow server kept Continue to campaign shut while it ran.
        return AudienceSummary(**_DEMO_SUMMARY)
    summary, _ = _build(db, filters, with_contacts=False)
    return AudienceSummary(**summary)


_DEMO_SUMMARY = dict(total_businesses=1, with_phone=1, already_contacted=0, never_contacted=1,
                     sendable=1, limit_applied=1, opted_out=0)


def _is_demo(request: Request) -> bool:
    """Signed in as the demo account (services/demo_account); set by the session gate."""
    return bool(getattr(request.state, "demo", False))


def _demo_audience(db: Session, filters: AudienceFilters, summary: dict) -> list:
    """
    The demo account's audience: one person, the demo number, whatever was
    picked (the user, 14 Dec 2026). The first business of the selection, the
    already messaged included, lends its name and details for the template's
    blanks; with none, the contact is the demo number alone.
    """
    from src.services import demo_account
    number = demo_account.demo_number()
    if not number:
        raise HTTPException(status_code=409, detail="No demo number is set on the server (DEMO_NUMBER).")
    fields = ("name", "category", "district", "state")
    pool = []
    if not all((os.environ.get("DEMO_" + f.upper()) or "").strip() for f in fields[:3]):
        _, pool = _build(db, filters.model_copy(update={"include_already_contacted": True, "limit": 1}),
                         with_contacts=True)
    contact = dict(pool[0]) if pool else {"name": "Demo"}
    contact["phone"] = number
    # What the server's .env sets for the demo (DEMO_NAME, DEMO_CATEGORY,
    # DEMO_DISTRICT, DEMO_STATE) wins over the business's own details.
    for field in ("name", "category", "district", "state"):
        value = (os.environ.get("DEMO_" + field.upper()) or "").strip()
        if value:
            contact[field] = value
    # Sent as the template's values, so they fill its blanks as they are.
    contact["variables"] = {k: contact[k] for k in ("name", "category", "district", "state") if contact.get(k)}
    summary.update(sendable=1, limit_applied=1)
    return [contact]


@router.post("/preview", response_model=AudiencePreview)
def audience_preview(filters: AudienceFilters, request: Request, db: Session = Depends(get_db)):
    """The contacts a campaign would be created with, ready to hand over."""
    if _is_demo(request):
        summary = dict(_DEMO_SUMMARY)
        contacts = _demo_audience(db, filters, summary)
        return AudiencePreview(**summary, contacts=contacts)
    summary, contacts = _build(db, filters, with_contacts=True)
    logger.info(
        f"audience event=AUDIENCE_SELECTED selection={_selection(filters)} branches={filters.branches} "
        f"limit={filters.limit} "
        f"include_contacted={filters.include_already_contacted} sendable={summary['sendable']}"
    )
    return AudiencePreview(**summary, contacts=contacts)
