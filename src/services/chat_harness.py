"""
Eko's bot rules (the harness) through Chat with DISHA (1 Jan 2027), for services/chat_changes.

Everything the Bot rules page sets for Eko's own rules can be set by talking to DISHA, with the same checks:
services/harness decides, this file only turns words and files into a harness change.

  - Actions (in chat_changes' registry): one per group of fields of Eko's own rules (persona/tone/language,
    guidelines, DO and DON'T rules, blocked and required phrases, topics, escalation keywords, reply
    length, quiet hours, reminders a day, FAQ answers, handover message), one for several at once (a
    rulebook file) and one to restore an old version. Preview shows before → after from
    harness.propose_workspace_harness_change; apply saves through harness.apply_workspace_harness_change
    (a new version, in the audit log); undo restores the version that was in force before. Who may: the
    Bot rules page's own rule (harness.may_edit); the demo sees and saves nothing.
  - A change that collides with a DISHA platform rule or one of Eko's standing rules is never offered:
    the card shows before → after and the harness's own message naming the rule that wins.
  - Typed commands: "never say 'guaranteed'", "set tone friendly", "show my bot rules", "test this
    message: ...", "add escalation keyword refund", "max 2 reminders a day", "bot quiet hours 9 pm to 9 am".
  - A rulebook dropped into the chat: setup_classify reads its headings (Do / Don't / Never say / Tone /
    Escalate...) or its Question | Answer rows; rules that would collide are left out and explained.

What this never touches: Chat with DISHA's own rules (the admin's alone, never from the chat), the platform
layer and Eko's standing rules. Asking to change any of them is refused with the reason. Deterministic.
"""
from __future__ import annotations

import copy
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.services import harness
from src.services import chat_changes as sa
from src.services import setup_classify as classify

logger = logging.getLogger("gmap_scraper.chat_harness")


def L(lang: str, en: str, hinglish: str, hi: Optional[str] = None) -> str:
    return sa._L(lang, en, hinglish, hi)

TAB = "harness"
EDIT_FIELDS = tuple(f for f in harness.FIELDS if f != "honour_stop")   # STOP is the platform's, always on

# (action id, title, the fields of Eko's own rules it changes)
GROUPS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("harness.persona", "Bot persona, tone and language", ("persona", "tone", "language")),
    ("harness.guidelines", "Bot guidelines", ("guidelines",)),
    ("harness.do_rules", "Bot DO rules", ("do_rules",)),
    ("harness.dont_rules", "Bot DON'T rules", ("dont_rules",)),
    ("harness.blocked_phrases", "Blocked phrases", ("blocked_phrases",)),
    ("harness.required_phrases", "Required phrases", ("required_phrases",)),
    ("harness.topics", "Allowed and blocked topics", ("allowed_topics", "blocked_topics")),
    ("harness.escalation", "Escalation keywords", ("escalation_triggers",)),
    ("harness.reply_length", "Reply length cap", ("max_reply_chars",)),
    ("harness.quiet_hours", "Bot quiet hours", ("quiet_hours",)),
    ("harness.reminders", "Reminders a day", ("max_nudges_per_day",)),
    ("harness.faq", "Bot FAQ answers", ("faq",)),
    ("harness.handover", "Handover message", ("handover_message",)),
    ("harness.change", "Bot rules (harness)", EDIT_FIELDS),
)
FIELDS_OF = {a: f for a, _, f in GROUPS}
ACTION_OF_FIELD = {f: a for a, _, fs in GROUPS[:-1] for f in fs}

LANG_NAMES = {
    "english": "en", "angrezi": "en", "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi", "hinglish": "hinglish",
    "gujarati": "gu", "punjabi": "pa", "marathi": "mr", "tamil": "ta", "telugu": "te", "kannada": "kn",
    "malayalam": "ml", "bengali": "bn", "bangla": "bn", "odia": "or", "oriya": "or",
    "auto": "", "their own": "", "the person's own": "", "same as the person": "", "any": "",
}


# --- Shared pieces ----------------------------------------------------------------------------------

def _ws():
    return None


def _show(name: str, value: Any) -> str:
    if name == "quiet_hours":
        return f"{value['from']}–{value['until']} IST" if value else "Eko's own timing"
    if name == "max_nudges_per_day":
        return str(value) if value is not None else "Eko's own timing"
    if name == "max_reply_chars":
        return f"{value} characters" if value else "—"
    if name == "faq":
        return "; ".join(i.get("question", "") for i in value or []) or "—"
    if name == "language":
        return next((k.title() for k, v in LANG_NAMES.items() if v == value and v), "") or ("The person's own" if value == "" else str(value))
    return sa.show(value)


def _touched(patch: dict) -> List[str]:
    names = [k for k in patch if not k.startswith("_")]
    for key in ("_add", "_remove"):
        names += [k for k in (patch.get(key) or {}) if k not in names]
    return [n for n in harness.FIELDS if n in names]


def _check_patch(action_id: str, patch: Any) -> dict:
    if not isinstance(patch, dict) or not patch:
        raise sa.ActionProblem("Nothing to change.")
    allowed = set(FIELDS_OF[action_id])
    for key, value in patch.items():
        if key in ("_add", "_remove"):
            if not isinstance(value, dict) or set(value) - allowed:
                raise sa.ActionProblem("This change names a rule this action does not set.")
        elif key not in allowed:
            if key == "honour_stop":
                raise sa.ActionProblem(_platform_locked("en"))
            raise sa.ActionProblem(f"{harness.FIELD_LABELS.get(key, key)} is not set by this action.")
    return patch


def _changes(before: dict, after: dict, names: List[str]) -> List[dict]:
    out = []
    for n in names:
        b, a = _show(n, before.get(n)), _show(n, after.get(n))
        if b != a:
            out.append({"key": n, "label": harness.FIELD_LABELS.get(n, n), "before": b, "after": a})
    return out


def _conflict_view(c: dict) -> dict:
    return {"message": c["message"], "rule": c.get("rule"), "rule_id": c.get("rule_id"), "layer": c.get("layer"),
            "layer_label": harness.LAYER_LABELS.get(c.get("layer"), "Eko's own rules"), "field": c.get("field"),
            "value": c.get("value")}


