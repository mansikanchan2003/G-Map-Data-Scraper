"""
What an uploaded file is, and which of its columns mean what (Zero UI setup, 1 Jan 2027).

setup_files turns any file into tables, lists and text; this module looks at the headers and the values
and says which setup thing it is (a locations sheet, a categories sheet, FAQs, team members, message
templates, dispositions, document requirements, brand facts, the bot's rules and guidelines for the
workspace harness) and maps each column the target needs to one
of the file's own columns. A file in a different shape is mapped, not refused: "Zip" is the PIN code,
"Business type" the category. The person sees the mapping and can change it in the chat ("pincode is
Zip", "this is a categories sheet"). Deterministic: no model is needed.
"""
from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional, Tuple

# kind -> its fields: (field, label, synonyms); which fields it needs; what it is called.
KINDS: Dict[str, dict] = {
    "locations": {
        "title": "Locations", "icon": "location_on", "tab": "config",
        "fields": [
            ("location_name", "Place name", ["location name", "location", "place", "place name", "area", "locality",
                                             "anchor", "anchor name", "branch", "branch name", "village", "name", "site"]),
            ("pincode", "PIN code", ["pincode", "pin code", "pin", "postal code", "postcode", "zip", "zip code",
                                     "zipcode", "पिन", "पिनकोड", "पिन कोड"]),
            ("latitude", "Latitude", ["latitude", "lat"]),
            ("longitude", "Longitude", ["longitude", "lng", "lon", "long"]),
            ("radius_km", "Radius (km)", ["radius", "radius km", "radius_km", "km", "range"]),
            ("city", "City", ["city", "town", "शहर"]),
            ("district", "District", ["district", "dist", "zila", "जिला"]),
            ("state", "State", ["state", "province", "राज्य"]),
        ],
        "needs_any": [("pincode",), ("latitude", "longitude")],
    },
    "categories": {
        "title": "Categories", "icon": "category", "tab": "config",
        "fields": [
            ("category", "Category", ["category", "business type", "type", "segment", "vertical", "industry",
                                      "business category", "shop type", "trade"]),
            ("sub_category", "Sub-category", ["sub category", "subcategory", "sub type", "subtype", "sub_category"]),
            ("search_keywords", "Search words", ["search keywords", "keywords", "search words", "search terms",
                                                 "search", "google maps search", "query", "queries", "search query"]),
            ("exclude_keywords", "Words to leave out", ["exclude", "exclude keywords", "exclusions", "negative",
                                                        "negative keywords", "skip words"]),
            ("label", "Label", ["label", "tag"]),
        ],
        "needs_any": [("search_keywords",), ("category",)],
    },
    "faqs": {
        "title": "FAQs", "icon": "quiz", "tab": "settings",
        "fields": [
            ("question", "Question", ["question", "questions", "q", "faq", "query", "sawal", "prashn", "प्रश्न", "सवाल"]),
            ("answer", "Answer", ["answer", "answers", "a", "reply", "response", "jawab", "uttar", "उत्तर", "जवाब"]),
        ],
        "needs_any": [("question", "answer")],
    },
    "team": {
        "title": "Team members", "icon": "group_add", "tab": "approvals",
        "fields": [
            ("email", "Email", ["email", "e-mail", "mail", "email id", "email address", "official email", "work email"]),
            ("full_name", "Name", ["name", "full name", "member", "employee", "employee name", "person"]),
            ("role", "Role", ["role", "access", "access level", "permission", "user type"]),
        ],
        "needs_any": [("email",)],
    },
    "templates": {
        "title": "Message templates", "icon": "chat", "tab": "whatsapp-templates",
        "fields": [
            ("name", "Template name", ["template name", "name", "title", "template"]),
            ("body", "Message", ["message", "body", "text", "template text", "content", "wording", "message text",
                                 "sms", "whatsapp message"]),
            ("language", "Language", ["language", "lang", "bhasha"]),
        ],
        "needs_any": [("body",)],
    },
    "dispositions": {
        "title": "Dispositions", "icon": "fact_check", "tab": "settings",
        "fields": [
            ("category", "Category", ["category", "group", "outcome group", "stage", "disposition category", "bucket"]),
            ("label", "Disposition", ["disposition", "dispositions", "outcome", "call outcome", "sub disposition",
                                      "result", "call status", "status"]),
        ],
        "needs_any": [("label",)],
    },
    "documents": {
        "title": "Document requirements", "icon": "description", "tab": "settings",
        "fields": [
            ("label", "Document", ["document", "documents", "document name", "doc", "docs", "proof", "kagaz",
                                   "दस्तावेज", "document required"]),
            ("required", "Required", ["required", "mandatory", "compulsory", "must", "needed", "zaroori", "optional"]),
        ],
        "needs_any": [("label",)],
    },
    "brand": {
        "title": "Brand & offer", "icon": "storefront", "tab": "settings",
        "fields": [
            ("field", "What", ["field", "key", "item", "property", "detail", "attribute"]),
            ("value", "Value", ["value", "answer", "details", "info", "description"]),
        ],
        "needs_any": [("field", "value")],
    },
    # The WhatsApp bot's rules (the workspace layer of the harness): a rulebook with headings such as
    # Do / Don't / Never say / Tone / Escalate, read as one row per rule (services/setup_harness).
    "harness": {
        "title": "Bot rules & guidelines", "icon": "verified_user", "tab": "harness",
        "fields": [
            ("section", "Kind of rule", ["section", "rule type", "heading", "rule kind", "harness field", "kind of rule"]),
            ("rule", "Rule", ["rule", "rules", "guideline", "guidelines", "instruction", "instructions", "policy"]),
        ],
        "needs_any": [("section", "rule")],
    },
    "contacts": {
        "title": "Contacts", "icon": "contacts", "tab": "whatsapp-campaign",
        "fields": [
            ("phone", "Phone", ["phone", "mobile", "mobile number", "phone number", "whatsapp", "whatsapp number",
                                "contact", "contact number", "number", "msisdn"]),
            ("name", "Name", ["name", "full name", "customer", "customer name", "shop name", "business name"]),
        ],
        "needs_any": [("phone",)],
    },
}

