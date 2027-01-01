"""
The WhatsApp inbox: conversations with the business number, and replying.

A conversation exists once someone has written to the number — a typed
message, a quick-reply tap, anything. Its thread also shows the campaign
messages that reached the same number, so a reply is read next to what it
answers.

Phone numbers appear in paths as digits only ("919876543210"): a "+" in a
path is easy to lose to URL encoding.
"""
import logging
import os
from datetime import datetime
from typing import List, Literal, Optional
from urllib.parse import quote

from contextvars import ContextVar

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from src.database import get_db
from src.models import Business
from src.models.inbox import (ChatActivity, FollowUp, OnboardingDocument, WhatsAppConversation,
                              WhatsAppInboundEffect, WhatsAppInboundTask, WhatsAppInboundTaskReview,
                              WhatsAppMessage, WhatsAppOutboundIntent)
from src.models.user import User
from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate
from src.routers.auth import current_admin, current_user
from src.services import dispositions as dz, followups, handover, nudge_templates, tickets
from src.services import document_store, inbox, lead_source, onboarding_bot, opt_out

logger = logging.getLogger("gmap_scraper.inbox")

# Which chats the signed-in account may see: None for all, "autogmap" for those
# a campaign reached, "not_autogmap" for every other (users.inbox_scope). Set
# per request by the auth middleware, bound here for the routes below.
_SCOPE: ContextVar[Optional[str]] = ContextVar("inbox_scope", default=None)


async def _bind_scope(request: Request) -> None:
    # Async, so it runs in the request's own context and the routes, run in a
    # thread with a copy of it, see the value.
    _SCOPE.set(getattr(request.state, "inbox_scope", None))


router = APIRouter(prefix="/api/v1/inbox", tags=["WhatsApp Inbox"], dependencies=[Depends(_bind_scope)])


def _scoped(db: Session, query):
    """A conversations query narrowed to the chats this account may see."""
    scope = _SCOPE.get()
    if not scope:
        return query
    ours = (db.query(WhatsAppCampaignRecipient.phone)
            .filter(WhatsAppCampaignRecipient.provider_message_id.isnot(None)))
    inside = WhatsAppConversation.phone.in_(ours)
    return query.filter(inside if scope == "autogmap" else ~inside)


def _may_see(db: Session, phone: str) -> bool:
    scope = _SCOPE.get()
    if not scope:
        return True
    ours = inbox.from_campaign(db, phone)
    return ours if scope == "autogmap" else not ours


class ConversationSummary(BaseModel):
    phone: str
    name: Optional[str] = None
    last_message: Optional[str] = None
    last_direction: Optional[str] = None
    last_message_at: Optional[datetime] = None
    unread: int = 0
    window_expires_at: Optional[datetime] = None
    bot_step: Optional[str] = None
    bot_step_label: Optional[str] = None
    bot_paused: bool = False
    documents: int = 0
    # Reached by an DISHA campaign. Only these does the bot answer; the
    # number is shared, and everyone else is another team's to handle.
    from_campaign: bool = False
    # A question waiting for a person; see onboarding_bot.flag.
    needs_attention: bool = False
    attention_reason: Optional[str] = None
    attention_at: Optional[datetime] = None
    # Agent to Human: the person answering by hand while the bot waits, and since when.
    handled_by: Optional[str] = None
    handled_since: Optional[datetime] = None
    # The chat's outcome now: {key, label, note, by, at, source ("team" or "bot")}.
    disposition: Optional[dict] = None
    # Where the lead came from (lead_source): {key, label, detail, via}; None when not a lead.
    source: Optional[dict] = None


class ThreadMessage(BaseModel):
    id: str
    direction: str
    # text, button, interactive, image, ... ; for OUT also buttons, link, and
    # campaign for a template sent by a campaign.
    kind: str
    body: Optional[str] = None
    payload: Optional[object] = None
    status: Optional[str] = None
    error_reason: Optional[str] = None
    sent_by: Optional[str] = None
    campaign: Optional[str] = None
    created_at: datetime


class DocumentInfo(BaseModel):
    document_id: str
    doc_type: str
    label: str
    original_name: Optional[str] = None
    content_type: str
    size_bytes: int
    uploaded_at: datetime
    drive_url: Optional[str] = None
    drive_error: Optional[str] = None
    # An Aadhaar whose number is not blacked out yet (document_store.needs_mask), and when it was.
    needs_mask: bool = False
    masked_at: Optional[datetime] = None
    masked_by_auto: bool = False


class ConversationDetail(ConversationSummary):
    category: Optional[str] = None
    district: Optional[str] = None
    state: Optional[str] = None
    bot_data: Optional[dict] = None
    documents_submitted_at: Optional[datetime] = None
    upload_url: Optional[str] = None
    drive_folder_url: Optional[str] = None
    messages: List[ThreadMessage] = []
    document_files: List[DocumentInfo] = []
    # The open ticket while it needs attention.
    ticket_id: Optional[str] = None
    # On the do-not-message list (services/opt_out): why, by whom, when.
    opted_out: Optional[dict] = None
    # A contact DISHA's campaigns reached: only their chat files may be filed as documents.
    campaign_contact: bool = False
    # This person's own document rows, for "File as...": {key, label, required, done}.
    document_rows: List[dict] = []


class FileDocumentRequest(BaseModel):
    doc_type: str = Field(..., min_length=1, max_length=40)


class SendRequest(BaseModel):
    message: str
    # The ready reply the Inbox suggested, when this message started from it: what the
    # team member changed in it is the agent's correction (agent_telemetry).
    suggested: Optional[str] = Field(None, max_length=4096)


class BotStateRequest(BaseModel):
    paused: bool


class AttentionRequest(BaseModel):
    # True marks the conversation for a person; False is "Question resolved".
    needed: bool
    reason: Optional[str] = Field(None, max_length=500)
    # Recorded with "Question resolved": how the chat ended up.
    disposition: Optional[str] = Field(None, max_length=40)
    note: Optional[str] = Field(None, max_length=500)
    # The time to call back, or the date to follow up on, for dispositions that ask.
    at: Optional[datetime] = None


class HandoverRequest(BaseModel):
    # "person": a person takes over and the bot stays quiet; "bot": the bot carries on.
    to: str = Field(..., pattern="^(person|bot)$")
    disposition: Optional[str] = Field(None, max_length=40)
    note: Optional[str] = Field(None, max_length=500)
    # Ask again the question the bot was waiting on (on handing back).
    resume: bool = True
    at: Optional[datetime] = None


class TeachRequest(BaseModel):
    faq_id: str = Field(..., max_length=40)
    question: str = Field(..., min_length=1, max_length=300)
    # The conversation it came from: the answer comes back in that person's language.
    phone: Optional[str] = Field(None, max_length=20)


