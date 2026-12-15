from sqlalchemy import Column, Integer, JSON, String, DateTime, func

from src.database import Base


class User(Base):
    """
    Someone who may sign in.

    Signing up does not grant access: a new account sits at PENDING until an
    admin approves it. That is the point of the flow — the address being on
    the company domain proves only that it is a colleague's, not that this
    particular colleague should see campaign data and send messages from the
    company's WhatsApp number.
    """
    __tablename__ = "users"

    user_id = Column(String(32), primary_key=True, index=True)
    email = Column(String(200), unique=True, nullable=False, index=True)
    full_name = Column(String(200), nullable=True)
    password_hash = Column(String(255), nullable=False)

    # admin can approve others and see the approvals queue; member cannot.
    role = Column(String(20), nullable=False, default="member")
    # The tabs this person sees, when narrower than their role's (["whatsapp-inbox", ...]);
    # empty means everything the role allows.
    allowed_tabs = Column(JSON, nullable=True)
    # Which chats the Inbox shows this person: None for all, "autogmap" for
    # those an AutoGMap campaign reached, "not_autogmap" for every other.
    # Enforced on the server, not only hidden on the page.
    inbox_scope = Column(String(20), nullable=True)
    # PENDING -> APPROVED | REJECTED, and DISABLED for revoking later.
    status = Column(String(20), nullable=False, default="PENDING", index=True)

    # Who decided, and when — an approval that cannot be traced back to a
    # person is not much of a control.
    decided_by = Column(String(200), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(String(500), nullable=True)

    last_login_at = Column(DateTime(timezone=True), nullable=True)
    # When the password was last changed. A session issued before this no
    # longer works, so a change signs out whoever held the old password.
    password_changed_at = Column(DateTime(timezone=True), nullable=True)

    # A forgotten-password code, emailed to the administrator to pass on. Only
    # its hash is kept, with when it was sent and how many wrong guesses it
    # has had: a six-digit code is safe only while both are bounded.
    reset_code_hash = Column(String(64), nullable=True)
    reset_code_sent_at = Column(DateTime(timezone=True), nullable=True)
    reset_code_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    # pinTwin, the second sign-in step (15 Dec 2026): the mobile number it is set up
    # for, and a keyed fingerprint of the PIN (HMAC under PINTWIN_PIN_SECRET), never
    # the PIN. Both empty: the next sign-in sets it up.
    pintwin_mobile = Column(String(10), nullable=True)
    pintwin_pin_hash = Column(String(64), nullable=True)
    pintwin_set_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now(), nullable=False)