# Words in chat that name a kind ("this is a categories sheet", "ye locations hain").
KIND_WORDS = {
    "locations": {"location", "locations", "place", "places", "pincode", "pincodes", "pin", "area", "areas", "jagah"},
    "categories": {"category", "categories", "keyword", "keywords", "business", "businesses", "shop", "shops"},
    "faqs": {"faq", "faqs", "question", "questions", "sawal", "answers"},
    "team": {"team", "member", "members", "user", "users", "staff", "people", "employees"},
    "templates": {"template", "templates", "message", "messages"},
    "dispositions": {"disposition", "dispositions", "outcome", "outcomes"},
    "documents": {"document", "documents", "doc", "docs", "kagaz"},
    "brand": {"brand", "company", "offer", "about", "facts"},
    "contacts": {"contact", "contacts", "leads", "numbers"},
    "harness": {"harness", "guidelines", "guideline", "rulebook", "guardrails", "guardrail"},
}

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)
_PIN = re.compile(r"^[1-9]\d{5}$")
_PHONE = re.compile(r"^\+?\d[\d\s-]{8,15}$")


def norm(h: str) -> str:
    return re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", str(h or "").lower()).strip()


def _header_score(header: str, synonyms: List[str]) -> float:
    h = norm(header)
    if not h:
        return 0.0
    best = 0.0
    for s in synonyms:
        s = norm(s)
        if h == s:
            return 3.0
        if len(s) > 2 and (re.search(rf"\b{re.escape(s)}\b", h) or re.search(rf"\b{re.escape(h)}\b", s) and len(h) > 2):
            best = max(best, 2.0)
        elif len(h) > 3 and difflib.SequenceMatcher(None, h, s).ratio() > 0.82:
            best = max(best, 1.2)
    return best


def _values(rows: List[List[str]], i: int, n: int = 60) -> List[str]:
    return [r[i] for r in rows[:n] if i < len(r) and str(r[i]).strip()]


def _share(vals: List[str], test) -> float:
    return sum(1 for v in vals if test(v)) / len(vals) if vals else 0.0