class DispositionRequest(BaseModel):
    disposition: str = Field(..., max_length=40)
    note: Optional[str] = Field(None, max_length=500)
    # The time to call back, or the date to follow up on, for dispositions that ask.
    at: Optional[datetime] = None


class TaskDoneRequest(BaseModel):
    outcome: str = Field(..., min_length=1, max_length=60)
    note: Optional[str] = Field(None, max_length=500)


class InboundTaskReviewRequest(BaseModel):
    expected_version: int = Field(..., ge=0)
    # RELEASE skips the uncertain message for good and lets the bot answer
    # the person's next messages; KEEP_UNCERTAIN only records the review.
    action: Literal["KEEP_UNCERTAIN", "RELEASE"] = "KEEP_UNCERTAIN"
    reason: str = Field(..., min_length=10, max_length=500)
    evidence_refs: List[str] = Field(default_factory=list, max_length=10)

    @field_validator("evidence_refs")
    @classmethod
    def validate_evidence_refs(cls, value):
        if any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in value):
            raise ValueError("Evidence references must be short non-empty identifiers")
        return value


class BotSettings(BaseModel):
    enabled: bool
    triggers: List[str] = Field(default_factory=list)


class BotSettingsResponse(BotSettings):
    radius_km: float
    documents: List[dict]
    public_base_url_set: bool


def _phone(digits: str) -> str:
    phone = inbox.normalize_phone(digits)
    if not phone:
        raise HTTPException(status_code=400, detail="Not a phone number")
    return phone


def _get_conversation(db: Session, digits: str) -> WhatsAppConversation:
    conv = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == _phone(digits)).first()
    # A chat outside this account's inbox is as if it did not exist.
    if conv is None or not _may_see(db, conv.phone):
        raise HTTPException(status_code=404, detail="No conversation with this number")
    return conv


def _require_inbound_task_operator(user: User) -> None:
    if getattr(user, "role", None) not in {"admin", "manager", "operator"}:
        raise HTTPException(status_code=403, detail="Operator permission required")
    allowed = getattr(user, "allowed_tabs", None)
    if user.role != "admin" and allowed and "whatsapp-inbox" not in allowed:
        raise HTTPException(status_code=403, detail="Inbox access required")


def _names(db: Session, phones: list) -> dict:
    """A name for each number: the campaign recipient's, else the business's."""
    if not phones:
        return {}
    names = {}
    for b in db.query(Business.phone, Business.name).filter(Business.phone.in_(phones)).all():
        names.setdefault(b.phone, b.name)
    rows = (db.query(WhatsAppCampaignRecipient.phone, WhatsAppCampaignRecipient.name)
            .filter(WhatsAppCampaignRecipient.phone.in_(phones),
                    WhatsAppCampaignRecipient.name.isnot(None))
            .order_by(WhatsAppCampaignRecipient.created_at.asc()).all())
    for r in rows:
        names[r.phone] = r.name  # the latest campaign's name wins
    return names


def _unread(db: Session, convs: list) -> dict:
    if not convs:
        return {}
    epoch = datetime(1970, 1, 1)
    out = {}
    for conv in convs:
        since = conv.last_read_at or epoch
        out[conv.phone] = since
    rows = (db.query(WhatsAppMessage.phone, WhatsAppMessage.created_at)
            .filter(WhatsAppMessage.phone.in_(list(out)), WhatsAppMessage.direction == "IN")
            .all())
    counts = {}
    for phone, at in rows:
        if inbox.aware(at) > inbox.aware(out[phone]):
            counts[phone] = counts.get(phone, 0) + 1
    return counts


def _summary(conv, name, last, unread, docs, from_campaign=False, source=None) -> dict:
    return dict(
        phone=conv.phone,
        name=conv.profile_name or name,
        last_message=(last.body if last else None),
        last_direction=(last.direction if last else None),
        last_message_at=inbox.aware(conv.last_message_at),
        unread=unread,
        window_expires_at=inbox.window_expires_at(conv),
        bot_step=conv.bot_step,
        bot_step_label=onboarding_bot.STEP_LABELS.get(conv.bot_step),
        bot_paused=bool(conv.bot_paused),
        documents=docs,
        from_campaign=from_campaign,
        needs_attention=bool(conv.needs_attention),
        attention_reason=conv.attention_reason,
        attention_at=inbox.aware(conv.attention_at),
        handled_by=conv.handled_by if conv.bot_paused else None,
        handled_since=inbox.aware(conv.handled_since) if conv.bot_paused else None,
        disposition=handover.current(conv),
        source=source,
    )


