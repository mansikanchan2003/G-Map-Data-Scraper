"""
DISHA's WhatsApp Inbox for Pranjal's Google Ads dashboard (30 Dec 2026, Mansi: "Pranjal wants to
display my Inbox messages and wants to reply them when the 24 hours window is open").

  GET  /api/partner/v1/inbox/conversations                    The Inbox, newest activity first (filters, pages)
  GET  /api/partner/v1/inbox/conversations/{digits}/messages  One chat's messages, newest first (pages)
  POST /api/partner/v1/inbox/conversations/{digits}/reply     A typed reply, only while the 24-hour window is open
  GET  /api/partner/v1/inbox/media/{message_id}               A file from a chat, view-only, through a signed link

"Authorization: Bearer <PARTNER_GOOGLEADS_API_KEY>" (services/partner_keys): no key set = 404,
a wrong one = 401, every call in the audit log as "partner:googleads", rate-limited.

The Inbox is the whole of it, as the owner's admin account sees it; ?source=GoogleAds narrows it
to the Google Ads leads (services/lead_source, the Inbox's own source label). A reply goes through
the Inbox's own send (routers/inbox.send_team_reply): the window is checked again at sending,
a blocked number is refused, the message is recorded in the thread with "Pranjal (API)" as its
sender, and the chat is taken over from the bot exactly as a team member's reply takes it over.
Every message of a chat is listed, of every kind (typed, bot, team, campaign, media, reactions,
system notices), as the owner's Inbox shows the thread.

Files in a chat (30 Dec 2026, the owner's decision: "for Files sent in chat, he should be able to see
and open those docs as well"): each media message carries a view_url, signed for this caller and
this message and valid for MEDIA_LINK_MINUTES, that opens the file in the browser (inline, no-store).
The file is the one the owner's Inbox opens (routers/inbox.media_file: the stored copy, else fetched
from WhatsApp). This is allowed although a chat photo may be an unmasked Aadhaar: the owner chose it,
and Pranjal's docs ask him to treat these files as confidential and view-only. A file blocked as
unsafe is never served. Every open is in the audit log.
"""
import logging
import os
import re
import time
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.inbox import PartnerReplyKey, WhatsAppConversation, WhatsAppMessage
from src.routers import inbox as inbox_router
from src.services import inbox, lead_source, partner_keys

logger = logging.getLogger("gmap_scraper.partner_inbox")

router = APIRouter(prefix="/api/partner/v1/inbox", tags=["Partner inbox"])

CALLER = "googleads"
READS_PER_MINUTE = 120
REPLIES_PER_MINUTE = 20
MEDIA_LINK_MINUTES = 30
MAX_REPLY = 4096  # WhatsApp's own limit for a text message, as the Inbox's
# Message kinds whose payload is shown as it is (buttons, a link, a location, a button tapped).
_PAYLOAD_KINDS = {"buttons", "link", "campaign", "button", "interactive", "location"}


def _iso(value) -> Optional[str]:
    value = inbox.aware(value)
    return value.isoformat() if value else None


def _source_key(raw: str) -> str:
    """?source= as a lead_source key: "GoogleAds", "google_ads", "Google Ads" -> "google_ads"."""
    raw = (raw or "").strip()
    for key, shown in lead_source.SOURCES.items():
        if raw.lower() in (key, shown.lower()):
            return key
    return lead_source.canonical(raw)["key"]


def _conversation(db: Session, digits: str, method: str, path: str) -> WhatsAppConversation:
    phone = inbox.normalize_phone(digits)
    conv = db.get(WhatsAppConversation, phone) if phone else None
    if conv is None:
        partner_keys.audit(CALLER, method, path, 404, {"refused": "no such conversation"})
        raise HTTPException(status_code=404, detail="No conversation with this number")
    return conv


def _line(s: dict) -> dict:
    expires = s.get("window_expires_at")
    return {
        "phone": s["phone"], "name": s.get("name"),
        "source": s.get("source"),
        "last_message": s.get("last_message"), "last_direction": s.get("last_direction"),
        "last_message_at": _iso(s.get("last_message_at")),
        "unread": s.get("unread", 0),
        "window_open": bool(expires and inbox.now() < expires),
        "window_closes_at": _iso(expires),
        "bot_step_label": s.get("bot_step_label"),
        "bot_paused": s.get("bot_paused", False),
        "handled_by": s.get("handled_by"), "handled_since": _iso(s.get("handled_since")),
        "needs_attention": s.get("needs_attention", False), "attention_reason": s.get("attention_reason"),
        "disposition": s.get("disposition"),
        "documents": s.get("documents", 0),
        "from_campaign": s.get("from_campaign", False),
    }