def _num(v: str) -> Optional[float]:
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _content_score(field: str, vals: List[str]) -> float:
    """A column's values that look like the field (6-digit PINs, emails, latitudes...)."""
    if not vals:
        return 0.0
    if field == "pincode":
        return 2.5 * _share(vals, lambda v: bool(_PIN.match(v.replace(" ", "").split(".")[0])))
    if field == "email":
        return 3.0 * _share(vals, lambda v: bool(_EMAIL.match(v)))
    if field == "phone":
        return 2.0 * _share(vals, lambda v: bool(_PHONE.match(v)) and not _PIN.match(v))
    if field == "latitude":
        return 1.5 * _share(vals, lambda v: (_num(v) is not None and 6 <= _num(v) <= 37 and "." in v))
    if field == "longitude":
        return 1.5 * _share(vals, lambda v: (_num(v) is not None and 68 <= _num(v) <= 98 and "." in v))
    if field in ("answer", "body"):
        avg = sum(len(v) for v in vals) / len(vals)
        return 1.5 if avg > 40 else 0.0
    if field == "question":
        return 2.0 * _share(vals, lambda v: v.strip().endswith("?"))
    if field == "required":
        return 1.5 * _share(vals, lambda v: norm(v) in ("y", "n", "yes", "no", "true", "false", "required",
                                                        "optional", "mandatory", "haan", "nahi", "1", "0"))
    return 0.0


def map_columns(kind: str, headers: List[str], rows: List[List[str]]) -> Tuple[Dict[str, Optional[str]], float]:
    """Each of the kind's fields -> one of the headers (or None), and how well the table fits the kind."""
    spec = KINDS[kind]
    scores: List[Tuple[float, str, int]] = []
    for field, _label, syn in spec["fields"]:
        for i, h in enumerate(headers):
            s = _header_score(h, syn) + _content_score(field, _values(rows, i))
            if s > 0.9:
                scores.append((s, field, i))
    scores.sort(key=lambda x: -x[0])
    mapping: Dict[str, Optional[str]] = {f: None for f, _, _ in spec["fields"]}
    used, total = set(), 0.0
    for s, field, i in scores:
        if mapping[field] is not None or i in used:
            continue
        mapping[field] = headers[i]
        used.add(i)
        total += s
    if not any(all(mapping.get(f) for f in group) for group in spec["needs_any"]):
        total *= 0.25
    return mapping, total


def missing(kind: str, mapping: Dict[str, Optional[str]]) -> List[str]:
    """The fields the kind needs that have no column, by label."""
    spec = KINDS[kind]
    if any(all(mapping.get(f) for f in group) for group in spec["needs_any"]):
        return []
    labels = dict((f, l) for f, l, _ in spec["fields"])
    return [" + ".join(labels[f] for f in group) for group in spec["needs_any"]]


def label_of(kind: str, field: str) -> str:
    return next((l for f, l, _ in KINDS[kind]["fields"] if f == field), field)


# --- Text without a table ---------------------------------------------------------------------------

_QA = re.compile(r"^\s*(?:q(?:uestion)?|prashn|sawal|प्रश्न|सवाल)\s*[\d.]*\s*[:.)-]\s*(.+)$", re.I)
_AA = re.compile(r"^\s*(?:a(?:ns(?:wer)?)?|uttar|jawab|उत्तर|जवाब)\s*[\d.]*\s*[:.)-]\s*(.+)$", re.I)


def faqs_from_text(text: str, headings: List[str]) -> List[List[str]]:
    """Question/answer pairs written out in text: "Q: ... A: ...", or a line ending in "?" and the text under it."""
    lines = [l.strip() for l in (text or "").splitlines()]
    pairs: List[List[str]] = []
    q: Optional[str] = None
    answer: List[str] = []

    def flush():
        if q and answer:
            pairs.append([q[:500], " ".join(answer)[:2000]])

    for line in lines:
        if not line:
            continue
        mq, ma = _QA.match(line), _AA.match(line)
        if mq or (line.endswith("?") and len(line) < 250 and not ma):
            flush()
            q, answer = (mq.group(1) if mq else line).strip(), []
        elif ma and q:
            answer.append(ma.group(1).strip())
        elif q is not None:
            answer.append(line)
    flush()
    return pairs[:500]


