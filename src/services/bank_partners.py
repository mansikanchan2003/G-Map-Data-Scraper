"""
The banks a template, a campaign and a lead can be for (29 Dec 2026): SBI, HDFC Bank and
ESAF Small Finance Bank.

Shared by the Studio (which bank a template is written for), the conversation (which
bank's journey the bot takes a lead through) and the CRM (the lead's programme). What the
agents write for each bank is in partner_copy; this holds only the banks themselves and
which one the work in hand is for.

The bank is set once, where a piece of work starts (`with using(key):`), and read wherever
SBI used to be written in (`current()`). SBI is the default, so old templates and chats,
which name no bank, stay SBI's.
"""
import contextlib
import contextvars
import os
from dataclasses import dataclass
from typing import Dict, Iterator, Optional

SBI, HDFC, ESAF = "sbi", "hdfc", "esaf"
KEYS = (SBI, HDFC, ESAF)
DEFAULT = SBI

ASSETS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "partners")


@dataclass(frozen=True)
class Bank:
    key: str
    short: str          # "SBI", "HDFC Bank", "ESAF Bank": in team-facing text
    name: str           # "State Bank of India"
    service: str        # what the person opens, in English
    colour: str
    accent: str
    logo_file: str      # under src/assets/partners; "" for SBI's drawn mark


BANKS: Dict[str, Bank] = {
    SBI: Bank(SBI, "SBI", "State Bank of India", "SBI Customer Service Point", "#1E3A8A", "#29A8E0", ""),
    HDFC: Bank(HDFC, "HDFC Bank", "HDFC Bank", "HDFC Bank Customer Service Point", "#004C8F", "#ED232A",
               "hdfc-logo.png"),
    ESAF: Bank(ESAF, "ESAF Bank", "ESAF Small Finance Bank", "ESAF Bank Banking Agent", "#283F8C", "#C8202A",
               "esaf-logo.jpg"),
}

_CURRENT: contextvars.ContextVar = contextvars.ContextVar("bank_partner", default=SBI)


def normalise(key: Optional[str]) -> str:
    """A known bank key; SBI for anything else (old templates and chats have none)."""
    key = (key or "").strip().lower() if isinstance(key, str) else ""
    return key if key in BANKS else DEFAULT


def get(key: Optional[str]) -> Bank:
    return BANKS[normalise(key)]


def current_key() -> str:
    return _CURRENT.get()


def current() -> Bank:
    """The bank the work in hand is for."""
    return BANKS[_CURRENT.get()]


@contextlib.contextmanager
def using(key: Optional[str]) -> Iterator[Bank]:
    """Everything inside is for this bank."""
    token = _CURRENT.set(normalise(key))
    try:
        yield BANKS[_CURRENT.get()]
    finally:
        _CURRENT.reset(token)


def of_generation(generation) -> str:
    """The bank a template's generation record names; SBI when it names none."""
    return normalise(generation.get("partner") if isinstance(generation, dict) else None)


def of_template(template) -> str:
    """The bank a template was written for."""
    return of_generation(getattr(template, "generation", None))


def of_conversation(conv) -> str:
    """
    The bank a chat's lead is for: ESAF once they said yes to ESAF's banking agent (or came from
    an ESAF campaign), HDFC when an HDFC campaign brought them, else SBI.
    """
    data = (getattr(conv, "bot_data", None) or {}) if conv is not None else {}
    if data.get("esaf") is True or data.get("partner") == ESAF:
        return ESAF
    return HDFC if data.get("partner") == HDFC else SBI


# SBI's name in a fixed text, and what stands in its place for another bank: the longest
# phrases first, so "SBI Customer Service Point" is not caught as bare "SBI".
_SBI_PHRASES = {
    HDFC: (
        ("SBI Customer Service Point", "HDFC Bank Customer Service Point"),
        ("SBI कस्टमर सर्विस पॉइंट", "HDFC बैंक कस्टमर सर्विस पॉइंट"),
        ("SBI ग्राहक सेवा केंद्र", "HDFC बैंक ग्राहक सेवा केंद्र"),
        ("SBI Kiosk", "HDFC Bank CSP"), ("SBI CSP", "HDFC Bank CSP"), ("SBI", "HDFC Bank"),
    ),
    ESAF: (
        ("SBI Customer Service Point", "ESAF Bank Banking Agent"),
        ("SBI कस्टमर सर्विस पॉइंट", "ESAF बैंक बैंकिंग एजेंट"),
        ("SBI ग्राहक सेवा केंद्र", "ESAF बैंक बैंकिंग एजेंट"),
        ("SBI Kiosk", "ESAF Bank Banking Agent"), ("SBI CSP", "ESAF Bank Banking Agent"), ("SBI", "ESAF Bank"),
    ),
}


def for_bank(text: Optional[str], key: Optional[str]) -> Optional[str]:
    """A fixed text written for SBI, naming this bank instead; unchanged for SBI."""
    key = normalise(key)
    if not text or key == SBI or "SBI" not in text:
        return text
    for old, new in _SBI_PHRASES[key]:
        text = text.replace(old, new)
    return text
