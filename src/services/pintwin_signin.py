"""
pinTwin as DISHA's second sign-in step (15 Dec 2026).

After the password (or Google) is accepted, no session is issued yet. The
browser gets a short-lived "second step" cookie instead, and must finish one of:

  setup   first time: mobile number -> SMS code -> PIN typed through key 1 ->
          the same PIN through key 2 -> pinTwin's setpin -> PIN set
  verify  every later sign-in: a one-time key strip, the PIN typed through it
  reset   Forgot PIN: SMS code to the saved number -> a new booklet -> as setup

pinTwin has no "check this PIN" call, so DISHA checks it itself against a
fingerprint: HMAC-SHA256 under a server secret (PINTWIN_PIN_SECRET), of the
user id and the PIN. The PIN itself is never stored, logged or sent back to the
browser. Keys and the first PIN entry live in this process's memory only
(the API runs one worker), for the life of one challenge, and are dropped
when it ends.

Off unless PINTWIN_ENABLED is set, so the code can be deployed before the
team has checked that pinTwin's SMS reaches their phones.
"""
import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

import jwt

from src.services import pintwin_client as pt

logger = logging.getLogger(__name__)

COOKIE_NAME = "autogmap_2step"
CHALLENGE_TTL = 15 * 60      # seconds to finish the second step
KEY_TTL = 180                # a key is dead after 3 minutes (guide 6.1)
OTP_RESEND_GAP = 30
MAX_OTP_SENDS = 3
MAX_OTP_WRONG = 5
MAX_PIN_WRONG = 5
MAX_MISMATCH = 3
MAX_ASSIGNS = 3              # each assign uses one booklet from pinTwin's stock
MAX_KEY_FETCHES = 10

GENERIC = "Something went wrong. Please try again in a moment."
RESTART = "We could not finish setting up. Please start again."


