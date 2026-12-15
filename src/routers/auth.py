"""
Sign up, sign in, and the approvals queue.

Signing up records a request; it does not create access. Only an admin moves
an account to APPROVED, and only then can it sign in.
"""
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.database import get_db
from src.models import User
from src.services import auth_service as auth
from src.services import notifier
from src.services import pintwin_signin as pintwin

logger = logging.getLogger("gmap_scraper.auth")

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------

class SignupRequest(BaseModel):
    email: str = Field(..., max_length=200)
    password: str = Field(..., max_length=200)
    full_name: Optional[str] = Field(None, max_length=200)
    # The role being asked for: member, manager or operator. It is a request,
    # shown to the administrator, who can give a different one on approval.
    role: Optional[str] = Field(None, max_length=20)


class LoginRequest(BaseModel):
    email: str = Field(..., max_length=200)
    password: str = Field(..., max_length=200)


class ChangePasswordRequest(BaseModel):
    email: str = Field(..., max_length=200)
    current_password: str = Field(..., max_length=200)
    new_password: str = Field(..., max_length=200)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., max_length=200)


class ResetPasswordRequest(BaseModel):
    email: str = Field(..., max_length=200)
    code: str = Field(..., max_length=12)
    new_password: str = Field(..., max_length=200)


class UserResponse(BaseModel):
    user_id: str
    email: str
    full_name: Optional[str] = None
    role: str
    status: str
    created_at: datetime
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None
    last_login_at: Optional[datetime] = None
    # Tabs this account is limited to; None means all its role allows.
    allowed_tabs: Optional[List[str]] = None
    # Which chats its Inbox shows: None (all), "autogmap" or "not_autogmap".
    inbox_scope: Optional[str] = None
    # The tab this person lands on, and the simple Applications page (auth_service.ui_prefs).
    home_tab: Optional[str] = None
    simple_view: bool = False
    # When this person set their pinTwin PIN; empty means their next sign-in sets it up.
    pintwin_set_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ApproveRequest(BaseModel):
    # The role to give: "member" or "manager". Left out, the account keeps
    # the role it has, which for a new request is member.
    role: Optional[str] = None


class RejectRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


# --------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------

