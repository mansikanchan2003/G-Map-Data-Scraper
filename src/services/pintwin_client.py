"""
The pinTwin registration API (legacy mode), called by the backend only.

The browser never talks to pinTwin: it holds neither the server address nor
org_id, and it never sees the OTP pinTwin puts in its reply. Every function
here returns only what the sign-in step needs.

Rules from the integration guide (pinTwin-Registration-API-Integration-Guide):
- Calls 1, 2, 4, 5 are form-encoded with org_id=1; call 3 (assigndigitalbooklet) is JSON.
- HTTP 200 does not mean success. A form call succeeded only when response_type_id is
  the one expected AND response_status_id is not 1 ("Failed! Exception" reuses type 2).
- Never log the PIN, pin1/pin2, the OTP, id_token or a key: the log gets the call's
  name and the type number, nothing else.
"""
import logging
import os
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://dev.simplibank.eko.in:25008/pintwin/v1"
ORG_ID = "1"
TIMEOUT = 15


class PinTwinError(Exception):
    """pinTwin could not be reached, or answered with something we cannot use."""


@dataclass
class Reply:
    """A form call's answer, minus everything secret the caller did not ask for."""
    type_id: Optional[int]
    failed: bool          # response_status_id == 1
    data: dict

    def ok(self, *types: int) -> bool:
        return self.type_id in types and not self.failed


def base_url() -> str:
    return (os.environ.get("PINTWIN_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _form(method: str, name: str, path: str, form: dict) -> Reply:
    try:
        r = requests.request(method, base_url() + path, data={"org_id": ORG_ID, **form},
                             headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        logger.warning(f"pintwin call={name} network_error={type(exc).__name__}")
        raise PinTwinError("pinTwin could not be reached") from None
    if r.status_code != 200:
        logger.warning(f"pintwin call={name} http={r.status_code}")
        raise PinTwinError(f"pinTwin answered HTTP {r.status_code}")
    try:
        body = r.json()
    except ValueError:
        logger.warning(f"pintwin call={name} not_json")
        raise PinTwinError("pinTwin answered something that is not JSON") from None
    type_id = body.get("response_type_id")
    try:
        type_id = int(type_id) if type_id is not None else None
    except (TypeError, ValueError):
        type_id = None
    failed = str(body.get("response_status_id")) == "1"
    # pinTwin's message is fixed text ("Failed! Exception", "Sucess!"), never a secret: kept for diagnosis.
    message = str(body.get("message") or "")[:80]
    logger.info(f"pintwin call={name} type={type_id} status={1 if failed else 0} message={message!r}")
    return Reply(type_id, failed, body.get("data") or {})


def valid_mobile(number: str) -> bool:
    return isinstance(number, str) and len(number) == 10 and number.isdigit()


def send_otp(number: str) -> bool:
    """Call 1. True when the SMS is queued. pinTwin's reply also carries the OTP: it is dropped here."""
    reply = _form("POST", "verification", "/customers/verification",
                  {"id": f"mobile_number:{number}", "customer_id": number, "is_server_initiated": "true"})
    return reply.ok(1)


def send_otp_keep_code(number: str) -> Optional[str]:
    """
    Call 1, keeping the code pinTwin puts in its reply, for PINTWIN_SKIP_SMS only (no SMS
    service yet, guide sections 3 and 8). The code stays on the server: the caller verifies
    it at once and drops it. None when the call failed.
    """
    reply = _form("POST", "verification", "/customers/verification",
                  {"id": f"mobile_number:{number}", "customer_id": number, "is_server_initiated": "true"})
    if not reply.ok(1):
        return None
    code = str(reply.data.get("otp") or "")
    return code or None


def verify_otp(number: str, otp: str) -> str:
    """Call 2. 'ok', 'wrong' (type 13), 'none_sent' (type 12) or 'error'. id_token is dropped."""
    if not (otp.isdigit() and 3 <= len(otp) <= 10):
        return "wrong"
    reply = _form("PUT", "verify_otp", f"/customers/verification/otp:{otp}",
                  {"id": f"mobile_number:{number}", "customer_id": number})
    if reply.ok(11):
        return "ok"
    if reply.type_id == 13:
        return "wrong"
    if reply.type_id == 12:
        return "none_sent"
    return "error"


def _booklet(number: str, new: bool) -> dict:
    name = "assign_booklet" if new else "lookup_booklet"
    try:
        r = requests.post(base_url() + "/customers/assigndigitalbooklet", timeout=TIMEOUT,
                          json={"cellNumber": number, "assignNewBooklet": 1 if new else 0},
                          headers={"Accept": "application/json"})
        body = r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        body = None
    if not isinstance(body, dict):
        logger.warning(f"pintwin call={name} failed")
        raise PinTwinError("pinTwin's booklet call failed")
    logger.info(f"pintwin call={name} status={body.get('status')} description={body.get('description')!r}")
    return body


def has_booklet(number: str) -> bool:
    """Call 3 with assignNewBooklet 0: whether the number is registered with pinTwin already."""
    body = _booklet(number, new=False)
    return str(body.get("status")) == "1" and body.get("description") == "Booklet Assigned"


def assign_new_booklet(number: str) -> bool:
    """Call 3 with assignNewBooklet 1. Uses one booklet from pinTwin's stock: only after an OTP check."""
    body = _booklet(number, new=True)
    ok = str(body.get("status")) == "1" and body.get("description") == "Registered"
    if ok:
        _settle()
    return ok


def _settle() -> None:
    """
    The guide's workaround (section 5): right after an assign, the next key call can
    read stale data and return key_id 1 twice. One harmless request in between
    (an unknown number, which answers type 10) avoids it.
    """
    try:
        _form("PUT", "settle", "/customers/mobile_number:0000000000/keys", {"customer_token": "0000000000"})
    except PinTwinError:
        pass


def is_key(key: object) -> bool:
    """A pinTwin key: 10 characters, each digit 0-9 exactly once."""
    return isinstance(key, str) and len(key) == 10 and sorted(key) == list("0123456789")


def next_key(number: str) -> tuple[str, int]:
    """Call 4: the next key of the number's booklet and its position (key_id). Uses that key up."""
    reply = _form("PUT", "keys", f"/customers/mobile_number:{number}/keys", {"customer_token": number})
    if not reply.ok(2):
        raise PinTwinError(f"pinTwin gave no key (type {reply.type_id})")
    key = str(reply.data.get("pintwin_key") or reply.data.get("NextPinTwin") or "")
    try:
        key_id = int(reply.data.get("key_id"))
    except (TypeError, ValueError):
        key_id = -1
    if not is_key(key):
        raise PinTwinError("pinTwin's key is not a 0-9 permutation")
    return key, key_id


def set_pin(number: str, pin1: str, pin2: str) -> str:
    """Call 5. 'set' (type 18), 'mismatch' (type 19) or 'error'. pin1 and pin2 are already encoded."""
    reply = _form("POST", "setpin", "/customers/setpin",
                  {"id": f"mobile_number:{number}", "customer_id": number, "customer_token": number,
                   "pin1": pin1, "pin2": pin2})
    if reply.ok(18):
        return "set"
    if reply.type_id == 19:
        return "mismatch"
    return "error"


def encode(pin: str, key: str) -> str:
    """The guide's rule (7.1): for each PIN digit d, the key's character at index d."""
    return "".join(key[int(d)] for d in pin)


def decode(encoded: str, key: str) -> str:
    """The reverse, as pinTwin's server does it: the position of each typed digit in the key."""
    return "".join(str(key.index(c)) for c in encoded)