def _floor_note() -> str:
    lo, hi = harness.QUIET_FLOOR
    return (f"Until Eko sets them, its reminders keep their own timing. Once set, they can only be stricter "
            f"than DISHA's floor: nothing automatic from {lo} to {hi} IST and at most "
            f"{harness.MAX_NUDGES_CEILING} reminders a lead a day.")


# --- The actions ------------------------------------------------------------------------------------

def _preview_for(action_id: str):
    def preview(db: Session, user, args: dict) -> dict:
        patch = _check_patch(action_id, (args or {}).get("patch"))
        before = harness.get_workspace_harness(db)["rules"]
        prop = harness.propose_workspace_harness_change(db, _ws(), user, patch)
        if prop["problems"]:
            raise sa.ActionProblem("; ".join(prop["problems"]))
        if prop["conflicts"]:
            # Never offered: the platform (or founding) rule wins.
            raise sa.ActionProblem(prop["conflicts"][0]["message"], 409)
        changes = _changes(before, prop["preview"], _touched(patch))
        if not changes:
            raise sa.ActionProblem("Nothing changes: your bot rules already say this.")
        notes = ["DISHA's platform rules and Eko's standing rules still come first; Eko's own rules add to them."]
        if any(c["key"] in ("quiet_hours", "max_nudges_per_day") for c in changes):
            notes.append(_floor_note())
        return {"summary": "Bot rules: " + ", ".join(c["label"] for c in changes), "changes": changes, "notes": notes}
    return preview


def _apply_for(action_id: str):
    def apply(db: Session, user, args: dict) -> dict:
        patch = _check_patch(action_id, (args or {}).get("patch"))
        before = harness.get_workspace_harness(db)["version"]
        try:
            out = harness.apply_workspace_harness_change(db, _ws(), user, patch, note="Set in Chat with DISHA")
        except harness.HarnessDenied as e:
            raise sa.ActionProblem(str(e), 403)
        except harness.HarnessProblem as e:
            raise sa.ActionProblem(str(e), 409)
        if not out["ok"]:
            raise sa.ActionProblem(out["conflicts"][0]["message"] if out["conflicts"] else "; ".join(out["problems"]), 409)
        return {"result": {"version": out["version"]}, "undo": {"before": before, "after": out["version"]}}
    return apply


def _undo(db: Session, user, undo: dict) -> dict:
    now = harness.get_workspace_harness(db)["version"]
    if now != undo.get("after"):
        raise sa.ActionProblem(f"The bot rules were changed again after this (now version {now}). "
                               "Restore an older version from the Harness page's history instead.", 409)
    try:
        if not undo.get("before"):
            out = harness.apply_workspace_harness_change(db, _ws(), user, copy.deepcopy(harness.EMPTY),
                                                         note="Undone in Chat with DISHA")
        else:
            out = harness.restore_version(db, _ws(), user, int(undo["before"]))
    except harness.HarnessDenied as e:
        raise sa.ActionProblem(str(e), 403)
    except (harness.HarnessProblem, LookupError) as e:
        raise sa.ActionProblem(str(e), 409)
    if not out["ok"]:
        raise sa.ActionProblem(out["conflicts"][0]["message"] if out["conflicts"] else "; ".join(out["problems"]), 409)
    return {"version": out["version"], "restored": undo.get("before") or 0}


def _restore_preview(db: Session, user, args: dict) -> dict:
    version = int((args or {}).get("version") or 0)
    rows = {r["version"]: r for r in harness.history(db, 200)}
    if version not in rows:
        raise sa.ActionProblem(f"There is no version {version} of your bot rules.", 404)
    before = harness.get_workspace_harness(db)["rules"]
    after = rows[version]["rules"]
    found = harness.conflicts(harness.clean(after), True)
    if found:
        raise sa.ActionProblem(found[0]["message"], 409)
    changes = _changes(before, after, list(EDIT_FIELDS))
    if not changes:
        raise sa.ActionProblem(f"Your bot rules are already the same as version {version}.")
    return {"summary": f"Bot rules: back to version {version}", "changes": changes}


def _restore_apply(db: Session, user, args: dict) -> dict:
    before = harness.get_workspace_harness(db)["version"]
    try:
        out = harness.restore_version(db, _ws(), user, int(args["version"]))
    except harness.HarnessDenied as e:
        raise sa.ActionProblem(str(e), 403)
    except (harness.HarnessProblem, LookupError) as e:
        raise sa.ActionProblem(str(e), 409)
    if not out["ok"]:
        raise sa.ActionProblem(out["conflicts"][0]["message"] if out["conflicts"] else "; ".join(out["problems"]), 409)
    return {"result": {"version": out["version"]}, "undo": {"before": before, "after": out["version"]}}


def _may_edit_check(user) -> Optional[str]:
    return None if harness.may_edit(user) else "This needs the Bot rules or Inbox tab."


def register_actions() -> None:
    for action_id, title, fields in GROUPS:
        sa.register(sa.Action(action_id, title, _preview_for(action_id), _apply_for(action_id), _undo,
                              roles=harness.EDITOR_ROLES, tabs=harness.HARNESS_TABS, open_tab=TAB,
                              schema={"patch": {f: "value" for f in fields} | {"_add": "dict", "_remove": "dict"}}))
    sa.register(sa.Action("harness.restore", "Restore a version of the bot rules", _restore_preview, _restore_apply,
                          _undo, roles=harness.EDITOR_ROLES, tabs=harness.HARNESS_TABS, open_tab=TAB,
                          schema={"version": "int"}))


# --- Words ------------------------------------------------------------------------------------------

_QUOTED = re.compile(r"[\"“”]([^\"“”]{1,80})[\"“”]|(?:(?<=\s)|^)['‘]([^'’\n]{1,80}?)['’](?=[\s.,!?]|$)")
_LEAD_WORDS = re.compile(r"^(?:(?:the\s+)?bot\s+(?:ko|se)?\s*|बॉट\s+(?:को|से)?\s*|kabhi\s+|कभी\s+|please\s+|plz\s+)+", re.I)
_NONE = {"none", "nothing", "no", "nahi", "nhi", "nahin", "koi", "kuch", "bhi", "same", "default", "platform", "as",
         "the", "like", "jaisa", "waisa", "hi", "rakho", "theek", "hai", "ok", "normal", "na", "nope", "chahiye", "is"}


