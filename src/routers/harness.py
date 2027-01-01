"""
The Harness page (1 Jan 2027): the platform's rules and Eko's standing rules (both locked) and Eko's own,
which an admin, manager or operator changes. Everything saved is a new version; any version can be
restored, checked again against today's platform rules. Everyone signed in reads it; the session gate
already refuses a member's and the demo's writes (trying a message and checking a change only read:
auth_service.READ_ONLY_SAFE_POSTS).
"""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models import User
from src.routers.auth import current_user
from src.services import audit, harness

logger = logging.getLogger("gmap_scraper.harness")

router = APIRouter(prefix="/api/v1/harness", tags=["Harness"])


class HarnessBody(BaseModel):
    persona: Optional[str] = None
    tone: Optional[str] = None
    language: Optional[str] = None
    guidelines: Optional[str] = None
    do_rules: Optional[List[str]] = None
    dont_rules: Optional[List[str]] = None
    blocked_phrases: Optional[List[str]] = None
    required_phrases: Optional[List[str]] = None
    allowed_topics: Optional[List[str]] = None
    blocked_topics: Optional[List[str]] = None
    escalation_triggers: Optional[List[str]] = None
    max_reply_chars: Optional[int] = None
    quiet_hours: Optional[Dict[str, Any]] = None
    max_nudges_per_day: Optional[int] = None
    honour_stop: Optional[bool] = None
    faq: Optional[List[Dict[str, Any]]] = None
    handover_message: Optional[str] = None


class SaveBody(BaseModel):
    rules: HarnessBody
    note: Optional[str] = Field(None, max_length=300)
    # The version the page started from: a save over someone else's newer one is refused.
    base_version: Optional[int] = None


class TestBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    direction: str = Field("outgoing", pattern="^(outgoing|incoming)$")


def _patch(body: HarnessBody) -> dict:
    return body.model_dump(exclude_unset=True)


def _editor(user: User) -> None:
    if not harness.may_edit(user):
        raise HTTPException(status_code=403, detail="Only an admin, a manager or an operator can change the harness.")


def _refused(result: dict):
    raise HTTPException(status_code=409 if result["conflicts"] else 400,
                        detail={"message": (result["conflicts"][0]["message"] if result["conflicts"]
                                            else "; ".join(result["problems"])),
                                "conflicts": result["conflicts"], "problems": result["problems"]})


@router.get("")
def effective(db: Session = Depends(get_db), user: User = Depends(current_user)):
    out = harness.effective_harness(db)
    out["may_edit"] = harness.may_edit(user)
    return out


@router.get("/workspace")
def workspace(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return harness.get_workspace_harness(db)


@router.post("/workspace/check")
def check(body: HarnessBody, db: Session = Depends(get_db), _: User = Depends(current_user)):
    """What a change would collide with; saves nothing."""
    return harness.propose_workspace_harness_change(db, None, None, _patch(body))


@router.put("/workspace")
def save(body: SaveBody, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _editor(user)
    current = harness.get_workspace_harness(db)["version"]
    if body.base_version is not None and body.base_version != current:
        raise HTTPException(status_code=409, detail={
            "message": f"Someone saved version {current} after you opened this page. Reload it and try again.",
            "conflicts": [], "problems": []})
    try:
        result = harness.apply_workspace_harness_change(db, None, user, _patch(body.rules),
                                                        note=body.note or "")
    except harness.HarnessProblem as e:
        raise HTTPException(status_code=409, detail={"message": str(e), "conflicts": [], "problems": [str(e)]})
    if not result["ok"]:
        db.commit()  # the rejection's event
        audit.note(request, outcome="rejected", conflicts=len(result["conflicts"]),
                   rules=sorted({c["rule_id"] for c in result["conflicts"]}))
        _refused(result)
    db.commit()
    audit.note(request, outcome="saved", version=result["version"])
    return {"ok": True, "version": result["version"], "rules": result["rules"]}


@router.post("/test")
def test(body: TestBody, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return harness.test_message(db, body.text, body.direction)


@router.get("/history")
def history(limit: int = 50, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return {"versions": harness.history(db, limit)}


@router.post("/history/{version}/restore")
def restore(version: int, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _editor(user)
    try:
        result = harness.restore_version(db, None, user, version)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except harness.HarnessProblem as e:
        raise HTTPException(status_code=409, detail={"message": str(e), "conflicts": [], "problems": [str(e)]})
    if not result["ok"]:
        audit.note(request, outcome="rejected", conflicts=len(result["conflicts"]))
        _refused(result)
    db.commit()
    audit.note(request, outcome="restored", version=result["version"], restored_from=version)
    return {"ok": True, "version": result["version"], "rules": result["rules"]}


@router.get("/events")
def events(days: int = 30, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return harness.events_summary(db, days)


@router.get("/prompt")
def prompt(db: Session = Depends(get_db), _: User = Depends(current_user)):
    """The block every agent puts first (shown on the page so people see what the agents are told)."""
    return {"prompt": harness.effective_harness_prompt(db)}
