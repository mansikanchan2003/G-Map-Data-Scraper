"""
Documents people send in the chat instead of on the upload page (15 Nov 2026).

Brinda Computer sent their documents in the middle of the WhatsApp chat. Each
photo or PDF a campaign contact sends is read on our own server (Tesseract OCR;
nothing leaves it: these are identity documents) and recognised from its words:
the Aadhaar number, "Income Tax Department", "Election Commission", an IFSC, a
board's marksheet... A recognised one is filed with the person's documents under
its own name ("Aadhaar Card.jpg"), kept on our server like an upload (never in
Google Drive, 11 Dec 2026), and counts towards the upload page. Once every required document is in, the
person is thanked and the bot stops asking (onboarding_bot.documents_submitted),
and the admin and Kavya get the documents report. A file it cannot place is left
for a person to look at, and the team can file it under a document type by hand
in the Inbox (file_by_hand, 25 Dec 2026). Files the reader never got to (the
switch was off, or the person became a campaign contact later) are read by
catch_up: at start-up, after each message from that person, and from the CLI.
"""
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from src.models.inbox import OnboardingDocument, WhatsAppConversation, WhatsAppMessage
from src.services import onboarding_bot as bot

logger = logging.getLogger("gmap_scraper.chat_documents")

# What each recognised document is called in the person's folder and in Drive.
NAMES = {
    "aadhaar": "Aadhaar Card", "pan": "PAN Card", "voter_dl": "Voter ID or Driving Licence",
    "bank": "Bank Proof", "edu_12": "12th Certificate", "edu_higher": "Graduation Certificate",
    "edu_other": "Education Certificate", "police": "Police Verification", "cibil": "CIBIL Report",
    "photo": "Photo", "esaf_bank": "Bank Proof", "esaf_edu": "Education Certificate",
    "esaf_shop_photo": "Photo at the Shop", "iibf": "IIBF Certificate",
}
OCR_SECONDS = 60
# A file older than this that the reader cannot place is not flagged for the team (catch_up):
# it still shows "File as..." in the Inbox.
FLAG_WITHIN_DAYS = 3
PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b[2-9][0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b")


def _has(t: str, *words) -> bool:
    return any(w in t for w in words)


def classify(text: str, hint: str = "", is_image: bool = True) -> Optional[str]:
    """
    Which document this is, from its words (OCR text, plus the file name and the
    caption as a hint); None when it cannot tell. Most specific first: a PAN card
    also says "Govt. of India", an Aadhaar letter may carry a PAN-like code.
    """
    raw = f"{text or ''}\n{hint or ''}"
    t = raw.lower()
    if _has(t, "income tax", "permanent account number", "pan card") or PAN_RE.search(raw.upper()):
        if not _has(t, "aadhaar", "aadhar", "uidai", "unique identification", "आधार"):
            return "pan"
    if _has(t, "aadhaar", "aadhar", "uidai", "unique identification", "आधार", "enrolment no") or AADHAAR_RE.search(raw):
        return "aadhaar"
    if _has(t, "election commission", "elector", "epic no", "voter", "driving licen", "driving license",
            "transport department", "licence no", "dl no"):
        return "voter_dl"
    if _has(t, "ifsc", "passbook", "pass book", "statement of account", "account statement", "a/c no",
            "account no", "account number", "cheque", "micr"):
        return "bank"
    if _has(t, "cibil", "credit score", "transunion", "credit report", "credit information"):
        return "cibil"
    if _has(t, "police") and _has(t, "verification", "clearance", "character", "certificate", "station"):
        return "police"
    if _has(t, "university", "bachelor", "degree", "b.com", "b.a.", "b.sc", "bca", "master of", "graduat",
            "convocation"):
        return "edu_higher"
    if _has(t, "higher secondary", "senior secondary", "h.s.c", "hsc", "class xii", "class 12", "12th",
            "std 12", "std. xii", "intermediate"):
        return "edu_12"
    if _has(t, "marksheet", "mark sheet", "statement of marks", "board of", "secondary", "examination", "diploma",
            "certificate"):
        return "edu_other"
    # A photo with almost no words on it: the passport-size photo, or one at the shop.
    if is_image and len(re.sub(r"[^A-Za-z0-9]", "", text or "")) < 25:
        return "photo"
    return None


def for_conversation(conv: WhatsAppConversation, key: str) -> str:
    """The key in this person's own document list: ESAF has its own bank, education and photo rows."""
    if bot.is_esaf(conv):
        return {"bank": "esaf_bank", "edu_12": "esaf_edu", "edu_higher": "esaf_edu", "edu_other": "esaf_edu",
                "photo": "esaf_shop_photo"}.get(key, key)
    return key


def _normalize_document_key(conv: WhatsAppConversation, msg: WhatsAppMessage, key: str) -> str:
    """Apply the existing programme-specific key mapping through a typed metadata worker."""
    from src.services import template_workers

    esaf_program = bot.is_esaf(conv)
    task = template_workers.WorkerTask(
        parent_id=f"document:{msg.message_id}",
        parent_agent="chat_document_reader",
        worker_type=template_workers.WorkerType.DOCUMENT_KEY_NORMALIZATION,
        input={"phone": conv.phone, "message_id": msg.message_id,
               "document_key": key, "esaf_program": esaf_program},
    )

    def normalize(data):
        if (data.phone != conv.phone or data.message_id != msg.message_id
                or data.esaf_program != bot.is_esaf(conv)):
            raise ValueError("document classification context changed before execution")
        return {"phone": data.phone, "message_id": data.message_id,
                "document_key": for_conversation(conv, data.document_key)}

    return template_workers.execute(task, normalize).output.document_key


def _run(args: list) -> str:
    out = subprocess.run(args, capture_output=True, timeout=OCR_SECONDS, check=False)
    return out.stdout.decode("utf-8", "ignore")


def ocr(path: str, mime: str) -> str:
    """The words in an image or a PDF's first page, read here on the server."""
    if not shutil.which("tesseract"):
        raise RuntimeError("Tesseract is not installed on this server")
    if mime == "application/pdf" or path.lower().endswith(".pdf"):
        text = _run(["pdftotext", "-l", "2", path, "-"]) if shutil.which("pdftotext") else ""
        if len(text.strip()) > 40:
            return text
        with tempfile.TemporaryDirectory() as tmp:
            _run(["pdftoppm", "-png", "-r", "200", "-f", "1", "-l", "1", path, os.path.join(tmp, "p")])
            pages = sorted(f for f in os.listdir(tmp) if f.endswith(".png"))
            return _run(["tesseract", os.path.join(tmp, pages[0]), "stdout", "-l", "eng+hin"]) if pages else ""
    return _run(["tesseract", path, "stdout", "-l", "eng+hin"])


def _file(db: Session, conv: WhatsAppConversation, key: str, src: str, mime: str) -> OnboardingDocument:
    """File it with the person's documents, under its own name; the caller commits."""
    from src.services import document_store
    ext = os.path.splitext(src)[1].lstrip(".").lower() or "bin"
    with open(src, "rb") as fh:
        data = fh.read()
    return document_store.save(db, conv.phone, key, data, f"{NAMES.get(key, 'Document')}.{ext}", mime,
                               replace=False)


def process(db: Session, msg: WhatsAppMessage, read=ocr, flag: bool = True) -> Optional[str]:
    """
    Recognise and file one photo or PDF from the chat. Returns the document's key
    when it was filed. Only for campaign contacts, only files we have downloaded.
    flag=False: a file it cannot place is not flagged for a person (old files, catch_up).
    """
    payload = dict(msg.payload or {})
    path = payload.get("stored")
    if msg.direction != "IN" or msg.kind not in ("image", "document") or not path or payload.get("document"):
        return None
    from src.services import agent_controls
    if not agent_controls.is_on(db, "chat_documents"):
        return None
    conv = db.get(WhatsAppConversation, msg.phone)
    if conv is None or not (conv.bot_data or {}).get("campaign"):
        return None
    mime = (payload.get("mime_type") or "").split(";")[0].strip()
    hint = " ".join(x for x in (payload.get("filename"), payload.get("caption"), msg.body) if x)
    try:
        text = read(path, mime)
    except Exception as exc:
        logger.warning(f"chat_documents event=OCR_FAILED message_id={msg.message_id} reason={type(exc).__name__}")
        msg.payload = {**payload, "document": {"key": None, "error": "could not be read"}}
        db.commit()
        return None

    key = classify(text, hint, is_image=msg.kind == "image")
    if key is None:
        msg.payload = {**payload, "document": {"key": None}}
        if flag:
            bot.flag(conv, "Sent a file in the chat that the bot could not recognise as a document: "
                           "please look at it.")
        db.commit()
        return None
    key = _normalize_document_key(conv, msg, key)
    have = {d for (d,) in db.query(OnboardingDocument.doc_type).filter(OnboardingDocument.phone == conv.phone)}
    if key in bot.rows_done(have):
        # Already in (from the upload page, or an earlier photo): the first stays.
        msg.payload = {**payload, "document": {"key": key, "label": NAMES.get(key), "kept": False}}
        db.commit()
        return None
    _file(db, conv, key, path, mime or "application/octet-stream")
    msg.payload = {**payload, "document": {"key": key, "label": NAMES.get(key), "kept": True}}
    db.commit()
    logger.info(f"chat_documents event=FILED phone=...{conv.phone[-4:]} key={key}")
    _all_in(db, conv)
    return key


def _all_in(db: Session, conv: WhatsAppConversation) -> None:
    """Every required document is in: thank them once, stop the questions, and tell the team."""
    have = bot.rows_done(d for (d,) in db.query(OnboardingDocument.doc_type)
                         .filter(OnboardingDocument.phone == conv.phone))
    complete = all(d["key"] in have for d in bot.required_for(conv))
    if complete and not conv.documents_submitted_at:
        bot.documents_submitted(db, conv)
        db.commit()
        from src.services import documents_report
        documents_report.send(conv.phone, bot.public_base_url())


def label(key: Optional[str]) -> Optional[str]:
    """What a filed document is called in the chat's chip: its filed name, else the upload page's row."""
    if not key:
        return None
    return NAMES.get(key) or bot.DOCUMENT_LABELS.get(key) or key


def is_campaign_contact(db: Session, conv: Optional[WhatsAppConversation]) -> bool:
    """A contact one of DISHA's campaigns reached: the only chats whose files DISHA reads or files."""
    if conv is None:
        return False
    if (conv.bot_data or {}).get("campaign"):
        return True
    from src.services import inbox
    return inbox.from_campaign(db, conv.phone)


class AlreadyOnFile(ValueError):
    """That document row is already filled (the Inbox answers 409)."""


def file_by_hand(db: Session, msg: WhatsAppMessage, key: str, by: str) -> dict:
    """
    A team member files a photo or PDF from the chat under one of the person's
    document rows (the Inbox's "File as..."), as the reader would have. Raises
    ValueError with a message for the team when it cannot be filed; returns the
    message's new payload["document"].
    """
    from src.services import inbox
    payload = dict(msg.payload or {})
    if msg.direction != "IN" or msg.kind not in ("image", "document"):
        raise ValueError("Only a photo or a document the person sent can be filed.")
    if inbox.unsafe_reason(payload):
        raise ValueError("This file was blocked as unsafe, so it cannot be filed.")
    path = payload.get("stored")
    if not path or not os.path.isfile(path):
        raise ValueError("This file is not held on our server, so it cannot be filed.")
    conv = db.get(WhatsAppConversation, msg.phone)
    if not is_campaign_contact(db, conv):
        raise ValueError("Documents are filed only for contacts DISHA's campaigns reached.")
    rows = {d["key"]: d for d in bot.documents_for(conv)}
    if key not in rows:
        raise ValueError("That is not one of this person's documents.")
    before = payload.get("document") or {}
    if before.get("key") and before.get("kept"):
        raise AlreadyOnFile(f"This file is already filed as {label(before['key'])}.")
    have = {d for (d,) in db.query(OnboardingDocument.doc_type).filter(OnboardingDocument.phone == conv.phone)}
    if key in bot.rows_done(have):
        raise AlreadyOnFile(f"They already have {label(key)} on file.")
    mime = (payload.get("mime_type") or "").split(";")[0].strip()
    _file(db, conv, key, path, mime or "application/octet-stream")
    document = {"key": key, "label": label(key), "kept": True, "by_hand": True, "by": by}
    msg.payload = {**payload, "document": document}
    db.commit()
    logger.info(f"chat_documents event=FILED_BY_HAND phone=...{conv.phone[-4:]} key={key}")
    _all_in(db, conv)
    return document


def _waiting(db: Session, phone: Optional[str] = None) -> list:
    """Photos and PDFs of campaign contacts that we hold and the reader never read."""
    query = db.query(WhatsAppMessage).filter(WhatsAppMessage.direction == "IN",
                                             WhatsAppMessage.kind.in_(("image", "document")))
    if phone:
        query = query.filter(WhatsAppMessage.phone == phone)
    campaign = {}
    out = []
    for msg in query.order_by(WhatsAppMessage.created_at.asc()).all():
        payload = msg.payload if isinstance(msg.payload, dict) else {}
        if not payload.get("stored") or payload.get("document"):
            continue
        if msg.phone not in campaign:
            conv = db.get(WhatsAppConversation, msg.phone)
            campaign[msg.phone] = bool(conv is not None and (conv.bot_data or {}).get("campaign"))
        if campaign[msg.phone]:
            out.append(msg)
    return out


def catch_up(db: Session, read=ocr, phone: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """
    Read every file the reader missed (the switch was off, the media came late, or
    the person became a campaign contact only later), by the same rules as process.
    A file older than FLAG_WITHIN_DAYS that it cannot place is not flagged.
    """
    counts = {"read": 0, "filed": 0, "not_recognised": 0}
    from src.services import agent_controls
    if not agent_controls.is_on(db, "chat_documents"):
        return counts
    at = now or datetime.now(timezone.utc)
    for msg in _waiting(db, phone):
        created = msg.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        recent = created is None or at - created <= timedelta(days=FLAG_WITHIN_DAYS)
        try:
            key = process(db, msg, read=read, flag=recent)
        except Exception:
            db.rollback()
            logger.exception(f"chat_documents event=CATCH_UP_FAILED message_id={msg.message_id}")
            continue
        doc = (msg.payload or {}).get("document") if isinstance(msg.payload, dict) else None
        if not doc:
            continue
        counts["read"] += 1
        if key:
            counts["filed"] += 1
        elif doc.get("key") is None:
            counts["not_recognised"] += 1
    if counts["read"] or not phone:
        who = f" phone=...{phone[-4:]}" if phone else ""
        logger.info(f"chat_documents event=CATCH_UP{who} read={counts['read']} filed={counts['filed']} "
                    f"not_recognised={counts['not_recognised']}")
    return counts


def catch_up_in_background() -> None:
    """Once at start-up, in its own thread and session, so OCR never holds the start up."""
    import threading

    def run():
        from src.database import SessionLocal
        db = SessionLocal()
        try:
            catch_up(db)
        except Exception:
            logger.exception("chat_documents event=CATCH_UP_FAILED")
        finally:
            db.close()

    threading.Thread(target=run, name="chat-documents-catch-up", daemon=True).start()


def process_in_background(message_ids: list) -> None:
    """
    After the media is downloaded, in its own session. Then the person's earlier
    files the reader missed (catch_up for that phone): someone who became a
    campaign contact only now has the documents they sent before read too.
    """
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        phones = []
        for message_id in message_ids:
            msg = db.query(WhatsAppMessage).filter(WhatsAppMessage.message_id == message_id).first()
            if msg is None:
                continue
            if msg.phone not in phones:
                phones.append(msg.phone)
            try:
                process(db, msg)
            except Exception:
                db.rollback()
                logger.exception(f"chat_documents event=FAILED message_id={message_id}")
        for phone in phones:
            try:
                catch_up(db, phone=phone)
            except Exception:
                db.rollback()
                logger.exception("chat_documents event=CATCH_UP_FAILED")
    finally:
        db.close()


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Read the chat's photos and PDFs that the document reader missed")
    ap.add_argument("--catch-up", action="store_true", help="count the files waiting (required)")
    ap.add_argument("--run", action="store_true", help="read them; without it, only count them")
    args = ap.parse_args(argv)
    if not args.catch_up:
        ap.print_help()
        return 2
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        left = _waiting(db)
        people = len({m.phone for m in left})
        print(f"{len(left)} file(s) of {people} campaign contact(s) were never read.")
        if not args.run:
            print("Add --run to read them (and file the ones recognised).")
            return 0
        out = catch_up(db)
        print(f"Read: {out['read']}. Filed: {out['filed']}. Not recognised: {out['not_recognised']}.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