def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(auth.COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not signed in")
    user = auth.user_from_token(db, token)
    if not user:
        raise HTTPException(status_code=401, detail="Session expired or account no longer active")
    return user


def as_response(user: User) -> "UserResponse":
    """The signed-in user, with how the app opens for them."""
    return UserResponse.model_validate(user).model_copy(update=auth.ui_prefs(user))


def current_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admins only")
    return user


def _public_app_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/") or "http://localhost:5173"


def _set_session_cookie(response: Response, token: str) -> None:
    # httponly keeps the token out of reach of page scripts; secure follows
    # the deployment, since a Secure cookie is dropped over plain http in dev.
    https = _public_app_url().startswith("https://")
    response.set_cookie(
        auth.COOKIE_NAME, token,
        httponly=True,
        secure=https,
        samesite="lax",
        max_age=auth.TOKEN_TTL_HOURS * 3600,
        path="/",
    )


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------

@router.post("/signup", status_code=201)
def signup(payload: SignupRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Records a request for access. It does not sign anyone in.

    The domain check decides who may ask; an admin decides who gets in.
    """
    email = auth.normalise_email(payload.email)

    if not auth.email_is_allowed(email):
        raise HTTPException(
            status_code=400,
            detail=f"Only @{auth.ALLOWED_DOMAIN} addresses can request access.",
        )

    problem = auth.password_problem(payload.password)
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    role = (payload.role or "member").strip().lower()
    if role not in auth.GRANTABLE_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"Role must be one of: {', '.join(auth.GRANTABLE_ROLES)}.",
        )

    existing = db.query(User).filter(User.email == email).first()
    if existing:
        # The seeded admin is never claimed from here, even while it has no
        # password: nothing proves the person submitting this owns the
        # mailbox. Its password comes from BOOTSTRAP_ADMIN_PASSWORD.
        if existing.status == "PENDING":
            raise HTTPException(status_code=409, detail="A request for this address is already awaiting approval.")
        if existing.status == "REJECTED":
            raise HTTPException(status_code=403, detail="This address was declined. Contact the administrator.")
        raise HTTPException(status_code=409, detail="An account already exists for this address.")

    user = User(
        user_id=uuid.uuid4().hex,
        email=email,
        full_name=(payload.full_name or "").strip() or None,
        password_hash=auth.hash_password(payload.password),
        # Held on a PENDING account, which cannot sign in: it takes effect
        # only if the administrator approves it as asked.
        role=role,
        status="PENDING",
    )
    db.add(user)
    db.commit()
    logger.info(f"auth event=SIGNUP_REQUESTED email={email}")

    # Sent in the background: a slow or broken mail server must not make the
    # signup itself fail, and the request is already safely recorded.
    background.add_task(
        notifier.notify_signup_request,
        auth.BOOTSTRAP_ADMIN, email, user.full_name,
        f"{_public_app_url()}/#approvals",
    )

    return {"status": "PENDING", "email": email,
            "message": "Request sent. You can sign in once an administrator approves it."}


def client_ip(request: Request) -> Optional[str]:
    """The caller's address. The backend listens on 127.0.0.1 only, so the proxy's header is the real one."""
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or request.headers.get("x-real-ip") or (request.client.host if request.client else None)


@router.post("/login")
def login(payload: LoginRequest, response: Response, request: Request, db: Session = Depends(get_db)):
    email = auth.normalise_email(payload.email)
    ip = client_ip(request)
    # Too many wrong passwords lately: refused before the password is even read.
    wait = auth.login_locked(email, ip)
    if wait:
        from types import SimpleNamespace
        from src.services import audit
        audit.write(SimpleNamespace(email=email[:200] or "(blank)", role=None), "POST", "/api/v1/auth/login", 429,
                    {"refused": "too many attempts"})
        raise HTTPException(status_code=429,
                            detail=f"Too many sign-in attempts. Try again in {wait} minute{'s' if wait > 1 else ''}.")
    user = db.query(User).filter(User.email == email).first()

    # One message for "no such account" and "wrong password", so the form
    # cannot be used to find out which addresses exist.
    invalid = HTTPException(status_code=401, detail="Incorrect email or password.")
    refused = None
    if not user or not auth.has_usable_password(user) or not auth.verify_password(payload.password, user.password_hash):
        refused = invalid
    elif user.status == "PENDING":
        refused = HTTPException(status_code=403, detail="Your account is still waiting for approval.")
    elif user.status == "REJECTED":
        refused = HTTPException(status_code=403, detail="This account was declined.")
    elif user.status != "APPROVED":
        refused = HTTPException(status_code=403, detail="This account is not active.")
    # Every sign-in, and every failed one, is in the audit log (services/audit).
    from types import SimpleNamespace
    from src.services import audit
    audit.write(SimpleNamespace(email=email[:200] or "(blank)", role=getattr(user, "role", None)), "POST",
                "/api/v1/auth/login", refused.status_code if refused else 200, None)
    if refused:
        if refused.status_code == 401:
            auth.login_failed(email, ip)
        raise refused
    auth.login_succeeded(email)
    return _after_first_step(user, response, db, "password")


def _after_first_step(user: User, response: Response, db: Session, via: str):
    """
    The password (or Google) is right. With pinTwin off, that is a session. With it
    on, it is only a second-step cookie: the session comes after the PIN.
    """
    if pintwin.enabled():
        ch = pintwin.begin(user)
        response.delete_cookie(auth.COOKIE_NAME, path="/")
        _set_second_step_cookie(response, pintwin.cookie_for(ch, auth.jwt_secret()))
        logger.info(f"auth event=SECOND_STEP email={user.email} mode={ch.mode} via={via}")
        return pintwin.state(ch)
    return _signed_in(user, response, db, via)


def _signed_in(user: User, response: Response, db: Session, via: str, second_step: bool = False):
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    _set_session_cookie(response, auth.issue_token(user, second_step=second_step))
    logger.info(f"auth event=LOGIN email={user.email} role={user.role} via={via}")
    return as_response(user)


def _set_second_step_cookie(response: Response, token: str) -> None:
    response.set_cookie(pintwin.COOKIE_NAME, token, httponly=True,
                        secure=_public_app_url().startswith("https://"), samesite="strict",
                        max_age=pintwin.CHALLENGE_TTL, path="/")


# --------------------------------------------------------------------------
# pinTwin: the second step (15 Dec 2026)
#
# Every pinTwin call is made here, by the server. The browser sends the mobile
# number, the SMS code and the four digits it typed through the key strip; it
# gets back only the strip, the step and a masked number. Bodies are not logged.
# --------------------------------------------------------------------------

class PinTwinMobile(BaseModel):
    mobile: Optional[str] = Field(None, max_length=20)


class PinTwinOtp(BaseModel):
    otp: str = Field(..., max_length=10)


class PinTwinPin(BaseModel):
    # The four digits typed through the key strip: the PIN encoded with that key, never the PIN.
    digits: str = Field(..., max_length=4)


def _challenge(request: Request) -> pintwin.Challenge:
    if not pintwin.enabled():
        raise HTTPException(status_code=404, detail="Not found")
    ch = pintwin.from_cookie(request.cookies.get(pintwin.COOKIE_NAME, ""), auth.jwt_secret())
    if not ch:
        raise HTTPException(status_code=401, detail={"message": "Your sign-in timed out. Please sign in again.",
                                                     "code": "restart"})
    return ch


def _step(ch: pintwin.Challenge, fn, *args):
    with ch.lock:   # one pinTwin call at a time per person: pinTwin locks the number for 5 s
        try:
            return fn(ch, *args)
        except pintwin.StepError as err:
            if err.code == "restart":
                pintwin.end(ch)
            raise HTTPException(status_code=err.status, detail={"message": err.message, "code": err.code})


@router.get("/pintwin/state")
def pintwin_state(request: Request):
    return pintwin.state(_challenge(request))


@router.post("/pintwin/send-otp")
def pintwin_send_otp(payload: PinTwinMobile, request: Request):
    ch = _challenge(request)
    return _step(ch, pintwin.send_otp, payload.mobile)


@router.post("/pintwin/verify-otp")
def pintwin_verify_otp(payload: PinTwinOtp, request: Request):
    ch = _challenge(request)
    return _step(ch, pintwin.verify_otp, payload.otp)


@router.post("/pintwin/key")
def pintwin_key(request: Request):
    """The key strip for the screen in front of the person. Never prefetched by the page."""
    ch = _challenge(request)
    return _step(ch, pintwin.key)


@router.post("/pintwin/forgot")
def pintwin_forgot(request: Request):
    ch = _challenge(request)
    return _step(ch, pintwin.forgot)


@router.post("/pintwin/start-over")
def pintwin_start_over(request: Request):
    ch = _challenge(request)
    return _step(ch, pintwin.start_over)


@router.post("/pintwin/pin")
def pintwin_pin(payload: PinTwinPin, request: Request, response: Response, db: Session = Depends(get_db)):
    """One PIN entry, typed through the key on screen. The last one signs the person in."""
    from types import SimpleNamespace
    from src.services import audit

    ch = _challenge(request)
    user = db.query(User).filter(User.user_id == ch.user_id).first()
    if not user or user.status != "APPROVED":
        pintwin.end(ch)
        raise HTTPException(status_code=403, detail={"message": "This account is not active.", "code": "restart"})
    ip = client_ip(request)
    if ch.mode == "verify":
        wait = auth.login_locked(user.email, ip)
        if wait:
            pintwin.end(ch)
            raise HTTPException(status_code=429, detail={
                "message": f"Too many sign-in attempts. Try again in {wait} minute{'s' if wait > 1 else ''}.",
                "code": "restart"})

    result = _step(ch, pintwin.enter_pin, payload.digits)
    if result is not None and "typed_fingerprint" not in result:
        return result                                    # the next screen of set-up

    if result is None:                                   # a PIN was just set
        user.pintwin_mobile = ch.mobile
        user.pintwin_pin_hash = ch.new_fingerprint
        user.pintwin_set_at = datetime.now(timezone.utc)
        logger.info(f"auth event=PINTWIN_SET email={user.email} mode={ch.mode}")
    else:
        import hmac
        if not (user.pintwin_pin_hash and hmac.compare_digest(result["typed_fingerprint"], user.pintwin_pin_hash)):
            ch.pin_wrong += 1
            auth.login_failed(user.email, ip)
            audit.write(SimpleNamespace(email=user.email, role=user.role), "POST", "/api/v1/auth/pintwin/pin", 401,
                        {"refused": "wrong pinTwin PIN"})
            if ch.pin_wrong >= pintwin.MAX_PIN_WRONG:
                pintwin.end(ch)
                raise HTTPException(status_code=401, detail={
                    "message": "Too many wrong PINs. Please sign in again.", "code": "restart"})
            raise HTTPException(status_code=401, detail={
                "message": "That PIN is not right. Get a new key and try again.", "code": "wrong"})
        auth.login_succeeded(user.email)
    pintwin.end(ch)
    audit.write(SimpleNamespace(email=user.email, role=user.role), "POST", "/api/v1/auth/pintwin/pin", 200, None)
    response.delete_cookie(pintwin.COOKIE_NAME, path="/")
    return _signed_in(user, response, db, "pintwin", second_step=True)


# --------------------------------------------------------------------------
# Google: sign in, or ask for access, with an @eko.co.in Google account
# --------------------------------------------------------------------------

class GoogleRequest(BaseModel):
    # The ID token Google's sign-in button hands the page.
    credential: str = Field(..., max_length=4096)
    # Asked for only when this Google account has no AutoGMap account yet.
    role: Optional[str] = Field(None, max_length=20)


def google_client_id() -> str:
    """The OAuth client of the Google Cloud project, from GOOGLE_CLIENT_ID. Empty: Google sign-in is off."""
    return (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()


def verify_google(credential: str, client_id: str) -> dict:
    """The claims of a Google ID token, checked against Google's keys and our client; ValueError if not sound."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(credential, google_requests.Request(), client_id)


@router.get("/google/config")
def google_config():
    """What the sign-in page needs for Google's button; the client id is public by design."""
    cid = google_client_id()
    return {"enabled": bool(cid), "client_id": cid or None, "domain": auth.ALLOWED_DOMAIN}


@router.post("/google")
def google_sign_in(payload: GoogleRequest, response: Response, request: Request, background: BackgroundTasks,
                   db: Session = Depends(get_db)):
    """
    Signs in with Google, or asks for access with it. Google proves the person
    owns the address, so no password is needed; it does not decide who gets in.
    An address with no account becomes a request, PENDING like any signup,
    until the admin approves it.
    """
    from types import SimpleNamespace
    from src.services import audit

    cid = google_client_id()
    if not cid:
        raise HTTPException(status_code=400, detail="Google sign-in is not set up on this server.")
    try:
        claims = verify_google(payload.credential, cid)
    except Exception:
        raise HTTPException(status_code=401, detail="Google could not confirm this sign-in. Please try again.")
    email = auth.normalise_email(claims.get("email") or "")
    if not claims.get("email_verified") or not auth.email_is_allowed(email):
        raise HTTPException(status_code=403, detail=f"Use your @{auth.ALLOWED_DOMAIN} Google account.")

    user = db.query(User).filter(User.email == email).first()
    if user is None:
        role = (payload.role or "member").strip().lower()
        if role not in auth.GRANTABLE_ROLES:
            raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(auth.GRANTABLE_ROLES)}.")
        user = User(user_id=uuid.uuid4().hex, email=email,
                    full_name=(claims.get("name") or "").strip()[:200] or None,
                    # No password: this account signs in with Google ("!" is never a match).
                    password_hash="!", role=role, status="PENDING")
        db.add(user)
        db.commit()
        logger.info(f"auth event=SIGNUP_REQUESTED email={email} via=google")
        background.add_task(notifier.notify_signup_request, auth.BOOTSTRAP_ADMIN, email, user.full_name,
                            f"{_public_app_url()}/#approvals")
        response.status_code = 201
        return {"status": "PENDING", "email": email,
                "message": "Request sent. You can sign in with Google once an administrator approves it."}

    refused = None
    if user.status == "PENDING":
        refused = HTTPException(status_code=403, detail="Your account is still waiting for approval.")
    elif user.status == "REJECTED":
        refused = HTTPException(status_code=403, detail="This account was declined.")
    elif user.status != "APPROVED":
        refused = HTTPException(status_code=403, detail="This account is not active.")
    audit.write(SimpleNamespace(email=email, role=user.role), "POST", "/api/v1/auth/google",
                refused.status_code if refused else 200, None)
    if refused:
        raise refused
    if not user.full_name and claims.get("name"):
        user.full_name = claims["name"].strip()[:200]
    db.commit()
    return _after_first_step(user, response, db, "google")


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, db: Session = Depends(get_db)):
    """
    Emails a six-digit code for the account to the administrator.

    Not to the person asking: the administrator decides whether the request
    is genuine and passes the code on. The answer is the same whether or not
    the address has an account, so this cannot be used to find out which do.
    """
    if not notifier.smtp_configured():
        # True for every address alike, so it gives nothing away.
        raise HTTPException(
            status_code=503,
            detail="Password reset by email is not set up on this server. Ask the administrator.",
        )

    email = auth.normalise_email(payload.email)
    user = db.query(User).filter(User.email == email).first()
    if auth.may_reset_password(user):
        code = auth.start_password_reset(db, user)
        if code:
            sent = notifier.send_reset_code(auth.BOOTSTRAP_ADMIN, email, code,
                                            auth.RESET_CODE_TTL_MINUTES)
            logger.info(f"auth event=RESET_CODE_SENT email={email} delivered={sent}")
        else:
            logger.info(f"auth event=RESET_CODE_THROTTLED email={email}")

    return {
        "status": "sent",
        "message": f"If {email} has an account, a 6-digit code has been emailed to the "
                   f"administrator ({auth.BOOTSTRAP_ADMIN}). Ask them for it; it works for "
                   f"{auth.RESET_CODE_TTL_MINUTES} minutes.",
    }


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, response: Response, db: Session = Depends(get_db)):
    """Sets a new password for whoever holds the code that was emailed."""
    problem = auth.password_problem(payload.new_password)
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    email = auth.normalise_email(payload.email)
    user = db.query(User).filter(User.email == email).first()
    if not auth.finish_password_reset(db, user, payload.code, payload.new_password):
        raise HTTPException(
            status_code=400,
            detail="That code is incorrect or has expired. Ask for a new one and try again.",
        )
    logger.info(f"auth event=PASSWORD_RESET email={email}")
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"status": "changed", "message": "Password changed. Sign in with the new one."}