def enabled() -> bool:
    return (os.environ.get("PINTWIN_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def skip_sms() -> bool:
    """
    PINTWIN_SKIP_SMS (15 Dec 2026): no SMS service yet. pinTwin still returns the code in
    its reply (guide 3), so the server verifies the number with it at once and the person
    goes from the mobile number straight to the PIN. The code never reaches the page.
    Nothing then proves the person holds that phone: for testing only, off once SMS works.
    """
    return (os.environ.get("PINTWIN_SKIP_SMS") or "").strip().lower() in ("1", "true", "yes", "on")


class StepError(Exception):
    """A refusal the page shows as it is. `code` tells the page what to do next."""

    def __init__(self, message: str, code: str = "error", status: int = 400):
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


# --------------------------------------------------------------------------
# The PIN fingerprint
# --------------------------------------------------------------------------

SECRET_FILE = os.environ.get("PINTWIN_SECRET_FILE", os.path.join("data", ".pintwin_pin_secret"))
_file_secret: Optional[str] = None


def _pin_secret() -> bytes:
    """PINTWIN_PIN_SECRET, or a random key made once in data/ (owner-readable only)."""
    global _file_secret
    env = (os.environ.get("PINTWIN_PIN_SECRET") or "").strip()
    if len(env) >= 32:
        return env.encode()
    if not _file_secret:
        try:
            with open(SECRET_FILE, encoding="utf-8") as fh:
                _file_secret = fh.read().strip()
        except OSError:
            _file_secret = None
        if not _file_secret or len(_file_secret) < 32:
            os.makedirs(os.path.dirname(SECRET_FILE) or ".", exist_ok=True)
            _file_secret = secrets.token_hex(32)
            fd = os.open(SECRET_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(_file_secret)
            logger.warning(f"pintwin event=PIN_SECRET_CREATED in {SECRET_FILE}: keep it, or every PIN must be set again")
    return _file_secret.encode()


def fingerprint(user_id: str, pin: str) -> str:
    return hmac.new(_pin_secret(), f"{user_id}:{pin}".encode(), hashlib.sha256).hexdigest()


def weak_pin(pin: str) -> bool:
    """
    pinTwin does not block weak PINs (gotcha 9), so DISHA does: one digit repeated,
    a straight run up or down, a repeated pair (1212), or a year from 1950 to 2029.
    """
    if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210" or pin[:2] == pin[2:]:
        return True
    return 1950 <= int(pin) <= 2029


def mask(mobile: Optional[str]) -> Optional[str]:
    return f"+91 ••••• •{mobile[-4:]}" if mobile else None


# --------------------------------------------------------------------------
# Challenges: one per half-signed-in browser
# --------------------------------------------------------------------------

@dataclass
class Key:
    value: str
    key_id: int
    at: float

    def fresh(self) -> bool:
        return time.monotonic() - self.at < KEY_TTL

    def left(self) -> int:
        return max(0, int(KEY_TTL - (time.monotonic() - self.at)))


@dataclass
class Challenge:
    id: str
    user_id: str
    mode: str                         # setup | verify | reset
    mobile: Optional[str] = None      # setup: once given; verify/reset: the saved one
    created: float = field(default_factory=time.monotonic)
    step: str = "mobile"              # mobile | otp | pin1 | pin2 | enter
    path: Optional[str] = None        # new (fresh booklet, setpin) | registered (booklet already there)
    otp_sends: int = 0
    otp_sent_at: float = 0.0
    otp_wrong: int = 0
    assigns: int = 0
    key_fetches: int = 0
    pin_wrong: int = 0
    mismatches: int = 0
    key1: Optional[Key] = None
    key2: Optional[Key] = None
    one_time: Optional[Key] = None
    pin1: Optional[str] = None        # the first entry, encoded under key1; memory only
    new_fingerprint: Optional[str] = None   # set when a PIN was just set; read once by the router
    lock: threading.Lock = field(default_factory=threading.Lock)

    def expired(self) -> bool:
        return time.monotonic() - self.created > CHALLENGE_TTL

    def wipe(self) -> None:
        self.key1 = self.key2 = self.one_time = None
        self.pin1 = None


_challenges: dict[str, Challenge] = {}
_guard = threading.Lock()


def _sweep() -> None:
    for cid in [c for c, ch in _challenges.items() if ch.expired()]:
        _challenges.pop(cid).wipe()


def begin(user) -> Challenge:
    """A new challenge for a user whose password (or Google) was just accepted."""
    ready = bool(user.pintwin_mobile and user.pintwin_pin_hash)
    ch = Challenge(id=secrets.token_urlsafe(18), user_id=user.user_id,
                   mode="verify" if ready else "setup",
                   mobile=user.pintwin_mobile if ready else None,
                   step="enter" if ready else "mobile")
    with _guard:
        _sweep()
        # One challenge per person at a time: a new sign-in replaces the old one.
        for cid in [c for c, old in _challenges.items() if old.user_id == user.user_id]:
            _challenges.pop(cid).wipe()
        _challenges[ch.id] = ch
    return ch


def end(ch: Challenge) -> None:
    with _guard:
        _challenges.pop(ch.id, None)
    ch.wipe()


def _cookie_key(jwt_secret: str) -> str:
    # Not the session key: a second-step cookie must never pass for a session.
    return hmac.new(jwt_secret.encode(), b"pintwin-second-step", hashlib.sha256).hexdigest()


def cookie_for(ch: Challenge, jwt_secret: str) -> str:
    now = int(time.time())
    return jwt.encode({"sub": ch.user_id, "cid": ch.id, "iat": now, "exp": now + CHALLENGE_TTL},
                      _cookie_key(jwt_secret), algorithm="HS256")


def from_cookie(token: str, jwt_secret: str) -> Optional[Challenge]:
    try:
        claims = jwt.decode(token or "", _cookie_key(jwt_secret), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    with _guard:
        ch = _challenges.get(claims.get("cid") or "")
    if not ch or ch.user_id != claims.get("sub") or ch.expired():
        return None
    return ch


def state(ch: Challenge) -> dict:
    """What the page may know: the mode, the step, the masked number. Never a key id, never the number."""
    return {"two_step": ch.mode, "step": ch.step, "mobile_hint": mask(ch.mobile) if ch.step != "mobile" else None}


# --------------------------------------------------------------------------
# The steps
# --------------------------------------------------------------------------

def _call(fn, *args):
    try:
        return fn(*args)
    except pt.PinTwinError:
        raise StepError(GENERIC, "error", 502)


def send_otp(ch: Challenge, mobile: Optional[str]) -> dict:
    if ch.mode == "verify":
        raise StepError(GENERIC)
    if ch.mode == "setup" and ch.step in ("mobile", "otp"):
        number = "".join(c for c in (mobile or "") if c.isdigit())
        if number.startswith("91") and len(number) == 12:
            number = number[2:]
        if not pt.valid_mobile(number):
            raise StepError("Enter a 10-digit mobile number.", "mobile")
        if ch.mobile and number != ch.mobile:
            ch.otp_wrong = 0
        ch.mobile = number
    elif ch.step not in ("otp",):
        raise StepError(GENERIC)
    if ch.otp_sends >= MAX_OTP_SENDS:
        raise StepError("Too many codes sent. Please sign in again later.", "restart", 429)
    wait = OTP_RESEND_GAP - (time.monotonic() - ch.otp_sent_at)
    if ch.otp_sends and wait > 0:
        raise StepError(f"Please wait {int(wait) + 1} seconds before asking for another code.", "wait", 429)
    if skip_sms():
        code = _call(pt.send_otp_keep_code, ch.mobile)
        if not code:
            raise StepError(GENERIC, "error", 502)
        ch.otp_sends += 1
        ch.otp_sent_at = time.monotonic()
        ch.step = "otp"
        logger.warning("pintwin event=SMS_SKIPPED: the number was verified with pinTwin's own reply (PINTWIN_SKIP_SMS)")
        return verify_otp(ch, code)
    if not _call(pt.send_otp, ch.mobile):
        raise StepError(GENERIC, "error", 502)
    ch.otp_sends += 1
    ch.otp_sent_at = time.monotonic()
    ch.step = "otp"
    return state(ch)


def _start_booklet(ch: Challenge) -> None:
    """A new booklet, so keys 1 and 2 can carry setpin. Counted: pinTwin's stock is limited."""
    if ch.assigns >= MAX_ASSIGNS:
        raise StepError(RESTART, "restart")
    ch.assigns += 1
    if not _call(pt.assign_new_booklet, ch.mobile):
        raise StepError(RESTART, "restart", 502)
    ch.path = "new"
    ch.key1 = ch.key2 = None
    ch.pin1 = None
    ch.step = "pin1"


def verify_otp(ch: Challenge, otp: str) -> dict:
    if ch.step != "otp":
        raise StepError(GENERIC)
    if ch.otp_wrong >= MAX_OTP_WRONG:
        raise StepError("Too many wrong codes. Please sign in again.", "restart", 429)
    otp = (otp or "").strip()
    result = _call(pt.verify_otp, ch.mobile, otp)
    if result == "wrong":
        ch.otp_wrong += 1
        raise StepError("That code is not right. Please try again.", "otp")
    if result == "none_sent":
        raise StepError("Please tap Resend code to get a new code.", "otp")
    if result != "ok":
        raise StepError(GENERIC, "error", 502)
    if ch.mode == "setup" and _call(pt.has_booklet, ch.mobile):
        # Already registered with pinTwin: no new booklet (its stock is limited, and a new one
        # would change the PIN their pinTwin app knows). They type their PIN through two
        # one-time keys instead, and DISHA keeps its fingerprint.
        ch.path = "registered"
        ch.step = "pin1"
    else:
        _start_booklet(ch)   # first registration, or Forgot PIN (guide 15.3)
    return state(ch)


def _fetch(ch: Challenge) -> Key:
    if ch.key_fetches >= MAX_KEY_FETCHES:
        raise StepError("Too many keys asked for. Please sign in again.", "restart", 429)
    ch.key_fetches += 1
    value, key_id = _call(pt.next_key, ch.mobile)
    return Key(value, key_id, time.monotonic())


def key(ch: Challenge) -> dict:
    """The key strip for the current screen. Asked again while fresh, the same key comes back."""
    if ch.step == "enter":
        if not (ch.one_time and ch.one_time.fresh()):
            ch.one_time = _fetch(ch)
        k = ch.one_time
    elif ch.step == "pin1":
        if not (ch.key1 and ch.key1.fresh()):
            if ch.key1 and ch.path == "new":
                _start_booklet(ch)            # set-up keys ran out: a new booklet, not old keys
            k = _fetch(ch)
            if ch.path == "new" and k.key_id != 1:
                _start_booklet(ch)            # the key fault after an assign (guide 5): once more
                k = _fetch(ch)
                if k.key_id != 1:
                    raise StepError(RESTART, "restart")
            ch.key1 = k
        k = ch.key1
    elif ch.step == "pin2":
        if not (ch.key2 and ch.key2.fresh()):
            if ch.key2 and ch.path == "new":
                _start_booklet(ch)
                raise StepError("Your keys ran out of time. Please type your PIN again.", "pin1")
            k = _fetch(ch)
            if ch.path == "new" and k.key_id != 2:
                # Not keys 1 and 2 of one booklet (the guide's key fault): setpin would fail.
                # A new booklet, and the PIN again from the first screen.
                _start_booklet(ch)
                raise StepError("We could not finish setting up. Please type your PIN again.", "pin1")
            ch.key2 = k
        k = ch.key2
    else:
        raise StepError(GENERIC)
    return {**state(ch), "strip": k.value, "expires_in": k.left()}


def _typed(digits: str) -> str:
    digits = (digits or "").strip()
    if len(digits) != 4 or not digits.isdigit():
        raise StepError("Type all 4 digits.", "pin")
    return digits


def enter_pin(ch: Challenge, digits: str) -> Optional[dict]:
    """
    One PIN entry, typed through the key on screen. Returns the next state, or
    None when a PIN was set (new_fingerprint holds it). At sign-in it returns the
    fingerprint of what was typed, for the router to compare with the saved one.
    """
    digits = _typed(digits)
    if ch.step == "pin1":
        if not (ch.key1 and ch.key1.fresh()):
            raise StepError("Your key ran out of time. Get a new one and type your PIN again.", "expired")
        if weak_pin(pt.decode(digits, ch.key1.value)):
            raise StepError("Please choose a PIN that is harder to guess.", "pin")
        ch.pin1 = digits
        ch.step = "pin2"
        return state(ch)
    if ch.step == "pin2":
        if not (ch.key2 and ch.key2.fresh() and ch.key1 and ch.pin1):
            raise StepError("Your key ran out of time. Please type your PIN again.", "expired")
        pin = pt.decode(ch.pin1, ch.key1.value)
        # DISHA holds both keys, so it sees a mismatch itself and never sends a doomed
        # setpin: the dev server answers one with "Failed! Exception", not the guide's type 19.
        same = pin == pt.decode(digits, ch.key2.value)
        if same and ch.path == "new":
            result = _call(pt.set_pin, ch.mobile, ch.pin1, digits)
            if result == "mismatch":
                same = False
            elif result != "set":
                raise StepError(GENERIC, "error", 502)
        if not same:
            ch.mismatches += 1
            if ch.mismatches >= MAX_MISMATCH:
                raise StepError("The PINs did not match again. Please sign in and start over.", "restart")
            raise StepError("The two PINs did not match. Please try again.", "mismatch")
        ch.new_fingerprint = fingerprint(ch.user_id, pin)
        ch.wipe()
        return None
    if ch.step == "enter":
        if not (ch.one_time and ch.one_time.fresh()):
            raise StepError("Your key ran out of time. Get a new key.", "expired")
        typed = pt.decode(digits, ch.one_time.value)
        ch.one_time = None                    # single use, right or wrong
        return {"typed_fingerprint": fingerprint(ch.user_id, typed)}
    raise StepError(GENERIC)


def forgot(ch: Challenge) -> dict:
    """Forgot PIN, from the verify screen: an SMS code to the saved number, then a fresh set-up."""
    if ch.mode != "verify" or not ch.mobile:
        raise StepError(GENERIC)
    ch.mode = "reset"
    ch.step = "otp"
    ch.one_time = None
    return send_otp(ch, None)


def start_over(ch: Challenge) -> dict:
    """After a mismatch: type the PIN afresh. A fresh-booklet set-up needs a new booklet for that."""
    if ch.step not in ("pin1", "pin2") or not ch.path:
        raise StepError(GENERIC)
    if ch.path == "new":
        _start_booklet(ch)
    else:
        ch.key1 = ch.key2 = None
        ch.pin1 = None
        ch.step = "pin1"
    return state(ch)
