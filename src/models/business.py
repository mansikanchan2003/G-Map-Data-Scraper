from sqlalchemy.orm import validates
from src.utils.district_names import canonical as _canonical_district
from sqlalchemy import Column, String, Float, Boolean, DateTime, ForeignKey, Text, and_, func, or_
from sqlalchemy import false as sa_false, true as sa_true
from sqlalchemy.orm import relationship
from src.database import Base

class Business(Base):
    __tablename__ = "businesses"

    business_id = Column(String(16), primary_key=True, index=True)
    job_id = Column(String(16), ForeignKey("jobs.job_id"), nullable=False, index=True)
    name = Column(String(500), nullable=False)
    address = Column(Text, nullable=True)
    phone = Column(String(20), nullable=True, index=True)
    email = Column(String(200), nullable=True)
    email_source_url = Column(String(500), nullable=True)
    email_enrichment_status = Column(String(100), nullable=True)
    email_enriched_at = Column(DateTime(timezone=True), nullable=True)
    website = Column(String(500), nullable=True)
    google_maps_url = Column(Text, nullable=True)
    place_id = Column(String(100), nullable=True)
    category = Column(String(200), nullable=False, index=True)
    district = Column(String(100), nullable=True)

    @validates("district")
    def _one_spelling(self, _key, value):
        # One spelling per district (src/utils/district_names): LUDHIANA and Ludhiana are one place.
        return _canonical_district(value)

    # Mirrors the location's tehsil alongside district/state/officename so an
    # audience can be filtered without joining back through jobs.
    tehsil = Column(String(100), nullable=True, index=True)
    state = Column(String(100), nullable=True)
    officename = Column(String(200), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    distance_km = Column(Float, nullable=True)
    source_query = Column(Text, nullable=False)
    dedup_key = Column(String(200), nullable=False, unique=True)
    is_valid = Column(Boolean, nullable=False, default=True, index=True)
    # Who this business was found for (13 Nov 2026). A business found by both a
    # CSP and a DC search carries both. Everything found before is CSP.
    for_csp = Column(Boolean, nullable=False, default=True, server_default=sa_true(), index=True)
    for_dc = Column(Boolean, nullable=False, default=False, server_default=sa_false(), index=True)
    for_state_head = Column(Boolean, nullable=False, default=False, server_default=sa_false(), index=True)
    # A CSP prospect in a District Coordinator's area: found by a search at one of the
    # SBI-allocated CSP centres in the DCs' districts (17 Nov 2026). "CSPs near DCs".
    near_dc = Column(Boolean, nullable=False, default=False, server_default=sa_false(), index=True)
    # Found by a search for something else, named by its label (1 Dec 2026): "Other".
    for_other = Column(Boolean, nullable=False, default=False, server_default=sa_false(), index=True)
    # The labels of the searches that found it, as "|label|other label|" (see add_label),
    # so a label is found with LIKE in both SQLite and Postgres.
    labels = Column(String(500), nullable=True)
    validation_errors = Column(Text, nullable=True)
    discovered_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    job = relationship("Job")


# A business someone can be reached on: it has a phone number or an email.
#
# A listing with only a website is saved before its email is looked for, so
# for a minute or two a row exists with neither. Everything that shows or
# hands out businesses uses this, so such a row is never seen while it waits,
# nor if the job is interrupted before it can be removed.
CONTACTABLE = or_(
    and_(Business.phone.isnot(None), Business.phone != ""),
    and_(Business.email.isnot(None), Business.email != ""),
)


# Categories whose results are organisations to partner with (NGOs, RSETIs,
# SHG federations...) rather than businesses to invite. They are scraped at
# SBI branch PIN codes only and listed on their own tab, so everything that
# lists or messages businesses leaves them out with NOT_PARTNER.
PARTNER_PERSONA = "Partner organisation"


def _partner_names():
    from sqlalchemy import select
    from src.models.category import Category
    return select(Category.category_name).where(Category.persona == PARTNER_PERSONA)


IS_PARTNER = Business.category.in_(_partner_names())
NOT_PARTNER = ~IS_PARTNER


# Who a search is hiring for (13 Nov 2026): the value on a job, the flag on a business,
# and the label the team sees. CSP is the autopilot's; DC and State Head are run by hand.
HIRING_FOR = {
    "CSP": ("for_csp", "CSP"),
    # CSP searches at the SBI-allocated CSP centres in the DCs' districts (17 Nov 2026).
    "CSP_NEAR_DC": ("near_dc", "CSPs near DCs"),
    "DC": ("for_dc", "District Coordinator"),
    "STATE_HEAD": ("for_state_head", "State Head"),
    # Anything else, run by hand with a label of the team's own (1 Dec 2026).
    "OTHER": ("for_other", "Other"),
}

# A search's own label (1 Dec 2026): put on every business it finds, shown in Business
# Data and its exports. Up to this many characters; "|" is kept out, as it separates them.
LABEL_MAX = 60


def clean_label(label) -> str:
    """A label as stored: spaces tidied, no "|", at most LABEL_MAX characters ("" for none)."""
    return " ".join(str(label or "").replace("|", " ").split())[:LABEL_MAX]


def labels_of(biz) -> list:
    """A business's labels, in the order they were added."""
    return [x for x in (getattr(biz, "labels", None) or "").split("|") if x]


def add_label(biz, label) -> bool:
    """Puts a label on a business; True if it was not there already."""
    label = clean_label(label)
    have = labels_of(biz)
    if not label or label.lower() in (x.lower() for x in have):
        return False
    biz.labels = "|" + "|".join(have + [label]) + "|"
    return True


def has_label(label):
    """The filter for businesses carrying a label (any case)."""
    return Business.labels.ilike(f"%|{clean_label(label)}|%")


def hiring_flag(hiring_for: str):
    """The business column for a hiring type ("CSP", "DC", "STATE_HEAD")."""
    return getattr(Business, HIRING_FOR[hiring_for][0])


def hiring_types(biz) -> list:
    """The hiring types a business was found for, in order: ["CSP", "DC", ...]."""
    return [k for k, (col, _) in HIRING_FOR.items() if getattr(biz, col, False)]


# Only businesses found for CSPs get the CSP campaigns and CSP-only screens.
FOR_CSP = Business.for_csp.is_(True)


def audience_flag(hiring_for: str = "CSP"):
    """
    Who a campaign may reach for a chosen type: only businesses carrying that label.
    "CSP" leaves out the CSPs near DCs, which are chosen on their own (17 Nov 2026).
    """
    if hiring_for not in HIRING_FOR:
        hiring_for = "CSP"
    flag = hiring_flag(hiring_for).is_(True)
    return and_(flag, Business.near_dc.is_(False)) if hiring_for == "CSP" else flag
