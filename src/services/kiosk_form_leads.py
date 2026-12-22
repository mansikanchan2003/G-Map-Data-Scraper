"""
The Kiosk Application Form's leads on DISHA's Applications tab (11 Dec 2026).

Every lead from the form's Leads API (kiosk_form_api) is shown with the labels the
form's own admin dashboard uses (kiosk_form_labels): stage, qualification, pincode
match, source, bank, documents, call notes, the activity timeline and the answers to
the qualification questions, plus every other column the API sends.

One list (the user's choice, 10 Dec 2026): a lead whose mobile matches one of DISHA's
applications is joined to that row (the same person, who chatted with the bot and
also filled the form); the rest are rows of their own, marked "Kiosk form". DISHA's
totals stay DISHA's own; the form's are counted beside them.
"""
import re
from typing import Dict, List, Optional

from src.services import kiosk_form_api
from src.services import kiosk_form_labels as L


def last10(phone: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-10:] if len(digits) >= 10 else ""


def source_label(lead: Dict) -> str:
    """sourceLabel() in the form's AdminBadges.tsx: Facebook, else utm_source, else Direct.
    Our own links said utm_source=AutoGMap before the rename, so those leads show as DISHA (22 Dec 2026)."""
    if lead.get("fbclid"):
        return "Facebook"
    src = lead.get("utm_source") or "Direct"
    return "DISHA" if src.strip().lower() in ("autogmap", "disha") else src


def _flags(raw: Optional[str]) -> List[str]:
    return [L.FLAGS.get(f, f) for f in str(raw or "").split(",") if f]


def _answers(raw) -> List[Dict]:
    """Each answered question as the form's dashboard reads it: the question, then the answer."""
    if not isinstance(raw, dict):
        return []
    out = []
    for qid, key in raw.items():
        q = L.QUESTIONS.get(qid)
        out.append({"id": qid, "question": q["text"] if q else qid,
                    "answer": (q["options"].get(str(key)) if q else None) or str(key)})
    return out


def _shown(key: str, value):
    """A column's value as text for the details table."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key == "qualification_verdict":
        return L.VERDICTS.get(value, value)
    if key == "qualification_ko_flags":
        return ", ".join(_flags(value)) or None
    if key == "gender":
        return L.QUESTIONS.get("gender", {}).get("options", {}).get(str(value), str(value))
    if key == "partner_bank":
        return L.BANKS.get(str(value).lower(), str(value).upper())
    if isinstance(value, (dict, list)):
        return None  # shown in their own sections (answers, documents, notes, activity)
    return str(value)


SKIP = {"documents", "notes", "activity", "qualification_answers"}


def view(lead: Dict) -> Dict:
    """One form lead, labelled as the form's admin dashboard labels it."""
    verdict = lead.get("qualification_verdict") or ""
    name = " ".join(p for p in (lead.get("first_name"), lead.get("last_name")) if p).strip()
    known = [k for k, _ in L.FIELDS]
    fields = [{"key": k, "label": label, "value": _shown(k, lead.get(k))} for k, label in L.FIELDS if k in lead]
    fields += [{"key": k, "label": k.replace("_", " ").capitalize(), "value": _shown(k, v)}
               for k, v in lead.items() if k not in known and k not in SKIP]
    docs = lead.get("documents") or []
    return {
        "id": lead.get("id"),
        "name": name or None,
        "mobile": lead.get("mobile"),
        "stage": lead.get("stage"),
        "verdict": verdict,
        "verdict_label": L.VERDICTS.get(verdict, verdict),
        "knocked_out_on": lead.get("qualification_ko_failed") if lead.get("qualification_ko_failed") not in (None, "", "pincode") else None,
        "flagged": _flags(lead.get("qualification_ko_flags")),
        "pincode_matched": bool(lead.get("pincode_matched")),
        "source": source_label(lead),
        "source_detail": " / ".join(str(lead[k]) for k in ("utm_source", "utm_medium", "utm_campaign") if lead.get(k)) or None,
        "bank": L.BANKS.get(str(lead.get("partner_bank") or "sbi").lower(), str(lead.get("partner_bank")).upper()),
        "pan_verified": bool(lead.get("pan_verified")),
        "aadhaar_verified": bool(lead.get("aadhaar_verified")),
        "document_count": lead.get("document_count", len(docs)),
        "visit_count": lead.get("visit_count") or 0,
        "submitted_at": lead.get("submitted_at"),
        "started_at": lead.get("created_at"),
        "changed_at": lead.get("changed_at") or lead.get("updated_at"),
        "pincode": lead.get("pincode") or None,
        "district": lead.get("district") or None,
        "state": lead.get("state") or None,
        "fields": [f for f in fields if f["value"] is not None],
        "answers": _answers(lead.get("qualification_answers")),
        "documents": [{"key": d.get("key"), "label": L.DOCUMENTS.get(d.get("key"), d.get("key")),
                       "filename": d.get("filename"), "mime_type": d.get("mime_type"), "size": d.get("size"),
                       "uploaded_at": d.get("uploaded_at")} for d in docs],
        "notes": [{"author": n.get("author"), "note": n.get("note"), "created_at": n.get("created_at")}
                  for n in lead.get("notes") or []],
        "activity": [{"event": a.get("event"), "label": L.ACTIVITY.get(a.get("event"), a.get("event")),
                      "detail": a.get("detail") or None, "actor": a.get("actor") or None,
                      "created_at": a.get("created_at")} for a in lead.get("activity") or []],
    }