@router.get("/conversations")
def conversations(request: Request,
                  source: Optional[str] = Query(None, max_length=40),
                  window_open: Optional[bool] = None,
                  page: int = Query(1, ge=1, le=10000),
                  per_page: int = Query(50, ge=1, le=200),
                  db: Session = Depends(get_db)):
    """The Inbox, newest activity first. ?source=GoogleAds (or any Inbox source label), ?window_open=true."""
    path = "/api/partner/v1/inbox/conversations"
    partner_keys.authorize(CALLER, request, "GET", path, "read", READS_PER_MINUTE)
    convs = (db.query(WhatsAppConversation)
             .order_by(WhatsAppConversation.last_message_at.desc().nullslast()).all())
    if window_open is not None:
        # The Inbox's own rule (inbox.window_open), not a second copy of it in SQL.
        convs = [c for c in convs if inbox.window_open(c) == window_open]
    sources = None
    if source:
        key = _source_key(source)
        phones = [c.phone for c in convs]
        sources = lead_source.for_phones(phones, inbox.campaign_phones(db, phones))
        convs = [c for c in convs if (sources.get(c.phone) or {}).get("key") == key]
    total = len(convs)
    start = (page - 1) * per_page
    lines = inbox_router.summaries(db, convs[start:start + per_page], sources)
    partner_keys.audit(CALLER, "GET", path, 200, {"conversations": len(lines), "total": total,
                                                 "source": source, "window_open": window_open})
    return {"count": total, "page": page, "per_page": per_page, "data": [_line(s) for s in lines]}


def _media_id(message_id: str) -> str:
    # Signed apart from DISHA's documents (partner_leads), so a document's link never opens a chat file.
    return f"inbox-media:{message_id}"


def media_url(message_id: str, expires: int) -> str:
    base = (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/") or "http://localhost:8000"
    sig = partner_keys.sign(CALLER, _media_id(message_id), expires)
    return f"{base}/api/partner/v1/inbox/media/{message_id}?caller={CALLER}&expires={expires}&sig={sig}"


def _message(m, expires: int) -> dict:
    out = {"id": m.id, "direction": m.direction, "kind": m.kind, "body": m.body, "status": m.status,
           "error_reason": m.error_reason, "sent_by": m.sent_by, "campaign": m.campaign,
           "created_at": _iso(m.created_at)}
    p = m.payload if isinstance(m.payload, (dict, list)) else None
    if m.kind in inbox.MEDIA_KINDS:
        p = p if isinstance(p, dict) else {}
        blocked = inbox.unsafe_reason(p) if m.direction == "IN" else None
        out["media"] = {"type": m.kind, "mime_type": p.get("mime_type"), "file_name": p.get("filename"),
                        "blocked": blocked,
                        "view_url": None if blocked else media_url(m.id, expires),
                        "view_url_expires_at": None if blocked else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires))}
    elif m.kind in _PAYLOAD_KINDS and p is not None:
        out["payload"] = p
    return out


@router.get("/conversations/{digits}/messages")
def messages(digits: str, request: Request,
             page: int = Query(1, ge=1, le=10000),
             per_page: int = Query(50, ge=1, le=200),
             db: Session = Depends(get_db)):
    """One chat's messages, newest first, with the campaign messages that reached the number."""
    path = f"/api/partner/v1/inbox/conversations/{digits}/messages"
    partner_keys.authorize(CALLER, request, "GET", path, "read", READS_PER_MINUTE)
    conv = _conversation(db, digits, "GET", path)
    thread = list(reversed(inbox_router._thread(db, conv.phone)))
    start = (page - 1) * per_page
    expires = inbox.window_expires_at(conv)
    expires_at = int(time.time()) + MEDIA_LINK_MINUTES * 60
    partner_keys.audit(CALLER, "GET", path, 200, {"messages": len(thread[start:start + per_page])})
    return {"phone": conv.phone, "window_open": inbox.window_open(conv), "window_closes_at": _iso(expires),
            "bot_paused": bool(conv.bot_paused), "handled_by": conv.handled_by if conv.bot_paused else None,
            "count": len(thread), "page": page, "per_page": per_page,
            "media_note": f"Files open for viewing only, through media.view_url, for {MEDIA_LINK_MINUTES} minutes; "
                          "fetch again for new links. They may hold personal documents: confidential.",
            "data": [_message(m, expires_at) for m in thread[start:start + per_page]]}


class ReplyIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=MAX_REPLY)


def _sent(msg: WhatsAppMessage, replayed: bool = False) -> dict:
    return {"id": msg.message_id, "direction": msg.direction, "kind": msg.kind, "body": msg.body,
            "status": msg.status, "sent_by": msg.sent_by, "created_at": _iso(msg.created_at), "replayed": replayed}


