from sqlalchemy import (Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON,
                        LargeBinary, String, Text, UniqueConstraint, func)

from src.database import Base


class WhatsAppConversation(Base):
    """
    One row per phone number that has written to the business number.

    The inbox lists these. It also holds where the onboarding bot is with this
    person, because the bot's next move depends only on the last thing it
    asked: a PIN code typed while it waits for one means something different
    from the same digits sent at any other time.
    """
    __tablename__ = "whatsapp_conversations"

    # E.164 with the plus, the form campaign recipients are stored in, so a
    # thread can be joined to the campaigns that reached the same number.
    phone = Column(String(20), primary_key=True, index=True)
    # The name the person set in WhatsApp, as Meta reports it.
    profile_name = Column(String(200), nullable=True)

    last_message_at = Column(DateTime(timezone=True), nullable=True, index=True)
    # Meta accepts a free-form message only within 24 hours of this.
    last_inbound_at = Column(DateTime(timezone=True), nullable=True)
    # Inbound messages after this are unread.
    last_read_at = Column(DateTime(timezone=True), nullable=True)

    # The onboarding bot. A step of NULL means it has never been started here.
    bot_step = Column(String(40), nullable=True, index=True)
    bot_data = Column(JSON, nullable=True)
    # Set when someone takes the conversation over by hand, so the bot does
    # not answer across them.
    bot_paused = Column(Boolean, nullable=False, default=False, server_default="0")
    bot_updated_at = Column(DateTime(timezone=True), nullable=True)

    # The document upload link sent to this person. Unguessable, because the
    # page behind it is public: the person filling it in has no account.
    upload_token = Column(String(64), nullable=True, unique=True, index=True)
    upload_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    documents_submitted_at = Column(DateTime(timezone=True), nullable=True)
    # The Google Drive folder this person's documents were copied into.
    drive_folder_url = Column(String(500), nullable=True)

    # A question the bot could not answer, waiting for a person. Cleared only
    # by someone pressing "Question resolved" after answering it, never by
    # the bot and never by a reply alone: a reply may not settle it.
    needs_attention = Column(Boolean, nullable=False, default=False, server_default="0", index=True)
    attention_reason = Column(String(500), nullable=True)
    attention_at = Column(DateTime(timezone=True), nullable=True)
    attention_resolved_by = Column(String(200), nullable=True)
    attention_resolved_at = Column(DateTime(timezone=True), nullable=True)

    # Who is answering by hand while the bot is paused (Agent to Human), and
    # since when; cleared when they hand it back to the bot.
    handled_by = Column(String(200), nullable=True)
    handled_since = Column(DateTime(timezone=True), nullable=True)
    # The outcome the team last recorded for this chat (a disposition key);
    # the bot's own outcome is read from its step when it is more recent.
    disposition = Column(String(40), nullable=True)
    disposition_note = Column(String(500), nullable=True)
    disposition_by = Column(String(200), nullable=True)
    disposition_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ChatActivity(Base):
    """
    What the team did in a chat, in order: handing it from the bot to a
    person and back, and every disposition recorded, with who and when.
    """
    __tablename__ = "chat_activity"

    activity_id = Column(String(32), primary_key=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    # "to_person", "to_bot" or "disposition".
    kind = Column(String(20), nullable=False)
    value = Column(String(40), nullable=True)
    note = Column(String(500), nullable=True)
    by = Column(String(200), nullable=False)
    at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class WhatsAppMessage(Base):
    """
    Every message in a conversation, in either direction.

    Campaign sends are not copied here: they are already rows in
    whatsapp_campaign_recipients, and the thread reads them from there.
    """
    __tablename__ = "whatsapp_messages"

    message_id = Column(String(32), primary_key=True, index=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)

    direction = Column(String(3), nullable=False)  # IN, OUT
    # text, button (a template quick reply), interactive (a reply to one of
    # our buttons), image, document, audio, video, location, ... for IN;
    # text, buttons, link for OUT.
    kind = Column(String(20), nullable=False, default="text")
    body = Column(Text, nullable=True)
    # A tapped button's id or payload, or for OUT the buttons offered:
    # [{"id": ..., "title": ...}] or {"text": ..., "url": ...}.
    payload = Column(JSON, nullable=True)

    # Meta's id. Unique so a redelivered webhook is recorded once.
    provider_message_id = Column(String(100), nullable=True, unique=True, index=True)
    # For IN: the id of the message it answers, when it answers one.
    context_id = Column(String(100), nullable=True)

    # OUT only: SENT, DELIVERED, READ, FAILED.
    status = Column(String(20), nullable=True)
    error_reason = Column(String(500), nullable=True)
    # "bot", or the email of whoever typed it.
    sent_by = Column(String(200), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class WhatsAppInboundTask(Base):
    """Durable onboarding work linked to one persisted inbound message."""
    __tablename__ = "whatsapp_inbound_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'UNCERTAIN', 'RELEASED')",
            name="ck_whatsapp_inbound_task_status",
        ),
        Index("ix_whatsapp_inbound_task_phone_status_sequence", "phone", "status", "sequence_id"),
        Index("ix_whatsapp_inbound_task_status_lease", "status", "lease_expires_at"),
    )

    # This sequence establishes database insertion order for each phone.
    sequence_id = Column(Integer, primary_key=True, autoincrement=True)
    message_id = Column(String(32), ForeignKey("whatsapp_messages.message_id", ondelete="CASCADE"),
                        nullable=False, unique=True)
    provider_message_id = Column(String(100), nullable=True, unique=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False)
    # Meta phone_number_id, when supplied by the validated webhook. This is
    # provider routing context, not a workspace or tenant authorization claim.
    provider_account_id = Column(String(100), nullable=True)

    status = Column(String(20), nullable=False, default="PENDING", server_default="PENDING")
    owner_id = Column(String(64), nullable=True)
    fencing_token = Column(Integer, nullable=False, default=0, server_default="0")
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0, server_default="0")
    reconciliation_version = Column(Integer, nullable=False, default=0, server_default="0")
    error_code = Column(String(64), nullable=True)
    result = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    uncertain_at = Column(DateTime(timezone=True), nullable=True)


