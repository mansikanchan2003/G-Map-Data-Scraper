"""The Applications tab: onboarding applications, their qualification and the team's comments."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models import User
from src.routers.auth import current_user
from src.services import applications, inbox

router = APIRouter(prefix="/api/v1/applications", tags=["Applications"])


class CommentIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=2000)


class ApplySuggestion(BaseModel):
    comment_id: str = Field(..., max_length=40)
    disposition: str = Field(..., max_length=40)
    # The time to call back, or the date to follow up on, where the comment gave one.
    at: Optional[datetime] = None


def _phone(digits: str) -> str:
    return inbox.normalize_phone(digits)


@router.get("")
def list_applications(removed: bool = False, db: Session = Depends(get_db)):
    """Applications with their totals; removed=true lists the ones taken off the tab."""
    return applications.list_applications(db, removed=removed)


@router.get("/qualified")
def list_qualified(db: Session = Depends(get_db)):
    """Everyone who ever reached Qualified or Strongly qualified, kept for good, with the nearest SBI branch."""
    from src.services import qualified_leads
    return qualified_leads.list_leads(db)


@router.get("/{digits}/brief")
def lead_brief(digits: str, db: Session = Depends(get_db)):
    """One lead on one page: what was said, everything they told us, and a warm call script (19 Nov 2026)."""
    from src.services import call_script
    try:
        return call_script.brief(db, _phone(digits))
    except LookupError:
        raise HTTPException(status_code=404, detail="No such application")


@router.post("/{digits}/comments")
def add_comment(digits: str, payload: CommentIn, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    try:
        c = applications.add_comment(db, _phone(digits), payload.body, user.full_name or user.email)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    # The disposition the comment's words point to is set at once, as the person who wrote it
    # (12 Dec 2026, Mansi; before, it was only suggested for a click). Changed like any other if wrong.
    from src.services import comment_dispositions
    conv = applications._conversation(db, _phone(digits))
    found = comment_dispositions.suggest(c.body, conv.disposition)
    applied = None
    if found:
        at = datetime.fromisoformat(found["at"]) if found.get("at") else None
        applications.apply_suggestion(db, _phone(digits), c.comment_id, found["key"], user.email, at=at)
        applied = found
    return {"comment_id": c.comment_id, "body": c.body, "author": c.author,
            "created_at": applications._iso(c.created_at), "suggestion": None, "applied": applied}


@router.post("/{digits}/comments/apply")
def apply_comment_suggestion(digits: str, payload: ApplySuggestion, db: Session = Depends(get_db),
                             user: User = Depends(current_user)):
    """Records the disposition a comment pointed to (older comments, saved before it was set at once)."""
    try:
        return applications.apply_suggestion(db, _phone(digits), payload.comment_id, payload.disposition,
                                             user.email, at=payload.at)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/comments/{comment_id}")
def delete_comment(comment_id: str, db: Session = Depends(get_db)):
    try:
        applications.delete_comment(db, comment_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "deleted"}


@router.delete("/{digits}")
def remove_application(digits: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Takes the application off the tab. The chat and its documents are kept."""
    try:
        applications.remove(db, _phone(digits), user.full_name or user.email)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"status": "removed"}


@router.post("/{digits}/restore")
def restore_application(digits: str, db: Session = Depends(get_db)):
    applications.restore(db, _phone(digits))
    return {"status": "restored"}