# The headings of a bot rulebook, the most specific first: (harness field, the words that name it).
HARNESS_SECTIONS: List[Tuple[str, List[str]]] = [
    ("handover_message", ["handover message", "handover text", "hand over message", "handoff message"]),
    ("blocked_phrases", ["never say", "never use", "blocked words", "blocked phrases", "blocked word", "banned words",
                         "banned phrases", "forbidden words", "words to avoid", "phrases to avoid", "do not say",
                         "don't say", "dont say", "kabhi mat bolo", "mat bolo", "कभी मत बोलो", "मत बोलो", "वर्जित शब्द"]),
    ("required_phrases", ["required phrases", "required phrase", "disclaimers", "disclaimer", "always include",
                          "must include", "mandatory text"]),
    ("blocked_topics", ["blocked topics", "topics to avoid", "avoid topics", "do not discuss", "don't discuss",
                        "never discuss", "never talk about", "off limits", "off-limits", "forbidden topics"]),
    ("allowed_topics", ["allowed topics", "topics", "talk about", "subjects"]),
    ("escalation_triggers", ["escalate", "escalation", "escalation keywords", "hand over", "handover", "hand off",
                             "send to a person", "to a person", "human handover", "insaan ko do", "इंसान को दें"]),
    ("dont_rules", ["don't", "dont", "don'ts", "donts", "do not", "never", "never do", "avoid", "must not",
                    "mat karein", "mat karo", "na karein", "न करें", "मत करें", "मत करो"]),
    ("do_rules", ["do", "do's", "dos", "always", "should", "must", "must do", "karein", "kya karein", "करें",
                  "क्या करें", "हमेशा"]),
    ("tone", ["tone", "tone of voice", "voice", "style", "lehja", "लहजा"]),
    ("persona", ["persona", "who you are", "identity", "about the bot", "bot persona", "character"]),
    ("language", ["language", "bhasha", "भाषा", "reply language"]),
    ("guidelines", ["guidelines", "general", "general rules", "rules", "notes", "instructions", "niyam", "नियम"]),
]
_HEAD_CLEAN = re.compile(r"^[\s#>*_\-•\d.)(]+|[\s:*_\-–—]+$")
_ITEM_CLEAN = re.compile(r"^\s*(?:[-*•·▪◦‣]|\d+[.)]|[a-z][.)])\s+", re.I)


def harness_section(heading: str) -> Optional[str]:
    """The harness field a rulebook heading names ("Don'ts", "## Never say:", "Tone"), or None."""
    h = _HEAD_CLEAN.sub("", (heading or "").strip()).lower().replace("’", "'")
    h = re.sub(r"\s+(rules?|list|section)$", "", h).strip()
    if not h or len(h) > 40:
        return None
    for field, names in HARNESS_SECTIONS:
        if h in names:
            return field
    return None


def guidelines_from_text(text: str) -> List[List[str]]:
    """
    A rulebook written out in text: rows of [harness field, rule], each rule under the heading it came
    after ("Don't" then "- promise income"), or written on one line ("Tone: friendly and short").
    """
    rows: List[List[str]] = []
    section: Optional[str] = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        head = harness_section(line)
        if head:
            section = head
            continue
        m = re.match(r"^\s*[#*_]*\s*([^:：]{2,40}?)\s*[:：]\s*(.+)$", line)
        if m and harness_section(m.group(1)):
            rows.append([harness_section(m.group(1)), m.group(2).strip()[:1000]])
            continue
        if section:
            item = _ITEM_CLEAN.sub("", line).strip().strip("\"'“”‘’")
            if item:
                rows.append([section, item[:1000]])
    return rows[:400]


def lines_with(text: str, pattern: re.Pattern) -> List[str]:
    return [m.group(0) for m in pattern.finditer(text or "")]


_PIN_IN_TEXT = re.compile(r"\b[1-9]\d{5}\b")
_EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


# --- The whole file ---------------------------------------------------------------------------------

