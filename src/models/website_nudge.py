from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, func

from src.database import Base


class WebsiteNudge(Base):
    """
    The WhatsApp nudges one Kiosk-website application has had (services/website_nudges).

    One row an application on the Kiosk Application Form, keyed by the form's lead id
    (the form itself is only ever read). At most three nudges an application, whatever
    the step; `snapshot` is the form as it stood at the last nudge, so any change on the
    form afterwards (stage, documents, visits) counts as movement and ends the series.
    """
    __tablename__ = "website_nudges"

    lead_id = Column(String(64), primary_key=True)
    phone = Column(String(20), nullable=False, index=True)
    source = Column(String(20), nullable=False)        # googleads, instagram, facebook, direct, chatgpt
    bank = Column(String(10), nullable=False)          # sbi, esaf, hdfc
    language = Column(String(10), nullable=False)      # en, hinglish
    step = Column(String(20), nullable=False)          # incomplete, pending_step, received
    pending_item = Column(String(20), nullable=True)   # documents, submit
    # active (series running), moved (form changed after a nudge), stopped (STOP), replied
    # (wrote back and the team took over, or they said not interested / later; a reply the bot
    # answered leaves the series active, services/website_replies), exhausted (three nudges,
    # no movement), done.
    status = Column(String(20), nullable=False, default="active", index=True)
    sent_count = Column(Integer, nullable=False, default=0)      # every nudge, all steps (max 3)
    series_sent = Column(Integer, nullable=False, default=0)     # nudges of the current step
    last_sent_at = Column(DateTime(timezone=True), nullable=True)
    moved_after_nudge = Column(Boolean, nullable=False, default=False)
    moved_at = Column(DateTime(timezone=True), nullable=True)
    snapshot = Column(JSON, nullable=True)
    history = Column(JSON, nullable=True)   # [{at, step, template, ok}]
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