@router.post("/change-password")
def change_password(payload: ChangePasswordRequest, response: Response, db: Session = Depends(get_db)):
    """
    Changes a password for whoever can give the current one.

    The current password is the proof of ownership, so this works signed in
    or not, and for every role. It is no help with a forgotten password:
    nothing here can be done without the old one.
    """
    email = auth.normalise_email(payload.email)
    user = db.query(User).filter(User.email == email).first()

    # The same answer for an unknown address and a wrong password, as on
    # sign-in, so this cannot be used to find out which addresses exist.
    invalid = HTTPException(status_code=401, detail="Incorrect email or current password.")
    if not user or not auth.has_usable_password(user):
        raise invalid
    if not auth.verify_password(payload.current_password, user.password_hash):
        raise invalid

    problem = auth.password_problem(payload.new_password)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="The new password must be different from the current one.")

    user.password_hash = auth.hash_password(payload.new_password)
    user.password_changed_at = datetime.now(timezone.utc)
    db.commit()
    logger.info(f"auth event=PASSWORD_CHANGED email={email}")

    # Every session issued before now has just stopped working, this
    # browser's included, so its cookie is cleared rather than left to fail.
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"status": "changed", "message": "Password changed. Sign in with the new one."}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    response.delete_cookie(pintwin.COOKIE_NAME, path="/")
    return {"status": "signed out"}


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(current_user)):
    return as_response(user)


