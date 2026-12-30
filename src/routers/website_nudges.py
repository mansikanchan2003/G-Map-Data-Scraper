"""
The Kiosk-website nudges on the Applications tab (services/website_nudges).

Reading is for everyone signed in; a view-only member sees numbers masked. Submitting the
templates to Meta is for operators, managers and the admin, and only when they press it.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.user import User
from src.routers.auth import current_user
from src.services import website_nudges

router = APIRouter(prefix="/api/v1/website-nudges", tags=["Website-lead nudges"])

PHONE_ROLES = ("admin", "manager", "operator", "demo")
ACTING_ROLES = ("admin", "manager", "operator")


def _shows_phone(request: Request, user: User) -> bool:
    return user.role in PHONE_ROLES and not getattr(request.state, "inbox_scope", None)


@router.get("/summary")
def summary(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Due, sent, moved, stopped and held by source and bank; the no-movement list."""
    return website_nudges.summary(db, show_phone=_shows_phone(request, user))


@router.get("/preview")
def preview(request: Request, limit: int = 100, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The dry run: what the next pass would do, sending nothing."""
    return {"enabled": website_nudges.enabled(),
            "items": website_nudges.preview(db, show_phone=_shows_phone(request, user), limit=max(1, min(limit, 500)))}


@router.get("/templates")
def templates(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Every catalog template and where it stands with Meta."""
    return website_nudges.template_status(db)


@router.post("/templates/submit")
def submit(request: Request, source: Optional[str] = None, db: Session = Depends(get_db),
           user: User = Depends(current_user)):
    """Send the templates not yet submitted to Meta (pressed by a person)."""
    if user.role not in ACTING_ROLES or getattr(request.state, "inbox_scope", None) \
            or getattr(request.state, "demo", False):
        raise HTTPException(status_code=403, detail="View only: an operator, manager or the admin submits templates")
    if source and source not in website_nudges.catalog.SOURCES:
        raise HTTPException(status_code=400, detail="Unknown source")
    return {"results": website_nudges.submit(db, user.email, source=source)}