def classify(parsed: dict, kind_hint: Optional[str] = None) -> dict:
    """
    What the file is: {"kind", "confidence" (0-1), "table" (index or None), "headers", "rows",
    "mapping", "missing", "alternatives": [(kind, score)], "derived": how a table was made from text}.
    `kind_hint` (from the question being asked, or the person) wins when the file fits it at all.
    """
    candidates: List[Tuple[float, str, int, dict]] = []
    for ti, t in enumerate(parsed.get("tables") or []):
        if not t["rows"]:
            continue
        for kind in KINDS:
            mapping, score = map_columns(kind, t["headers"], t["rows"])
            if kind == "brand" and len(t["headers"]) != 2:
                score *= 0.3
            if (kind == kind_hint and score == 0 and len(t["headers"]) == 1
                    and kind in ("categories", "documents", "dispositions", "team", "locations")):
                # A one-column list under a header we do not know, sent while that question was asked.
                first = {"categories": "search_keywords", "dispositions": "label"}.get(kind, KINDS[kind]["fields"][0][0])
                mapping = {f: None for f, _, _ in KINDS[kind]["fields"]}
                mapping[first] = t["headers"][0]
                score = 1.5
            if kind_hint == kind and score > 0:
                score += 2.5
            candidates.append((score, kind, ti, mapping))
    derived = None
    if not candidates or max(c[0] for c in candidates) < 3:
        # No table that fits: make one from the text.
        text = parsed.get("text") or ""
        pairs = faqs_from_text(text, parsed.get("headings") or [])
        made: List[Tuple[str, List[str], List[List[str]]]] = []
        rules = guidelines_from_text(text)
        if len({r[0] for r in rules}) >= 2 or (rules and kind_hint == "harness"):
            made.append(("harness", ["Kind of rule", "Rule"], rules))
        if len(pairs) >= 2 or (pairs and kind_hint == "faqs"):
            made.append(("faqs", ["Question", "Answer"], pairs))
        emails = list(dict.fromkeys(lines_with(text, _EMAIL_IN_TEXT)))
        if emails:
            made.append(("team", ["Email"], [[e] for e in emails[:200]]))
        pins = list(dict.fromkeys(lines_with(text, _PIN_IN_TEXT)))
        if pins and len(pins) >= 2 or (pins and kind_hint == "locations"):
            made.append(("locations", ["PIN code"], [[p] for p in pins[:MAX_PINS]]))
        items = [i for lst in parsed.get("lists") or [] for i in lst]
        if items:
            hint_kind = kind_hint if kind_hint in ("categories", "documents", "dispositions") else None
            made.append((hint_kind or "brand_facts", ["Item"], [[i] for i in items[:200]]))
        for kind, headers, rows in made:
            real = kind if kind in KINDS else "brand"
            if kind == "brand_facts":
                mapping, score = {"field": None, "value": "Item"}, 2.0 + (2.5 if kind_hint == "brand" else 0)
            elif kind == "harness":
                # A rulebook's headings say what it is more surely than a stray "?" line says FAQ.
                mapping = {"section": "Kind of rule", "rule": "Rule"}
                score = 6.0 + min(4, len({r[0] for r in rows})) + (2.5 if kind_hint == "harness" else 0)
            elif kind in ("categories", "documents", "dispositions"):
                first = KINDS[kind]["fields"][0][0] if kind != "categories" else "search_keywords"
                if kind == "dispositions":
                    first = "label"
                mapping = {f: None for f, _, _ in KINDS[kind]["fields"]}
                mapping[first] = "Item"
                score = 4.0
            else:
                mapping, score = map_columns(real, headers, rows)
                score += 1.0 + (2.5 if kind_hint == kind else 0)
            parsed.setdefault("tables", []).append({"name": "From the text", "headers": headers, "rows": rows})
            candidates.append((score, real, len(parsed["tables"]) - 1, mapping))
            derived = derived or kind
    if not candidates:
        return {"kind": None, "confidence": 0.0, "table": None, "headers": [], "rows": [], "mapping": {},
                "missing": [], "alternatives": [], "derived": None}
    candidates.sort(key=lambda c: -c[0])
    best = candidates[0]
    if kind_hint in KINDS:
        hinted = [c for c in candidates if c[1] == kind_hint and c[0] >= 2]
        if hinted:
            best = hinted[0]
    score, kind, ti, mapping = best
    table = parsed["tables"][ti]
    alts, seen = [], {kind}
    for s, k, _, _ in candidates:
        if k not in seen and s >= 2:
            alts.append((k, round(s, 2)))
            seen.add(k)
    return {"kind": kind, "confidence": round(min(1.0, score / 8.0), 2), "table": ti, "table_name": table["name"],
            "headers": table["headers"], "rows": table["rows"], "mapping": mapping, "missing": missing(kind, mapping),
            "alternatives": alts[:3], "derived": derived if table["name"] == "From the text" else None}


