"""
Chat with DISHA (services/disha_chat): the chat button on every screen. Ask, wait for Claude
when needed, and confirm the one kind of change it offers (an agent switch, admins only).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.user import User
from src.routers.auth import current_user
from src.services import audit, disha_chat

router = APIRouter(prefix="/api/v1/chat", tags=["Chat with DISHA"])


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=disha_chat.MAX_QUESTION)


class ConfirmRequest(BaseModel):
    kind: str = Field(..., pattern="^(agent|context)$")
    key: str = Field(..., max_length=60)
    on: bool


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """What the chat knows (counts from the project index), Claude's state and budget, and
    whether this person may switch agents."""
    return disha_chat.summary(db, user)


@router.post("/ask")
def ask(req: AskRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """An instant answer card, or {"pending": id} while Claude answers. Reads only: a member
    may ask too (auth_service.READ_ONLY_SAFE_POSTS)."""
    return disha_chat.ask(db, user, req.question)


@router.get("/questions/{qid}")
def question(qid: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Where a question to Claude stands; the answer card once it is in. Only its asker sees it."""
    out = disha_chat.status(db, user, qid)
    if out is None:
        raise HTTPException(status_code=404, detail="No such question")
    return out


@router.post("/confirm")
def confirm(req: ConfirmRequest, request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Carry out an agent switch the person confirmed in the chat (admins only, as on Controls)."""
    audit.note(request, via="chat", kind=req.kind, key=req.key, on=req.on)
    try:
        return disha_chat.confirm(db, user, req.kind, req.key, req.on)
    except disha_chat.NotAllowed as e:
        raise HTTPException(status_code=403, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such agent or context source")
