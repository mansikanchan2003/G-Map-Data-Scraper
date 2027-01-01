"""
How the harness reads a message before its rules look at it (1 Jan 2027, hardened the same day).

Two things, both pure functions of the text (no database, nothing logged):

1. Normalisation. A rule must not be dodged by writing "G-u-a-r-a-n-t-e-e-d", "RBl approved" (a small L for
   the I), "JACKP0T", Cyrillic look-alike letters or zero-width characters. `views(text)` gives the text as a
   few folded *views*, each with a map back to the original characters so what a rule found is shown as it
   was written:
     - "plain":  Unicode NFKC, zero-width characters removed, lower case, Latin/Cyrillic/Greek look-alikes
                 folded to Latin, Latin accents dropped, Devanagari nukta and chandrabindu folded, a small L
                 in an all-capitals word read as I (and a capital I inside a small-letter word as L);
     - "folded": plain, plus leetspeak inside words (0→o, 1→i, 3→e, 4→a, 5→s, 7→t, @→a, $→s) and letters
                 split by spaces, dots, dashes, underscores or asterisks joined again ("j a c k p o t");
     - "folded_article": as folded, but a split run that starts with "a" or "i" keeps it as a word
                 ("I am a h u m a n"), only when there is such a run;
     - "folded_l": as folded with 1→l, only when the text has a 1 inside a word.
   Numbers are never touched: a digit is read as a letter only inside a word that is mostly letters and
   is not an amount ("₹2,100", "Rs1,999", a PIN code, "10th", "50k" stay as they are). The case-sensitive
   rules (PAN, Aadhaar digits) read "cased": NFKC and zero-width removal only.

2. Scoped negation. "We never guarantee income" denies the claim; "No risk at all, guaranteed income!"
   makes it. A negator (no, not, never, don't, nahi, mat, na, नहीं, मत, ...) cancels a match only when it
   governs it:
     - before the match: at most NEG_WINDOW words before it, in the same clause (no . ! ? । ; : between,
       and no comma unless the words run on as a list: "not guaranteed, fixed or assured income"), with no
       contrastive word between ("but", "lekin", "magar", "balki", "लेकिन", ...), and not an idiom of
       reassurance ("no risk", "don't worry", "no tension", "fikar mat": those never govern what follows);
     - after the match (Hindi and Hinglish put it there: "guaranteed income nahi milegi"): the next word,
       or after at most three helper words ("hai", "koi", "bhi", "milegi", "is"...), in the same clause. A
       bare "na" counts only when a verb follows it ("share na karein"; "bhejo na" is a request);
     - inside the match, for the rules that are requests ("never share your OTP" is a warning, not a
       request: see Rule.neg_inside).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

_DEV = "\u0900-\u097F"

# ---------------------------------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------------------------------

_ZERO_WIDTH = set("\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\u180e\u034f")

# Look-alikes of Latin letters, after lower-casing (Cyrillic, Greek, IPA and a few symbols).
_HOMOGLYPHS: Dict[str, str] = {
    # Cyrillic
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o", "п": "n",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "ѕ": "s", "і": "i", "ї": "i", "ј": "j", "ԁ": "d",
    "һ": "h", "ԛ": "q", "ԝ": "w", "ӏ": "l", "ь": "b", "г": "r",
    # Greek
    "α": "a", "β": "b", "γ": "y", "ε": "e", "η": "n", "ι": "i", "κ": "k", "μ": "u", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w", "ϲ": "c", "ϳ": "j",
    # Latin variants NFKC keeps
    "ı": "i", "ɩ": "i", "ł": "l", "ɡ": "g", "ɑ": "a", "ɒ": "a", "ʀ": "r", "ʙ": "b", "ɴ": "n", "ᴏ": "o",
    "ø": "o", "đ": "d", "ħ": "h", "ŧ": "t",
    # Punctuation look-alikes
    "\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u2032": "'", "`": "'", "\u00b4": "'",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-",
}

# Devanagari: nukta dropped (फ़ → फ, ज़ → ज), chandrabindu read as anusvara (हूँ → हूं).
_NUKTA, _CHANDRABINDU, _ANUSVARA = "\u093c", "\u0901", "\u0902"
_DEV_NUKTA_LETTERS = {chr(c): unicodedata.normalize("NFD", chr(c))[0] for c in range(0x0958, 0x0960)}

_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
# A number with a unit or ordinal is a number: "10th", "50k", "5g", "2pm", "3rd".
_NUMBER_WORD = re.compile(
    r"\d+(st|nd|rd|th|k|l|cr|am|pm|g|gb|mb|kb|x|lakh|lac|lacs|kg|km|m|cm|mm|hr|hrs|min|mins|s|yr|yrs|pc|pcs|d)")
_SPLIT_SEP = r"[\s.\-_*·•|/+~'\"]{1,3}"
_SPLIT_RUN = re.compile(rf"(?<![a-z0-9])[a-z](?:{_SPLIT_SEP}[a-z]){{2,}}(?![a-z0-9])")

Chars = List[Tuple[str, int]]          # (character, index in the original text)


def fold_pattern(pattern: str) -> str:
    """The same Devanagari folding for a rule's pattern as for the text it reads."""
    for k, v in _DEV_NUKTA_LETTERS.items():
        pattern = pattern.replace(k, v)
    return pattern.replace(_NUKTA, "").replace(_CHANDRABINDU, _ANUSVARA)


