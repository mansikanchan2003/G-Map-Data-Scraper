"""
Where applicants' documents are kept: in DISHA's own database (11 Dec 2026).

Each file is a row of document_files beside its onboarding_documents record,
so it is backed up with the database, never written to Google Drive or any
other outside service, and opens only for someone signed in to DISHA
(routers/inbox.get_document). Files saved before this date are on the
server's disk (data/onboarding_documents/); they are read from there and
moved into the table the first time they are opened, or all at once by
import_local_files() at start-up.

Encrypted at rest (SBI audit AGM-F02, 11 Dec 2026): with DOCUMENTS_ENCRYPTION_KEY
set (32 bytes, base64), each file is sealed with AES-256-GCM before it is
written, so a copy of the database or a backup does not show anyone's
documents. encrypt_existing() seals the files saved before the key was set.
Without the key files are stored as they are, and the Documents card says so.
"""
import base64
import hashlib
import logging
import os
import uuid
from typing import Iterable, Optional, Set

from sqlalchemy.orm import Session

from src.models.inbox import DocumentFile, OnboardingDocument

logger = logging.getLogger("gmap_scraper.document_store")

# What stored_path holds for a file kept in the table (the column predates it and may not be empty).
IN_DB = "db:"

# A sealed file starts with this, then a 12-byte nonce, then the AES-GCM ciphertext and tag.
# No PDF, JPEG or PNG starts with it, so sealed and plain files can sit side by side.
SEALED = b"DISHAENC1"


class KeyMissing(RuntimeError):
    """A file is sealed but DOCUMENTS_ENCRYPTION_KEY is not set (or is not the one it was sealed with)."""


def _key() -> Optional[bytes]:
    raw = (os.environ.get("DOCUMENTS_ENCRYPTION_KEY") or "").strip()
    if not raw:
        return None
    try:
        key = base64.b64decode(raw, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise KeyMissing("DOCUMENTS_ENCRYPTION_KEY must be 32 random bytes, base64 (44 characters)")
    return key


def encryption_on() -> bool:
    try:
        return _key() is not None
    except KeyMissing:
        return False


def _seal(data: bytes, doc_id: str) -> bytes:
    key = _key()
    if key is None:
        return data
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    # The document's id is bound in, so a sealed file cannot be passed off as another's.
    return SEALED + nonce + AESGCM(key).encrypt(nonce, data, doc_id.encode())


def _open(blob: bytes, doc_id: str) -> bytes:
    if not blob.startswith(SEALED):
        return blob
    key = _key()
    if key is None:
        raise KeyMissing("This document is encrypted and DOCUMENTS_ENCRYPTION_KEY is not set on the server")
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    body = blob[len(SEALED):]
    try:
        return AESGCM(key).decrypt(body[:12], body[12:], doc_id.encode())
    except InvalidTag:
        raise KeyMissing("This document was encrypted with a different DOCUMENTS_ENCRYPTION_KEY")


def _row(doc_id: str, data: bytes) -> DocumentFile:
    return DocumentFile(document_id=doc_id, data=_seal(data, doc_id), sha256=hashlib.sha256(data).hexdigest(),
                        size_bytes=len(data))


def save(db: Session, phone: str, doc_type: str, data: bytes, name: str, content_type: str,
         replace: bool = True) -> OnboardingDocument:
    """File one document; by default it replaces the person's last one of its kind. The caller commits."""
    if replace:
        for old in db.query(OnboardingDocument).filter(OnboardingDocument.phone == phone,
                                                       OnboardingDocument.doc_type == doc_type).all():
            delete(db, old)
    doc_id = uuid.uuid4().hex
    doc = OnboardingDocument(document_id=doc_id, phone=phone, doc_type=doc_type, original_name=name,
                             stored_path=IN_DB + doc_id, content_type=content_type, size_bytes=len(data))
    db.add(doc)
    db.flush()
    db.add(_row(doc_id, data))
    return doc


def _on_disk(doc: OnboardingDocument) -> Optional[str]:
    path = doc.stored_path or ""
    return path if path and not path.startswith(IN_DB) and os.path.isfile(path) else None


def read(db: Session, doc: OnboardingDocument) -> Optional[bytes]:
    """The file's bytes, or None when there is none (e.g. its only copy was in Google Drive)."""
    row = db.get(DocumentFile, doc.document_id)
    if row is not None:
        return _open(row.data, doc.document_id)
    path = _on_disk(doc)
    if path is None:
        return None
    with open(path, "rb") as fh:
        data = fh.read()
    _move_in(db, doc, data, path)
    return data


def _move_in(db: Session, doc: OnboardingDocument, data: bytes, path: str) -> None:
    """Move an older file from the disk into the table."""
    db.add(_row(doc.document_id, data))
    doc.stored_path = IN_DB + doc.document_id
    db.commit()
    try:
        os.remove(path)
    except OSError:
        pass


def stored_ids(db: Session, ids: Iterable[str]) -> Set[str]:
    """Which of these documents still have their file (in the table, or an older one on disk)."""
    ids = list(ids)
    if not ids:
        return set()
    have = {i for (i,) in db.query(DocumentFile.document_id).filter(DocumentFile.document_id.in_(ids))}
    for doc in db.query(OnboardingDocument).filter(OnboardingDocument.document_id.in_([i for i in ids if i not in have])):
        if _on_disk(doc):
            have.add(doc.document_id)
    return have


def delete(db: Session, doc: OnboardingDocument) -> None:
    """Remove a document and its file. The caller commits."""
    db.query(DocumentFile).filter(DocumentFile.document_id == doc.document_id).delete(synchronize_session=False)
    path = _on_disk(doc)
    if path:
        try:
            os.remove(path)
        except OSError as e:
            logger.warning(f"document_store event=FILE_NOT_REMOVED error={type(e).__name__}")
    db.delete(doc)


def import_local_files(db: Session) -> int:
    """Move every older file still on disk into the table. Safe to run again; returns how many moved."""
    moved = 0
    for doc in db.query(OnboardingDocument).filter(~OnboardingDocument.stored_path.like(IN_DB + "%")).all():
        path = _on_disk(doc)
        if path and db.get(DocumentFile, doc.document_id) is None:
            with open(path, "rb") as fh:
                data = fh.read()
            _move_in(db, doc, data, path)
            moved += 1
    if moved:
        logger.info(f"document_store event=IMPORTED files={moved}")
    return moved


def encrypt_existing(db: Session) -> int:
    """Seal every file stored before the key was set. Safe to run again; returns how many it sealed."""
    if not encryption_on():
        return 0
    from sqlalchemy import func
    sealed = 0
    ids = [i for (i,) in db.query(DocumentFile.document_id)
           .filter(func.substr(DocumentFile.data, 1, len(SEALED)) != SEALED)]
    for doc_id in ids:
        row = db.get(DocumentFile, doc_id)
        if row is not None and not row.data.startswith(SEALED):
            row.data = _seal(row.data, doc_id)
            sealed += 1
            db.commit()
    if sealed:
        logger.info(f"document_store event=ENCRYPTED files={sealed}")
    return sealed
