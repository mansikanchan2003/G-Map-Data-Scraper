from sqlalchemy import Column, String, Float, Boolean, DateTime, ForeignKey, Text, func, Integer, BigInteger, JSON, UniqueConstraint
from sqlalchemy.orm import relationship
from src.database import Base

class WhatsAppAccount(Base):
    __tablename__ = "whatsapp_accounts"
    
    account_id = Column(String(32), primary_key=True, index=True)
    display_name = Column(String(200), nullable=True)
    phone_number = Column(String(20), nullable=False, unique=True)
    phone_number_id = Column(String(100), nullable=True)
    waba_id = Column(String(100), nullable=True)
    status = Column(String(50), nullable=False, default="Configuration Pending") # "Configuration Pending", "Connected", "Error"
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class WhatsAppTemplate(Base):
    __tablename__ = "whatsapp_templates"

    template_id = Column(String(32), primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    status = Column(String(50), nullable=False, default="Draft") # Draft, Ready, Submitted, Active, Archived

    # Name of the matching template registered and APPROVED in the Meta WABA.
    # Meta resolves template sends by this name, not by the local display name.
    meta_template_name = Column(String(200), nullable=True)
    # Language code the Meta template was approved under (e.g. en_US, en, en_IN).
    language_code = Column(String(20), nullable=False, default="en_US")
    # Meta's billing category: UTILITY, MARKETING or MARKETING_LITE. It is set
    # by Meta at review time and can differ from what was requested, so it is
    # synced back rather than assumed.
    category = Column(String(40), nullable=True)
    
    header_type = Column(String(50), nullable=True) # NONE, IMAGE, VIDEO, TEXT
    header_content = Column(Text, nullable=True) # URL to media, or text
    
    body = Column(Text, nullable=False)
    footer = Column(String(500), nullable=True)
    
    buttons = Column(JSON, nullable=True) # JSON array of buttons configurations

    # "manual" for templates composed by hand, "agent" for ones the Template
    # Studio generated. An agent template is never sent to Meta until someone
    # approves it; until then it lives only in the Studio.
    origin = Column(String(20), nullable=False, default="manual", server_default="manual")
    # The state the template was written for, which fixed its language.
    target_state = Column(String(100), nullable=True, index=True)
    # How the agent made it: the angle it tests, poster copy, photo prompt and
    # check, models used. Kept so results can be traced back to the idea.
    generation = Column(JSON, nullable=True)
    # The reviewer's decision. A rejection's reason is fed back to the agent.
    review_note = Column(Text, nullable=True)
    reviewed_by = Column(String(200), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    last_used_at = Column(DateTime(timezone=True), nullable=True)

    @property
    def sheet_variables(self) -> list:
        """Blanks a sheet or business-agent template fills per recipient; [] otherwise."""
        if self.origin not in ("sheet", "agent"):
            return []
        return [v for v in ((self.generation or {}).get("variables") or []) if v not in ("name", "link")]

    @property
    def rejected_reason(self):
        """Meta's reason for rejecting it, while it is rejected; kept by the status sync."""
        if (self.status or "").upper() != "REJECTED":
            return None
        return (self.generation or {}).get("rejected_reason")


class WhatsAppCampaign(Base):
    __tablename__ = "whatsapp_campaigns"
    
    campaign_id = Column(String(32), primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    
    # Campaign history outlives the template: deleting a template clears the
    # link rather than blocking the delete or erasing the campaign.
    template_id = Column(String(32), ForeignKey("whatsapp_templates.template_id", ondelete="SET NULL"), nullable=True)
    account_id = Column(String(32), ForeignKey("whatsapp_accounts.account_id"), nullable=True)
    
    data_source_type = Column(String(50), nullable=False) # "scraped", "upload"
    status = Column(String(50), nullable=False, default="PENDING") # PENDING, RUNNING, COMPLETED, PARTIAL, FAILED, CANCELLED
    
    total_contacts = Column(Integer, nullable=False, default=0)
    successful_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    pending_count = Column(Integer, nullable=False, default=0)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Who launched it, and, for a large one, the second person who approved it
    # (maker-checker, services/campaign_approval): never the same person.
    created_by = Column(String(200), nullable=True)
    approved_by = Column(String(200), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    review_note = Column(String(500), nullable=True)
    # A demo campaign (services/demo_account) may reach this one number and no
    # other: checked when it is made and again before each message is sent.
    locked_to_phone = Column(String(20), nullable=True)

    template = relationship("WhatsAppTemplate")
    account = relationship("WhatsAppAccount")
    recipients = relationship("WhatsAppCampaignRecipient", back_populates="campaign", cascade="all, delete-orphan")


class WhatsAppCampaignRecipient(Base):
    __tablename__ = "whatsapp_campaign_recipients"
    
    recipient_id = Column(String(32), primary_key=True, index=True)
    campaign_id = Column(String(32), ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False, index=True)

    # Opaque per-recipient token used in the tracking link. Attribution is only
    # genuine if each recipient gets their own URL; a link shared by everyone
    # cannot tell who clicked, or separate a unique visitor from a repeat one.
    tracking_token = Column(String(32), nullable=True, unique=True, index=True)
    
    # Using existing business relationships where applicable, but keeping them independent
    business_id = Column(String(16), ForeignKey("businesses.business_id", ondelete="SET NULL"), nullable=True, index=True)
    
    name = Column(String(500), nullable=True)
    phone = Column(String(20), nullable=False, index=True)
    # This person's values from the sheet they were uploaded with, keyed by
    # placeholder name ({"amount": "500"}). A template made from a sheet is
    # filled from these; others never read them.
    variables = Column(JSON, nullable=True)
    
    status = Column(String(50), nullable=False, default="PENDING") # PENDING, SENDING, SENT, DELIVERED, READ, FAILED, SKIPPED
    reason = Column(Text, nullable=True) # E.g., "Invalid mobile number", "Provider 4xx"

    # The delivery stages are timestamps rather than one status, because they
    # accumulate: a message that was read was also delivered. Collapsed into a
    # single field, READ overwrites DELIVERED and the delivered count is lost.
    sent_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    failed_at = Column(DateTime(timezone=True), nullable=True)
    # Meta's own error code for a failure, kept beside the human-readable reason.
    failure_code = Column(String(50), nullable=True)

    provider_message_id = Column(String(100), nullable=True, index=True) # WhatsApp Meta API Message ID
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    campaign = relationship("WhatsAppCampaign", back_populates="recipients")
    business = relationship("Business")


class WhatsAppDispatchAttempt(Base):
    """Durable outbound intent. SENDING after restart is quarantined as uncertain."""
    __tablename__ = "whatsapp_dispatch_attempts"
    __table_args__ = (
        UniqueConstraint("recipient_id", "attempt_number", name="uq_dispatch_recipient_attempt"),
        UniqueConstraint("idempotency_key", name="uq_dispatch_idempotency_key"),
    )

    dispatch_id = Column(String(32), primary_key=True)
    idempotency_key = Column(String(64), nullable=False)
    campaign_id = Column(String(32), ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False, index=True)
    recipient_id = Column(String(32), ForeignKey("whatsapp_campaign_recipients.recipient_id"), nullable=False, index=True)
    # Nullable: campaigns made before an account was required still send (no backfill).
    account_id = Column(String(32), ForeignKey("whatsapp_accounts.account_id"), nullable=True, index=True)
    attempt_number = Column(Integer, nullable=False)
    state = Column(String(24), nullable=False, index=True)  # PREPARED, SENDING, ACCEPTED, FAILED, DELIVERY_UNCERTAIN
    provider_message_id = Column(String(100), nullable=True, unique=True)
    provider_status = Column(String(20), nullable=True)
    provider_code = Column(String(50), nullable=True)
    worker_owner_id = Column(String(64), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(BigInteger, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sending_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class WhatsAppUsageEvent(Base):
    """Account-scoped operational usage facts; not a pricing or billing ledger."""
    __tablename__ = "whatsapp_usage_events"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_whatsapp_usage_idempotency"),)

    event_id = Column(String(32), primary_key=True)
    idempotency_key = Column(String(160), nullable=False)
    account_id = Column(String(32), ForeignKey("whatsapp_accounts.account_id"), nullable=False, index=True)
    dispatch_id = Column(String(32), ForeignKey("whatsapp_dispatch_attempts.dispatch_id"), nullable=True, index=True)
    provider_message_id = Column(String(100), nullable=True, index=True)
    usage_type = Column(String(32), nullable=False)  # ATTEMPTED, ACCEPTED, REJECTED, UNCERTAIN, DELIVERED, READ
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    provider_metadata = Column(JSON, nullable=True)


class WhatsAppCampaignLog(Base):
    __tablename__ = "whatsapp_campaign_logs"
    
    log_id = Column(String(32), primary_key=True, index=True)
    campaign_id = Column(String(32), ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False, index=True)
    recipient_id = Column(String(32), ForeignKey("whatsapp_campaign_recipients.recipient_id", ondelete="SET NULL"), nullable=True)
    
    status = Column(String(50), nullable=False)
    provider_status = Column(String(100), nullable=True)
    provider_code = Column(String(50), nullable=True)
    error_reason = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    campaign = relationship("WhatsAppCampaign")


class WhatsAppLinkClick(Base):
    """
    One row per actual click on a campaign's tracking link.

    Rows are only ever written by the redirect endpoint when a real request
    arrives, so counts derived from this table reflect genuine visits rather
    than anything inferred. WhatsApp does not report clicks on links written
    in a message body, which is why the redirect exists at all.
    """
    __tablename__ = "whatsapp_link_clicks"

    click_id = Column(String(32), primary_key=True, index=True)
    campaign_id = Column(String(32), ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False, index=True)
    recipient_id = Column(String(32), ForeignKey("whatsapp_campaign_recipients.recipient_id", ondelete="SET NULL"), nullable=True, index=True)

    target_url = Column(Text, nullable=False)
    # Hashed, never the raw address: enough to spot obvious bot repeats
    # without storing a visitor's IP.
    ip_hash = Column(String(64), nullable=True)
    user_agent = Column(String(500), nullable=True)

    # Why this hit was judged not to be a person — a link-preview fetcher, a
    # scanner, a script — or NULL for a real visit. Automated hits are kept,
    # so nothing is silently discarded, but never counted as clicks: six of
    # the first seven recorded "clicks" were curl, urllib and headless Chrome.
    automated_reason = Column(String(80), nullable=True, index=True)

    clicked_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    campaign = relationship("WhatsAppCampaign")
    recipient = relationship("WhatsAppCampaignRecipient")


# The filter every click count uses, so none of them can forget it.
HUMAN_LINK_CLICK = WhatsAppLinkClick.automated_reason.is_(None)


class WhatsAppButtonClick(Base):
    """
    One row per quick-reply button tap on a campaign message.

    Meta reports a quick-reply tap as an inbound message carrying the original
    message's id in `context.id`, which is what attributes it back to a
    recipient. It reports nothing at all when a call-to-action URL button is
    tapped, so those clicks are only ever visible through the tracking-link
    redirect — see WhatsAppLinkClick.
    """
    __tablename__ = "whatsapp_button_clicks"

    click_id = Column(String(32), primary_key=True, index=True)
    campaign_id = Column(String(32), ForeignKey("whatsapp_campaigns.campaign_id"), nullable=False, index=True)
    recipient_id = Column(String(32), ForeignKey("whatsapp_campaign_recipients.recipient_id", ondelete="SET NULL"), nullable=True, index=True)

    # The label the recipient saw, and the payload the template attached to it.
    button_text = Column(String(200), nullable=True)
    button_payload = Column(String(500), nullable=True)
    # Meta's id for the inbound tap, so a redelivered webhook is not counted twice.
    provider_message_id = Column(String(100), nullable=True, unique=True, index=True)

    clicked_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    campaign = relationship("WhatsAppCampaign")
    recipient = relationship("WhatsAppCampaignRecipient")


class WhatsAppReply(Base):
    """
    One row per free-form message sent back to someone who tapped a button.

    Kept so the panel can show what was already said: without it a reply
    vanishes on the next refresh and the same person gets messaged twice.
    Failures are kept too, with their reason, because a reply that Meta
    refused is the one worth seeing.
    """
    __tablename__ = "whatsapp_replies"

    reply_id = Column(String(32), primary_key=True, index=True)
    click_id = Column(String(32), ForeignKey("whatsapp_button_clicks.click_id", ondelete="CASCADE"), nullable=True, index=True)
    phone = Column(String(20), nullable=False, index=True)

    body = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="SENT")
    provider_message_id = Column(String(100), nullable=True, index=True)
    error_reason = Column(String(500), nullable=True)

    # Who typed it, so a shared console still says who answered.
    sent_by = Column(String(200), nullable=True)
    sent_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class NumberActivity(Base):
    """
    A message another app sent from our WhatsApp number, seen through the
    delivery updates Meta sends every app on the number (2026-10-20: the team
    wanted to know what the number is used for besides AutoGMap). Only the
    last four digits of the recipient are kept.
    """
    __tablename__ = "number_activity"

    message_id = Column(String(100), primary_key=True)
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    sent_at = Column(DateTime(timezone=True), nullable=True, index=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
    failed_at = Column(DateTime(timezone=True), nullable=True)
    # Meta's pricing category (marketing, utility, service...) and whether it was charged.
    category = Column(String(30), nullable=True)
    billable = Column(Boolean, nullable=True)
    # Who opened the conversation: business_initiated, user_initiated, service...
    origin = Column(String(40), nullable=True)
    recipient_last4 = Column(String(4), nullable=True)
    error_code = Column(String(20), nullable=True)
