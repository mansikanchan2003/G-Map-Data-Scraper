"""
Changes made by talking to Chat with DISHA (services/chat_changes, 1 Jan 2027), and files dropped into it.

Nothing is changed by the chat itself: DISHA proposes, the person sees before → after and presses Apply.
Every proposal and what became of it is kept here (and each Apply and Undo in the audit log), with what
Undo needs to put things back.
"""
from sqlalchemy import JSON, Column, DateTime, Integer, String, func

from src.database import Base


class ChatChange(Base):
    """
    One change DISHA proposed in the chat: proposed -> applied -> undone, or proposed -> skipped | expired.
    `preview` is the before/after the person saw; `undo` what is needed to put things back.
    """
    __tablename__ = "chat_changes"

    id = Column(String(32), primary_key=True)
    user_id = Column(String(32), nullable=False, index=True)
    actor_email = Column(String(255), nullable=False)
    action_id = Column(String(80), nullable=False, index=True)
    args = Column(JSON, nullable=True)
    preview = Column(JSON, nullable=True)
    status = Column(String(16), nullable=False, default="proposed", index=True)
    result = Column(JSON, nullable=True)
    undo = Column(JSON, nullable=True)
    upload_id = Column(String(32), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)


class ChatUpload(Base):
    """
    A file dropped into Chat with DISHA. Only what DISHA read from it is kept (rows, lists and text,
    capped by services/setup_files), never the file's bytes.
    """
    __tablename__ = "chat_uploads"

    id = Column(String(32), primary_key=True)
    user_id = Column(String(32), nullable=False, index=True)
    file_name = Column(String(255), nullable=False)
    size = Column(Integer, nullable=False, default=0)
    format = Column(String(12), nullable=False)
    kind = Column(String(30), nullable=True)
    parsed = Column(JSON, nullable=True)
    mapping = Column(JSON, nullable=True)
    # read -> proposed -> applied | skipped | failed
    status = Column(String(16), nullable=False, default="read", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
