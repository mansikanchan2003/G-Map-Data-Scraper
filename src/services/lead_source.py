"""
Where a lead came from, for the Inbox's source label (29 Dec 2026, the user: "Label the leads in
the Inbox ... where the leads are from? Facebook, Instagram, GoogleAds, DISHA, Direct, ChatGpt etc.").

A chat's number is looked up among the Kiosk Application Form's leads (kiosk_form_api, read-only,
the list the Applications tab already holds). When the number filled the form, the form's own
utm_source names the channel; otherwise a chat our campaign started is DISHA's. Anyone else is not
a lead (the number is shared with other teams) and gets no label.

The form's raw values are many spellings of a few channels (fb and facebook, chatgpt.com, ...), so
they are folded into one name each. A form lead with no utm_source is "Direct": the form cannot tell
a typed-in visit from a link that carried no tag.

Reading never waits for the form: when its list is not held yet, a read starts in the background
and the chats show their campaign label until it arrives.
"""
import re
from typing import Dict, Iterable, Optional, Set

from src.services import kiosk_form_api

# key -> label shown in the Inbox. The order is the order of the Inbox's source filter.
SOURCES = {
    "disha": "DISHA",
    "google_ads": "Google Ads",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "chatgpt": "ChatGPT",
    "google": "Google",
    "direct": "Direct",
}

# Raw utm_source (lower case, "www." and ".com" stripped) -> key.
_ALIASES = {
    "disha": "disha", "autogmap": "disha",
    "googleads": "google_ads", "google_ads": "google_ads", "google-ads": "google_ads", "gads": "google_ads",
    "adwords": "google_ads", "google ads": "google_ads", "googleadwords": "google_ads",
    "facebook": "facebook", "fb": "facebook", "m.facebook": "facebook", "l.facebook": "facebook",
    "instagram": "instagram", "ig": "instagram", "l.instagram": "instagram",
    "chatgpt": "chatgpt", "openai": "chatgpt",
    "google": "google",
}


def last10(phone: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    return digits[-10:] if len(digits) >= 10 else ""


def canonical(utm_source: Optional[str], fbclid: Optional[str] = None) -> Dict:
    """{"key", "label"} for one form lead's utm_source. An unknown source keeps its own name."""
    raw = (utm_source or "").strip()
    if not raw:
        # The form's own dashboard reads a Facebook click id with no tag as Facebook.
        key = "facebook" if fbclid else "direct"
        return {"key": key, "label": SOURCES[key]}
    norm = re.sub(r"^(https?://)?(www\.)?", "", raw.lower()).rstrip("/")
    norm = re.sub(r"\.com$", "", norm)
    key = _ALIASES.get(norm)
    if key:
        return {"key": key, "label": SOURCES[key]}
    return {"key": "other:" + norm, "label": raw[:40]}


def _form_by_phone() -> Dict[str, Dict]:
    leads = kiosk_form_api.peek() or []
    out: Dict[str, Dict] = {}
    for lead in leads:
        k = last10(lead.get("mobile"))
        if k and k not in out:
            out[k] = lead
    return out


def for_phones(phones: Iterable[str], from_campaign: Set[str]) -> Dict[str, Dict]:
    """
    phone -> {"key", "label", "detail", "via"} for every phone that is a lead; others are left out.
    via = "form" (the Kiosk form's utm_source) or "campaign" (a DISHA campaign reached them).
    """
    form = _form_by_phone()
    out: Dict[str, Dict] = {}
    for phone in phones:
        lead = form.get(last10(phone))
        ours = phone in from_campaign
        if lead:
            src = canonical(lead.get("utm_source"), lead.get("fbclid"))
            tags = " / ".join(str(lead[k]) for k in ("utm_source", "utm_medium", "utm_campaign") if lead.get(k))
            detail = f"Kiosk website form ({tags})" if tags else "Kiosk website form, no source tag"
            if ours and src["key"] != "disha":
                detail += "; also reached by a DISHA campaign"
            out[phone] = {**src, "detail": detail, "via": "form"}
        elif ours:
            out[phone] = {"key": "disha", "label": SOURCES["disha"],
                          "detail": "Reached by a DISHA campaign; not on the Kiosk website form yet", "via": "campaign"}
    return out
