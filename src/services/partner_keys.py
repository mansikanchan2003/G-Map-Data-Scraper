"""
Outside systems' keys for DISHA's partner API (/api/partner/v1/), shared by every partner route.

Each outside system ("caller") has its own key in its own environment variable, so one can be
changed or revoked without touching the others, and a key opens only its own caller's routes.
No key set (or one shorter than MIN_KEY_LENGTH) = that caller's routes answer 404, as if absent.
Keys are compared in constant time. Every call, refused ones too, is written to the audit log as
"partner:<caller>" (never the message text, a name or a number). Calls are rate-limited per caller
(per app process), so a runaway loop on the other side cannot flood the Inbox or the database.

Document links are signed for one caller and one document, and end when the caller's key changes.

  esaf         Shiwangi's Onboarding Agent (22 Dec 2026): the ESAF leads.
  acquisition  The Acquisition page (22 Dec 2026): every lead.
  googleads    Pranjal's Google Ads dashboard (30 Dec 2026): the Inbox, replies while the 24-hour
               window is open, and the Kiosk website's Google Ads applications with comments.
"""
import hashlib
import hmac
import os
import threading
import time
from collections import deque
from types import SimpleNamespace
from typing import Deque, Dict, Optional, Tuple

# caller -> (environment variable with its key, who it is, as shown in DISHA: in the Inbox beside
# a reply it sent, and as the author of its comments).
CALLERS = {
    "esaf": ("PARTNER_ESAF_API_KEY", "Shiwangi's Onboarding Agent"),
    "acquisition": ("PARTNER_ACQUISITION_API_KEY", "Acquisition page"),
    "googleads": ("PARTNER_GOOGLEADS_API_KEY", "Pranjal (API)"),
}
MIN_KEY_LENGTH = 32


def label(caller: str) -> str:
    return CALLERS[caller][1]


def _expected(caller: str) -> str:
    return (os.environ.get(CALLERS[caller][0]) or "").strip()


def configured(caller: str) -> bool:
    return len(_expected(caller)) >= MIN_KEY_LENGTH


def key_ok(caller: str, authorization: Optional[str]) -> bool:
    """True for "Authorization: Bearer <this caller's key>", compared in constant time."""
    if not configured(caller):
        return False
    raw = (authorization or "").strip()
    if not raw.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(_expected(caller), raw[7:].strip())


def _secret(caller: str) -> bytes:
    # Bound to the caller's own key: changing that key also ends every link it was given.
    from src.services import auth_service
    return hashlib.sha256(f"partner-docs|{caller}|{_expected(caller)}|{auth_service.jwt_secret()}".encode()).digest()


def sign(caller: str, document_id: str, expires: int) -> str:
    return hmac.new(_secret(caller), f"{caller}:{document_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def link_ok(caller: str, document_id: str, expires: int, sig: str, now: Optional[float] = None) -> bool:
    if caller not in CALLERS or not configured(caller):
        return False
    if expires < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(sign(caller, document_id, expires), sig or "")


def audit(caller: str, method: str, path: str, status: int, detail: Optional[dict]) -> None:
    from src.services import audit as audit_log
    audit_log.write(SimpleNamespace(email=f"partner:{caller}", role=None), method, path, status, detail)


# ---- Rate limits: (caller, bucket) -> the times of its recent calls, per app process ----------
_LOCK = threading.Lock()
_CALLS: Dict[Tuple[str, str], Deque[float]] = {}


def allow(caller: str, bucket: str, limit: int, per_seconds: int = 60, now: Optional[float] = None) -> Optional[int]:
    """None when the call may go ahead (and counts it); else the seconds to wait."""
    t = now if now is not None else time.monotonic()
    with _LOCK:
        q = _CALLS.setdefault((caller, bucket), deque())
        while q and q[0] <= t - per_seconds:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(q[0] + per_seconds - t) + 1)
        q.append(t)
        return None


def reset_limits() -> None:
    with _LOCK:
        _CALLS.clear()


def authorize(caller: str, request, method: str, path: str, bucket: str = "read", limit: int = 120) -> None:
    """
    Lets the call through, or raises the HTTPException a refused one gets (written to the audit
    log first): 404 with no key set, 401 for a missing or wrong key, 429 over the rate limit.
    """
    from fastapi import HTTPException
    if not configured(caller):
        audit(caller, method, path, 404, {"refused": "no key set on the server"})
        raise HTTPException(status_code=404, detail="Not found")
    if not key_ok(caller, request.headers.get("authorization")):
        audit(caller, method, path, 401, {"refused": "missing or wrong key"})
        raise HTTPException(status_code=401, detail="A valid key is required (Authorization: Bearer <key>)")
    wait = allow(caller, bucket, limit)
    if wait is not None:
        audit(caller, method, path, 429, {"refused": "rate limit", "bucket": bucket})
        raise HTTPException(status_code=429, detail=f"Too many requests. Try again in {wait} seconds.",
                            headers={"Retry-After": str(wait)})
