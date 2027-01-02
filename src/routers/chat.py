"""
Chat with DISHA (services/disha_chat): the chat button on every screen. Ask, wait for Claude
when needed, confirm an agent switch (admins only), and Apply or Undo a change asked for in words
(services/chat_changes: bot rules, teaching the bot, bot settings, the revenue goal, a rulebook file).
"""
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models.user import User
from src.routers.auth import current_user
from src.services import audit, chat_changes, disha_chat
from src.services import disha_chat_feedback as feedback

router = APIRouter(prefix="/api/v1/chat", tags=["Chat with DISHA"])


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=disha_chat.MAX_QUESTION)
    # The exchange before ("Q: ...\nA: ..."), so a follow-up ("I am asking about the amount") is understood.
    previous: Optional[str] = Field(None, max_length=2_000)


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
    return disha_chat.ask(db, user, req.question, req.previous)


class FeedbackRequest(BaseModel):
    vote: str = Field(..., pattern="^(up|down)$")
    question: str = Field("", max_length=2_000)
    answer: str = Field("", max_length=4_000)
    text: str = Field("", max_length=1_000)
    lang: Optional[str] = Field(None, pattern="^(en|hinglish|hi)$")


class LessonDecision(BaseModel):
    decision: str = Field(..., pattern="^(approve|disable|enable)$")


@router.post("/feedback")
def give_feedback(req: FeedbackRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """A thumbs up or down (with an optional note) on one of DISHA's answers, kept for her to learn from
    (services/disha_chat_feedback). Anyone signed in may give it, a member too (auth_service.READ_ONLY_SAFE_POSTS);
    the demo account saves nothing."""
    out = feedback.record(db, user, question=req.question, answer=req.answer, vote=req.vote, text=req.text,
                          lang=req.lang or "")
    lang = req.lang or disha_chat.lang_of(req.question or req.text)
    return {**out, "message": feedback.ack_text(lang, req.vote, demo=bool(out.get("demo")))}


@router.get("/lessons")
def lessons(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Lessons learned: the feedback DISHA got, what she learned, her answer before and after, and repeat
    mistakes, with the totals. Everyone may read it."""
    return feedback.view(db, user)


@router.post("/lessons/{fid}/decide")
def decide_lesson(fid: str, req: LessonDecision, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """Approve, turn off or turn back on a lesson (admins and managers)."""
    audit.note(request, via="chat", lesson=fid, decision=req.decision)
    try:
        return feedback.decide(db, user, fid, req.decision)
    except feedback.NotAllowed as e:
        raise HTTPException(status_code=403, detail=str(e))
    except feedback.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="No such lesson")


@router.get("/weak")
def weak(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The questions DISHA could not answer instantly or well (last 200, emails, numbers and team names taken out),
    newest first, so the team can teach her. Admins only."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only an admin sees these.")
    return {"items": disha_chat.weak_questions(db)}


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


class DecideRequest(BaseModel):
    decision: str = Field(..., pattern="^(apply|skip)$")


def _problem(p: chat_changes.ActionProblem):
    return HTTPException(status_code=p.status, detail=p.detail)


@router.get("/changes")
def changes(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The change waiting for this person's Apply, and their recent ones (only their own)."""
    return {"pending": chat_changes.pending(db, user), "history": chat_changes.history(db, user),
            "actions": chat_changes.actions()}


@router.post("/changes/{change_id}/decide")
def decide(change_id: str, req: DecideRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Apply or skip a proposed change. Applying checks this person's rights again, as its page does."""
    try:
        row = chat_changes.decide(db, user, change_id, req.decision)
    except chat_changes.ActionProblem as p:
        raise _problem(p)
    return {"change": row, "card": chat_changes.decided_card(disha_chat.lang_of(""), row)}


@router.post("/changes/{change_id}/undo")
def undo(change_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    try:
        row = chat_changes.undo(db, user, change_id)
    except chat_changes.ActionProblem as p:
        raise _problem(p)
    return {"change": row, "card": chat_changes.decided_card(disha_chat.lang_of(""), row)}


@router.post("/uploads")
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(current_user)):
    """A rulebook or FAQ file dropped into the chat: read safely (services/setup_files), proposed as a card."""
    from src.services import setup_files
    data = await file.read(setup_files.MAX_BYTES + 1)
    if len(data) > setup_files.MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 5 MB.")
    return chat_changes.upload(db, user, data, file.filename or "file")