@router.get("/users", response_model=List[UserResponse])
def list_users(status: Optional[str] = None, _: User = Depends(current_admin),
               db: Session = Depends(get_db)):
    query = db.query(User)
    if status:
        query = query.filter(User.status == status.upper())
    return query.order_by(User.created_at.desc()).all()


@router.post("/users/{user_id}/approve", response_model=UserResponse)
def approve_user(user_id: str, background: BackgroundTasks, payload: ApproveRequest = None,
                 admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    """
    Lets someone in, as a member or a manager. Called again on an account
    that is already approved, it changes the role.
    """
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such user")

    role = ((payload.role if payload else None) or "").strip().lower() or None
    if role is not None:
        if role not in auth.ADMIN_SET_ROLES:
            raise HTTPException(
                status_code=400,
                detail=f"Role must be one of: {', '.join(auth.ADMIN_SET_ROLES)}.",
            )
        if user.role == "admin":
            raise HTTPException(status_code=400, detail="The administrator's role cannot be changed.")
        user.role = role

    already = user.status == "APPROVED"
    user.status = "APPROVED"
    user.decided_by = admin.email
    user.decided_at = datetime.now(timezone.utc)
    user.rejection_reason = None
    db.commit()
    db.refresh(user)
    logger.info(f"auth event=USER_APPROVED email={user.email} role={user.role} by={admin.email}")

    # Someone already let in is not told again when only their role changes.
    if not already:
        background.add_task(notifier.notify_decision, user.email, True, _public_app_url())
    return user


@router.post("/users/{user_id}/revoke", response_model=UserResponse)
def revoke_user(user_id: str, admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    """
    Takes access away from someone who had it. Their next request is
    refused, since every request looks the account up afresh; approving
    them again restores it.
    """
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such user")
    if user.user_id == admin.user_id or user.role == "admin":
        raise HTTPException(status_code=400, detail="The administrator's access cannot be removed.")

    user.status = "DISABLED"
    user.decided_by = admin.email
    user.decided_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    logger.info(f"auth event=USER_REVOKED email={user.email} by={admin.email}")
    return user


@router.post("/users/{user_id}/reject", response_model=UserResponse)
def reject_user(user_id: str, payload: RejectRequest, background: BackgroundTasks,
                admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such user")
    if user.user_id == admin.user_id:
        raise HTTPException(status_code=400, detail="You cannot decline your own account.")

    user.status = "REJECTED"
    user.decided_by = admin.email
    user.decided_at = datetime.now(timezone.utc)
    user.rejection_reason = (payload.reason or "").strip() or None
    db.commit()
    db.refresh(user)
    logger.info(f"auth event=USER_REJECTED email={user.email} by={admin.email}")

    background.add_task(notifier.notify_decision, user.email, False,
                        _public_app_url(), user.rejection_reason)
    return user


TAB_KEYS = {"dashboard", "businesses", "partners", "jobs", "config", "whatsapp-campaign", "whatsapp-templates",
            "whatsapp-studio", "whatsapp-history", "whatsapp-insights", "whatsapp-inbox", "applications",
            "dispositions", "agent-quality", "dc-data"}


class TabsRequest(BaseModel):
    # None or [] gives the account every tab its role allows.
    tabs: Optional[List[str]] = None


INBOX_SCOPES = {"autogmap", "not_autogmap"}


class InboxScopeRequest(BaseModel):
    # None shows every chat; "autogmap" only those a campaign reached; "not_autogmap" every other.
    scope: Optional[str] = None


@router.put("/users/{user_id}/inbox-scope", response_model=UserResponse)
def set_inbox_scope(user_id: str, payload: InboxScopeRequest, db: Session = Depends(get_db),
                    admin: User = Depends(current_admin)):
    """Which chats an account's Inbox shows (admin only); enforced on the server."""
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such account")
    if payload.scope and payload.scope not in INBOX_SCOPES:
        raise HTTPException(status_code=400, detail="Unknown inbox scope")
    user.inbox_scope = payload.scope or None
    db.commit()
    db.refresh(user)
    return user


@router.put("/users/{user_id}/tabs", response_model=UserResponse)
def set_user_tabs(user_id: str, payload: TabsRequest, db: Session = Depends(get_db),
                  admin: User = Depends(current_admin)):
    """Limit an account to some tabs (admin only)."""
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such account")
    unknown = sorted(set(payload.tabs or []) - TAB_KEYS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown tabs: {', '.join(unknown)}")
    user.allowed_tabs = list(dict.fromkeys(payload.tabs)) if payload.tabs else None
    db.commit()
    db.refresh(user)
    return user


class CreateUserRequest(BaseModel):
    email: str = Field(..., max_length=200)
    full_name: Optional[str] = Field(None, max_length=200)
    role: str = Field("member", max_length=20)
    # A starting password, if the admin gives one; they pass it on and the person
    # changes it (Change password). Left out, the account has none: the person signs in
    # with Google, or asks for a reset code from the sign-in page.
    password: Optional[str] = Field(None, max_length=200)
    tabs: Optional[List[str]] = None
    inbox_scope: Optional[str] = None


@router.post("/users/{user_id}/pintwin-reset", response_model=UserResponse)
def reset_pintwin(user_id: str, admin: User = Depends(current_admin), db: Session = Depends(get_db)):
    """
    Clears someone's pinTwin set-up, for a lost or changed phone: their next sign-in
    asks for a mobile number and a PIN again. Their open sessions stay as they are.
    """
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="No such user")
    user.pintwin_mobile = None
    user.pintwin_pin_hash = None
    user.pintwin_set_at = None
    db.commit()
    logger.info(f"auth event=PINTWIN_RESET email={user.email} by={admin.email}")
    return as_response(user)


@router.post("/users", response_model=UserResponse, status_code=201)
def create_user(payload: CreateUserRequest, background: BackgroundTasks, db: Session = Depends(get_db),
                admin: User = Depends(current_admin)):
    """
    Creates an account the admin lets in at once, from Access Requests (23 Nov 2026), for
    someone who has not asked through the sign-in page. Same rules as a request: an
    @eko.co.in address, a role that can be granted (never admin), and a sound password if one
    is given. The person is emailed that they have access; the password never is.
    """
    email = auth.normalise_email(payload.email)
    if not auth.email_is_allowed(email):
        raise HTTPException(status_code=400, detail=f"Only @{auth.ALLOWED_DOMAIN} addresses can have an account.")
    role = (payload.role or "member").strip().lower()
    if role not in auth.ADMIN_SET_ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of: {', '.join(auth.ADMIN_SET_ROLES)}.")
    password = payload.password or None
    if password:
        problem = auth.password_problem(password)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
    unknown = sorted(set(payload.tabs or []) - TAB_KEYS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown tabs: {', '.join(unknown)}")
    if payload.inbox_scope and payload.inbox_scope not in INBOX_SCOPES:
        raise HTTPException(status_code=400, detail="Unknown inbox scope")
    existing = db.query(User).filter(User.email == email).first()
    if existing:
        hint = {"PENDING": " It is waiting in the requests above: approve it there.",
                "REJECTED": " It was declined earlier: approve it from the list to let them in."}.get(existing.status, "")
        raise HTTPException(status_code=409, detail="An account already exists for this address." + hint)

    now = datetime.now(timezone.utc)
    user = User(
        user_id=uuid.uuid4().hex, email=email, full_name=(payload.full_name or "").strip() or None,
        # No password: "!" never matches, so the person signs in with Google or a reset code.
        password_hash=auth.hash_password(password) if password else "!",
        password_changed_at=now if password else None,
        role=role, status="APPROVED", decided_by=admin.email, decided_at=now,
        allowed_tabs=list(dict.fromkeys(payload.tabs)) if payload.tabs else None,
        inbox_scope=payload.inbox_scope or None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info(f"auth event=USER_CREATED email={email} role={role} by={admin.email} password={'set' if password else 'none'}")
    background.add_task(notifier.notify_account_created, email, _public_app_url(), bool(password),
                        bool(google_client_id()))
    return user