# Shown only when a lead is opened, read then with detail() (22 Dec 2026): on the list they were
# two thirds of a 2 MB answer, and the Applications tab waited for all of it.
HEAVY = ("fields", "activity")


def _light(v: Dict) -> Dict:
    out = {k: x for k, x in v.items() if k not in HEAVY}
    out["activity_count"] = len(v.get("activity") or [])
    return out


def detail(lead_id: str) -> Optional[Dict]:
    """One form lead in full, with its fields and activity timeline, from the cached list."""
    for lead in kiosk_form_api.leads()["leads"] or []:
        if str(lead.get("id")) == str(lead_id):
            return view(lead)
    return None


def _row(v: Dict) -> Dict:
    """A form lead with no DISHA application, in the shape of an Applications row."""
    return {
        "phone": "+91" + last10(v["mobile"]) if last10(v["mobile"]) else (v["mobile"] or ""),
        "name": v["name"], "origin": "kiosk", "kiosk": v,
        "pincode": v["pincode"], "pincode_unchecked": False,
        "state": v["state"], "district": v["district"], "tehsil": None,
        "place": None, "distance_km": None, "sbi_branch": None, "sbi_area_km": None, "nearest_sbi": None,
        "csp_centre": None, "near_dc": False, "category": None,
        "qualification": None, "franchise_background": None, "can_invest": None, "language": None,
        "stage": f"Kiosk form · {v['stage']}" if v["stage"] else "Kiosk form", "bot_step": None,
        # DISHA's own qualification is for its WhatsApp applications: a form-only lead counts in none of
        # DISHA's boxes. Its own (the form's) verdict is in the kiosk block and on the row.
        "pin_qualified": False, "strongly_qualified": False, "not_qualified": False,
        "not_qualified_reasons": [], "other_proposal": False,
        "verdict": f"Kiosk form: {v['verdict_label']}", "esaf": False,
        "documents": [], "documents_count": 0, "documents_total": 0, "required_documents_done": False,
        "drive_folder_url": None, "programme": "esaf" if v["bank"] == "ESAF" else "sbi",
        "disposition": None, "interest": None,
        "submitted": False, "submitted_at": None,
        "started_at": v["started_at"], "lead_at": v["started_at"],
        "last_message_at": v["changed_at"],
        "source": None, "comments": [], "disposition_at": None, "removed": False, "removed_by": None,
    }


def merge(items: List[Dict], include_form_only: bool = True) -> Dict:
    """
    Joins the form's leads to DISHA's rows by mobile (in place) and, with
    include_form_only, adds the form-only leads as rows. Returns the form's totals.
    """
    got = kiosk_form_api.leads()
    stats = {"configured": got["configured"], "error": got["error"], "read_at": got["read_at"],
             "total": 0, "matched": 0, "only": 0, "by_stage": {}, "by_source": {}}
    for it in items:
        it.setdefault("origin", "disha")
        it.setdefault("kiosk", None)
    if not got["leads"]:
        return stats
    by_mobile: Dict[str, Dict] = {}
    no_mobile: List[Dict] = []
    for lead in got["leads"]:
        v = _light(view(lead))
        key = last10(v["mobile"])
        # Two form records for one number: the one changed last wins.
        if key and (key not in by_mobile or (v["changed_at"] or "") > (by_mobile[key]["changed_at"] or "")):
            by_mobile[key] = v
        elif not key:
            no_mobile.append(v)
        stats["total"] += 1
        stats["by_stage"][v["stage"] or "—"] = stats["by_stage"].get(v["stage"] or "—", 0) + 1
        stats["by_source"][v["source"]] = stats["by_source"].get(v["source"], 0) + 1
    joined = set()
    for it in items:
        key = last10(it.get("phone"))
        if key in by_mobile:
            it["kiosk"] = by_mobile[key]
            joined.add(key)
    stats["matched"] = len(joined)
    only = [v for k, v in by_mobile.items() if k not in joined] + no_mobile
    stats["only"] = len(only)
    if include_form_only:
        items.extend(_row(v) for v in only)
    return stats
