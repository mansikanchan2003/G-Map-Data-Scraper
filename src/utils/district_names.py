"""
One spelling per district (12 Dec 2026).

Businesses arrive with their district from different sources: the PIN code
dataset writes them in capitals ("LUDHIANA"), sheets and Google in title case
("Ludhiana"), and some districts have two names ("Ferozpur" / "Firozpur").
Every count, audience and comparison by district then saw two places: Punjab
had LUDHIANA 2,334 and Ludhiana 225, MOHALI and Mohali, FAZILKA and Fazilka.

canonical() gives the one name kept: a name written all in capitals is put
in title case, a known other name becomes the usual one, and anything else
(already mixed case) is left exactly as written.
"""
import re
from typing import Optional

# Other names → the name kept, keyed by letters only, lower case.
ALIASES = {
    "ferozpur": "Firozpur",
    "firozepur": "Firozpur",
    "ferozepur": "Firozpur",
    "sahibzadaajitsinghnagar": "Mohali",
    "sasnagar": "Mohali",
    "sasnagarmohali": "Mohali",
    "jyotibaphulenagar": "Amroha",
    "gurugram": "Gurgaon",
}

# Small words kept in lower case inside a name ("Dadra and Nagar Haveli").
_SMALL = {"and", "of", "the"}


def _key(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def _title(word: str, first: bool) -> str:
    # "(CGH)" and other bracketed codes stay as they are; so do words with digits.
    if word.startswith("(") or any(ch.isdigit() for ch in word):
        return word
    lower = word.lower()
    if not first and lower in _SMALL:
        return lower
    # "BILASPUR(CGH)": title the name, keep the bracket.
    head, bracket, tail = word.partition("(")
    titled = "-".join(part[:1].upper() + part[1:].lower() for part in head.split("-"))
    return titled + (bracket + tail if bracket else "")


def canonical(name: Optional[str]) -> Optional[str]:
    if name is None:
        return None
    cleaned = re.sub(r"\s+", " ", str(name)).strip()
    if not cleaned:
        return None
    alias = ALIASES.get(_key(cleaned))
    if alias:
        return alias
    letters = [ch for ch in cleaned if ch.isalpha()]
    if letters and all(ch.isupper() for ch in letters):
        return " ".join(_title(w, i == 0) for i, w in enumerate(cleaned.split(" ")))
    return cleaned

