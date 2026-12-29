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

The team's comments, and how DISHA itself scores and calls people, are not sent to these two.

A third, googleads (Pranjal's Google Ads dashboard, 30 Dec 2026), reads the Kiosk website's Google Ads
applications as the Applications tab shows them, comments included, and may add comments (below).
"""
import os
import re
import time
from typing import Dict, List, Optional

# The keys, their check and the document links' signatures are shared by every partner route
# (services/partner_keys); re-exported here, where they began.
from src.services.partner_keys import CALLERS, MIN_KEY_LENGTH, configured, key_ok, link_ok, sign  # noqa: F401

LINK_MINUTES = 30
# What a browser shows by itself; anything else could only be downloaded.
VIEWABLE = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}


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
        "programme": "esaf" if is_esaf(a) else "hdfc" if a.get("programme") == "hdfc" else "sbi",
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


# ---- Pranjal's Google Ads dashboard (30 Dec 2026, Mansi) ---------------------------------------
# "He also wants to display the Applications that are coming from the Kiosk website that are under
# the label of GoogleAds, he should be able to see those details in the same format as it shows in
# mine, he should be able to comment as well on them."
#
# The rows are the Applications tab's own (applications.list_applications), unchanged but for the
# documents: DISHA's open through signed view-only links (as above), never through Drive, and an
# Aadhaar only once masked. A row is a Google Ads one when its Kiosk form source (the label the tab
# shows) is one of the spellings services/lead_source folds into "Google Ads".

GOOGLE_ADS_SPELLINGS = {"googleads", "googleadwords", "adwords", "gads"}


def is_google_ads(a: Dict) -> bool:
    k = a.get("kiosk") or {}
    return k.get("id") is not None and re.sub(r"[^a-z]", "", str(k.get("source") or "").lower()) in GOOGLE_ADS_SPELLINGS


def _mask_aadhaar(fields: List[Dict]) -> List[Dict]:
    """A form field holding an Aadhaar number shows only its last four digits."""
    out = []
    for f in fields:
        v = f.get("value")
        if "aadhaar" in str(f.get("key") or "").lower() and isinstance(v, str) and len(re.sub(r"\D", "", v)) >= 8:
            v = "XXXX XXXX " + re.sub(r"\D", "", v)[-4:]
        out.append({**f, "value": v})
    return out


def googleads_row(caller: str, a: Dict, expires: int) -> Dict:
    row = dict(a)
    row["lead_id"] = str(a["kiosk"]["id"])
    docs = []
    for d in a.get("documents") or []:
        link = _document(caller, d, expires)
        docs.append({**d, "drive_url": None, "status": link["status"], "view_url": link["view_url"],
                     "view_url_expires_at": link["view_url_expires_at"]})
    row["documents"] = docs
    row["drive_folder_url"] = None
    return row


def _googleads_rows(db) -> Dict:
    from src.services import applications
    got = applications.list_applications(db, removed=False, with_kiosk=True)
    return {"rows": [a for a in got["items"] if is_google_ads(a)], "kiosk": got["stats"].get("kiosk") or {}}


def googleads_applications(db, caller: str, page: int = 1, per_page: int = 50, now: Optional[float] = None) -> Dict:
    got = _googleads_rows(db)
    rows, kiosk = got["rows"], got["kiosk"]
    expires = int(now if now is not None else time.time()) + LINK_MINUTES * 60
    start = (page - 1) * per_page
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "count": len(rows), "page": page, "per_page": per_page,
        "kiosk_form": {"read": bool(kiosk.get("configured")) and not kiosk.get("error"),
                       "read_at": kiosk.get("read_at"), "error": kiosk.get("error")},
        "documents_note": f"DISHA's documents open for viewing only, through view_url, for {LINK_MINUTES} minutes; "
                          "fetch again for new links. A Kiosk form lead's documents are listed only.",
        "data": [googleads_row(caller, a, expires) for a in rows[start:start + per_page]],
    }


def googleads_find(db, lead_id: str) -> Optional[Dict]:
    """The Google Ads application with this Kiosk form lead id, as the Applications tab lists it, or None."""
    return next((a for a in _googleads_rows(db)["rows"] if str(a["kiosk"]["id"]) == str(lead_id)), None)


def googleads_application(db, caller: str, lead_id: str, now: Optional[float] = None) -> Optional[Dict]:
    """One application opened, as the tab opens it: the form's side in full (its fields and activity)."""
    from src.services import kiosk_form_leads
    a = googleads_find(db, lead_id)
    if a is None:
        return None
    row = googleads_row(caller, a, int(now if now is not None else time.time()) + LINK_MINUTES * 60)
    full = kiosk_form_leads.detail(lead_id)
    if full:
        row["kiosk"] = {**full, "fields": _mask_aadhaar(full.get("fields") or [])}
    return row


def googleads_add_comment(db, caller: str, a: Dict, body: str) -> Dict:
    """
    A note on a Google Ads application, kept where the Applications tab keeps that row's notes:
    a DISHA application's in its comments (the disposition its words point to set at once, as the tab
    does); a form-only lead's as a KioskLeadComment, shown on its row (the rules' reading is returned,
    not applied: such a lead has no DISHA chat to set a disposition on).
    """
    from src.services import applications, comment_dispositions
    from src.services.partner_keys import label
    who = label(caller)
    if a.get("origin") != "kiosk":
        out = applications.comment(db, a["phone"], body, who, who)
        return {**out, "reading": out.get("applied"), "kept_with": "disha_application"}
    c = applications.add_kiosk_comment(db, str(a["kiosk"]["id"]), body, who)
    reading = comment_dispositions.suggest(c.body, None, taught=comment_dispositions.learned(db))
    return {"comment_id": c.comment_id, "body": c.body, "author": c.author,
            "created_at": applications._iso(c.created_at), "suggestion": None, "applied": None,
            "can_undo": False, "reading": reading, "kept_with": "kiosk_lead"}
