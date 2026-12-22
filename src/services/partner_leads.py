"""
Leads for two outside systems, which fetch them from DISHA (22 Dec 2026, Mansi):

  esaf         Shiwangi's Onboarding Agent: the ESAF leads only.
  acquisition  The Acquisition page: every lead.

Both get DISHA's own applications and the Kiosk Application Form's leads, as the
Applications tab joins them (removed applications are left out). Each system has
its own key, PARTNER_ESAF_API_KEY and PARTNER_ACQUISITION_API_KEY, and a key reads
only its own list: one can be changed or revoked without touching the other.
No key set = that list is closed.

Documents are view-only: DISHA's own files are offered as links that open the file
in the browser, signed for this system and this document, and valid for
LINK_MINUTES. The file is never offered as a download, and no other type than a
picture or a PDF is served. An Aadhaar is offered only once it has been masked;
until then it is listed as waiting. A Kiosk form lead's documents are listed only
(name, type, size): the form keeps the files behind its own admin login.

The team's comments, and how DISHA itself scores and calls people, are not sent.
"""
import hashlib
import hmac
import os
import time
from typing import Dict, List, Optional

CALLERS = {
    "esaf": ("PARTNER_ESAF_API_KEY", "Shiwangi's Onboarding Agent"),
    "acquisition": ("PARTNER_ACQUISITION_API_KEY", "Acquisition page"),
}
MIN_KEY_LENGTH = 32
LINK_MINUTES = 30
# What a browser shows by itself; anything else could only be downloaded.
VIEWABLE = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}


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


def _base() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/") or "http://localhost:8000"


def document(db, document_id: str) -> Optional[Dict]:
    from src.services import applications
    return applications.document_for_viewing(db, document_id, VIEWABLE)


def _document(caller: str, d: Dict, expires: int) -> Dict:
    out = {"document_id": d["document_id"], "type": d["type"], "label": d["label"], "file_name": d["name"],
           "content_type": d["content_type"], "size_bytes": d["size_bytes"], "uploaded_at": d["uploaded_at"],
           "view_url": None, "view_url_expires_at": None}
    if not d["available"]:
        out["status"] = "file_missing"
    elif d["needs_mask"]:
        out["status"] = "waiting_for_masking"
    elif d["content_type"] not in VIEWABLE:
        out["status"] = "open_in_disha"
    else:
        out["status"] = "viewable"
        out["view_url"] = (f"{_base()}/api/partner/v1/documents/{d['document_id']}"
                           f"?caller={caller}&expires={expires}&sig={sign(caller, d['document_id'], expires)}")
        out["view_url_expires_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires))
    return out


def _form(k: Optional[Dict]) -> Optional[Dict]:
    """The Kiosk form's side of a lead: its stage, verdict, source and its documents as a list."""
    if not k:
        return None
    return {"id": k.get("id"), "stage": k.get("stage"), "verdict": k.get("verdict_label"),
            "bank": k.get("bank"), "source": k.get("source"), "pincode": k.get("pincode"),
            "district": k.get("district"), "state": k.get("state"),
            "pan_verified": k.get("pan_verified"), "aadhaar_verified": k.get("aadhaar_verified"),
            "started_at": k.get("started_at"), "submitted_at": k.get("submitted_at"), "changed_at": k.get("changed_at"),
            "documents": [{"type": d.get("key"), "label": d.get("label"), "file_name": d.get("filename"),
                           "content_type": d.get("mime_type"), "size_bytes": d.get("size"),
                           "uploaded_at": d.get("uploaded_at"), "status": "on_kiosk_form"}
                          for d in k.get("documents") or []]}


def is_esaf(a: Dict) -> bool:
    return a.get("programme") == "esaf" or ((a.get("kiosk") or {}).get("bank") == "ESAF")


def lead(caller: str, a: Dict, expires: int) -> Dict:
    disha = a.get("origin") != "kiosk"
    return {
        "lead_id": a["phone"].lstrip("+"),
        "source": "DISHA" if disha else "Kiosk Application Form",
        "on_kiosk_form": bool(a.get("kiosk")),
        "name": a.get("name"),
        "phone": a["phone"],
        "programme": "esaf" if is_esaf(a) else "sbi",
        "location": {"pincode": a.get("pincode"), "district": a.get("district"), "state": a.get("state"),
                     "tehsil": a.get("tehsil")},
        "nearest_sbi_branch": a.get("sbi_branch") if disha else None,
        "education": a.get("qualification") if disha else None,
        "can_invest": a.get("can_invest") if disha else None,
        "verdict": a.get("verdict") if disha else None,
        "stage": a.get("stage"),
        "started_at": a.get("lead_at") or a.get("started_at"),
        "documents_submitted_at": a.get("submitted_at") if disha else None,
        "required_documents_done": a.get("required_documents_done") if disha else None,
        "documents": [_document(caller, d, expires) for d in a.get("documents") or []] if disha else [],
        "kiosk_form": _form(a.get("kiosk")),
    }


def leads(db, caller: str, now: Optional[float] = None) -> Dict:
    """This caller's list: ESAF leads for "esaf", every lead for "acquisition"."""
    from src.services import applications

    got = applications.list_applications(db, removed=False, with_kiosk=True)
    rows: List[Dict] = got["items"]
    if caller == "esaf":
        rows = [a for a in rows if is_esaf(a)]
    expires = int(now if now is not None else time.time()) + LINK_MINUTES * 60
    kiosk = got["stats"].get("kiosk") or {}
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "count": len(rows),
        "kiosk_form": {"read": bool(kiosk.get("configured")) and not kiosk.get("error"),
                       "read_at": kiosk.get("read_at"), "error": kiosk.get("error")},
        "documents_note": f"DISHA's documents open for viewing only, through view_url, for {LINK_MINUTES} minutes; "
                          "fetch the list again for new links. A Kiosk form lead's documents are listed only.",
        "data": [lead(caller, a, expires) for a in rows],
    }
