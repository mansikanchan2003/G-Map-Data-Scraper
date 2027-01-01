"""
Eko's own harness (services/harness, 1 Jan 2027): every saved version of Eko's own rules for the bot and
the agents, and the record of what the harness stopped (rule id and layer only, never the message).
"""
from sqlalchemy import JSON, Column, DateTime, Integer, String, func

from src.database import Base


class HarnessVersion(Base):
    """
    One saved version of Eko's own rules (the workspace layer in services/harness). The newest is in force; older ones stay for history and
    restore (a restore saves a new version with the old rules, so nothing is ever rewritten).
    """
    __tablename__ = "harness_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    version = Column(Integer, nullable=False, unique=True, index=True)
    rules = Column(JSON, nullable=False)
    saved_by = Column(String(200), nullable=False)
    note = Column(String(300), nullable=True)
    restored_from = Column(Integer, nullable=True)
    # The platform harness this version was checked against (services/harness.PLATFORM_VERSION).
    platform_version = Column(String(20), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class HarnessEvent(Base):
    """
    Something the harness did: a bot message replaced, a chat handed to a person, a reminder held for
    quiet hours. Which rule and which layer, never the message, the person or their number.
    """
    __tablename__ = "harness_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    layer = Column(String(20), nullable=False)        # platform | founding (Eko's standing rules) | workspace (Eko's own)
    rule_id = Column(String(80), nullable=False, index=True)
    action = Column(String(20), nullable=False)       # replaced | escalated | held | answered | rejected
    source = Column(String(20), nullable=False)       # bot | flow | template | agent | inbound