@router.get("/conversations", response_model=List[ConversationSummary])
def list_conversations(
    q: Optional[str] = Query(None, max_length=100),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """Conversations, most recent first. `q` matches a number or a name."""
    query = _scoped(db, db.query(WhatsAppConversation))
    if q and q.strip():
        term = q.strip()
        digits = "".join(ch for ch in term if ch.isdigit())
        conds = [WhatsAppConversation.profile_name.ilike(f"%{term}%")]
        if digits:
            conds.append(WhatsAppConversation.phone.like(f"%{digits}%"))
        from sqlalchemy import or_
        query = query.filter(or_(*conds))
    convs = (query.order_by(WhatsAppConversation.last_message_at.desc().nullslast())
             .limit(limit).all())
    return [ConversationSummary(**s) for s in summaries(db, convs)]


def summaries(db: Session, convs: list, sources: Optional[dict] = None) -> List[dict]:
    """The Inbox list's line for each of these conversations, in their order (also the partner API's,
    routers/partner_inbox). `sources`: their lead_source labels, when the caller has them already."""
    if not convs:
        return []
    phones = [c.phone for c in convs]

    latest = (db.query(WhatsAppMessage.phone, func.max(WhatsAppMessage.created_at).label("at"))
              .filter(WhatsAppMessage.phone.in_(phones))
              .group_by(WhatsAppMessage.phone).subquery())
    last_by_phone = {}
    for m in (db.query(WhatsAppMessage)
              .join(latest, (WhatsAppMessage.phone == latest.c.phone)
                    & (WhatsAppMessage.created_at == latest.c.at)).all()):
        last_by_phone[m.phone] = m

    docs = dict(db.query(OnboardingDocument.phone, func.count(OnboardingDocument.document_id))
                .filter(OnboardingDocument.phone.in_(phones))
                .group_by(OnboardingDocument.phone).all())
    names = _names(db, phones)
    unread = _unread(db, convs)
    ours = inbox.campaign_phones(db, phones)
    if sources is None:
        sources = lead_source.for_phones(phones, ours)

    return [_summary(
        c, names.get(c.phone), last_by_phone.get(c.phone), unread.get(c.phone, 0), docs.get(c.phone, 0),
        c.phone in ours, sources.get(c.phone),
    ) for c in convs]


@router.get("/summary")
def inbox_summary(db: Session = Depends(get_db)):
    """How many conversations have something unread, for the sidebar badge."""
    convs = _scoped(db, db.query(WhatsAppConversation)).all()
    unread = _unread(db, convs)
    return {"unread_conversations": sum(1 for n in unread.values() if n)}


def _public_payload(m: WhatsAppMessage):
    """The payload as the page may see it: whether a file is held (never where), or why it is blocked."""
    if not isinstance(m.payload, dict):
        return m.payload
    blocked = inbox.unsafe_reason(m.payload) if m.direction == "IN" and m.kind in inbox.MEDIA_KINDS else None
    if blocked:
        return {**{k: v for k, v in m.payload.items() if k not in ("stored", "media_id")}, "blocked": blocked}
    if "stored" not in m.payload:
        return m.payload
    return {**{k: v for k, v in m.payload.items() if k != "stored"}, "available": True}


def _thread(db: Session, phone: str) -> List[ThreadMessage]:
    items = [ThreadMessage(
        id=m.message_id, direction=m.direction, kind=m.kind, body=m.body, payload=_public_payload(m),
        status=m.status, error_reason=m.error_reason, sent_by=m.sent_by, created_at=inbox.aware(m.created_at),
    ) for m in db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == phone).all()]

    # The campaign messages this number was sent, so a reply sits under what
    # it answers. Ones never handed to Meta are left out.
    sends = (db.query(WhatsAppCampaignRecipient, WhatsAppCampaign, WhatsAppTemplate)
             .join(WhatsAppCampaign, WhatsAppCampaign.campaign_id == WhatsAppCampaignRecipient.campaign_id)
             .outerjoin(WhatsAppTemplate, WhatsAppTemplate.template_id == WhatsAppCampaign.template_id)
             .filter(WhatsAppCampaignRecipient.phone == phone,
                     WhatsAppCampaignRecipient.provider_message_id.isnot(None))
             .all())
    for r, campaign, template in sends:
        items.append(ThreadMessage(
            id=r.recipient_id, direction="OUT", kind="campaign",
            # The words as they went out to this person, not the template's blanks.
            body=onboarding_bot.campaign_text(r, template) if template else None,
            payload=[b.get("text") for b in (template.buttons or []) if isinstance(b, dict) and b.get("text")]
            if template else None,
            status=r.status, error_reason=r.reason, sent_by="campaign", campaign=campaign.name,
            created_at=inbox.aware(r.sent_at or r.created_at),
        ))

    items.sort(key=lambda m: m.created_at)
    return items


@router.get("/conversations/{digits}", response_model=ConversationDetail)
def get_conversation(digits: str, db: Session = Depends(get_db)):
    conv = _get_conversation(db, digits)
    business = db.query(Business).filter(Business.phone == conv.phone).first()
    names = _names(db, [conv.phone])
    messages = _thread(db, conv.phone)
    last = next((m for m in reversed(messages) if m.kind != "campaign"), None)
    files = (db.query(OnboardingDocument).filter(OnboardingDocument.phone == conv.phone)
             .order_by(OnboardingDocument.uploaded_at.asc()).all())
    labels = onboarding_bot.DOCUMENT_LABELS

    from_campaign = any(m.kind == "campaign" for m in messages)
    summary = _summary(conv, names.get(conv.phone), None, _unread(db, [conv]).get(conv.phone, 0), len(files),
                       from_campaign,
                       lead_source.for_phones([conv.phone], {conv.phone} if from_campaign else set()).get(conv.phone))
    summary["last_message"] = last.body if last else None
    summary["last_direction"] = last.direction if last else None

    from src.services import chat_documents
    done = onboarding_bot.rows_done(f.doc_type for f in files)
    document_rows = [{"key": d["key"], "label": d["label"], "required": bool(d["required"]),
                      "done": d["key"] in done} for d in onboarding_bot.documents_for(conv)]

    token_live = conv.upload_token and inbox.aware(conv.upload_token_expires_at) and \
        inbox.aware(conv.upload_token_expires_at) > inbox.now()
    return ConversationDetail(
        **summary,
        category=business.category if business else None,
        district=business.district if business else None,
        state=business.state if business else None,
        bot_data=conv.bot_data,
        documents_submitted_at=inbox.aware(conv.documents_submitted_at),
        upload_url=onboarding_bot.upload_url(conv) if token_live else None,
        drive_folder_url=conv.drive_folder_url,
        ticket_id=(lambda t: t.ticket_id if t else None)(tickets.open_ticket(db, conv.phone)) if conv.needs_attention else None,
        opted_out=opt_out.as_dict(opt_out.entry(db, conv.phone)),
        campaign_contact=bool((conv.bot_data or {}).get("campaign")) or bool(summary.get("from_campaign")),
        document_rows=document_rows,
        messages=messages,
        document_files=[DocumentInfo(
            document_id=f.document_id, doc_type=f.doc_type, label=labels.get(f.doc_type, f.doc_type),
            original_name=f.original_name, content_type=f.content_type,
            size_bytes=f.size_bytes, uploaded_at=inbox.aware(f.uploaded_at),
            drive_url=f.drive_url, drive_error=f.drive_error,
            needs_mask=document_store.needs_mask(f), masked_at=inbox.aware(f.masked_at) if f.masked_at else None,
            masked_by_auto=f.masked_by == "auto",
        ) for f in files],
    )


@router.post("/conversations/{digits}/messages/{message_id}/document")
def file_chat_document(digits: str, message_id: str, payload: FileDocumentRequest, request: Request,
                       db: Session = Depends(get_db), user: User = Depends(current_user)):
    """
    "File as...": a photo or PDF the person sent in the chat, filed by a team member
    under one of their document rows (services/chat_documents.file_by_hand).
    """
    from src.services import audit, chat_documents
    conv = _get_conversation(db, digits)
    msg = (db.query(WhatsAppMessage)
           .filter(WhatsAppMessage.message_id == message_id, WhatsAppMessage.phone == conv.phone).first())
    if msg is None:
        raise HTTPException(status_code=404, detail="No such message in this conversation")
    try:
        document = chat_documents.file_by_hand(db, msg, payload.doc_type, getattr(user, "email", None) or "team")
    except chat_documents.AlreadyOnFile as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    audit.note(request, document=document["key"], filed_by_hand=True)
    db.refresh(msg)
    return {"document": document,
            "message": ThreadMessage(
                id=msg.message_id, direction=msg.direction, kind=msg.kind, body=msg.body,
                payload=_public_payload(msg), status=msg.status, error_reason=msg.error_reason,
                sent_by=msg.sent_by, created_at=inbox.aware(msg.created_at)).model_dump(mode="json")}