@router.post("/conversations/{digits}/reply", status_code=201)
def reply(digits: str, payload: ReplyIn, request: Request,
          idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key", max_length=100),
          db: Session = Depends(get_db)):
    """A typed reply from the business number, only while the person's 24-hour window is open."""
    path = f"/api/partner/v1/inbox/conversations/{digits}/reply"
    partner_keys.authorize(CALLER, request, "POST", path, "reply", REPLIES_PER_MINUTE)
    body = payload.message.strip()
    if not body:
        partner_keys.audit(CALLER, "POST", path, 400, {"refused": "empty message"})
        raise HTTPException(status_code=400, detail="Message is empty")
    conv = _conversation(db, digits, "POST", path)
    key = (idempotency_key or "").strip() or None
    if key and not re.fullmatch(r"[A-Za-z0-9._:\-]{1,100}", key):
        partner_keys.audit(CALLER, "POST", path, 400, {"refused": "bad idempotency key"})
        raise HTTPException(status_code=400, detail="Idempotency-Key may hold letters, digits and . _ : - only")

    if key:
        held = db.get(PartnerReplyKey, (CALLER, key))
        if held is None:
            db.add(PartnerReplyKey(caller=CALLER, idempotency_key=key, phone=conv.phone, created_at=inbox.now()))
            try:
                db.commit()
            except IntegrityError:  # the same key, sent at the same moment
                db.rollback()
                held = db.get(PartnerReplyKey, (CALLER, key))
        if held is not None:
            if held.phone != conv.phone:
                partner_keys.audit(CALLER, "POST", path, 409, {"refused": "idempotency key used for another chat"})
                raise HTTPException(status_code=409, detail="This Idempotency-Key was used for another conversation")
            first = db.get(WhatsAppMessage, held.message_id) if held.message_id else None
            if first is None:
                partner_keys.audit(CALLER, "POST", path, 409, {"refused": "same key still sending"})
                raise HTTPException(status_code=409, detail="A reply with this Idempotency-Key is still being sent")
            partner_keys.audit(CALLER, "POST", path, 200, {"replayed": True})
            from fastapi.responses import JSONResponse
            return JSONResponse(_sent(first, replayed=True), status_code=200)

    def _forget_key():
        if key:
            db.query(PartnerReplyKey).filter(PartnerReplyKey.caller == CALLER,
                                             PartnerReplyKey.idempotency_key == key).delete()
            db.commit()

    try:
        msg = inbox_router.send_team_reply(db, conv, body, sent_by=partner_keys.label(CALLER))
    except inbox_router.ReplyRefused as e:
        db.rollback()
        _forget_key()
        closed = e.closed_at
        partner_keys.audit(CALLER, "POST", path, 409,
                           {"refused": "window closed" if not inbox.window_open(conv) else "blocked"})
        raise HTTPException(status_code=409, detail={
            "message": e.detail,
            "window_open": inbox.window_open(conv),
            "window_closed_at": _iso(closed),
            "template_needed": not inbox.window_open(conv),
        })
    if key and msg.status != "FAILED":
        db.query(PartnerReplyKey).filter(PartnerReplyKey.caller == CALLER,
                                         PartnerReplyKey.idempotency_key == key).update({"message_id": msg.message_id})
    db.commit()
    if msg.status == "FAILED":
        _forget_key()
        partner_keys.audit(CALLER, "POST", path, 502, {"failed": "whatsapp refused"})
        raise HTTPException(status_code=502, detail=msg.error_reason)
    partner_keys.audit(CALLER, "POST", path, 201, {"message": msg.message_id})
    logger.info(f"partner_inbox event=REPLY_SENT caller={CALLER} message={msg.message_id}")
    return _sent(msg)


@router.get("/media/{message_id}")
def view_media(message_id: str, caller: str = "", expires: int = 0, sig: str = "", db: Session = Depends(get_db)):
    """A file from a chat, shown in the browser only, through a link from the messages list."""
    path = f"/api/partner/v1/inbox/media/{message_id}"
    who = caller if caller in partner_keys.CALLERS else "unknown"
    # Only this API's caller is given chat files; another caller's valid-looking link is refused too.
    if caller != CALLER or not partner_keys.link_ok(caller, _media_id(message_id), expires, sig):
        partner_keys.audit(who, "GET", path, 403, {"refused": "link expired or not valid"})
        raise HTTPException(status_code=403, detail="This link has expired or is not valid. Fetch the messages again for a new one.")
    msg = db.get(WhatsAppMessage, message_id)
    if msg is None or msg.kind not in inbox.MEDIA_KINDS:
        partner_keys.audit(CALLER, "GET", path, 404, None)
        raise HTTPException(status_code=404, detail="No such file")
    try:
        file_path, mime = inbox_router.media_file(db, msg)
    except HTTPException as e:
        partner_keys.audit(CALLER, "GET", path, e.status_code, {"refused": "blocked" if e.status_code == 403 else "not fetched",
                                                                "kind": msg.kind})
        raise
    name = (msg.payload or {}).get("filename") or os.path.basename(file_path)
    partner_keys.audit(CALLER, "GET", path, 200, {"kind": msg.kind})
    return FileResponse(file_path, media_type=mime, headers={
        "Content-Disposition": f"inline; filename*=utf-8''{quote(name)}",
        "Cache-Control": "private, no-store, max-age=0",
        "X-Content-Type-Options": "nosniff",
        # A file someone sent can never run as a page on DISHA's domain.
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    })
