"""
Leads for outside systems (22 Dec 2026, Mansi); services/partner_leads has the rules.

  GET /api/partner/v1/esaf-leads              Shiwangi's Onboarding Agent (PARTNER_ESAF_API_KEY)
  GET /api/partner/v1/leads                   The Acquisition page (PARTNER_ACQUISITION_API_KEY)
  GET /api/partner/v1/documents/{document_id} One document, view-only, through a signed link from those lists

Pranjal's Google Ads dashboard (PARTNER_GOOGLEADS_API_KEY, 30 Dec 2026; its Inbox routes are in
routers/partner_inbox; docs/api/googleads-partner-api.md):
  GET  /api/partner/v1/googleads/applications                       The Kiosk website's Google Ads applications
  GET  /api/partner/v1/googleads/applications/{lead_id}             One, opened as the Applications tab opens it
  GET  /api/partner/v1/googleads/applications/{lead_id}/comments    Its comments
  POST /api/partner/v1/googleads/applications/{lead_id}/comments    Add one, as "Pranjal (API)"

The lists take "Authorization: Bearer <key>"; the document links carry their own
signature, so a browser can open them. Every call, refused ones too, is in the audit log.
"""
import logging
from types import SimpleNamespace
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.services import partner_keys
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


# ---- Pranjal's Google Ads dashboard -----------------------------------------------------------
GOOGLEADS = "googleads"
READS_PER_MINUTE = 120
COMMENTS_PER_MINUTE = 30


class PartnerCommentIn(BaseModel):
    # As long as the Applications tab allows (routers/applications.CommentIn).
    body: str = Field(..., min_length=1, max_length=2000)


def _googleads_or_404(db: Session, lead_id: str, method: str, path: str) -> dict:
    a = pl.googleads_find(db, lead_id)
    if a is None:
        partner_keys.audit(GOOGLEADS, method, path, 404, {"refused": "not a Google Ads application"})
        raise HTTPException(status_code=404, detail="No Google Ads application from the Kiosk website with this id")
    return a


@router.get("/googleads/applications")
def googleads_applications(request: Request, page: int = Query(1, ge=1, le=10000),
                           per_page: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    """The Kiosk website's applications labelled Google Ads, in the Applications tab's own format."""
    path = "/api/partner/v1/googleads/applications"
    partner_keys.authorize(GOOGLEADS, request, "GET", path, "read", READS_PER_MINUTE)
    out = pl.googleads_applications(db, GOOGLEADS, page, per_page)
    partner_keys.audit(GOOGLEADS, "GET", path, 200, {"applications": len(out["data"]), "total": out["count"]})
    return out


@router.get("/googleads/applications/{lead_id}")
def googleads_application(lead_id: str, request: Request, db: Session = Depends(get_db)):
    path = f"/api/partner/v1/googleads/applications/{lead_id}"
    partner_keys.authorize(GOOGLEADS, request, "GET", path, "read", READS_PER_MINUTE)
    row = pl.googleads_application(db, GOOGLEADS, lead_id)
    if row is None:
        partner_keys.audit(GOOGLEADS, "GET", path, 404, {"refused": "not a Google Ads application"})
        raise HTTPException(status_code=404, detail="No Google Ads application from the Kiosk website with this id")
    partner_keys.audit(GOOGLEADS, "GET", path, 200, None)
    return row


@router.get("/googleads/applications/{lead_id}/comments")
def googleads_comments(lead_id: str, request: Request, db: Session = Depends(get_db)):
    path = f"/api/partner/v1/googleads/applications/{lead_id}/comments"
    partner_keys.authorize(GOOGLEADS, request, "GET", path, "read", READS_PER_MINUTE)
    a = _googleads_or_404(db, lead_id, "GET", path)
    partner_keys.audit(GOOGLEADS, "GET", path, 200, {"comments": len(a.get("comments") or [])})
    return {"lead_id": str(lead_id), "kept_with": "kiosk_lead" if a.get("origin") == "kiosk" else "disha_application",
            "form_notes": (a.get("kiosk") or {}).get("notes") or [], "comments": a.get("comments") or []}


@router.post("/googleads/applications/{lead_id}/comments", status_code=201)
def googleads_add_comment(lead_id: str, payload: PartnerCommentIn, request: Request, db: Session = Depends(get_db)):
    path = f"/api/partner/v1/googleads/applications/{lead_id}/comments"
    partner_keys.authorize(GOOGLEADS, request, "POST", path, "comment", COMMENTS_PER_MINUTE)
    body = payload.body.strip()
    if not body:
        partner_keys.audit(GOOGLEADS, "POST", path, 400, {"refused": "empty comment"})
        raise HTTPException(status_code=400, detail="The comment is empty")
    a = _googleads_or_404(db, lead_id, "POST", path)
    try:
        out = pl.googleads_add_comment(db, GOOGLEADS, a, body)
    except LookupError as e:
        partner_keys.audit(GOOGLEADS, "POST", path, 404, {"refused": "no such application"})
        raise HTTPException(status_code=404, detail=str(e))
    partner_keys.audit(GOOGLEADS, "POST", path, 201,
                       {"comment": out["comment_id"], "kept_with": out["kept_with"],
                        "disposition": (out.get("applied") or {}).get("key")})
    return out
