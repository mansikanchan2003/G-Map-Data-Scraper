from sqlalchemy import Column, DateTime, Integer, JSON, String, Text, func

from src.database import Base


class ChatQuestion(Base):
    """
    Chat with DISHA's queue for Claude CLI (services/disha_chat): a question the instant answers
    could not settle waits here until the host bridge (scripts/run_chat_bridge.sh) asks Claude.

    Only the question with emails and numbers taken out, and the prompt built from the project
    index, are kept; the prompt is cleared once answered and every row is deleted 15 minutes
    after it is answered or given up on.
    """
    __tablename__ = "disha_chat_questions"

    id = Column(String(32), primary_key=True)
    user_id = Column(String(32), nullable=False, index=True)
    # waiting -> asking -> answered | failed
    status = Column(String(16), nullable=False, default="waiting", index=True)
    lang = Column(String(12), nullable=False, default="en")
    question = Column(Text, nullable=False)
    prompt = Column(Text, nullable=True)
    cache_key = Column(String(64), nullable=False)
    context_tokens = Column(Integer, nullable=False, default=0)
    answer = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
