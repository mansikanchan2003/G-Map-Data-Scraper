"""
The WhatsApp inbox: every conversation with the business number.

Inbound messages arrive through the webhook and are recorded here whatever
they are — a typed message, a quick-reply tap, a photo. Outbound ones are sent
through here too, whether a person typed them in the dashboard or the
onboarding bot sent them, so the thread shows both and says which was which.

Campaign template sends are not copied in. They already live in
whatsapp_campaign_recipients, and the thread reads them from there.
"""
import json
import logging
import os
import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.models.inbox import WhatsAppConversation, WhatsAppInboundEffect, WhatsAppInboundTask, WhatsAppMessage
from src.services.meta_whatsapp_service import MetaWhatsAppService

logger = logging.getLogger("gmap_scraper.inbox")

_INBOUND_EFFECT_CONTEXT: ContextVar[Optional[dict]] = ContextVar("inbound_effect_context", default=None)


@contextmanager
def correlate_inbound_effects(*, sequence_id: int, message_id: str, phone: str,
                              provider_account_id: Optional[str], attempt_count: int,
                              fencing_token: int):
    """Bind non-sensitive task identity while the existing inbound pipeline runs."""
    token = _INBOUND_EFFECT_CONTEXT.set({
        "sequence_id": sequence_id, "message_id": message_id, "phone": phone,
        "provider_account_id": provider_account_id, "attempt_count": attempt_count,
        "fencing_token": fencing_token,
    })
    try:
        yield
    finally:
        _INBOUND_EFFECT_CONTEXT.reset(token)


def _record_inbound_send_effect(db: Session, message: WhatsAppMessage, *, ok: bool,
                                provider_id: Optional[str], provider_status: Optional[str]) -> None:
    context = _INBOUND_EFFECT_CONTEXT.get()
    if context is None:
        return
    if message.phone != context["phone"]:
        raise ValueError("outbound effect phone does not match inbound task")
    status = str(provider_status)[:12] if provider_status is not None else None
    state = ("PROVIDER_ACKNOWLEDGED" if ok else
             "PROVIDER_REJECTED" if status is not None else "OUTCOME_UNKNOWN")
    db.add(WhatsAppInboundEffect(
        effect_id=message.message_id,
        task_sequence_id=context["sequence_id"],
        task_message_id=context["message_id"],
        phone=context["phone"],
        provider_account_id=context["provider_account_id"],
        effect_type="OUTBOUND_WHATSAPP",
        affected_record_id=message.message_id,
        attempt_count=context["attempt_count"],
        fencing_token=context["fencing_token"],
        state=state,
        provider_ack_id=(str(provider_id)[:100] if provider_id else None),
        provider_status=status,
        error_code=None if ok else ("PROVIDER_REJECTED" if status is not None else "OUTCOME_UNKNOWN"),
        created_at=message.created_at,
    ))


def record_inbound_database_effect(db: Session, *, phone: str, effect_type: str,
                                  affected_record_id: str) -> None:
    """Add non-content evidence in the same transaction as an existing DB effect."""
    context = _INBOUND_EFFECT_CONTEXT.get()
    if context is None:
        return
    if phone != context["phone"]:
        raise ValueError("database effect phone does not match inbound task")
    if effect_type not in {"CRM_ACTIVITY", "FOLLOWUP_SCHEDULED", "FOLLOWUP_CANCELLED"}:
        raise ValueError("unsupported inbound database effect type")
    db.add(WhatsAppInboundEffect(
        effect_id=uuid.uuid4().hex,
        task_sequence_id=context["sequence_id"],
        task_message_id=context["message_id"],
        phone=phone,
        provider_account_id=context["provider_account_id"],
        effect_type=effect_type,
        affected_record_id=affected_record_id,
        attempt_count=context["attempt_count"],
        fencing_token=context["fencing_token"],
        state="DATABASE_COMMITTED",
        error_code=None,
    ))

# Meta accepts a free-form message only within 24 hours of the person's last
# message to us. Anything later needs an approved template.
REPLY_WINDOW = timedelta(hours=24)