class WhatsAppInboundTaskReview(Base):
    """Append-only operator decisions for quarantined inbound work."""
    __tablename__ = "whatsapp_inbound_task_reviews"
    __table_args__ = (
        CheckConstraint("action IN ('KEEP_UNCERTAIN', 'RELEASE')", name="ck_inbound_review_action"),
        Index("ix_inbound_task_review_task_version", "task_sequence_id", "version"),
        UniqueConstraint("task_sequence_id", "version", name="uq_inbound_task_review_version"),
    )

    review_id = Column(String(32), primary_key=True)
    task_sequence_id = Column(Integer, nullable=False, index=True)
    task_message_id = Column(String(32), nullable=False, index=True)
    phone = Column(String(20), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    operator_id = Column(String(32), nullable=True)
    operator_email = Column(String(200), nullable=False)
    operator_role = Column(String(20), nullable=False)
    action = Column(String(32), nullable=False)
    reason = Column(String(500), nullable=False)
    evidence_refs = Column(JSON, nullable=False, default=list)
    reviewed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WhatsAppInboundEffect(Base):
    """Non-content evidence for an effect attempted while processing an inbound task."""
    __tablename__ = "whatsapp_inbound_effects"
    __table_args__ = (
        CheckConstraint(
            "state IN ('DATABASE_COMMITTED', 'PROVIDER_ACKNOWLEDGED', 'PROVIDER_REJECTED', 'OUTCOME_UNKNOWN')",
            name="ck_whatsapp_inbound_effect_state",
        ),
        Index("ix_whatsapp_inbound_effect_task_created", "task_sequence_id", "created_at"),
    )

    effect_id = Column(String(32), primary_key=True)
    task_sequence_id = Column(Integer, ForeignKey("whatsapp_inbound_tasks.sequence_id", ondelete="CASCADE"),
                              nullable=False, index=True)
    task_message_id = Column(String(32), ForeignKey("whatsapp_messages.message_id", ondelete="CASCADE"),
                             nullable=False, index=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    provider_account_id = Column(String(100), nullable=True)
    effect_type = Column(String(40), nullable=False)
    affected_record_id = Column(String(32), nullable=True)
    attempt_count = Column(Integer, nullable=False)
    fencing_token = Column(Integer, nullable=False)
    state = Column(String(32), nullable=False)
    provider_ack_id = Column(String(100), nullable=True)
    provider_status = Column(String(12), nullable=True)
    error_code = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WhatsAppOutboundIntent(Base):
    """Transactional intent to send an Inbox message after its authoring transaction commits."""
    __tablename__ = "whatsapp_outbound_intents"
    __table_args__ = (
        CheckConstraint(
            "state IN ('READY', 'CLAIMED', 'SENDING', 'ACKNOWLEDGED', 'REJECTED', 'UNCERTAIN', 'CANCELLED')",
            name="ck_whatsapp_outbound_intent_state",
        ),
        UniqueConstraint("task_message_id", "effect_key", name="uq_outbound_intent_task_effect"),
        UniqueConstraint("message_id", name="uq_outbound_intent_message"),
        Index("ix_outbound_intent_phone_state_sequence", "phone", "state", "sequence_id"),
        Index("ix_outbound_intent_state_lease", "state", "lease_expires_at"),
    )

    sequence_id = Column(Integer, primary_key=True, autoincrement=True)
    intent_id = Column(String(32), nullable=False, unique=True)
    task_sequence_id = Column(Integer, ForeignKey("whatsapp_inbound_tasks.sequence_id", ondelete="CASCADE"),
                              nullable=False, index=True)
    task_message_id = Column(String(32), ForeignKey("whatsapp_messages.message_id", ondelete="CASCADE"),
                             nullable=False, index=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    provider_account_id = Column(String(100), nullable=True)
    effect_key = Column(String(120), nullable=False)
    message_id = Column(String(32), ForeignKey("whatsapp_messages.message_id", ondelete="CASCADE"),
                        nullable=False)
    dispatch_kind = Column(String(20), nullable=False)
    dispatch_options = Column(JSON, nullable=True)
    state = Column(String(24), nullable=False, default="READY", server_default="READY")
    attempt_count = Column(Integer, nullable=False, default=0, server_default="0")
    owner_id = Column(String(64), nullable=True)
    fencing_token = Column(Integer, nullable=False, default=0, server_default="0")
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    provider_ack_id = Column(String(100), nullable=True)
    provider_status = Column(String(12), nullable=True)
    error_code = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sending_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class OnboardingDocument(Base):
    """A file uploaded through the onboarding link. One per document type, replaced on re-upload."""
    __tablename__ = "onboarding_documents"

    document_id = Column(String(32), primary_key=True, index=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    doc_type = Column(String(40), nullable=False)

    original_name = Column(String(255), nullable=True)
    stored_path = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=False)
    size_bytes = Column(Integer, nullable=False)

    # Until 11 Dec 2026 files were copied to Google Drive and the local copy
    # removed. Those Drive copies were deleted there; these columns only mark
    # the files whose one copy is gone. New files are never sent to Drive.
    drive_file_id = Column(String(100), nullable=True)
    drive_url = Column(String(500), nullable=True)
    drive_error = Column(String(500), nullable=True)

    # When the Aadhaar number on it was blacked out by hand, and by whom (12 Dec 2026,
    # services/document_store.mask): an Aadhaar is kept with its first eight digits hidden.
    masked_at = Column(DateTime(timezone=True), nullable=True)
    masked_by = Column(String(200), nullable=True)

    uploaded_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DocumentFile(Base):
    """
    The file itself, kept in DISHA's own database (11 Dec 2026): one row per
    onboarding document, never copied to Google Drive or any other service.
    Read and written only through services/document_store.
    """
    __tablename__ = "document_files"

    document_id = Column(String(32), ForeignKey("onboarding_documents.document_id", ondelete="CASCADE"),
                         primary_key=True)
    data = Column(LargeBinary, nullable=False)
    sha256 = Column(String(64), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    stored_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AttentionTicket(Base):
    """
    A conversation left for a person, as a ticket: raised when the bot (or
    someone in the team) marks it as needing attention, solved when someone
    presses "Question resolved". One open ticket per conversation; a further
    question while it is open is recorded as its latest question.
    """
    __tablename__ = "attention_tickets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    # The person the ticket is about: the one who asked.
    raised_by_name = Column(String(200), nullable=True)
    question = Column(String(500), nullable=True)
    latest_question = Column(String(500), nullable=True)
    questions_count = Column(Integer, nullable=False, default=1)
    # "bot", or the team member who marked it.
    raised_via = Column(String(200), nullable=False, default="bot")
    raised_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True, index=True)
    resolved_by = Column(String(200), nullable=True)
    # When the bot answered the question itself from what it knows: the answer
    # it sent. Such a ticket is raised and solved at once, by "bot".
    bot_answer = Column(Text, nullable=True)

    @property
    def ticket_id(self) -> str:
        return f"TKT-{self.id:05d}"

    @property
    def status(self) -> str:
        return "Resolved" if self.resolved_at else "Not resolved"


class FollowUp(Base):
    """
    One contact or task a disposition calls for: a nudge now, another
    tomorrow, a callback at the time asked, a visit for the District
    Coordinator. See dispositions.py for which, and followups.py for how
    they are carried out.

    `wants` is what the operations sheet asks for (mostly a call); `channel`
    is what was actually used, a WhatsApp nudge until calls are switched on.
    """
    __tablename__ = "follow_ups"

    followup_id = Column(String(32), primary_key=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    disposition = Column(String(40), nullable=False)
    purpose = Column(String(40), nullable=False)
    # bot, human or dc.
    owner = Column(String(10), nullable=False)
    wants = Column(String(20), nullable=False)
    channel = Column(String(20), nullable=True)
    due_at = Column(DateTime(timezone=True), nullable=False, index=True)
    # scheduled, waiting (no way to send yet), sent, replied, no_answer,
    # failed, done (a task), cancelled.
    status = Column(String(20), nullable=False, default="scheduled", index=True)
    attempt = Column(Integer, nullable=False, default=1)
    expects_reply = Column(Boolean, nullable=False, default=False)
    cancel_on_reply = Column(Boolean, nullable=False, default=True)
    task = Column(String(300), nullable=True)
    # The language variant the nudge went out in (en, hi, hinglish, gu...).
    language = Column(String(12), nullable=True)
    message_id = Column(String(64), nullable=True)
    note = Column(String(500), nullable=True)
    created_by = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    done_at = Column(DateTime(timezone=True), nullable=True)
    done_by = Column(String(200), nullable=True)


class LeadJourney(Base):
    """
    Every campaign lead's journey in short, kept up to date from the chats
    (lead_journey_store.py) so it can be queried with SQL: when each stage
    was reached, how it stands, and when it went to Eko Acquisition.
    """
    __tablename__ = "lead_journeys"

    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"), primary_key=True)
    name = Column(String(200), nullable=True)
    # in_progress, handed_over or closed.
    outcome = Column(String(20), nullable=False, index=True)
    furthest_stage = Column(String(30), nullable=True)
    furthest_index = Column(Integer, nullable=False, default=-1)
    disposition = Column(String(40), nullable=True)
    disposition_label = Column(String(120), nullable=True)
    campaign_at = Column(DateTime(timezone=True), nullable=True)
    interested_at = Column(DateTime(timezone=True), nullable=True)
    language_at = Column(DateTime(timezone=True), nullable=True)
    pin_at = Column(DateTime(timezone=True), nullable=True)
    education_at = Column(DateTime(timezone=True), nullable=True)
    investment_at = Column(DateTime(timezone=True), nullable=True)
    docs_ready_at = Column(DateTime(timezone=True), nullable=True)
    uploaded_at = Column(DateTime(timezone=True), nullable=True)
    handed_over_at = Column(DateTime(timezone=True), nullable=True)
    last_step = Column(String(300), nullable=True)
    last_activity_at = Column(DateTime(timezone=True), nullable=True, index=True)
    steps_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), nullable=False)


class LeadJourneyStep(Base):
    """One step of a lead's journey: what they did, and what we did next, with both times."""
    __tablename__ = "lead_journey_steps"

    step_id = Column(String(40), primary_key=True)
    phone = Column(String(20), ForeignKey("whatsapp_conversations.phone", ondelete="CASCADE"),
                   nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    # stage (a step of the journey) or event (something along the way).
    kind = Column(String(10), nullable=False)
    key = Column(String(60), nullable=False)
    at = Column(DateTime(timezone=True), nullable=True, index=True)
    what = Column(String(500), nullable=True)
    action = Column(String(500), nullable=True)
    action_at = Column(DateTime(timezone=True), nullable=True)
    by = Column(String(200), nullable=True)
    tone = Column(String(12), nullable=True)
    detail = Column(String(500), nullable=True)


class AICall(Base):
    """
    A call made by the AI calling agent (Voxomos), as it sent it back: the
    chat of the call turn by turn, how it ended, and the outcome AutoGMap
    marked from it (the user, 2026-11-05). Kept in full so the team can read
    what was said, and so the agent's own reading can be checked.
    """
    __tablename__ = "ai_calls"

    call_id = Column(String(32), primary_key=True)
    phone = Column(String(20), nullable=False, index=True)
    provider = Column(String(30), nullable=False, default="voxomos")
    # The provider's own id for the call: a repeat delivery updates, never duplicates.
    external_id = Column(String(120), nullable=True, unique=True)
    started_at = Column(DateTime(timezone=True), nullable=True, index=True)
    duration_seconds = Column(Integer, nullable=True)
    # "answered", "no_answer", "busy", "failed".
    status = Column(String(20), nullable=False, default="answered")
    # [{"speaker": "agent" | "candidate", "text": "...", "at": iso or null}]
    turns = Column(JSON, nullable=False, default=list)
    language = Column(String(10), nullable=True)
    recording_url = Column(String(500), nullable=True)
    # What the provider said the outcome was, as sent.
    provider_outcome = Column(String(200), nullable=True)
    # The disposition AutoGMap recorded from the call, and why.
    outcome = Column(String(40), nullable=True)
    outcome_reason = Column(String(300), nullable=True)
    outcome_at = Column(DateTime(timezone=True), nullable=True)
    summary = Column(Text, nullable=True)
    received_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CallRecording(Base):
    """
    A phone call's recording from the team's call-recorder app (Kavya Ma'am's
    phone, 11 Nov 2026), kept for training Sumit's AI calling agent. Only calls
    with people on the Applications tab are kept; the audio file is on disk
    under CALL_RECORDINGS_DIR.
    """
    __tablename__ = "call_recordings"

    recording_id = Column(String(32), primary_key=True)
    phone = Column(String(20), nullable=False, index=True)
    source = Column(String(30), nullable=False, default="phone_recorder")
    # The app's own id for the recording: sent twice, kept once.
    external_id = Column(String(200), nullable=True, unique=True)
    # "in" (they called us) or "out" (we called them); None when not said.
    direction = Column(String(10), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True, index=True)
    duration_seconds = Column(Integer, nullable=True)
    stored_path = Column(String(500), nullable=False)
    content_type = Column(String(100), nullable=True)
    size_bytes = Column(Integer, nullable=True)
    # Whose phone recorded it, as the app says.
    device = Column(String(100), nullable=True)
    received_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # What was said, written out on our server (18 Nov 2026), and what the call changed:
    # choosing the other programme (SBI or ESAF) on the call changes the chat's disposition.
    transcript = Column(Text, nullable=True)
    transcript_error = Column(String(300), nullable=True)
    outcome_note = Column(String(300), nullable=True)


class PartnerReplyKey(Base):
    """
    An outside system's Idempotency-Key for an Inbox reply (routers/partner_inbox, 30 Dec 2026):
    the same key sent twice gives back the first reply instead of sending a second one.
    message_id is empty while that first reply is being sent.
    """
    __tablename__ = "partner_reply_keys"

    caller = Column(String(40), primary_key=True)
    idempotency_key = Column(String(100), primary_key=True)
    phone = Column(String(20), nullable=False)
    message_id = Column(String(32), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
