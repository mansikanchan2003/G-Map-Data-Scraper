"""Chat with DISHA, generated accuracy battery (25 Dec 2026): every live number x every time window x many sentence
shapes x English / Hinglish / Hindi, plus the noise people type (misspellings, fillers, no capitals or "?").
Each answer must be the right card with the right number, counted separately (truth() of the accuracy battery).

About 13,000 questions. A fixed third of them runs by default (about 15 s); DISHA_CHAT_ALL=1 runs every one."""
import itertools
import os

from tests.test_disha_chat_accuracy import acc, truth  # noqa: F401  (acc is the module's seeded database)
from src.services import disha_chat as dc

# Time windows as people say them; None = no window named (the card's own default, DEFAULT_WIN).
WIN = {
    "en": {None: [""], "today": ["today", "so far today"], "yesterday": ["yesterday"],
           "week": ["this week", "in the last 7 days", "last week", "over the past 7 days"],
           "month": ["this month", "in the last 30 days", "last month"],
           "total": ["in total", "so far", "till now", "overall", "all time"]},
    "hinglish": {None: [""], "today": ["aaj", "aaj ke din"], "yesterday": ["kal"],
                 "week": ["is hafte", "pichhle 7 din mein", "pichle hafte"],
                 "month": ["is mahine", "pichhle 30 din mein", "pichle mahine"],
                 "total": ["ab tak", "kul", "total", "shuru se ab tak"]},
    "hi": {None: [""], "today": ["आज"], "yesterday": ["कल"], "week": ["इस हफ्ते", "पिछले 7 दिन में", "पिछले हफ्ते"],
           "month": ["इस महीने", "पिछले 30 दिन में"], "total": ["अब तक", "कुल"]},
}
FRAMES = {
    "en": ["How many {n} {w}?", "{w}, how many {n}?", "Number of {n} {w}", "Count of {n} {w}", "how many {n} {w}"],
    "hinglish": ["{w} kitne {n}?", "{w} kitne {n} hain?", "kitne {n} {w}?", "{n} {w} kitne?", "{w} ke {n} kitne hue?"],
    "hi": ["{w} कितने {n}?", "{w} कितने {n} हैं?", "{n} {w} कितने?"],
}
# (metric, field, windowed, nouns by language)
METRICS = [
    ("leads", None, True, {"en": ["leads", "new leads", "leads came in"], "hinglish": ["leads", "naye leads", "leads aaye"],
                           "hi": ["लीड", "नए लीड", "लीड आए"]}),
    ("documents", None, True, {"en": ["documents submitted", "people submitted documents"],
                               "hinglish": ["documents aaye", "docs submit hue"], "hi": ["डॉक्यूमेंट आए", "डॉक्यूमेंट जमा हुए"]}),
    ("applications", None, True, {"en": ["applications", "applications came in"],
                                  "hinglish": ["applications", "applications aayi"], "hi": ["आवेदन", "आवेदन आए"]}),
    ("qualified", None, True, {"en": ["qualified leads", "leads qualified"], "hinglish": ["qualified leads", "leads qualify hue"],
                               "hi": ["क्वालिफाइड लीड", "लीड क्वालिफाई हुए"]}),
    ("sent", None, True, {"en": ["messages sent", "campaign messages went out"], "hinglish": ["messages bheje", "messages gaye"],
                          "hi": ["मैसेज भेजे", "मैसेज गए"]}),
    ("sent", "failed", True, {"en": ["messages failed", "messages could not be sent"], "hinglish": ["messages fail hue"],
                              "hi": ["मैसेज फेल हुए"]}),
    ("sent", "read", True, {"en": ["messages were read"], "hinglish": ["messages padhe gaye"], "hi": ["मैसेज पढ़े गए"]}),
    ("sent", "delivered", True, {"en": ["messages delivered"], "hinglish": ["messages deliver hue"], "hi": ["मैसेज डिलीवर हुए"]}),
    ("replies", None, True, {"en": ["people replied", "replies"], "hinglish": ["logon ne reply kiya", "replies aaye"],
                             "hi": ["लोगों ने जवाब दिया", "जवाब आए"]}),
    ("campaigns", "count", True, {"en": ["campaigns", "campaigns created"], "hinglish": ["campaigns", "campaign bane"],
                                  "hi": ["कैंपेन", "कैंपेन बने"]}),
    ("scraping", None, True, {"en": ["businesses found", "shops found", "businesses scraped"],
                              "hinglish": ["businesses mile", "dukaan mili", "shops scrape hue"],
                              "hi": ["बिज़नेस मिले", "दुकानें मिलीं"]}),
    ("templates", "approved", False, {"en": ["approved templates", "templates approved"],
                                      "hinglish": ["templates approved hain"], "hi": ["टेम्पलेट अप्रूव हुए"]}),
    ("templates", "pending", False, {"en": ["templates pending", "templates waiting for approval"],
                                     "hinglish": ["templates pending hain"], "hi": ["टेम्पलेट पेंडिंग हैं"]}),
    ("templates", "rejected", False, {"en": ["rejected templates"], "hinglish": ["templates reject hue"],
                                      "hi": ["टेम्पलेट रिजेक्ट हुए"]}),
    ("attention", None, False, {"en": ["chats need attention"], "hinglish": ["chats attention mein hain"],
                                "hi": ["चैट ध्यान में हैं"]}),
]
DEFAULT_WIN = {"leads": "today", "documents": "today", "applications": "today", "sent": "today", "replies": "today",
               "qualified": "total", "campaigns": "total", "scraping": "total"}