# Labels for what cannot be shown as text, so the thread still says something
# arrived rather than showing an empty bubble.
_MEDIA_LABELS = {
    "image": "Photo", "video": "Video", "audio": "Voice message",
    "document": "Document", "sticker": "Sticker",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: Optional[datetime]) -> Optional[datetime]:
    """Read a stored timestamp as UTC. SQLite hands back a naive one."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def normalize_phone(raw: Optional[str]) -> str:
    """
    Meta sends "919876543210"; recipients are stored as "+919876543210".

    One form for both, or a thread could never be joined to the campaigns that
    reached the same number.
    """
    digits = re.sub(r"\D", "", raw or "")
    return f"+{digits}" if digits else ""


def campaign_phones(db: Session, phones: Optional[list] = None) -> set:
    """
    The numbers an AutoGMap campaign has reached.

    The business number is shared with other teams and their own outreach,
    so being in the inbox says nothing about where someone came from. A
    campaign message Meta accepted for the number does.
    """
    from src.models.whatsapp import WhatsAppCampaignRecipient

    query = db.query(WhatsAppCampaignRecipient.phone).filter(
        WhatsAppCampaignRecipient.provider_message_id.isnot(None))
    if phones is not None:
        if not phones:
            return set()
        query = query.filter(WhatsAppCampaignRecipient.phone.in_(phones))
    return {p for (p,) in query.distinct().all()}


def from_campaign(db: Session, phone: str) -> bool:
    return phone in campaign_phones(db, [phone])


def being_sent(db: Session, phone: str) -> bool:
    """
    A campaign message for this number is going out right now. A shop's
    auto-reply can arrive within seconds of it, before the send is saved
    (the user, 2026-10-26): the chat is a campaign's all the same.
    """
    from src.models.whatsapp import WhatsAppCampaignRecipient

    return db.query(WhatsAppCampaignRecipient.recipient_id).filter(
        WhatsAppCampaignRecipient.phone == phone,
        WhatsAppCampaignRecipient.status == "PROCESSING").first() is not None


def window_expires_at(conv: WhatsAppConversation) -> Optional[datetime]:
    last = aware(conv.last_inbound_at)
    return last + REPLY_WINDOW if last else None


def window_open(conv: WhatsAppConversation) -> bool:
    expires = window_expires_at(conv)
    return bool(expires and now() < expires)


def conversation(db: Session, phone: str, profile_name: Optional[str] = None) -> WhatsAppConversation:
    """The conversation with this number, created on first contact."""
    conv = db.query(WhatsAppConversation).filter(WhatsAppConversation.phone == phone).first()
    if conv is None:
        conv = WhatsAppConversation(phone=phone, bot_paused=False)
        db.add(conv)
        db.flush()
    if profile_name:
        conv.profile_name = profile_name[:200]
    return conv


def describe_inbound(message: dict):
    """(kind, body, payload) for one inbound message as Meta sends it."""
    kind = (message.get("type") or "unknown").lower()[:20]

    if kind == "text":
        return "text", (message.get("text") or {}).get("body") or "", None

    if kind == "button":
        # A quick-reply button on a template, such as a campaign's.
        button = message.get("button") or {}
        return "button", button.get("text") or "", {"payload": button.get("payload")}

    if kind == "interactive":
        # A reply button or list row on a message we sent outside a template,
        # which is what the onboarding bot sends. The id is what it matches on.
        inter = message.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply")
        if reply:
            return "interactive", reply.get("title") or "", {"id": reply.get("id")}
        form = (inter.get("nfm_reply") or {}).get("response_json")
        if form:
            try:
                answers = {k: v for k, v in json.loads(form).items() if k != "flow_token"}
            except (ValueError, AttributeError):
                answers = {}
            shown = "; ".join(f"{k}: {v}" for k, v in answers.items())
            return "interactive", f"[Form reply] {shown}".strip(), {"form": answers}
        return "interactive", "[Form reply]", None

    if kind in _MEDIA_LABELS:
        media = message.get(kind) or {}
        caption = media.get("caption") or media.get("filename") or ""
        label = _MEDIA_LABELS[kind]
        payload = {
            "media_id": media.get("id"),
            "mime_type": media.get("mime_type"),
            "filename": media.get("filename"),
        }
        reason = unsafe_reason(payload)
        if reason:
            payload["blocked"] = reason
        return kind, f"[{label}] {caption}".strip(), payload

    if kind == "location":
        loc = message.get("location") or {}
        place = ", ".join(p for p in (loc.get("name"), loc.get("address")) if p)
        return "location", f"[Location] {place}".strip(), {
            "latitude": loc.get("latitude"), "longitude": loc.get("longitude"),
        }

    if kind == "reaction":
        emoji = (message.get("reaction") or {}).get("emoji") or ""
        return "reaction", f"Reacted {emoji}".strip(), None

    if kind == "contacts":
        cards = message.get("contacts") or []
        people = [", ".join(filter(None, [(c.get("name") or {}).get("formatted_name"),
                                          *[p.get("phone") for p in c.get("phones") or []]])) for c in cards]
        return "contacts", f"[Contact card] {' | '.join(p for p in people if p)}".strip(), {"contacts": cards}

    if kind == "unsupported":
        # WhatsApp sends the API no content for these (Meta error 131051): a
        # poll, a view-once photo or video, an edited or deleted message, an
        # event, or something only newer WhatsApp apps can send.
        err = (message.get("errors") or [{}])[0]
        reason = ((err.get("error_data") or {}).get("details") or err.get("title") or "")[:300]
        return "unsupported", UNSUPPORTED_TEXT, {"code": err.get("code"), "reason": reason}

    if kind == "request_welcome":
        return kind, "[Opened a chat with us for the first time]", None

    if kind == "system":
        return kind, f"[WhatsApp notice] {(message.get('system') or {}).get('body') or ''}".strip(), message.get("system")

    if kind == "order":
        items = (message.get("order") or {}).get("product_items") or []
        return kind, f"[Order: {len(items)} item{'s' if len(items) != 1 else ''}]", message.get("order")

    # Anything newer: kept whole, so what it was can still be read later.
    return kind, f"[A {kind} message this inbox cannot show yet]", {"raw": message}


def _provider_message_exists(db: Session, provider_id: str) -> bool:
    return db.query(WhatsAppMessage.message_id).filter(
        WhatsAppMessage.provider_message_id == provider_id
    ).first() is not None


# What the inbox shows for a message WhatsApp does not pass on to the API.
UNSUPPORTED_TEXT = ("[WhatsApp did not pass this message on: it can be a poll, a view-once photo or video, an edited "
                    "or deleted message, or something newer. Ask them to send it again as a normal message]")


def record_inbound(
    db: Session,
    message: dict,
    profile_name: Optional[str] = None,
    *,
    provider_account_id: Optional[str] = None,
) -> Optional[WhatsAppMessage]:
    """
    Store one inbound message, or nothing if it was already stored.

    Meta redelivers a webhook until it gets a 200, so the same message can
    arrive more than once; its id decides.
    """
    phone = normalize_phone(message.get("from"))
    if not phone:
        return None

    provider_id = message.get("id")
    if provider_id and _provider_message_exists(db, provider_id):
        return None

    kind, body, payload = describe_inbound(message)
    try:
        at = datetime.fromtimestamp(int(message.get("timestamp")), tz=timezone.utc)
    except (TypeError, ValueError):
        at = now()

    conv = conversation(db, phone, profile_name)
    msg = WhatsAppMessage(
        message_id=uuid.uuid4().hex,
        phone=phone,
        direction="IN",
        kind=kind,
        body=body,
        payload=payload,
        provider_message_id=provider_id,
        context_id=(message.get("context") or {}).get("id"),
        created_at=at,
    )
    try:
        # The read above is a fast path. The database uniqueness constraint is
        # the concurrency guard when two webhook requests race after that read.
        # Keep a duplicate conflict inside a savepoint so the caller can still
        # commit other events from this webhook transaction.
        with db.begin_nested():
            db.add(msg)
            db.flush()
    except IntegrityError:
        if provider_id and _provider_message_exists(db, provider_id):
            return None
        raise

    # A reaction does not reopen the reply window in Meta's rules, but every
    # other inbound message does.
    if kind != "reaction" and (conv.last_inbound_at is None or aware(conv.last_inbound_at) < at):
        conv.last_inbound_at = at
        # A genuine reply starts a new pause. Clear the prior reminder markers
        # here, where receipt order is known, rather than inferring it from
        # second precision webhook timestamps or message row ordering.
        data = dict(conv.bot_data or {})
        changed = False
        for key in ("nudge_message_id", "closure_message_id", "nudge_for", "closure_for"):
            if key in data:
                data.pop(key)
                changed = True
        if changed:
            conv.bot_data = data
    if conv.last_message_at is None or aware(conv.last_message_at) < at:
        conv.last_message_at = at
    db.add(WhatsAppInboundTask(
        message_id=msg.message_id,
        provider_message_id=provider_id,
        phone=phone,
        provider_account_id=provider_account_id,
    ))
    return msg


def send(
    db: Session,
    phone: str,
    body: str,
    *,
    sent_by: str,
    buttons: Optional[list] = None,
    link: Optional[dict] = None,
) -> WhatsAppMessage:
    """
    Send a free-form message and record it, sent or not.

    `buttons` ([{"id", "title"}], at most three) makes it a reply-button
    message; `link` ({"text", "url"}) gives it one button that opens a page.
    A refusal by Meta is recorded with its reason rather than dropped: a
    message that silently failed is worse than one visibly marked failed.

    The caller decides whether the 24-hour window allows it. A blocked number
    (services/opt_out) is never sent to: the message is recorded as failed.
    """
    if _blocked(db, phone):
        return _refused(db, phone, body, sent_by)
    if sent_by in HARNESS_CHECKED:
        checked = harness_checked(db, phone, body, buttons=buttons, link=link, source=sent_by)
        if checked != body:
            body, buttons, link = checked, None, None
    meta = MetaWhatsAppService()
    if buttons:
        kind, payload = "buttons", buttons
        dispatch_kind, dispatch_options = "buttons", None
    elif link:
        kind, payload = "link", link
        dispatch_kind, dispatch_options = "link", None
    else:
        kind, payload = "text", None
        dispatch_kind, dispatch_options = "text", None

    ok, provider_id, provider_status, error, _c = invoke_outbound_provider(
        meta, dispatch_kind, phone, body, payload, dispatch_options)

    conv = conversation(db, phone)
    msg = WhatsAppMessage(
        message_id=uuid.uuid4().hex,
        phone=phone,
        direction="OUT",
        kind=kind,
        body=body,
        payload=payload,
        provider_message_id=provider_id,
        status="SENT" if ok else "FAILED",
        error_reason=None if ok else (error or "Unknown error")[:500],
        sent_by=sent_by,
        created_at=now(),
    )
    db.add(msg)
    conv.last_message_at = msg.created_at
    db.flush()
    _record_inbound_send_effect(db, msg, ok=ok, provider_id=provider_id, provider_status=provider_status)
    db.flush()
    if not ok:
        logger.warning(f"inbox event=SEND_FAILED phone=...{phone[-4:]} by={sent_by} reason={msg.error_reason}")
    return msg


# Who sends automatically (the bot, its reminders, the Kiosk-website nudges and replies): what they send
# is checked by the harness first (services/harness, 1 Jan 2027). The team's own replies are not.
HARNESS_CHECKED = ("bot", "website_nudge", "website_reply")


def harness_checked(db: Session, phone: str, body: str, *, buttons: Optional[list] = None,
                    link: Optional[dict] = None, source: str = "bot") -> str:
    """
    An automatic message as the harness lets it go: the body when no rule of the platform, Eko's standing
    rules or Eko's own fires (its buttons' and link's words are read too), else the handover message, and
    the chat goes to a person with the bot paused. Logged by rule id only, never the words.
    """
    from src.services import harness
    words = [body or ""]
    words += [str(b.get("title") or "") for b in buttons or [] if isinstance(b, dict)]
    if link:
        words.append(str(link.get("text") or ""))
    verdict = harness.check_outgoing(db, "\n".join(w for w in words if w), source[:20])
    if verdict.ok:
        return body
    conv = conversation(db, phone)
    conv.needs_attention = True
    conv.attention_reason = verdict.reason[:500]
    conv.attention_at = now()
    conv.attention_resolved_by = None
    conv.attention_resolved_at = None
    conv.bot_paused = True
    logger.info(f"inbox event=HARNESS_REPLACED phone=...{phone[-4:]} rules={[f['rule_id'] for f in verdict.fired]}")
    return verdict.text


def _blocked(db: Session, phone: str) -> bool:
    """Blocked by the team (services/opt_out.BLOCKED). Read by table, not by import: the
    do-not-message list belongs to the campaigns module, and the Inbox does not reach into it."""
    from sqlalchemy import text
    return db.execute(text("SELECT 1 FROM opt_outs WHERE phone = :p AND source = 'blocked'"),
                      {"p": phone}).first() is not None


BLOCKED_REASON = "Blocked: this number is blocked, so nothing is sent to it. Unblock it in the chat first."


def _refused(db: Session, phone: str, body: str, sent_by: str) -> WhatsAppMessage:
    """A message to a blocked number: never sent, recorded as failed with the reason."""
    conversation(db, phone)
    msg = WhatsAppMessage(message_id=uuid.uuid4().hex, phone=phone, direction="OUT", kind="text", body=body,
                          status="FAILED", error_reason=BLOCKED_REASON, sent_by=sent_by, created_at=now())
    db.add(msg)
    db.flush()
    logger.info(f"inbox event=BLOCKED_NOT_SENT phone=...{phone[-4:]} by={sent_by}")
    return msg


def invoke_outbound_provider(provider, dispatch_kind: str, phone: str, body: str,
                             payload=None, dispatch_options: Optional[dict] = None):
    """Inbox-owned provider dispatch mapping shared by direct and outbox sends."""
    if dispatch_kind == "text":
        return provider.send_text_message(phone, body)
    if dispatch_kind == "buttons":
        return provider.send_button_message(phone, body, payload or [])
    if dispatch_kind == "link":
        if not isinstance(payload, dict) or not payload.get("text") or not payload.get("url"):
            raise ValueError("link dispatch payload is invalid")
        return provider.send_link_message(phone, body, payload["text"], payload["url"])
    raise ValueError("unsupported Inbox dispatch kind")


def send_template(db: Session, phone: str, meta_name: str, language: str, body: str, *,
                  sent_by: str, components: Optional[list] = None) -> WhatsAppMessage:
    """
    Send an approved template, for when the 24-hour window is shut, and record
    it in the thread with the words it carries. Recorded as sent or failed,
    like send(). `components` carries the values of a template with placeholders.
    """
    if _blocked(db, phone):
        return _refused(db, phone, body, sent_by)
    if components:
        ok, provider_id, provider_status, error, _c = MetaWhatsAppService().send_template_message(
            phone, meta_name, language, components)
    else:
        ok, provider_id, provider_status, error, _c = MetaWhatsAppService().send_template_message(phone, meta_name, language)
    conv = conversation(db, phone)
    msg = WhatsAppMessage(
        message_id=uuid.uuid4().hex, phone=phone, direction="OUT", kind="text", body=body,
        payload={"template": meta_name, "language": language}, provider_message_id=provider_id,
        status="SENT" if ok else "FAILED", error_reason=None if ok else (error or "Unknown error")[:500],
        sent_by=sent_by, created_at=now(),
    )
    db.add(msg)
    conv.last_message_at = msg.created_at
    db.flush()
    _record_inbound_send_effect(db, msg, ok=ok, provider_id=provider_id, provider_status=provider_status)
    db.flush()
    if not ok:
        logger.warning(f"inbox event=TEMPLATE_SEND_FAILED phone=...{phone[-4:]} template={meta_name} reason={msg.error_reason}")
    return msg


MEDIA_DIR = os.environ.get("INBOX_MEDIA_DIR", os.path.join("data", "inbox_media"))
MEDIA_KINDS = tuple(_MEDIA_LABELS)

# Files that can carry malware: archives, programs, scripts, shortcuts, macro
# documents and web pages. Nobody applying needs to send one (2026-10-19: an
# "SOA.zip" came with "ask your finance head to open it on a computer"). They
# are never fetched from WhatsApp, never stored and never served: the thread
# shows that one was blocked, and the chat is left for a person.
RISKY_EXTENSIONS = {
    "zip", "rar", "7z", "tar", "gz", "tgz", "bz2", "xz", "cab", "iso", "img", "dmg",
    "exe", "msi", "bat", "cmd", "com", "scr", "pif", "cpl", "dll", "sys", "jar", "apk", "xapk", "aab",
    "js", "jse", "vbs", "vbe", "wsf", "wsh", "ps1", "psm1", "hta", "sh", "py", "lnk", "url", "reg", "inf",
    "docm", "dotm", "xlsm", "xltm", "xlam", "pptm", "potm", "ppam", "html", "htm", "xhtml", "svg", "mht",
}
RISKY_MIME_WORDS = ("zip", "rar", "7z", "x-tar", "gzip", "msdownload", "msdos", "executable", "x-sh",
                    "java-archive", "android.package", "javascript", "x-ms-shortcut", "macroenabled",
                    "text/html", "svg")


def unsafe_reason(payload: Optional[dict]) -> Optional[str]:
    """Why a file someone sent must not be opened here, or None if it is an ordinary file."""
    if not isinstance(payload, dict):
        return None
    if payload.get("blocked"):
        return payload["blocked"]
    name = (payload.get("filename") or payload.get("stored") or "").lower()
    ext = os.path.splitext(name)[1].lstrip(".")
    mime = (payload.get("mime_type") or "").lower()
    if ext in RISKY_EXTENSIONS or any(w in mime for w in RISKY_MIME_WORDS):
        return f"{(ext or mime).upper()} files can carry malware"
    return None

_EXTENSIONS = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/3gpp": "3gp", "audio/ogg": "ogg", "audio/mpeg": "mp3",
    "audio/mp4": "m4a", "audio/aac": "aac", "audio/amr": "amr", "application/pdf": "pdf",
}


# What WhatsApp accepts from us, and as what. Larger documents are allowed by
# Meta, but 16 MB keeps an upload from the dashboard quick and the server light.
SENDABLE = {
    "image/jpeg": "image", "image/png": "image",
    "video/mp4": "video", "video/3gpp": "video",
    "audio/aac": "audio", "audio/mp4": "audio", "audio/mpeg": "audio", "audio/amr": "audio",
    "audio/ogg": "audio",
}
SEND_LIMIT = {"image": 5 * 1024 * 1024, "video": 16 * 1024 * 1024, "audio": 16 * 1024 * 1024,
              "document": 16 * 1024 * 1024}
_LABELS_OUT = {"image": "Photo", "video": "Video", "audio": "Audio", "document": "Document"}


def media_kind(mime: str) -> str:
    """How WhatsApp will show a file of this type: any other type goes as a document."""
    return SENDABLE.get((mime or "").split(";")[0].strip().lower(), "document")


def send_media(db: Session, phone: str, content: bytes, mime: str, filename: str,
               caption: Optional[str], *, sent_by: str) -> WhatsAppMessage:
    """
    Send a file from the inbox and record it, sent or not.

    The file is kept so the thread can show what was sent; Meta is given its
    own copy. The caller checks the 24-hour window and the size.
    """
    kind = media_kind(mime)
    mime = (mime or "application/octet-stream").split(";")[0].strip().lower()
    ext = _EXTENSIONS.get(mime) or (os.path.splitext(filename or "")[1].lstrip(".")[:8]) or "bin"
    ext = re.sub(r"[^A-Za-z0-9]", "", ext) or "bin"
    message_id = uuid.uuid4().hex
    folder = os.path.join(MEDIA_DIR, re.sub(r"\D", "", phone))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{message_id}.{ext}")
    with open(path, "wb") as fh:
        fh.write(content)

    meta = MetaWhatsAppService()
    media_id = meta.upload_media(path, kind)
    if media_id:
        ok, provider_id, _s, error, _c = meta.send_media_message(phone, kind, media_id, caption, filename)
    else:
        ok, provider_id, error = False, None, getattr(meta, "last_media_error", None) or "Could not upload the file to WhatsApp"

    conv = conversation(db, phone)
    label = f"[{_LABELS_OUT[kind]}]"
    msg = WhatsAppMessage(
        message_id=message_id, phone=phone, direction="OUT", kind=kind,
        body=f"{label} {caption or (filename if kind == 'document' else '')}".strip(),
        payload={"stored": path, "mime_type": mime, "filename": filename, "size": len(content)},
        provider_message_id=provider_id,
        status="SENT" if ok else "FAILED",
        error_reason=None if ok else (error or "Unknown error")[:500],
        sent_by=sent_by, created_at=now(),
    )
    db.add(msg)
    conv.last_message_at = msg.created_at
    db.flush()
    return msg


def fetch_media(msg: WhatsAppMessage) -> Optional[str]:
    """
    Download the file an inbound message carries, and note where it was kept.

    Returns the reason when it could not be fetched; that is recorded too, so
    the thread can say so rather than show a broken image.
    """
    payload = dict(msg.payload or {})
    if msg.direction != "IN" or msg.kind not in MEDIA_KINDS or payload.get("stored"):
        return None
    reason = unsafe_reason(payload)
    if reason:
        # Never downloaded: kept only as a note that it was sent and blocked.
        msg.payload = {**payload, "blocked": reason}
        return f"Blocked: {reason}"
    media_id = payload.get("media_id")
    if not media_id:
        return "Meta sent no media id"

    content, mime, error = MetaWhatsAppService().download_media(media_id)
    if content is None:
        msg.payload = {**payload, "fetch_error": (error or "Unknown error")[:300]}
        return error

    mime = (mime or payload.get("mime_type") or "application/octet-stream").split(";")[0].strip()
    name = payload.get("filename") or ""
    ext = _EXTENSIONS.get(mime) or (os.path.splitext(name)[1].lstrip(".")[:8] if name else "") or "bin"
    folder = os.path.join(MEDIA_DIR, re.sub(r"\D", "", msg.phone))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{msg.message_id}.{re.sub(r'[^A-Za-z0-9]', '', ext) or 'bin'}")
    with open(path, "wb") as fh:
        fh.write(content)
    msg.payload = {**{k: v for k, v in payload.items() if k != "fetch_error"},
                   "stored": path, "mime_type": mime, "size": len(content)}
    return None


def fetch_media_in_background(message_ids: list) -> None:
    """Runs after the webhook has answered, in its own session."""
    from src.database import SessionLocal

    db = SessionLocal()
    try:
        for message_id in message_ids:
            msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == message_id).first()
            if msg is None or msg.kind not in MEDIA_KINDS:
                continue
            try:
                error = fetch_media(msg)
                db.commit()
                if error:
                    logger.warning(f"inbox event=MEDIA_NOT_FETCHED message_id={message_id} reason={error}")
            except Exception:
                db.rollback()
                logger.exception(f"inbox event=MEDIA_FETCH_FAILED message_id={message_id}")
    finally:
        db.close()


# How far along each outbound stage sits, so a late "delivered" cannot
# overwrite a "read".
_RANK = {"SENT": 1, "DELIVERED": 2, "READ": 3}


def apply_status(db: Session, status: dict) -> bool:
    """Move an inbox message's ticks forward. False if it is not an inbox message."""
    provider_id = status.get("id")
    stage = (status.get("status") or "").upper()
    if not provider_id or not stage:
        return False
    msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.provider_message_id == provider_id).first()
    if msg is None or msg.direction != "OUT":
        return False

    if stage == "FAILED":
        msg.status = "FAILED"
        errors = status.get("errors") or []
        if errors:
            err = errors[0]
            details = (err.get("error_data") or {}).get("details") or ""
            msg.error_reason = f"[{err.get('code')}] {err.get('title', '')} {details}".strip()[:500]
    elif stage in _RANK and msg.status != "FAILED" and _RANK[stage] > _RANK.get(msg.status or "", 0):
        msg.status = stage
    return True