MAX_PINS = 1000


def remap(result: dict, parsed: dict, kind: str) -> dict:
    """The same file read as another kind (the person said what it is)."""
    best = None
    for ti, t in enumerate(parsed.get("tables") or []):
        mapping, score = map_columns(kind, t["headers"], t["rows"])
        if best is None or score > best[0]:
            best = (score, ti, mapping)
    if best is None:
        return {**result, "kind": kind, "mapping": {f: None for f, _, _ in KINDS[kind]["fields"]},
                "missing": missing(kind, {})}
    score, ti, mapping = best
    t = parsed["tables"][ti]
    return {**result, "kind": kind, "table": ti, "table_name": t["name"], "headers": t["headers"], "rows": t["rows"],
            "mapping": mapping, "missing": missing(kind, mapping), "confidence": round(min(1.0, score / 8.0), 2)}


def records(result: dict) -> List[Dict[str, str]]:
    """The rows as {field: value}, by the mapping."""
    headers = result.get("headers") or []
    idx = {f: headers.index(h) for f, h in (result.get("mapping") or {}).items() if h in headers}
    out = []
    for r in result.get("rows") or []:
        rec = {f: (r[i] if i < len(r) else "").strip() for f, i in idx.items()}
        if any(rec.values()):
            out.append(rec)
    return out


def sample(result: dict, n: int = 4) -> List[List[str]]:
    return [r[:8] for r in (result.get("rows") or [])[:n]]


# --- The person fixing the mapping in words -------------------------------------------------------

def kind_named(text: str) -> Optional[str]:
    """"this is a categories sheet" / "ye locations hain" -> the kind."""
    ws = set(re.findall(r"[a-z]+", (text or "").lower()))
    hits = [k for k, words in KIND_WORDS.items() if ws & words]
    return hits[0] if len(hits) == 1 else None


def mapping_fix(text: str, kind: str, headers: List[str]) -> Optional[Tuple[str, Optional[str]]]:
    """
    "pincode is Zip", "map Zip to pincode", "Zip = PIN code", "use Area for place name", "no latitude"
    -> (field, header or None). None when the sentence names no field and column.
    """
    t = (text or "").strip()
    if not t:
        return None
    fields = KINDS[kind]["fields"]

    def field_in(s: str) -> Optional[str]:
        s = norm(s)
        for f, label, syn in fields:
            if s in (norm(f), norm(label)) or s in [norm(x) for x in syn]:
                return f
        for f, label, syn in fields:
            if norm(label) and norm(label) in s or norm(f.replace("_", " ")) in s:
                return f
        return None

    def header_in(s: str) -> Optional[str]:
        s = norm(s)
        for h in headers:
            if norm(h) == s:
                return h
        close = difflib.get_close_matches(s, [norm(h) for h in headers], n=1, cutoff=0.8)
        if close:
            return next(h for h in headers if norm(h) == close[0])
        return None

    m = re.match(r"^\s*(?:no|none for|skip|clear|nahi)\s+(.+)$", t, re.I)
    if m:
        f = field_in(m.group(1))
        return (f, None) if f else None
    for pat, order in ((r"^\s*(?:map|use)\s+(?:column\s+)?(.+?)\s+(?:to|for|as)\s+(.+?)\s*$", "hf"),
                       (r"^\s*(.+?)\s*(?:=|->|→|:)\s*(.+?)\s*$", "?"),
                       (r"^\s*(.+?)\s+(?:is|hai|means|matlab)\s+(?:the\s+|column\s+)?(.+?)\s*$", "?")):
        m = re.match(pat, t, re.I)
        if not m:
            continue
        a, b = m.group(1).strip(" \"'“”"), m.group(2).strip(" \"'“”.")
        if order == "hf":
            h, f = header_in(a), field_in(b)
            if h and f:
                return f, h
            continue
        for x, y in ((a, b), (b, a)):
            f, h = field_in(x), header_in(y)
            if f and h:
                return f, h
    return None