def _case_fixes(text: str) -> Dict[int, str]:
    """A small L in a word otherwise in capitals is an I ("RBl"); a capital I in a small-letter word an L."""
    out: Dict[int, str] = {}
    for m in re.finditer(r"[A-Za-z]{2,}", text):
        word = m.group(0)
        others = word.replace("l", "")
        if "l" in word and len(others) >= 2 and others.isupper():
            out.update({m.start() + i: "I" for i, ch in enumerate(word) if ch == "l"})
        inner = word[1:].replace("I", "")
        if "I" in word[1:] and len(word) >= 3 and (word[0] + inner).islower():
            out.update({m.start() + i: "l" for i, ch in enumerate(word) if ch == "I" and i > 0})
    return out


def _is_latin_letter(ch: str) -> bool:
    return "a" <= ch <= "z"


def _plain(text: str) -> Chars:
    fixes = _case_fixes(text)
    out: Chars = []
    for i, raw in enumerate(text):
        if raw in _ZERO_WIDTH:
            continue
        ch = fixes.get(i, raw)
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c in _ZERO_WIDTH or c == _NUKTA:
                continue
            c = _DEV_NUKTA_LETTERS.get(c, c)
            if c == _CHANDRABINDU:
                c = _ANUSVARA
            c = _HOMOGLYPHS.get(c, c)
            if ord(c) > 127 and not ("\u0900" <= c <= "\u097f"):
                parts = unicodedata.normalize("NFD", c)
                if _is_latin_letter(parts[0]) and all(unicodedata.category(p) == "Mn" for p in parts[1:]):
                    c = parts[0]
                elif unicodedata.category(c) == "Mn" and out and _is_latin_letter(out[-1][0]):
                    continue        # a stray accent on a Latin letter
            out.append((c, i))
    return out


def _leet(chars: Chars, one: str) -> Tuple[Chars, bool]:
    """Leetspeak inside words only; amounts and numbers with units are left alone."""
    s = "".join(c for c, _ in chars)
    out = list(chars)
    had_one = False
    for m in re.finditer(r"[a-z0-9@$]+", s):
        word = m.group(0)
        letters = sum(ch.isalpha() for ch in word)
        symbols = sum(ch in _LEET for ch in word)
        if not letters or not symbols or letters < len(word) - letters or _NUMBER_WORD.fullmatch(word):
            continue
        after, before = s[m.end():m.end() + 2], s[max(0, m.start() - 2):m.start()]
        if re.fullmatch(r"[.,]\d", after) or re.fullmatch(r"\d[.,]", before) or before.endswith("₹"):
            continue        # part of an amount: "Rs1,999", "₹2,100"
        for k, ch in enumerate(word):
            if ch in _LEET:
                pos = m.start() + k
                had_one = had_one or ch == "1"
                out[pos] = (one if ch == "1" else _LEET[ch], chars[pos][1])
    return out, had_one


def _join_split_letters(chars: Chars, keep_article: bool = False) -> Tuple[Chars, bool]:
    """Letters split by separators joined again. With keep_article, a leading "a" or "i" stays a word
    ("I am a h u m a n": the "a" is the article). Also says whether a run began with one."""
    s = "".join(c for c, _ in chars)
    drop = set()
    article = False
    for m in _SPLIT_RUN.finditer(s):
        run, start = m.group(0), m.start()
        if run[0] in "ai" and sum(_is_latin_letter(ch) for ch in run) >= 4:
            article = True
            if keep_article:
                first = next(k for k in range(1, len(run)) if _is_latin_letter(run[k]))
                run, start = run[first:], start + first
        gaps = [(g.start(), g.group(0)) for g in re.finditer(r"[^a-z]+", run)]
        narrow = min((len(g) for _, g in gaps), default=0)
        for at, gap in gaps:
            # A wider gap is a space between words: "G U A R A N T E E D  I N C O M E".
            keep = 1 if len(gap) > narrow and gap[0].isspace() else 0
            drop.update(start + at + k for k in range(keep, len(gap)))
    return ([c for k, c in enumerate(chars) if k not in drop] if drop else chars), article


