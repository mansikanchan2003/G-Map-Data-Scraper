"""
Leads for outside systems (22 Dec 2026, Mansi); services/partner_leads has the rules.

  GET /api/partner/v1/esaf-leads              Shiwangi's Onboarding Agent (PARTNER_ESAF_API_KEY)
  GET /api/partner/v1/leads                   The Acquisition page (PARTNER_ACQUISITION_API_KEY)
  GET /api/partner/v1/documents/{document_id} One document, view-only, through a signed link from those lists

The lists take "Authorization: Bearer <key>"; the document links carry their own
signature, so a browser can open them. Every call, refused ones too, is in the audit log.
"""
import logging
from types import SimpleNamespace
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.database import get_db
from src.services import partner_leads as pl

logger = logging.getLogger("gmap_scraper.partner_leads")

router = APIRouter(prefix="/api/partner/v1", tags=["Partner leads"])


def _audit(caller: str, path: str, status: int, detail: Optional[dict]) -> None:
    from src.services import audit
    audit.write(SimpleNamespace(email=f"partner:{caller}", role=None), "GET", path, status, detail)


def _list(caller: str, path: str, request: Request, db: Session) -> dict:
    if not pl.configured(caller):
        _audit(caller, path, 404, {"refused": "no key set on the server"})
        raise HTTPException(status_code=404, detail="Not found")
    if not pl.key_ok(caller, request.headers.get("authorization")):
        _audit(caller, path, 401, {"refused": "missing or wrong key"})
        raise HTTPException(status_code=401, detail="A valid key is required (Authorization: Bearer <key>)")
    out = pl.leads(db, caller)
    _audit(caller, path, 200, {"leads": out["count"]})
    return out


@router.get("/esaf-leads")
def esaf_leads(request: Request, db: Session = Depends(get_db)):
    """ESAF leads, DISHA's and the Kiosk form's, for Shiwangi's Onboarding Agent."""
    return _list("esaf", "/api/partner/v1/esaf-leads", request, db)


@router.get("/leads")
def all_leads(request: Request, db: Session = Depends(get_db)):
    """Every lead, DISHA's and the Kiosk form's, for the Acquisition page."""
    return _list("acquisition", "/api/partner/v1/leads", request, db)


@router.get("/documents/{document_id}")
def view_document(document_id: str, caller: str = "", expires: int = 0, sig: str = "",
                  db: Session = Depends(get_db)):
    """One of DISHA's documents, shown in the browser only (never as a download)."""
    path = f"/api/partner/v1/documents/{document_id}"
    who = caller if caller in pl.CALLERS else "unknown"
    if not pl.link_ok(caller, document_id, expires, sig):
        _audit(who, path, 403, {"refused": "link expired or not valid"})
        raise HTTPException(status_code=403, detail="This link has expired or is not valid. Fetch the list again for a new one.")
    doc = pl.document(db, document_id)
    if doc is None:
        _audit(who, path, 404, None)
        raise HTTPException(status_code=404, detail="Document not found")
    # Checked again here, not only when the link was made: a link must never open an unmasked Aadhaar.
    if doc["needs_mask"]:
        _audit(who, path, 409, {"refused": "aadhaar not masked", "document": doc["type"]})
        raise HTTPException(status_code=409, detail="This Aadhaar has not been masked yet")
    if doc["content_type"] not in pl.VIEWABLE:
        _audit(who, path, 415, {"refused": "not viewable", "document": doc["type"]})
        raise HTTPException(status_code=415, detail="This file cannot be viewed in a browser")
    if doc["locked"]:
        logger.error(f"partner_leads event=DOCUMENT_LOCKED doc={document_id}")
        raise HTTPException(status_code=503, detail="This document cannot be opened just now")
    if doc["data"] is None:
        _audit(who, path, 404, {"document": doc["type"], "missing": True})
        raise HTTPException(status_code=404, detail="Document not found")
    data, name = doc["data"], doc["name"]
    _audit(who, path, 200, {"document": doc["type"]})
    return Response(content=data, media_type=doc["content_type"], headers={
        "Content-Disposition": f"inline; filename*=utf-8''{quote(name)}",
        "Cache-Control": "private, no-store, max-age=0",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    })
