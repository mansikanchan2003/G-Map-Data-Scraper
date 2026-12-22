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
    """Applications with their totals, and the Kiosk form's leads beside them (11 Dec 2026);
    removed=true lists the ones taken off the tab."""
    return applications.list_applications(db, removed=removed, with_kiosk=True)


@router.get("/qualified")
def list_qualified(db: Session = Depends(get_db)):
    """Everyone who ever reached Qualified or Strongly qualified, kept for good, with the nearest SBI branch."""
    from src.services import qualified_leads
    return qualified_leads.list_leads(db)


class TeachIn(BaseModel):
    phrase: str = Field(..., min_length=3, max_length=80)
    disposition: str = Field(..., max_length=40)


class ForgetIn(BaseModel):
    phrase: str = Field(..., min_length=1, max_length=80)


@router.get("/note-chips")
def note_chips():
    """The quick notes above the note box: one click writes words the rules read as their disposition."""
    from src.services import comment_dispositions
    return comment_dispositions.CHIPS


@router.get("/note-rules")
def note_rules(db: Session = Depends(get_db)):
    """How the team's notes are read: corrections, notes no rule read, approved phrases (Agent quality)."""
    return applications.note_rules(db)


@router.post("/note-rules")
def teach_note_rule(payload: TeachIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The admin approves words for a disposition; notes are read with them from now on."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the admin approves note rules.")
    from src.services import comment_dispositions
    try:
        comment_dispositions.teach(db, payload.phrase, payload.disposition, user.email)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return applications.note_rules(db)


@router.post("/note-rules/forget")
def forget_note_rule(payload: ForgetIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only the admin approves note rules.")
    from src.services import comment_dispositions
    comment_dispositions.forget(db, payload.phrase)
    return applications.note_rules(db)


@router.get("/call-today")
def call_today(db: Session = Depends(get_db)):
    """Who to call today, most likely to apply first, with why (12 Dec 2026)."""
    from src.services import call_plan
    return call_plan.ranked_today(db)


@router.get("/kiosk/{lead_id}")
def kiosk_lead(lead_id: str):
    """One Kiosk form lead in full, with its fields and activity, when it is opened (22 Dec 2026)."""
    from src.services import kiosk_form_leads
    lead = kiosk_form_leads.detail(lead_id)
    if lead is None:
        raise HTTPException(404, "This lead is not on the Kiosk form")
    return lead


@router.post("/comments/{comment_id}/undo")
def undo_comment_disposition(comment_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Puts back the disposition a note's words replaced, when they were read wrongly."""
    try:
        return applications.undo_note(db, comment_id, user.email)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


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
    # The last thing the note says decides; the other readings come back as "also" (comment_dispositions).
    from src.services import comment_dispositions
    conv = applications._conversation(db, _phone(digits))
    found = comment_dispositions.suggest(c.body, conv.disposition, taught=comment_dispositions.learned(db))
    applied = None
    if found:
        applications.apply_note(db, _phone(digits), c, found, user.email)
        applied = found
    return {"comment_id": c.comment_id, "body": c.body, "author": c.author,
            "created_at": applications._iso(c.created_at), "suggestion": None, "applied": applied,
            "can_undo": bool(applied)}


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