class View:
    """One folded reading of a text: the string rules search, and where each character came from."""
    __slots__ = ("name", "text", "index", "_tokens")

    def __init__(self, name: str, chars: Chars):
        self.name = name
        self.text = "".join(c for c, _ in chars)
        self.index = [i for _, i in chars]
        self._tokens: Optional[List[Tuple[int, int, str]]] = None

    def original(self, source: str, start: int, end: int) -> str:
        if not self.index or start >= end:
            return ""
        return source[self.index[start]:self.index[end - 1] + 1]

    @property
    def tokens(self) -> List[Tuple[int, int, str]]:
        if self._tokens is None:
            self._tokens = [(m.start(), m.end(), m.group(0)) for m in _TOKEN.finditer(self.text)]
        return self._tokens


@lru_cache(maxsize=512)
def views(text: str) -> Tuple[View, ...]:
    """The readings of `text` the rules search (see the module's notes)."""
    plain = _plain(text)
    folded, had_one = _leet(plain, "i")
    joined, article = _join_split_letters(folded)
    out = [View("plain", plain), View("folded", joined)]
    if article:
        out.append(View("folded_article", _join_split_letters(folded, keep_article=True)[0]))
    if had_one:
        out.append(View("folded_l", _join_split_letters(_leet(plain, "l")[0])[0]))
    # Identical readings need not be searched twice.
    seen, unique = set(), []
    for v in out:
        if v.text not in seen:
            seen.add(v.text)
            unique.append(v)
    return tuple(unique)


@lru_cache(maxsize=512)
def cased(text: str) -> View:
    """NFKC and zero-width removal only, case kept: for the case-sensitive rules (PAN, Aadhaar digits)."""
    chars: Chars = []
    for i, raw in enumerate(text):
        if raw in _ZERO_WIDTH:
            continue
        chars.extend((c, i) for c in unicodedata.normalize("NFKC", raw) if c not in _ZERO_WIDTH)
    return View("cased", chars)


def normalise(text: str) -> str:
    """The most folded reading of `text` (for phrases the workspace blocks, and for tests)."""
    return views(text)[-1].text if text else ""


# ---------------------------------------------------------------------------------------------------
# Scoped negation
# ---------------------------------------------------------------------------------------------------

# Devanagari letters and signs, without the danda (।, ॥) that ends a sentence.
_DEV_WORD = "\u0900-\u0963\u0966-\u097F"
_TOKEN = re.compile(rf"[a-z0-9'{_DEV_WORD}]+")

NEGATORS = frozenset(fold_pattern(w) for w in (
    "no", "not", "never", "nor", "nobody", "none", "neither", "dont", "don't", "doesnt", "doesn't", "didnt",
    "didn't", "isnt", "isn't", "arent", "aren't", "wasnt", "wasn't", "werent", "weren't", "wont", "won't",
    "cannot", "cant", "can't", "shouldnt", "shouldn't", "mustnt", "mustn't", "wouldnt", "wouldn't",
    "nahi", "nahin", "nhi", "nahee", "nahii", "mat", "na",
    "नहीं", "नही", "नहि", "मत", "न", "નથી", "ਨਹੀਂ", "ਨਹੀ",
))
# A negator the next word makes an idiom of reassurance or urgency: it governs nothing after it.
IDIOMS = frozenset(fold_pattern(w) for w in (
    "worry", "worries", "worried", "tension", "tensions", "risk", "risks", "problem", "problems", "issue",
    "issues", "doubt", "doubts", "hassle", "hassles", "stress", "fear", "miss", "delay", "wait", "late",
    "hesitate", "fikar", "fikr", "fikkar", "chinta", "dikkat", "jhanjhat", "pareshani", "pareshaani", "dar",
    "ghabraiye", "ghabrao", "ghabrayein", "der",
    "चिंता", "फिकर", "फिक्र", "टेंशन", "रिस्क", "दिक्कत", "परेशानी", "झंझट", "डर", "घबराइए", "घबराएं", "देर",
))
# Hindi puts the idiom first: "tension nahi", "fikar mat karo", "koi dikkat nahi".
_CONTRAST = frozenset(fold_pattern(w) for w in (
    "but", "however", "yet", "though", "although", "instead", "except", "lekin", "magar", "parantu", "kintu",
    "balki", "phir", "लेकिन", "मगर", "परंतु", "किंतु", "बल्कि",
))
_CONTRAST_AFTER_COMMA = frozenset(("par", "pr", "पर"))
_LIST_JOIN = frozenset(fold_pattern(w) for w in ("or", "nor", "ya", "athva", "या", "अथवा", "और", "and", "aur"))
_AND = frozenset(fold_pattern(w) for w in ("and", "aur", "और", "plus"))
_DETERMINER_NEGATORS = frozenset(("no", "koi", "none", "nobody"))
_HELPERS = frozenset(fold_pattern(w) for w in (
    "hai", "hain", "he", "hoti", "hota", "hote", "hogi", "hoga", "honge", "milegi", "milega", "milti", "milta",
    "milenge", "koi", "bhi", "hi", "to", "toh", "ki", "ka", "ke", "deta", "dete", "deti", "de", "dena", "sakte",
    "sakta", "sakti", "bilkul", "is", "are", "was", "were", "will", "be", "ever", "at", "all",
    "है", "हैं", "होती", "होता", "होगी", "होगा", "मिलेगी", "मिलेगा", "मिलती", "मिलता", "कोई", "भी", "ही", "तो",
    "की", "का", "के", "बिल्कुल",
))
_HARD_STOP = re.compile(r"[.!?।;:\n()\[\]{}\u2014\u2013]|\s-\s")
NEG_WINDOW = 6          # words between a negator and what it denies, at most