@router.get("/conversations/{digits}/inbound-tasks/uncertain")
def list_uncertain_inbound_tasks(
    digits: str, db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Show quarantined work and uncorrelated side-effect context to Inbox operators."""
    _require_inbound_task_operator(user)
    conv = _get_conversation(db, digits)
    tasks = (db.query(WhatsAppInboundTask)
             .filter(WhatsAppInboundTask.phone == conv.phone,
                     WhatsAppInboundTask.status == "UNCERTAIN")
             .order_by(WhatsAppInboundTask.sequence_id.asc()).all())
    results = []
    for task in tasks:
        since = task.started_at or task.uncertain_at or task.created_at
        side_effect_context = {
            "correlated": False,
            "warning": "Counts are temporal context only; they do not prove which task caused an effect.",
            "outbound_messages": db.query(func.count(WhatsAppMessage.message_id)).filter(
                WhatsAppMessage.phone == conv.phone, WhatsAppMessage.direction == "OUT",
                WhatsAppMessage.created_at >= since).scalar() or 0,
            "chat_activities": db.query(func.count(ChatActivity.activity_id)).filter(
                ChatActivity.phone == conv.phone, ChatActivity.at >= since).scalar() or 0,
            "followups": db.query(func.count(FollowUp.followup_id)).filter(
                FollowUp.phone == conv.phone, FollowUp.created_at >= since).scalar() or 0,
        }
        reviews = (db.query(WhatsAppInboundTaskReview)
                   .filter(WhatsAppInboundTaskReview.task_sequence_id == task.sequence_id)
                   .order_by(WhatsAppInboundTaskReview.version.asc()).all())
        effects = (db.query(WhatsAppInboundEffect)
                   .filter(WhatsAppInboundEffect.task_sequence_id == task.sequence_id,
                           WhatsAppInboundEffect.task_message_id == task.message_id,
                           WhatsAppInboundEffect.phone == conv.phone)
                   .order_by(WhatsAppInboundEffect.created_at.asc()).all())
        outbox_intents = (db.query(WhatsAppOutboundIntent)
                          .filter(WhatsAppOutboundIntent.task_sequence_id == task.sequence_id,
                                  WhatsAppOutboundIntent.task_message_id == task.message_id,
                                  WhatsAppOutboundIntent.phone == conv.phone)
                          .order_by(WhatsAppOutboundIntent.sequence_id.asc()).all())
        results.append({
            "task_id": task.sequence_id,
            "message_id": task.message_id,
            "phone": task.phone,
            "status": task.status,
            "enqueued_at": task.created_at,
            "started_at": task.started_at,
            "uncertain_at": task.uncertain_at,
            "attempt_count": task.attempt_count,
            "lease_expires_at": task.lease_expires_at,
            "fencing_token": task.fencing_token,
            "error_code": task.error_code,
            "reconciliation_version": task.reconciliation_version,
            "side_effect_context": side_effect_context,
            "correlated_effects": [{
                "effect_id": effect.effect_id,
                "effect_type": effect.effect_type,
                "affected_record_id": effect.affected_record_id,
                "state": effect.state,
                "created_at": effect.created_at,
                "attempt_count": effect.attempt_count,
                "fencing_token": effect.fencing_token,
                "provider_ack_id": effect.provider_ack_id,
                "provider_status": effect.provider_status,
                "confidence": ("transactional_database_record" if effect.state == "DATABASE_COMMITTED"
                               else "provider_api_acknowledgement" if effect.state == "PROVIDER_ACKNOWLEDGED"
                               else "explicit_provider_rejection" if effect.state == "PROVIDER_REJECTED"
                               else "unknown_provider_outcome"),
                "limit": ("This CRM activity and its evidence share a database transaction."
                          if effect.state == "DATABASE_COMMITTED" else
                          "Provider acknowledgement is not delivery confirmation; missing evidence does not prove no send."),
            } for effect in effects],
            "correlated_outbox_intents": [{
                "intent_id": intent.intent_id,
                "state": intent.state,
                "provider_account_id": intent.provider_account_id,
                "created_at": intent.created_at,
                "sending_at": intent.sending_at,
                "completed_at": intent.completed_at,
                "provider_ack_id": intent.provider_ack_id,
                "provider_status": intent.provider_status,
                "error_code": intent.error_code,
                "attempt_count": intent.attempt_count,
                "fencing_token": intent.fencing_token,
                "terminal": intent.state in {"ACKNOWLEDGED", "REJECTED", "CANCELLED"},
                "uncertain": intent.state == "UNCERTAIN",
            } for intent in outbox_intents],
            "reviews": [{
                "version": review.version, "operator_email": review.operator_email,
                "operator_role": review.operator_role, "action": review.action,
                "reason": review.reason, "evidence_refs": review.evidence_refs,
                "reviewed_at": review.reviewed_at,
            } for review in reviews],
        })
    return results


@router.get("/conversations/{digits}/outbound-intents/uncertain")
def list_uncertain_outbound_intents(
    digits: str, db: Session = Depends(get_db), user: User = Depends(current_user),
):
    """Expose non-content evidence for quarantined outbox sends to Inbox operators."""
    _require_inbound_task_operator(user)
    conv = _get_conversation(db, digits)
    intents = (db.query(WhatsAppOutboundIntent)
               .filter(WhatsAppOutboundIntent.phone == conv.phone,
                       WhatsAppOutboundIntent.state == "UNCERTAIN")
               .order_by(WhatsAppOutboundIntent.sequence_id.asc()).all())
    return [{
        "intent_id": intent.intent_id,
        "task_id": intent.task_sequence_id,
        "inbound_message_id": intent.task_message_id,
        "phone": intent.phone,
        "state": intent.state,
        "provider_account_id": intent.provider_account_id,
        "created_at": intent.created_at,
        "sending_at": intent.sending_at,
        "completed_at": intent.completed_at,
        "provider_ack_id": intent.provider_ack_id,
        "provider_status": intent.provider_status,
        "error_code": intent.error_code,
        "attempt_count": intent.attempt_count,
        "fencing_token": intent.fencing_token,
        "resolution": "Read-only evidence. Provider acceptance/delivery may be unknown; no replay action is available.",
    } for intent in intents]


@router.post("/conversations/{digits}/inbound-tasks/{task_id}/review")
def review_uncertain_inbound_task(
    digits: str, task_id: int, payload: InboundTaskReviewRequest,
    db: Session = Depends(get_db), user: User = Depends(current_user),
    background: BackgroundTasks = None,
):
    """Record a review; RELEASE also skips the message and unblocks the phone. Nothing is replayed."""
    from src.services import inbound_tasks

    _require_inbound_task_operator(user)
    conv = _get_conversation(db, digits)
    try:
        result = inbound_tasks.review_uncertain(
            db, phone=conv.phone, task_id=task_id, expected_version=payload.expected_version,
            action=payload.action, reason=payload.reason, evidence_refs=payload.evidence_refs,
            operator_id=getattr(user, "user_id", None), operator_email=user.email,
            operator_role=user.role,
        )
    except inbound_tasks.ReviewNotFound:
        raise HTTPException(status_code=404, detail="Uncertain inbound task not found")
    except inbound_tasks.ReviewStale:
        raise HTTPException(status_code=409, detail="Task review is stale; refresh before reviewing")
    if result["phone_unblocked"] and background is not None:
        # Later messages that waited behind this one run now, in order.
        background.add_task(inbound_tasks.drain_phone, conv.phone)
    return result


@router.get("/attention-alerts")
def attention_alerts(db: Session = Depends(get_db)):
    """
    Every conversation waiting for a person, newest first: shown on every page
    of the app until someone presses "Question resolved" in the chat.
    """
    convs = (_scoped(db, db.query(WhatsAppConversation)).filter(WhatsAppConversation.needs_attention.is_(True))
             .order_by(WhatsAppConversation.attention_at.desc()).all())
    names = _names(db, [c.phone for c in convs])
    out = []
    for c in convs:
        ticket = tickets.open_ticket(db, c.phone)
        out.append({"phone": c.phone, "name": c.profile_name or names.get(c.phone),
                    "reason": c.attention_reason, "at": inbox.aware(c.attention_at),
                    "ticket_id": ticket.ticket_id if ticket else None})
    return out


@router.get("/tickets")
def list_tickets(status: Optional[str] = Query(None, pattern="^(open|resolved)$"), include_tests: bool = False,
                 db: Session = Depends(get_db)):
    """Every ticket raised, newest first: who raised it, why, and when it was solved (the team's solved tests left out)."""
    return [t for t in tickets.history(db, status, include_tests=include_tests) if _may_see(db, t["phone"])]


@router.get("/claude-answers")
def claude_answers_summary(db: Session = Depends(get_db)):
    """Claude CLI's drafts for hard questions, for the Agent quality page: asked, drafted, sent by
    a person, left, waiting (counts only, no names or numbers)."""
    from src.services import claude_answers
    return claude_answers.stats(db)


@router.get("/tickets/recently-resolved")
def recently_resolved_tickets(db: Session = Depends(get_db)):
    """Tickets solved in the last two hours, announced across the app."""
    return [t for t in tickets.recently_resolved(db) if _may_see(db, t["phone"])]


@router.get("/conversations/{digits}/summary")
def get_conversation_summary(digits: str, db: Session = Depends(get_db)):
    """The conversation at a glance: who, how far, what they asked, and what to send next."""
    from src.services import chat_summary
    return chat_summary.summarise(db, _get_conversation(db, digits))


class ReplyRefused(Exception):
    """Why a typed reply cannot go: the number is blocked, or the 24-hour window is closed
    (closed_at says when; then only an approved template can reach the number)."""

    def __init__(self, detail: str, closed_at: Optional[datetime] = None):
        super().__init__(detail)
        self.detail, self.closed_at = detail, closed_at


def send_team_reply(db: Session, conv: WhatsAppConversation, body: str, *, sent_by: str) -> WhatsAppMessage:
    """
    A person's typed reply from the Inbox, and every rule it goes by: never to a blocked number,
    only while the 24-hour window is open (checked now, at sending), recorded in the thread with
    who sent it, and the chat taken over from the bot. The partner API's replies go through here
    too (routers/partner_inbox). The caller commits.
    """
    if opt_out.is_blocked(db, conv.phone):
        raise ReplyRefused(inbox.BLOCKED_REASON)
    if not inbox.window_open(conv):
        expires = inbox.window_expires_at(conv)
        raise ReplyRefused("The 24-hour reply window closed"
                           + (f" at {expires.strftime('%d %b, %H:%M UTC')}" if expires else "")
                           + ". Only an approved template can reach this number now.", expires)
    msg = inbox.send(db, conv.phone, body, sent_by=sent_by)
    # Someone answering by hand has read the conversation, and has taken it
    # over: the bot stays quiet here until it is handed back.
    conv.last_read_at = inbox.now()
    if msg.status != "FAILED":
        handover.take_over(db, conv, sent_by)
    return msg


@router.post("/conversations/{digits}/messages", response_model=ThreadMessage)
def send_message(
    digits: str,
    payload: SendRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """
    Reply with a typed message, from the business number.

    Meta allows this only within 24 hours of the person's last message, so the
    window is checked here and the refusal explains itself, instead of
    Meta's 131047 coming back after the fact.
    """
    body = (payload.message or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Message is empty")
    if len(body) > 4096:
        raise HTTPException(status_code=400, detail="Message is longer than 4096 characters")

    conv = _get_conversation(db, digits)
    try:
        msg = send_team_reply(db, conv, body, sent_by=user.email)
    except ReplyRefused as e:
        raise HTTPException(status_code=409, detail=e.detail)
    if payload.suggested and msg.status != "FAILED":
        from src.services import agent_telemetry
        agent_telemetry.log(db, "inbox_ready_reply", "chat", conv.phone, payload.suggested.strip(),
                            final_output=body, finalized_by=user.email)
    db.commit()
    if msg.status == "FAILED":
        raise HTTPException(status_code=502, detail=msg.error_reason)
    return ThreadMessage(
        id=msg.message_id, direction=msg.direction, kind=msg.kind, body=msg.body,
        status=msg.status, sent_by=msg.sent_by, created_at=inbox.aware(msg.created_at),
    )


@router.post("/conversations/{digits}/read")
def mark_read(digits: str, db: Session = Depends(get_db)):
    conv = _get_conversation(db, digits)
    conv.last_read_at = inbox.now()
    db.commit()
    return {"status": "ok"}


@router.post("/conversations/{digits}/bot")
def set_bot_state(digits: str, payload: BotStateRequest, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """Pause the bot to answer by hand, or let it carry on (a handover, without asking again)."""
    conv = _get_conversation(db, digits)
    if payload.paused:
        handover.take_over(db, conv, user.email)
    else:
        handover.hand_back(db, conv, user.email, resume=False)
    db.commit()
    return {"bot_paused": conv.bot_paused}


class ClaudeDraftSend(BaseModel):
    # The answer as the person sends it: Claude's draft, or their edit of it.
    text: Optional[str] = None


@router.post("/conversations/{digits}/claude-draft/send")
def send_claude_draft(digits: str, payload: ClaudeDraftSend, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    """Send Claude's drafted answer after reading it (SBI audit AGM-F07: Claude never sends by itself)."""
    from src.services import claude_answers
    conv = _get_conversation(db, digits)
    try:
        return claude_answers.send_draft(db, conv, user.email, payload.text)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/conversations/{digits}/claude-draft/discard")
def discard_claude_draft(digits: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Drop Claude's drafted answer; the ticket stays with the team."""
    from src.services import claude_answers
    conv = _get_conversation(db, digits)
    try:
        claude_answers.discard_draft(db, conv, user.email)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"discarded": True}


@router.post("/conversations/{digits}/handover")
def hand_over(digits: str, payload: HandoverRequest, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    """
    Agent to Human ("person") or Human to Agent ("bot"). Handing back records
    the disposition, solves an open ticket and lets the bot ask its question again.
    """
    conv = _get_conversation(db, digits)
    if payload.disposition and dz.normalise(payload.disposition) not in handover.DISPOSITIONS:
        raise HTTPException(status_code=400, detail="Unknown disposition")
    sent = None
    if payload.to == "person":
        handover.take_over(db, conv, user.email)
        if payload.disposition:
            handover.record(db, conv, payload.disposition, user.email, payload.note, at=payload.at)
    else:
        sent = handover.hand_back(db, conv, user.email, payload.disposition, payload.note, payload.resume,
                                  at=payload.at)
    db.commit()
    return {"bot_paused": conv.bot_paused, "handled_by": conv.handled_by, "bot_said": sent,
            "disposition": handover.current(conv)}


@router.post("/conversations/{digits}/disposition")
def set_disposition(digits: str, payload: DispositionRequest, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    """Record how the chat ended up (Interested, Call back later, Not reachable...)."""
    conv = _get_conversation(db, digits)
    try:
        now = handover.record(db, conv, payload.disposition, user.email, payload.note, at=payload.at)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    db.commit()
    return now


class OptOutRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=300)


@router.post("/conversations/{digits}/opt-out")
def put_on_opt_out(digits: str, payload: OptOutRequest = None, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """Never message this number again: no campaign, reminder or follow-up (the person asked, on a call, say)."""
    conv = _get_conversation(db, digits)
    e = opt_out.record(db, conv.phone, opt_out.TEAM, user.email, (payload.reason if payload else None))
    handover._log(db, conv, "opt_out", user.email, None, (payload.reason if payload else None))
    db.commit()
    return opt_out.as_dict(e)


@router.delete("/conversations/{digits}/opt-out")
def take_off_opt_out(digits: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """They asked to hear from us again: campaigns may reach them."""
    conv = _get_conversation(db, digits)
    if opt_out.remove(db, conv.phone, user.email, "Taken off by the team", unblock=True):
        handover._log(db, conv, "opt_in", user.email, None, None)
    db.commit()
    return {"opted_out": None}


@router.post("/conversations/{digits}/block")
def block_number(digits: str, payload: OptOutRequest = None, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """
    Block the number (any chat, from a campaign or not): nothing goes to it from us, from
    anyone, until the team unblocks it (DELETE .../opt-out). What they write still shows.
    """
    conv = _get_conversation(db, digits)
    e = opt_out.block(db, conv.phone, user.email, (payload.reason if payload else None))
    handover._log(db, conv, "blocked", user.email, None, (payload.reason if payload else None))
    db.commit()
    return opt_out.as_dict(e)


class MaskRequest(BaseModel):
    # Boxes over the number, as fractions of the picture: [{"x", "y", "w", "h"}], 0 to 1.
    # No boxes: "Looks right" on one masked automatically (aadhaar_mask).
    boxes: List[dict] = Field(..., min_length=0, max_length=10)


@router.post("/documents/{document_id}/mask")
def mask_document(document_id: str, payload: MaskRequest, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """
    Black out an Aadhaar's number on its picture (12 Dec 2026): admin and managers. Only the
    masked picture is kept; the unmasked one is gone for good.
    """
    if user.role not in ("admin", "manager"):
        raise HTTPException(status_code=403, detail="Only the admin or a manager can mask a document.")
    doc = db.query(OnboardingDocument).filter(OnboardingDocument.document_id == document_id).first()
    if doc is None or not _may_see(db, doc.phone):
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        document_store.mask(db, doc, payload.boxes, user.email)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    db.commit()
    return {"document_id": doc.document_id, "masked_at": doc.masked_at, "size_bytes": doc.size_bytes}


class EraseRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=300)


@router.post("/conversations/{digits}/erase")
def erase_person(digits: str, payload: EraseRequest, db: Session = Depends(get_db),
                 admin: User = Depends(current_admin)):
    """
    Erase this person's data at their request (DPDP; admin only): documents
    and chat (see services/retention). Their number stays on the do-not-message list.
    """
    from src.services import retention
    conv = _get_conversation(db, digits)
    opt_out.record(db, conv.phone, opt_out.TEAM, admin.email, "Asked for their data to be erased")
    out = retention.erase(db, conv.phone, admin.email, payload.reason.strip(), retention.ALL)
    db.commit()
    return out


@router.get("/opt-outs")
def list_opt_outs(db: Session = Depends(get_db)):
    """Every number on the do-not-message list, newest first, with counts by reason."""
    from src.models.opt_out import OptOut
    rows = [r for r in db.query(OptOut).order_by(OptOut.created_at.desc()).all() if _may_see(db, r.phone)]
    names = _names(db, [r.phone for r in rows])
    by = {}
    for r in rows:
        by[r.source] = by.get(r.source, 0) + 1
    return {"total": len(rows), "by_source": by, "sources": opt_out.SOURCES,
            "numbers": [{"phone": r.phone, "name": names.get(r.phone), **opt_out.as_dict(r)} for r in rows]}


@router.get("/conversations/{digits}/activity")
def chat_activity(digits: str, db: Session = Depends(get_db)):
    """Handovers and dispositions in this chat, oldest first."""
    conv = _get_conversation(db, digits)
    return handover.activity(db, conv.phone)


@router.get("/faq")
def faq_answers(db: Session = Depends(get_db)):
    """Every answer the bot can give, and the questions the team has taught it for each."""
    from src.services import faq_learning
    return faq_learning.answers(db)


@router.post("/faq/teach")
def teach_the_bot(payload: TeachRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """
    Tie a question the bot did not recognise to the answer that covers it, so
    the bot answers it (and questions like it) itself from now on. Returns the
    answer in the person's language, ready to send.
    """
    from src.services import eko_knowledge, faq_learning
    try:
        faq_learning.teach(db, payload.faq_id, payload.question)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    lang = "hi"
    if payload.phone:
        conv = db.get(WhatsAppConversation, inbox.normalize_phone(payload.phone))
        if conv is not None:
            lang = (conv.bot_data or {}).get("lang") or "hi"
    logger.info(f"inbox event=BOT_TAUGHT faq={payload.faq_id} by={user.email}")
    return {"faq_id": payload.faq_id, "answer": eko_knowledge.answer(payload.faq_id, lang, payload.question)}


@router.delete("/faq/teach")
def forget_a_teaching(payload: TeachRequest, db: Session = Depends(get_db)):
    from src.services import faq_learning
    faq_learning.forget(db, payload.faq_id, payload.question)
    return {"status": "ok"}


@router.get("/conversations/{digits}/calls")
def conversation_calls(digits: str, db: Session = Depends(get_db)):
    """The AI calling agent's calls with this person, newest first: each call's chat and its outcome."""
    from src.services import ai_calls
    return ai_calls.for_phone(db, _get_conversation(db, digits).phone)


@router.get("/conversations/{digits}/recordings")
def conversation_recordings(digits: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Recordings of phone calls with this person, from the call-recorder app, newest first."""
    from src.routers.call_recorder import LISTENERS
    from src.services import call_recordings
    if user.role not in LISTENERS:
        return []          # the owner only (19 Nov 2026): nothing shows for anyone else
    return call_recordings.for_phone(db, _get_conversation(db, digits).phone)


@router.get("/dispositions")
def disposition_options():
    return handover.options()


@router.get("/dispositions/{key}/leads")
def disposition_leads(key: str, db: Session = Depends(get_db)):
    """The chats with this disposition (a category or a sub-category), with what the team needs to act."""
    try:
        return handover.leads(db, key)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such disposition")


@router.get("/dispositions/dashboard")
def disposition_dashboard(days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db)):
    """Every chat's disposition now, the team's recent ones, and the chats people are handling."""
    return handover.dashboard(db, days)


@router.get("/dispositions/followups")
def followup_board(days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db)):
    """The nudges coming up, the team's and the District Coordinator's tasks, and how recent nudges went."""
    return followups.board(db, days)


@router.get("/followups/queue")
def action_queue(owner: Optional[str] = Query(None), db: Session = Depends(get_db)):
    """Every open action item: overdue, due today and upcoming, for one owner type or all."""
    return followups.queue(db, owner)


@router.post("/followups/{followup_id}/done")
def finish_task(followup_id: str, payload: TaskDoneRequest, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """A task (a visit, a reassignment) is done."""
    try:
        f = followups.complete_task(db, followup_id, user.email, payload.outcome, payload.note)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if f is None:
        raise HTTPException(status_code=404, detail="Follow-up not found")
    db.commit()
    return followups.as_dict(f)


@router.get("/conversations/{digits}/call-plan")
def chat_call_plan(digits: str, db: Session = Depends(get_db)):
    """When to call this lead and what to talk about (for the team, and the AI calling agent)."""
    from src.services import call_plan
    return call_plan.for_lead(db, _get_conversation(db, digits))


@router.get("/calls")
def calls_due(db: Session = Depends(get_db)):
    """Every lead a call is planned for, soonest first, each with its call plan."""
    from src.services import call_plan
    return call_plan.due(db)


@router.get("/conversations/{digits}/journey")
def chat_journey(digits: str, db: Session = Depends(get_db)):
    """This lead's journey: each step with its date, and what we did after it."""
    from src.services import lead_journey
    return lead_journey.build(db, _get_conversation(db, digits))


@router.get("/journeys/missing-steps")
def missing_steps(db: Session = Depends(get_db)):
    """Leads whose recorded steps do not add up: a step with no record of the one before it."""
    from src.services import journey_checks
    return journey_checks.find(db)


@router.get("/journeys/missing-actions")
def missing_actions(db: Session = Depends(get_db)):
    """Leads with no disposition where one is due, and dispositions whose action item is missing or overdue."""
    from src.services import journey_checks
    return journey_checks.find(db, journey_checks.DISPOSITIONS_AND_ACTIONS)


@router.get("/dispositions/journeys")
def journeys(limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db)):
    """Every campaign lead's journey in short, most recently active first."""
    from src.services import lead_journey
    return lead_journey.board(db, limit)


@router.get("/conversations/{digits}/followups")
def chat_followups(digits: str, db: Session = Depends(get_db)):
    """What this chat's dispositions have set in motion, latest first."""
    conv = _get_conversation(db, digits)
    return followups.for_chat(db, conv.phone)


@router.get("/dispositions/nudge-templates")
def nudge_template_list(db: Session = Depends(get_db)):
    """Every nudge in every language, and where each stands with Meta."""
    try:
        nudge_templates.refresh(db)
    except Exception:
        logger.exception("inbox event=NUDGE_TEMPLATE_REFRESH_FAILED")
    return nudge_templates.listing(db)


@router.post("/dispositions/nudge-templates/submit-all")
def submit_all_nudge_templates(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Every nudge, in every language, to Meta for review, when a person presses Submit all."""
    return nudge_templates.submit_all(db, user.email)


@router.post("/dispositions/nudge-templates/{purpose}/submit")
def submit_nudge_templates(purpose: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Send one nudge, in every language, to Meta for review. Only when a person presses Submit."""
    try:
        return nudge_templates.submit(db, purpose, user.email)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/bot-settings", response_model=BotSettingsResponse)
def get_bot_settings(db: Session = Depends(get_db)):
    cfg = onboarding_bot.get_settings(db)
    from src.services.pincode_coverage import RADIUS_KM
    return BotSettingsResponse(
        **cfg, radius_km=RADIUS_KM, documents=onboarding_bot.DOCUMENTS,
        public_base_url_set=bool((os.environ.get("PUBLIC_BASE_URL") or "").strip()),
    )


@router.put("/bot-settings", response_model=BotSettingsResponse)
def update_bot_settings(payload: BotSettings, db: Session = Depends(get_db)):
    if payload.enabled and not [t for t in payload.triggers if t.strip()]:
        raise HTTPException(status_code=400, detail="Name at least one button that starts the bot")
    onboarding_bot.save_settings(db, payload.enabled, payload.triggers)
    return get_bot_settings(db)


@router.get("/documents/{document_id}")
def get_document(document_id: str, request: Request, download: bool = False, db: Session = Depends(get_db)):
    doc = db.query(OnboardingDocument).filter(OnboardingDocument.document_id == document_id).first()
    if doc is not None and not _may_see(db, doc.phone):
        raise HTTPException(status_code=404, detail="Document not found")
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    from src.services import audit
    audit.note(request, document=doc.doc_type, download=bool(download))
    try:
        data = document_store.read(db, doc)
    except document_store.KeyMissing as e:
        logger.error(f"inbox event=DOCUMENT_LOCKED doc={doc.document_id} reason={e}")
        raise HTTPException(status_code=503, detail="This document is encrypted and the server's key is missing. "
                                                    "Ask the admin to check DOCUMENTS_ENCRYPTION_KEY.")
    if data is None:
        # Before 11 Dec 2026 a file's only copy could be in Google Drive; those were removed there.
        if doc.drive_file_id:
            raise HTTPException(status_code=410, detail="This file was kept only in Google Drive and has been removed "
                                                        "there. Ask the person to upload it again.")
        raise HTTPException(status_code=404, detail="Document not found")
    name = doc.original_name or f"{doc.doc_type}"
    # Only PDFs and pictures open in the page; anything else is downloaded.
    inline = not download and doc.content_type in _INLINE_TYPES
    disposition = f"{'inline' if inline else 'attachment'}; filename*=utf-8''{quote(name)}"
    return Response(content=data, media_type=doc.content_type,
                    headers={"Content-Disposition": disposition, "Cache-Control": "private, no-store",
                             "X-Content-Type-Options": "nosniff",
                             # DISHA's own documents viewer shows PDFs in a frame; no other site may.
                             "X-Frame-Options": "SAMEORIGIN",
                             "Content-Security-Policy": "frame-ancestors 'self'"})


# Shown in the page itself; anything else is only ever downloaded, so a file
# someone sent cannot run as a page on our domain.
_INLINE_TYPES = {
    "image/jpeg", "image/png", "image/webp", "image/gif",
    "video/mp4", "video/3gpp",
    "audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "audio/amr",
    "application/pdf",
}


def media_file(db: Session, msg: WhatsAppMessage):
    """
    (path, mime type) of a file in a chat, as the Inbox opens it: the stored copy, else fetched from
    WhatsApp now, while Meta still keeps it. A file that can carry malware is never served (403);
    one that cannot be fetched is 404. Also the partner API's (routers/partner_inbox).
    """
    # A file that can carry malware is never served, even one stored before this rule.
    blocked = inbox.unsafe_reason(msg.payload) if msg.direction == "IN" else None
    if blocked:
        raise HTTPException(status_code=403, detail=f"Blocked as unsafe: {blocked}. It cannot be opened or downloaded here.")

    path = (msg.payload or {}).get("stored")
    if not path or not os.path.isfile(path):
        if path:  # held once, since lost: fetch it again
            msg.payload = {k: v for k, v in msg.payload.items() if k != "stored"}
        error = inbox.fetch_media(msg)
        db.commit()
        if error:
            raise HTTPException(status_code=404, detail=f"This file could not be fetched from WhatsApp: {error}")
        path = msg.payload["stored"]
    return path, (msg.payload or {}).get("mime_type") or "application/octet-stream"


@router.get("/media/{message_id}")
def get_media(message_id: str, download: bool = False, db: Session = Depends(get_db)):
    """
    A photo, video, voice note or document someone sent.

    Normally fetched from Meta when it arrived; if that failed, or it arrived
    before this existed, it is fetched now, while Meta still keeps it.
    """
    msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == message_id).first()
    if msg is None or msg.kind not in inbox.MEDIA_KINDS or not _may_see(db, msg.phone):
        raise HTTPException(status_code=404, detail="No such file")
    path, mime = media_file(db, msg)
    inline = mime in _INLINE_TYPES and not download
    name = (msg.payload or {}).get("filename") or os.path.basename(path)
    return FileResponse(
        path, media_type=mime if inline else "application/octet-stream", filename=name,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "default-src 'none'; sandbox"},
    )


@router.post("/conversations/{digits}/attention")
def set_attention(digits: str, payload: AttentionRequest, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """
    Mark a conversation as needing attention, or clear it once answered.

    Only people an DISHA campaign reached are marked, by the bot or by
    hand; the number is shared, and other teams' conversations are theirs.
    Clearing is done only here, by a person: the bot never clears it.
    """
    conv = _get_conversation(db, digits)
    if payload.needed:
        if not inbox.from_campaign(db, conv.phone):
            raise HTTPException(status_code=409,
                                detail="Only conversations from an DISHA campaign can be marked for attention")
        onboarding_bot.flag(conv, payload.reason or f"Marked by {user.email}")
        ticket = tickets.raise_or_update(db, conv, via=user.email)
    else:
        if payload.disposition and dz.normalise(payload.disposition) not in handover.DISPOSITIONS:
            raise HTTPException(status_code=400, detail="Unknown disposition")
        conv.needs_attention = False
        conv.attention_resolved_by = user.email
        conv.attention_resolved_at = inbox.now()
        ticket = tickets.resolve(db, conv.phone, user.email)
        if payload.disposition:
            # Resolving a ticket must not open the next one: the team is emailed, nothing more.
            handover.record(db, conv, payload.disposition, user.email, payload.note, at=payload.at, ticket=False)
    db.commit()
    return {"needs_attention": conv.needs_attention, "attention_reason": conv.attention_reason,
            "ticket": tickets.as_dict(ticket) if ticket else None}


@router.post("/conversations/{digits}/media", response_model=ThreadMessage)
async def send_media(
    digits: str,
    file: UploadFile = File(...),
    caption: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """
    Send a photo, video, audio clip or document from the business number.

    JPEG and PNG go as photos, MP4 and 3GP as videos, AAC, MP3, M4A, AMR and
    OGG as audio; anything else is sent as a document. Like a typed reply,
    only within 24 hours of the person's last message.
    """
    conv = _get_conversation(db, digits)
    if not inbox.window_open(conv):
        raise HTTPException(status_code=409, detail=(
            "The 24-hour reply window has closed. Only an approved template can reach this number now."))

    mime = (file.content_type or "application/octet-stream").split(";")[0].strip().lower()
    kind = inbox.media_kind(mime)
    limit = inbox.SEND_LIMIT[kind]
    content = await file.read(limit + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The file is empty")
    if len(content) > limit:
        raise HTTPException(status_code=413, detail=(
            f"WhatsApp takes a {kind} of up to {limit // (1024 * 1024)} MB; this file is larger."))

    msg = inbox.send_media(db, conv.phone, content, mime, os.path.basename(file.filename or "file"),
                           (caption or "").strip() or None, sent_by=user.email)
    conv.last_read_at = inbox.now()
    if msg.status != "FAILED":
        handover.take_over(db, conv, user.email)
    db.commit()
    if msg.status == "FAILED":
        raise HTTPException(status_code=502, detail=msg.error_reason)
    return ThreadMessage(
        id=msg.message_id, direction=msg.direction, kind=msg.kind, body=msg.body,
        payload=_public_payload(msg), status=msg.status, sent_by=msg.sent_by,
        created_at=inbox.aware(msg.created_at),
    )