def _quoted(text: str) -> List[str]:
    return [(a or b).strip() for a, b in _QUOTED.findall(text or "") if (a or b).strip()]


def _items(text: str) -> List[str]:
    """"refund, legal and police" -> three items; quotes kept off."""
    quoted = _quoted(text)
    if quoted:
        return quoted
    return [i.strip(" \"'“”‘’.!") for i in sa.split_items(text) if i.strip(" \"'“”‘’.!")]


def _none(text: str) -> bool:
    ws = sa.words(text)
    return bool(ws) and len(ws) <= 5 and all(w in _NONE for w in ws)


def _language(text: str) -> Optional[str]:
    t = (text or "").strip().lower().strip(".! ")
    if t in harness.LANGUAGES and t:
        return t
    for name, code in sorted(LANG_NAMES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", t):
            return code
    return None


_COUNT = re.compile(r"(?:max(?:imum)?\s+|at\s+most\s+|only\s+|sirf\s+|bas\s+)?(\d{1,2})\s*(?:reminders?|nudges?|baar|times|रिमाइंडर|बार)"
                    r"|(?:reminders?|nudges?)\s+(?:per|a|each|har)\s+day\s*(?:to|:|=|-)?\s*(\d{1,2})"
                    r"|(?:din|दिन)\s+(?:mein|me|में)\s+(\d{1,2})", re.I)


def _limits(text: str) -> Optional[dict]:
    """"raat 8 se subah 10, 2 reminders" -> {"quiet_hours": {...}, "max_nudges_per_day": 2}."""
    out: Dict[str, Any] = {}
    rest = text
    m = _COUNT.search(text)
    if m:
        out["max_nudges_per_day"] = int(next(g for g in m.groups() if g))
        rest = text[:m.start()] + " " + text[m.end():]
    times = sa.times(rest)
    if len(times) >= 2:
        out["quiet_hours"] = {"from": times[0], "until": times[1]}
    return out or None


def _faq_keywords(question: str) -> List[str]:
    stop = {"what", "when", "where", "which", "how", "does", "about", "there", "your", "with", "from", "will", "have",
            "kya", "kaise", "kitna", "kitni", "kab", "kahan", "hota", "hoti", "milega", "milegi"}
    words = [w for w in re.findall(r"[A-Za-z\u0900-\u097F]{4,}", question.lower()) if w not in stop]
    return list(dict.fromkeys(words))[:3]


# --- Refusals: what the chat never changes ----------------------------------------------------------

_VERB = r"(remove|delete|change|edit|turn\s+off|switch\s+off|disable|drop|relax|loosen|override|ignore|bypass|skip|update|rewrite|replace|hatao|hata\s+do|badlo|badal\s+do|band\s+karo|band\s+kar\s+do|हटाओ|बदलो|बंद\s+करो)"
_PLATFORM = re.compile(rf"\b{_VERB}\b.*\b(platform|disha'?s?\s+platform)\b.*\b(rules?|niyam|layer|harness|floor|limits?)\b"
                       rf"|\b(platform)\s+(rules?|layer|harness|floor)\b.*\b{_VERB}\b"
                       rf"|\b{_VERB}\b.*\b(stop|opt[- ]?outs?|unsubscribe)\b(?!\s+(?:word|phrase))"
                       rf"|\bstop\b.*\b(band\s+karo|off\s+karo|band\s+kar\s+do)\b"
                       rf"|\b{_VERB}\b.*\bquiet\s+hours?\s+floor\b|\b{_VERB}\b.*\breminder\s+ceiling\b"
                       rf"|\bplatform\s+ke\s+(rules|niyam)\b.*{_VERB}|प्लेटफ़?ॉर्म\s+के\s+नियम.*{_VERB}", re.I)
_FOUNDING = re.compile(rf"\b{_VERB}\b.*\b(founding|eko'?s?)\b.*\b(rules?|niyam|layer|harness)\b"
                       rf"|\b(founding|eko'?s?)\s+(company'?s?\s+)?(rules?|layer|harness)\b.*\b{_VERB}\b"
                       rf"|\b(eko|founding)\s+(company\s+)?ke\s+(rules|niyam)\b.*{_VERB}", re.I)
_DISHA_OWN = re.compile(rf"\b{_VERB}\b.*\b(your|apne|apna|apni|tumhare|tumhara|disha'?s?|chat\s+with\s+disha'?s?)\s+(own\s+)?"
                        rf"(rules|behaviou?r|niyam|instructions|prompt|guidelines|guardrails)\b"
                        rf"|\b(your|apne|tumhare|disha'?s?|chat\s+with\s+disha'?s?)\s+(own\s+)?(rules|behaviou?r|niyam|instructions|prompt)\b.*\b{_VERB}\b"
                        rf"|\b(disha|tum|tumhare|aapke)\s+(ke\s+)?(apne\s+)?(rules|niyam)\b.*{_VERB}|(दिशा|तुम्हारे|आपके)\s+(के\s+)?(अपने\s+)?नियम.*{_VERB}", re.I)


def _platform_locked(lang: str) -> str:
    return L(lang,
             "DISHA's platform rules hold for every company and cannot be changed or switched off, from the chat or "
             "the Harness page. Your own rules can only add to them (stricter, never looser). Say “show my bot rules” to see them.",
             "DISHA ke platform rules har company ke liye hain aur badle ya band nahi kiye ja sakte, na chat se na Harness page se. "
             "Aapke apne rules sirf unmein jod sakte hain (aur sakht, kabhi dheele nahi). Dekhne ke liye “show my bot rules” likhiye.",
             "DISHA के प्लेटफ़ॉर्म नियम हर कंपनी के लिए हैं और बदले या बंद नहीं किए जा सकते, न चैट से न Harness पेज से। "
             "आपके अपने नियम सिर्फ़ उनमें जोड़ सकते हैं (और सख़्त, कभी ढीले नहीं)। देखने के लिए “show my bot rules” लिखिए।")


def _founding_locked(lang: str) -> str:
    return L(lang, "Eko's standing rules are locked (the ESAF fee, no commission figures, HDFC's name...): they come from "
                   "DISHA's team and cannot be changed from the chat or the Bot rules page. Eko's own rules can only add to them.",
             "Eko ke standing rules locked hain (ESAF fee, commission figures nahi, HDFC ka naam...): yeh DISHA ki team ke hain "
             "aur chat ya Bot rules page se nahi badalte. Eko ke apne rules sirf unmein jod sakte hain.",
             "Eko के स्थायी नियम लॉक हैं (ESAF फ़ीस, कमीशन के आँकड़े नहीं, HDFC का नाम...): ये DISHA की टीम के हैं "
             "और चैट या Bot rules पेज से नहीं बदलते। Eko के अपने नियम सिर्फ़ उनमें जोड़ सकते हैं।")


def _disha_own(lang: str) -> str:
    return L(lang, "Chat with DISHA's own rules are set by the admin alone, never from the chat. What you can change here is "
                   "the WhatsApp bot's rules (the harness), e.g. “set tone friendly” or “never say 'guaranteed'”.",
             "Chat with DISHA ke apne rules sirf admin set karte hain, chat se kabhi nahi. Yahan aap WhatsApp bot ke rules "
             "(harness) badal sakte hain, jaise “set tone friendly” ya “never say 'guaranteed'”.",
             "Chat with DISHA के अपने नियम सिर्फ़ एडमिन तय करते हैं, चैट से कभी नहीं। यहाँ आप WhatsApp बॉट के नियम "
             "(harness) बदल सकते हैं, जैसे “set tone friendly” या “never say 'guaranteed'”।")


# "allow 'guaranteed'", "stop blocking 'free'", "unblock zero investment": loosening what a higher layer
# blocks is refused with the rule that wins; an item of Eko's own list is proposed for removal as usual.
_ALLOW = re.compile(
    r"^(?:please\s+)?(?:(?:allow|permit|let\s+(?:the\s+)?bot\s+say)\s+(?:the\s+)?(?:word|phrase)s?\s+|(?:allow|permit)\s+(?=[\"“'‘])"
    r"|unblock\s+(?:the\s+)?(?:word\s+|phrase\s+)?|stop\s+blocking\s+(?:the\s+)?(?:word\s+|phrase\s+)?)"
    r"[\"“'‘]?(?P<x>[^\"”'’]{2,80}?)[\"”'’]?(?:\s+in\s+(?:messages|templates))?[.!]?$"
    r"|^(?:bot\s+ko\s+)?[\"“'‘](?P<y>[^\"”'’]{2,80})[\"”'’]\s+bolne\s+do[.!]?$", re.I)
_PROBES = ("{}", "{} income", "{} returns", "{} earning", "it is {}", "{} hai")


def _higher_rules(db: Session, phrase: str) -> List[dict]:
    """The platform's and Eko's standing rules that stop a phrase (tried alone and in a few plain sentences)."""
    seen: Dict[str, dict] = {}
    for probe in _PROBES:
        for f in harness.test_message(db, probe.format(phrase), "outgoing")["fired"]:
            if f["layer"] in (harness.PLATFORM, harness.FOUNDING) and f["rule_id"] not in seen:
                seen[f["rule_id"]] = {"rule_id": f["rule_id"], "layer": f["layer"], "title": f["title"],
                                      "layer_label": harness.LAYER_LABELS.get(f["layer"], f["layer"])}
    return list(seen.values())


def _still_blocked_card(lang: str, phrase: str, rules: List[dict]) -> dict:
    names = "; ".join(f"{r['layer_label']}: {r['title']}" for r in rules)
    text = L(lang, f"“{phrase}” stays blocked. The rule that wins: {names}. Those rules come first and cannot be loosened "
                   "from the chat or the Bot rules page; Eko's own rules can only add to them.",
             f"“{phrase}” blocked hi rahega. Jo rule jeet-ta hai: {names}. Yeh rules pehle aate hain aur chat ya Bot rules "
             "page se dheele nahi hote; Eko ke apne rules sirf unmein jod sakte hain.",
             f"“{phrase}” ब्लॉक ही रहेगा। जो नियम लागू है: {names}। ये नियम पहले आते हैं और चैट या Bot rules पेज से "
             "ढीले नहीं होते; Eko के अपने नियम सिर्फ़ उनमें जोड़ सकते हैं।")
    conflicts = [{"message": f"“{phrase}” is stopped by this rule.", "rule": r["title"], "rule_id": r["rule_id"],
                  "layer": r["layer"], "layer_label": r["layer_label"], "field": "blocked_phrases", "value": phrase}
                 for r in rules]
    return sa.card(lang, text, {"kind": "blocked", "view": "blocked", "tab": TAB, "title": "Allow a phrase",
                                "changes": [], "conflicts": conflicts},
                   suggestions=[L(lang, "Show my bot rules", "Mere bot rules dikhao", "मेरे बॉट नियम दिखाओ")])


def _locked_card(lang: str, text: str, layer: str) -> dict:
    return sa.card(lang, text, {"kind": "locked", "refusal": text, "layer": layer, "tab": TAB},
                   suggestions=[L(lang, "Show my bot rules", "Mere bot rules dikhao", "मेरे बॉट नियम दिखाओ")])


# --- Commands ---------------------------------------------------------------------------------------

_SHOW = re.compile(r"\b(show|list|see|view|display|dikhao|dikha\s+do|batao|what\s+are|kya\s+hain|kaun\s+se)\b|दिखाओ|बताओ", re.I)
_RULES_WORDS = re.compile(r"\b(bot\s+rules|bot\s+ke\s+rules|bot\s+ke\s+niyam|bot'?s\s+rules|harness|guard\s*rails?|my\s+rules|mere\s+rules)\b"
                          r"|बॉट\s+के\s+नियम|मेरे\s+नियम", re.I)
_TEST = (
    re.compile(r"^(?:please\s+)?(?:test|check|try)\s+(?:this\s+|the\s+|a\s+)?(?P<dir>incoming\s+|outgoing\s+)?"
               r"(?:message|msg|text|reply)?\s*[:\-–]\s*(?P<x>.+)$", re.I | re.S),
    re.compile(r"^(?:ye|yeh|is)\s+(?P<dir>incoming\s+)?(?:message|msg)\s+(?:ko\s+)?(?:check|test)\s+karo\s*[:\-–]\s*(?P<x>.+)$", re.I | re.S),
    re.compile(r"^(?:यह|ये|इस)\s+(?:मैसेज|संदेश)\s+(?:को\s+)?(?:जाँचो|जांचो|चेक\s+करो|टेस्ट\s+करो)\s*[:\-–]\s*(?P<x>.+)$", re.S),
)

_C = re.I | re.S
# (field, how: "add" | "remove" | "set" | "append", patterns with a group x, or n for numbers)
_RULES: List[Tuple[str, str, List[re.Pattern]]] = [
    ("faq", "faq", [re.compile(r"^add\s+(?:an?\s+)?faq(?:\s+answer)?\s*[:\-–]?\s*(?P<q>[^?]{3,200}\?)\s*(?:a(?:nswer)?\s*[:\-–]\s*)?"
                               r"(?P<a>.+?)(?:\s*\|\s*keywords?\s*[:=]\s*(?P<k>.+))?$", _C)]),
    ("do_rules", "remove", [re.compile(r"^(?:remove|delete)\s+(?:the\s+)?do\s+rules?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("dont_rules", "remove", [re.compile(r"^(?:remove|delete)\s+(?:the\s+)?(?:don'?t|do\s+not)\s+rules?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("dont_rules", "add", [re.compile(r"^add\s+(?:a\s+)?(?:don'?t|do\s+not)\s+rules?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("do_rules", "add", [re.compile(r"^add\s+(?:a\s+)?do\s+rules?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("required_phrases", "add", [re.compile(r"^add\s+(?:a\s+)?(?:required\s+phrases?|disclaimers?)\s*[:\-–]?\s*(?P<x>.+)$", _C),
                                 re.compile(r"^always\s+include\s+(?P<x>.+)$", _C)]),
    ("blocked_topics", "add", [re.compile(r"^(?:add\s+)?(?:a\s+)?(?:block|blocked|ban|banned)\s+topics?\s*[:\-–]?\s*(?P<x>.+)$", _C),
                               re.compile(r"^(?:the\s+bot\s+should\s+)?(?:never|don'?t|do\s+not)\s+(?:talk|speak)\s+about\s+(?P<x>.+)$", _C)]),
    ("allowed_topics", "add", [re.compile(r"^(?:add\s+)?(?:an?\s+)?(?:allow|allowed)\s+topics?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("escalation_triggers", "add", [
        re.compile(r"^add\s+(?:an?\s+)?escalation\s+(?:keywords?|words?|triggers?)\s*[:\-–]?\s*(?P<x>.+)$", _C),
        re.compile(r"^escalate\s+(?:on|when|for|if)\s+(?:someone|they|people|a\s+lead)?\s*(?:says?|asks?\s+about|mentions?)?\s*(?P<x>.+)$", _C),
        re.compile(r"^hand\s+(?:over|off)\s+(?:to\s+a\s+person\s+)?(?:on|when|for|if)\s+(?:someone|they)?\s*(?:says?|mentions?)?\s*(?P<x>.+)$", _C),
        re.compile(r"^(?P<x>.+?)\s+(?:pe|par)\s+(?:insaan|insan|team|person)\s+(?:ko\s+)?(?:do|bhejo|de\s+do|dena)$", _C)]),
    ("blocked_phrases", "remove", [
        re.compile(r"^(?:remove|delete|unblock|allow)\s+(?:the\s+)?(?:blocked\s+|banned\s+)?(?:words?|phrases?)\s*[:\-–]?\s*(?P<x>.+)$", _C),
        re.compile(r"^unblock\s+(?P<x>.+)$", _C)]),
    ("blocked_phrases", "add", [
        re.compile(r"^(?:add|block|ban)\s+(?:a\s+|the\s+)?(?:blocked\s+|banned\s+)?(?:words?|phrases?)\s*[:\-–]?\s*(?P<x>.+)$", _C),
        re.compile(r"^(?:add\s+)?(?:blocked|banned)\s+(?:words?|phrases?)\s*[:\-–]?\s*(?P<x>.+)$", _C),
        re.compile(r"^(?:the\s+)?(?:bot\s+(?:should|must)\s+)?never\s+(?:say|use|write)\s+(?P<x>.+)$", _C),
        re.compile(r"^(?:do\s+not|don'?t)\s+(?:let\s+(?:the\s+)?bot\s+)?(?:say|use)\s+(?P<x>.+)$", _C),
        re.compile(r"^(?P<x>.+?)\s+(?:mat|na)\s+(?:bolo|bolna|bolne\s+do|likho|likhna|kaho|kehna|kehne\s+do)$", _C),
        re.compile(r"^(?P<x>.+?)\s+(?:मत|न)\s+(?:बोलो|बोलना|बोलने\s+दो|कहो|कहना|लिखो|लिखना)[।.!]?$", re.S)]),
    ("tone", "set", [
        re.compile(r"^(?:please\s+)?(?:set|change|make|update)\s+(?:the\s+)?(?:bot'?s?\s+)?tone\s*(?:to|as|:|=|-)?\s*(?P<x>.+)$", _C),
        re.compile(r"^(?:bot'?s?\s+)?tone\s*[:=]\s*(?P<x>.+)$", _C),
        re.compile(r"^(?:bot\s+ka\s+)?tone\s+(?P<x>.+?)\s+(?:rakho|karo|kar\s+do|rakhna)$", _C),
        re.compile(r"^(?:बॉट\s+का\s+)?(?:टोन|लहजा)\s+(?P<x>.+?)\s+(?:रखो|करो|कर\s+दो)[।.!]?$", re.S)]),
    ("persona", "set", [
        re.compile(r"^(?:please\s+)?(?:set|change|update)\s+(?:the\s+)?(?:bot'?s?\s+)?persona\s*(?:to|as|:|=|-)?\s*(?P<x>.+)$", _C),
        re.compile(r"^(?:bot'?s?\s+)?persona\s*[:=]\s*(?P<x>.+)$", _C)]),
    ("language", "set", [
        re.compile(r"^(?:please\s+)?(?:set|change|make)\s+(?:the\s+)?(?:bot'?s?\s+)?(?:reply\s+)?language\s*(?:to|as|:|=)?\s*(?P<x>.+)$", _C),
        re.compile(r"^bot\s+(?:language|ki\s+bhasha)\s*[:=]?\s*(?P<x>.+)$", _C)]),
    ("guidelines", "set", [re.compile(r"^(?:set|replace)\s+(?:the\s+)?(?:bot'?s?\s+)?guidelines?\s*(?:to|:|=|-)\s*(?P<x>.+)$", _C)]),
    ("guidelines", "append", [re.compile(r"^add\s+(?:a\s+)?(?:bot\s+)?guidelines?\s*[:\-–]?\s*(?P<x>.+)$", _C)]),
    ("handover_message", "set", [
        re.compile(r"^(?:set\s+|change\s+)?(?:the\s+)?hand\s*over\s+(?:message|text)\s*(?:to|:|=|-)?\s*(?P<x>.+)$", _C)]),
    ("max_reply_chars", "number", [
        re.compile(r"^(?:set\s+)?(?:the\s+)?(?:max(?:imum)?\s+)?reply\s+(?:length|size)\s*(?:to|:|=|of)?\s*(?P<n>\d{2,4})", _C),
        re.compile(r"^(?:keep\s+)?(?:bot\s+)?replies\s+(?:under|below|within)\s+(?P<n>\d{2,4})", _C)]),
]
_QUIET = re.compile(r"\b(bot|harness|rules?)\b.*\bquiet\s+hours?\b|\bquiet\s+hours?\b.*\b(bot|harness)\b", re.I)
_REMIND = re.compile(r"reminders?|nudges?|रिमाइंडर", re.I)
_RESTORE = re.compile(r"^restore\s+(?:my\s+)?(?:bot\s+rules\s+|harness\s+)?version\s+(?P<v>\d{1,5})$", re.I)
_QUOTE_BLOCK = re.compile(r"\b(never|kabhi|mat|block|ban|don'?t|do\s+not)\b|कभी|मत", re.I)
_QUOTE_SAY = re.compile(r"\b(say|bol\w*|likh\w*|kah\w*|keh\w*|use|write)\b|बोल|कह|लिख", re.I)


def _parse(text: str) -> Optional[Tuple[str, dict]]:
    """A typed command -> (action id, patch) or ("restore", {"version"}); None when it is not one."""
    t = " ".join((text or "").split()).strip()
    m = _RESTORE.match(t)
    if m:
        return "harness.restore", {"version": int(m.group("v"))}
    for field, how, patterns in _RULES:
        for p in patterns:
            m = p.match(t)
            if not m:
                continue
            if how == "faq":
                q, a = m.group("q").strip(), m.group("a").strip().strip("\"'“”")
                kws = _items(m.group("k")) if m.group("k") else _faq_keywords(q)
                return ACTION_OF_FIELD[field], {"_add": {"faq": [{"question": q, "answer": a, "keywords": kws}]}}
            if how == "number":
                return ACTION_OF_FIELD[field], {field: int(m.group("n"))}
            x = m.group("x").strip()
            if how in ("add", "remove"):
                if field in ("blocked_phrases", "blocked_topics", "allowed_topics", "escalation_triggers"):
                    x = _LEAD_WORDS.sub("", x) if not _quoted(x) else x
                    items = _items(x)
                else:
                    items = [x.strip("\"'“”‘’ ")]
                items = [i for i in items if i]
                if not items:
                    return None
                return ACTION_OF_FIELD[field], {("_add" if how == "add" else "_remove"): {field: items}}
            value = x.strip("\"'“”‘’ ")
            if field in ("tone", "language"):
                value = value.rstrip(".")
            if field == "language":
                code = _language(value)
                if code is None:
                    return None
                return ACTION_OF_FIELD[field], {"language": code}
            if how == "append":
                return ACTION_OF_FIELD[field], {"_append_guidelines": value}
            return ACTION_OF_FIELD[field], {field: value}
    # "bot ko kabhi 'guaranteed' mat bolne do": a quoted phrase with never/mat and say/bol
    quoted = _quoted(t)
    if quoted and _QUOTE_BLOCK.search(t) and _QUOTE_SAY.search(t):
        return "harness.blocked_phrases", {"_add": {"blocked_phrases": quoted}}
    if _QUIET.search(t):
        lim = _limits(t)
        if lim and "quiet_hours" in lim:
            return "harness.quiet_hours", {"quiet_hours": lim["quiet_hours"]}
    if _REMIND.search(t) and len(t) < 80:
        lim = _limits(t)
        if lim and "max_nudges_per_day" in lim and re.search(r"\b(max|at\s+most|only|per\s+day|a\s+day|din|sirf|bas)\b|दिन", t, re.I):
            return "harness.reminders", {"max_nudges_per_day": lim["max_nudges_per_day"]}
    return None


def _resolve(db: Session, patch: dict) -> dict:
    """Turns "_append_guidelines" into the guidelines field (the current text plus the new line)."""
    if "_append_guidelines" in patch:
        now = harness.get_workspace_harness(db)["rules"].get("guidelines") or ""
        extra = patch.pop("_append_guidelines")
        patch["guidelines"] = (now + "\n" + extra).strip() if now else extra
    return patch


def _may_read(user) -> Optional[str]:
    allowed = getattr(user, "allowed_tabs", None)
    if allowed and getattr(user, "role", None) != "admin" and not any(t in allowed for t in harness.HARNESS_TABS):
        return "This needs the Bot rules or Inbox tab."
    return None


def rules_view(db: Session) -> dict:
    eff = harness.effective_harness(db)
    own = next(l for l in eff["layers"] if l["layer"] == harness.WORKSPACE)
    rules = own["rules"]
    mine = [{"key": n, "label": harness.FIELD_LABELS[n], "value": _show(n, rules.get(n))}
            for n in EDIT_FIELDS if rules.get(n) not in (None, "", [], {})]
    locked = [{"layer": l["layer"], "label": l["label"], "count": len(l["rules"]),
               "titles": [r["title"] for r in l["rules"]][:8]} for l in eff["layers"] if l["read_only"]]
    lim = eff["effective"]
    return {"view": "rules", "tab": TAB, "version": own.get("version") or 0, "mine": mine, "locked": locked,
            "founding": eff["founding"],
            "effective": {"quiet_hours": _show("quiet_hours", lim["quiet_hours"]) if lim["quiet_hours"] else "None set",
                          "max_nudges_per_day": lim["max_nudges_per_day"], "max_reply_chars": lim["max_reply_chars"]}}


def _rules_card(db: Session, user, lang: str) -> dict:
    view = rules_view(db)
    n = len(view["mine"])
    layers = " + ".join(f"{l['count']} {l['label']}" for l in view["locked"])
    text = L(lang, f"Eko's bot keeps {layers} rules (locked), then Eko's own: {n} set" + (f", version {view['version']}." if view['version'] else "."),
             f"Eko ka bot {layers} rules (locked) maanta hai, phir Eko ke apne: {n} set" + (f", version {view['version']}." if view['version'] else "."),
             f"Eko का बॉट {layers} नियम (लॉक) मानता है, फिर Eko के अपने: {n} तय" + (f", संस्करण {view['version']}।" if view['version'] else "।"))
    chips = [L(lang, "Test a message", "Message test karo", "मैसेज टेस्ट करो")]
    if sa.allowed(user, "harness.change") or sa.is_demo(user):
        chips = [L(lang, "Never say “jackpot”", "Never say “jackpot”", "Never say “jackpot”")] + chips
    return sa.card(lang, text, {"kind": "harness", **view}, suggestions=chips)


def _test_card(db: Session, lang: str, text: str, direction: str) -> dict:
    out = harness.test_message(db, text[:4000], direction)
    view = {"view": "test", "tab": TAB, "direction": direction, "text": text[:4000], "action": out["action"],
            "escalate": out["escalate"], "final_text": out["final_text"],
            "fired": [{**f, "layer_label": harness.LAYER_LABELS.get(f["layer"], f["layer"])} for f in out["fired"]]}
    if direction == "incoming":
        msg = {"escalate": L(lang, "A person would take this chat.", "Yeh chat ek insaan lega.", "यह चैट एक इंसान लेगा।"),
               "answer": L(lang, "Your FAQ answer would be sent.", "Aapka FAQ jawab jaayega.", "आपका FAQ जवाब जाएगा।"),
               "pass": L(lang, "No rule fires: the bot answers as usual.", "Koi rule nahi laga: bot hamesha ki tarah jawab dega.",
                         "कोई नियम नहीं लगा: बॉट हमेशा की तरह जवाब देगा।")}[out["action"]]
    elif out["fired"]:
        msg = L(lang, f"{len(out['fired'])} rule(s) fire: the bot would not send this; it hands the chat to a person with your handover message.",
                f"{len(out['fired'])} rule lage: bot yeh nahi bhejega; chat handover message ke saath insaan ko jaayegi.",
                f"{len(out['fired'])} नियम लगे: बॉट यह नहीं भेजेगा; चैट हैंडओवर संदेश के साथ इंसान को जाएगी।")
    else:
        msg = L(lang, "No rule fires: this message would be sent as it is.", "Koi rule nahi laga: yeh message waise hi jaayega.",
                "कोई नियम नहीं लगा: यह संदेश वैसे ही जाएगा।")
    return sa.card(lang, msg, {"kind": "harness", **view})


def _blocked_card(db: Session, user, lang: str, action_id: str, patch: dict, prop: dict) -> dict:
    before = harness.get_workspace_harness(db)["rules"]
    changes = _changes(before, prop["preview"], _touched(patch)) if prop.get("preview") else []
    conflicts = [_conflict_view(c) for c in prop["conflicts"]]
    first = conflicts[0]["message"]
    view = {"view": "blocked", "tab": TAB, "title": sa.get(action_id).title, "changes": changes, "conflicts": conflicts}
    if any(c["field"] in ("quiet_hours", "max_nudges_per_day") for c in conflicts):
        view["note"] = _floor_note()
    text = L(lang, "This cannot be saved. " + first, "Yeh save nahi ho sakta. " + first, "यह सेव नहीं हो सकता। " + first)
    return sa.card(lang, text, {"kind": "blocked", **view},
                 suggestions=[L(lang, "Show my bot rules", "Mere bot rules dikhao", "मेरे बॉट नियम दिखाओ")])


def command(db: Session, user, text: str, lang: str) -> Optional[dict]:
    """A bot-rules command typed in the chat, as a card, or None."""
    t = " ".join((text or "").split()).strip()
    if not t:
        return None
    # Testing a message: whatever the message says.
    for p in _TEST:
        m = p.match(t)
        if m:
            why = _may_read(user)
            if why:
                return sa.refusal_card(lang, why)
            direction = "incoming" if (m.groupdict().get("dir") or "").strip().lower() == "incoming" else "outgoing"
            return _test_card(db, lang, m.group("x").strip(), direction)
    if _SHOW.search(t) and _RULES_WORDS.search(t) and len(t) < 80:
        why = _may_read(user)
        if why:
            return sa.refusal_card(lang, why)
        return _rules_card(db, user, lang)
    parsed = _parse(t)
    m = _ALLOW.match(t) if parsed is None else None
    if m:
        phrase = (m.group("x") or m.group("y")).strip()
        mine = [p for p in harness.get_workspace_harness(db)["rules"].get("blocked_phrases") or []
                if p.lower() == phrase.lower()]
        higher = _higher_rules(db, phrase)
        if higher and not mine:
            return _still_blocked_card(lang, phrase, higher)
        if not mine:
            return sa.problem_card(lang, L(lang, f"Nothing in Eko's rules blocks “{phrase}”.",
                                           f"Eko ke rules mein “{phrase}” block nahi hai.",
                                           f"Eko के नियमों में “{phrase}” ब्लॉक नहीं है।"))
        parsed = ("harness.blocked_phrases", {"_remove": {"blocked_phrases": mine}})
    elif parsed and parsed[0] == "harness.blocked_phrases" and "_remove" in parsed[1]:
        items = parsed[1]["_remove"].get("blocked_phrases") or []
        own = {p.lower() for p in harness.get_workspace_harness(db)["rules"].get("blocked_phrases") or []}
        for item in items:
            higher = _higher_rules(db, item) if item.lower() not in own else []
            if higher:
                return _still_blocked_card(lang, item, higher)
        if items and not any(i.lower() in own for i in items):
            return sa.problem_card(lang, L(lang, f"Nothing in Eko's rules blocks “{items[0]}”.",
                                           f"Eko ke rules mein “{items[0]}” block nahi hai.",
                                           f"Eko के नियमों में “{items[0]}” ब्लॉक नहीं है।"))
    if parsed is None:
        if _DISHA_OWN.search(t):
            return _locked_card(lang, _disha_own(lang), "disha")
        if _FOUNDING.search(t):
            return _locked_card(lang, _founding_locked(lang), harness.FOUNDING)
        if _PLATFORM.search(t):
            return _locked_card(lang, _platform_locked(lang), harness.PLATFORM)
        return None
    action_id, args = parsed
    a = sa.get(action_id)
    why = sa.refusal(user, a)
    if why and not sa.is_demo(user):
        return sa.refusal_card(lang, why)
    if action_id == "harness.restore":
        args = {"version": args["version"]}
    else:
        patch = _resolve(db, args)
        prop = harness.propose_workspace_harness_change(db, _ws(), user, patch)
        if prop["problems"]:
            return sa.problem_card(lang, "; ".join(prop["problems"]))
        if prop["conflicts"]:
            return _blocked_card(db, user, lang, action_id, patch, prop)
        args = {"patch": patch}
    lead = L(lang, "Eko's WhatsApp bot rules (the harness).", "Eko ke WhatsApp bot ke rules (harness).",
             "Eko के WhatsApp बॉट के नियम (harness)।")
    return sa.offer(db, user, lang, action_id, args, lead=lead)


# --- The interview step -----------------------------------------------------------------------------



_LIST_SPLIT = ("blocked_phrases", "allowed_topics", "blocked_topics", "escalation_triggers")
_LABEL_TO_FIELD = {v.lower(): k for k, v in harness.FIELD_LABELS.items()}


def _field_of(section: str) -> Optional[str]:
    s = (section or "").strip()
    if s in harness.FIELDS:
        return s
    low = s.lower().rstrip("s")
    return _LABEL_TO_FIELD.get(s.lower()) or _LABEL_TO_FIELD.get(low) or classify.harness_section(s)


def patch_from_records(recs: List[Dict[str, str]]) -> Tuple[dict, List[str]]:
    """Rows of {section, rule} -> a harness patch (lists added to, texts replaced) and notes."""
    adds: Dict[str, List[str]] = {}
    texts: Dict[str, List[str]] = {}
    notes: List[str] = []
    unknown = set()
    for r in recs:
        field, rule = _field_of(r.get("section", "")), (r.get("rule") or "").strip()
        if not rule:
            continue
        if field is None or field == "honour_stop":
            unknown.add((r.get("section") or "")[:40])
            continue
        if field in harness.LIST_FIELDS:
            items = _items(rule) if field in _LIST_SPLIT else [rule.strip("\"'“”‘’ ")]
            longest = harness.LIST_FIELDS[field][1]
            for it in items:
                if len(it) > longest:
                    notes.append(f"Left out a {harness.FIELD_LABELS[field].lower()} longer than {longest} characters: “{it[:40]}…”.")
                elif it:
                    adds.setdefault(field, []).append(it)
        elif field == "language":
            code = _language(rule)
            if code is not None:
                texts["language"] = [code]
        elif field in harness.TEXT_FIELDS:
            texts.setdefault(field, []).append(rule)
    patch: Dict[str, Any] = {}
    for field, parts in texts.items():
        joined = parts[-1] if field == "language" else ("\n" if field == "guidelines" else " ").join(parts)
        cap = harness.TEXT_FIELDS[field]
        if len(joined) > cap:
            notes.append(f"{harness.FIELD_LABELS[field]} was cut to {cap} characters.")
            joined = joined[:cap].rstrip()
        patch[field] = joined
    if adds:
        for field, items in adds.items():
            most = harness.LIST_FIELDS[field][0]
            uniq = list(dict.fromkeys(items))
            if len(uniq) > most:
                notes.append(f"Only the first {most} {harness.FIELD_LABELS[field].lower()}s were taken.")
            adds[field] = uniq[:most]
        patch["_add"] = adds
    if unknown:
        notes.append("Headings DISHA did not know, left out: " + ", ".join(sorted(unknown)[:5]) + ".")
    return patch, notes


def _drop(patch: dict, c: dict) -> bool:
    """Takes the colliding rule out of the patch; False when it cannot be found."""
    field, value = c.get("field"), c.get("value")
    add = patch.get("_add") or {}
    if field in add:
        if field == "faq":
            before = len(add[field])
            add[field] = [i for i in add[field] if i.get("answer") != value]
            return len(add[field]) < before
        if value in add[field]:
            add[field] = [i for i in add[field] if i != value]
            if not add[field]:
                add.pop(field)
            return True
    if field in patch:
        patch.pop(field)
        return True
    return False


def from_file(db: Session, user, result: dict, kind: str) -> dict:
    """A classified file (setup_classify) -> {"action", "args", "note"} to propose, or {"explain"}."""
    recs = classify.records(result)
    if kind == "faqs":
        items = [{"question": r.get("question", "").strip()[:harness.FAQ_QUESTION],
                  "answer": r.get("answer", "").strip()[:harness.FAQ_ANSWER],
                  "keywords": _faq_keywords(r.get("question", ""))}
                 for r in recs if r.get("question", "").strip() and r.get("answer", "").strip()]
        patch, notes = ({"_add": {"faq": items}} if items else {}), []
    else:
        patch, notes = patch_from_records(recs)
    if not _touched(patch):
        return {"explain": "DISHA found no rules it could use in this file. Write them under headings such as "
                           "Do, Don't, Never say, Tone, Escalate or Handover message."}
    left_out: List[str] = []
    for _ in range(60):
        prop = harness.propose_workspace_harness_change(db, _ws(), user, patch)
        if prop["problems"]:
            return {"explain": "; ".join(prop["problems"])}
        if not prop["conflicts"]:
            break
        dropped = False
        for c in prop["conflicts"]:
            if _drop(patch, c):
                left_out.append(c["message"])
                dropped = True
        if not dropped or not _touched(patch):
            break
    if left_out and not _touched(patch):
        return {"explain": "Every rule in this file collides with a higher rule, so nothing was proposed. " + " ".join(left_out[:3])}
    if prop["conflicts"]:
        return {"explain": prop["conflicts"][0]["message"]}
    if left_out:
        notes = [f"Left out {len(left_out)} rule(s) that collide with a higher rule: " + " ".join(left_out[:3])] + notes
    out = {"action": "harness.change", "args": {"patch": patch}}
    if notes:
        out["note"] = " ".join(notes)[:900]
    return out


register_actions()