def _idiom_after(tokens, k: int) -> bool:
    return k + 1 < len(tokens) and tokens[k + 1][2] in IDIOMS


def _idiom_before(tokens, k: int) -> bool:
    """Hindi/Hinglish order: "tension nahi", "koi risk nahi", "fikar mat karo"."""
    return k >= 1 and tokens[k - 1][2] in IDIOMS


def _is_negator(tokens, k: int, text: str) -> bool:
    word = tokens[k][2]
    if word not in NEGATORS or _idiom_after(tokens, k) or _idiom_before(tokens, k):
        return False
    if word in ("na", "न"):
        # "share na karein" denies; "bhejo na" and "na?" ask.
        if k + 1 >= len(tokens) or _HARD_STOP.search(text[tokens[k][1]:tokens[k + 1][0]]) \
                or "," in text[tokens[k][1]:tokens[k + 1][0]]:
            return False
    return True


def _negated_before(view: View, start: int) -> bool:
    text, tokens = view.text, view.tokens
    k = next((j for j in range(len(tokens) - 1, -1, -1) if tokens[j][1] <= start), None)
    if k is None:
        return False
    listing = joined = False
    edge = start
    for steps in range(NEG_WINDOW + 1):
        if k < 0:
            return False
        s, e, word = tokens[k]
        gap = text[e:edge]
        if _HARD_STOP.search(gap) or ("," in gap and not listing):
            return False
        if word in _CONTRAST:
            return False
        if word in _CONTRAST_AFTER_COMMA and k and "," in text[tokens[k - 1][1]:s]:
            return False
        if word in _LIST_JOIN:
            listing = listing or steps == 0
            joined = joined or word in _AND
        if _is_negator(tokens, k, text):
            # "No fees and guaranteed income": "no" names its own noun; "not fixed and assured" runs on.
            return not (joined and word in _DETERMINER_NEGATORS)
        edge = s
        k -= 1
    return False


def _negated_after(view: View, end: int) -> bool:
    text, tokens = view.text, view.tokens
    k = next((j for j, t in enumerate(tokens) if t[0] >= end), None)
    if k is None:
        return False
    edge = end
    for _ in range(4):
        if k >= len(tokens):
            return False
        s, e, word = tokens[k]
        gap = text[edge:s]
        if _HARD_STOP.search(gap) or "," in gap:
            return False
        if word in NEGATORS and word not in ("no", "never", "nobody", "none", "neither", "nor"):
            if _is_negator(tokens, k, text):
                return True
        if word not in _HELPERS:
            return False
        edge = e
        k += 1
    return False


def _negated_inside(view: View, start: int, end: int) -> bool:
    tokens = view.tokens
    return any(_is_negator(tokens, k, view.text) for k, t in enumerate(tokens) if t[0] >= start and t[1] <= end)


def negated(view: View, start: int, end: int, inside: bool = False) -> bool:
    """Whether a negator governs the words view.text[start:end] (see the module's notes)."""
    return _negated_before(view, start) or _negated_after(view, end) or (inside and _negated_inside(view, start, end))


def near_before(view: View, start: int, pattern: "re.Pattern[str]", words: int = 4) -> bool:
    """Whether `pattern` matches one of the `words` words before `start`, in the same clause."""
    text, tokens = view.text, view.tokens
    before = [t for t in tokens if t[1] <= start][-words:]
    if not before:
        return False
    if _HARD_STOP.search(text[before[0][0]:start]):
        cut = max(m.end() for m in _HARD_STOP.finditer(text[:start]))
        before = [t for t in before if t[0] >= cut]
    return any(pattern.fullmatch(t[2]) for t in before)