def backfill_from_leads(db: Session) -> int:
    """
    Copy quick-reply taps and typed replies recorded before the inbox existed.

    Each copy keeps the id of the row it came from, so running this again
    copies nothing twice. Returns how many messages were added.
    """
    from src.models.whatsapp import WhatsAppButtonClick, WhatsAppCampaignRecipient, WhatsAppReply

    existing = {m for (m,) in db.query(WhatsAppMessage.message_id).all()}
    # A tap the live webhook has already recorded is in the inbox under its
    # own id; it is recognised by Meta's id instead.
    seen_provider = {p for (p,) in db.query(WhatsAppMessage.provider_message_id)
                     .filter(WhatsAppMessage.provider_message_id.isnot(None)).all()}
    added = 0

    taps = (
        db.query(WhatsAppButtonClick, WhatsAppCampaignRecipient)
        .join(WhatsAppCampaignRecipient,
              WhatsAppCampaignRecipient.recipient_id == WhatsAppButtonClick.recipient_id)
        .all()
    )
    for click, recipient in taps:
        if click.click_id in existing or not recipient.phone or (
                click.provider_message_id and click.provider_message_id in seen_provider):
            continue
        conv = conversation(db, recipient.phone)
        at = aware(click.clicked_at)
        db.add(WhatsAppMessage(
            message_id=click.click_id, phone=recipient.phone, direction="IN",
            kind="button", body=click.button_text or "",
            payload={"payload": click.button_payload},
            # Carried over so a late redelivery of this tap is recognised.
            provider_message_id=click.provider_message_id,
            context_id=recipient.provider_message_id, created_at=at,
        ))
        if conv.last_inbound_at is None or aware(conv.last_inbound_at) < at:
            conv.last_inbound_at = at
        if conv.last_message_at is None or aware(conv.last_message_at) < at:
            conv.last_message_at = at
        added += 1

    for reply in db.query(WhatsAppReply).all():
        if reply.reply_id in existing or (
                reply.provider_message_id and reply.provider_message_id in seen_provider):
            continue
        conv = conversation(db, reply.phone)
        at = aware(reply.sent_at)
        db.add(WhatsAppMessage(
            message_id=reply.reply_id, phone=reply.phone, direction="OUT",
            kind="text", body=reply.body, status=reply.status,
            provider_message_id=reply.provider_message_id,
            error_reason=reply.error_reason, sent_by=reply.sent_by, created_at=at,
        ))
        if conv.last_message_at is None or aware(conv.last_message_at) < at:
            conv.last_message_at = at
        added += 1

    if added:
        db.commit()
        logger.info(f"inbox event=BACKFILLED messages={added}")
    return added


def document_for_viewing(db: Session, document_id: str, viewable: set) -> Optional[dict]:
    """
    One onboarding document for a view-only link (services/partner_leads, 22 Dec 2026), or None
    when there is no such document. The file is read only when it may be shown: not an Aadhaar
    waiting for masking, and a type a browser shows by itself. "locked": the encryption key is missing.
    """
    from src.models.inbox import OnboardingDocument
    from src.services import document_store

    doc = db.get(OnboardingDocument, document_id)
    if doc is None:
        return None
    out = {"type": doc.doc_type, "content_type": doc.content_type, "name": doc.original_name or doc.doc_type,
           "needs_mask": document_store.needs_mask(doc), "data": None, "locked": False}
    if out["needs_mask"] or doc.content_type not in viewable:
        return out
    try:
        out["data"] = document_store.read(db, doc)
    except document_store.KeyMissing:
        out["locked"] = True
    return out