# Misspellings people make, and fillers around the question.
TYPOS = {"campaigns": ["campaings", "campigns", "campains"], "campaign": ["campain", "campaing"],
         "qualified": ["qualifed", "qualifide", "quallified"], "templates": ["templetes", "tempaltes", "templats"],
         "messages": ["mesages", "massages", "messeges"], "businesses": ["bussinesses", "businesess", "busineses"],
         "approved": ["aproved", "approvd"], "delivered": ["deliverd", "delievered"], "rejected": ["rejectd", "rejeted"],
         "replied": ["replyed", "repled"], "applications": ["aplications", "applicatons"],
         "documents": ["documnets", "documets"], "pending": ["pendng", "pendig"], "submitted": ["submited", "sumbitted"],
         "yesterday": ["yesterdy", "yestarday"], "failed": ["faild", "fialed"], "attention": ["attension", "atention"]}
FILL = {"en": [("DISHA, ", ""), ("hey DISHA ", ""), ("please tell me ", ""), ("", " please"), ("can you tell me ", "")],
        "hinglish": [("bhai ", ""), ("", " batao"), ("yaar ", ""), ("DISHA ", " bata do"), ("", " bhai")],
        "hi": [("दिशा, ", ""), ("", " बताओ"), ("भाई ", ""), ("", " बता दो")]}


def _plain():
    for metric, field, windowed, nouns in METRICS:
        for lang, ns in nouns.items():
            wins = WIN[lang] if windowed else {None: [""]}
            for (win, phrases), n, frame in itertools.product(wins.items(), ns, FRAMES[lang]):
                for w in phrases:
                    q = " ".join(frame.format(n=n, w=w).split()).replace(" ?", "?").lstrip(", ").strip()
                    yield (q[0].upper() + q[1:] if q[:1].isascii() else q), lang, (metric, win, field)


def _noisy(q, lang, i):
    words = q.split()
    for j, w in enumerate(words):
        core = w.strip("?,").lower()
        if core in TYPOS:
            yield "typo", " ".join(words[:j] + [w.lower().replace(core, TYPOS[core][i % len(TYPOS[core])])] + words[j + 1:])
            break
    pre, post = FILL[lang][i % len(FILL[lang])]
    yield "filler", f"{pre}{q.rstrip('?')}{post}?"
    yield "bare", q.rstrip("?").lower() if q[:1].isascii() else q.rstrip("?")


def generated():
    """[(question, language, kind, (metric, window, field))], each question once, in a fixed order."""
    out, seen = [], set()
    for i, (q, lang, exp) in enumerate(_plain()):
        for kind, text in [("plain", q)] + list(_noisy(q, lang, i)):
            if text not in seen:
                seen.add(text)
                out.append((text, lang, kind, exp))
    return out


GENERATED = generated()


def test_the_generated_battery_is_big_and_covers_everything():
    assert len(GENERATED) >= 13000
    assert {e[0] for *_, e in GENERATED} >= {"leads", "documents", "applications", "qualified", "templates", "sent",
                                             "campaigns", "replies", "attention", "scraping"}
    assert {e[1] for *_, e in GENERATED} >= {None, "today", "yesterday", "week", "month", "total"}
    assert {lang for _, lang, _, _ in GENERATED} == {"en", "hinglish", "hi"}
    assert {kind for _, _, kind, _ in GENERATED} == {"plain", "typo", "filler", "bare"}


def test_every_generated_question_gets_the_right_card_and_number(acc):  # noqa: F811
    db, user = acc
    todo = GENERATED if os.environ.get("DISHA_CHAT_ALL") == "1" else GENERATED[::3]
    wrong = []
    for q, lang, kind, (metric, win, field) in todo:
        card = dc.instant(db, q, user)
        intent = (card or {}).get("intent") or "CLAUDE"
        if intent != f"live_{metric}":
            wrong.append(f"{q!r} ({lang}, {kind}): card {intent}, want live_{metric}")
            continue
        want = truth(db, metric, win or DEFAULT_WIN.get(metric), field, q)
        got = (card.get("stat") or {}).get("value")
        if want is not None and got != want:
            wrong.append(f"{q!r} ({lang}, {kind}): {got}, want {want} ({win or 'default'} window)")
    assert not wrong, f"{len(wrong)} of {len(todo)} wrong:\n" + "\n".join(wrong[:20])
