"""Chat with DISHA: "which template / campaign brought the most leads?" (25 Dec 2026).

After the 25 Dec deploy the team asked "सबसे ज़्यादा लीड्स किस कैंपेन से आई हैं", "...किस टेम्पलेट से..."
and "...किस कैंपेन के टेम्पलेट से..." and got "Claude could not answer". These plant campaigns with a
known result (how many replied, started applying and submitted documents) and check that every kind
of ranking question, in English, Hinglish and Hindi, is answered at once with the planted numbers,
and that a separate count over the same facts agrees row by row.
"""
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401  (registers the tables on Base)
from src.database import Base
from src.models import Business, WhatsAppCampaign, WhatsAppCampaignRecipient, WhatsAppTemplate
from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.services import campaign_insights as ci
from src.services import disha_chat as dc
from src.services import disha_chat_live as dcl
from src.services import disha_chat_rank as rank

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Session = sessionmaker(bind=engine)
Base.metadata.create_all(bind=engine)

ADMIN = SimpleNamespace(role="admin", user_id="u-admin", email="admin.test@eko.co.in", full_name="Test Admin")
NOW = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)          # Friday 25 Dec, 11:30 IST
SUN = datetime(2026, 12, 20, 5, 0, tzinfo=timezone.utc)          # Sunday, 10:30 IST: Morning (9–12)
MON = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)         # Monday, 17:30 IST: Late afternoon (15–18)
THU = datetime(2026, 12, 24, 14, 0, tzinfo=timezone.utc)         # Thursday (yesterday), 19:30 IST: Evening (18–21)

# What is planted: (campaign name, template, state, district, category, sent at, sent, replied, applying, leads)
PLANTED = [
    ("Gujarat Dec", "gujarat-101", "Gujarat", "Ahmedabad", "Kirana Store", SUN, 40, 6, 4, 3),
    ("Punjab Dec", "punjab-hindi", "Punjab", "Ludhiana", "Mobile Shop", MON, 35, 10, 2, 1),
    ("Gujarat Dec", "hinglish-offer", "Gujarat", "Surat", "Medical Store", THU, 12, 1, 0, 0),
]
GUJ1 = "Gujarat Dec (20 Dec)"      # two campaigns share the name: the day each was made tells them apart
GUJ2 = "Gujarat Dec (24 Dec)"


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setattr(dcl, "_now", lambda: NOW)
    s = Session()
    _clear(s)
    _seed(s)
    yield s
    s.rollback()
    _clear(s)
    s.close()


def _clear(s):
    for model in (WhatsAppMessage, WhatsAppConversation, WhatsAppCampaignRecipient, WhatsAppCampaign,
                  WhatsAppTemplate, Business):
        s.query(model).delete()
    s.commit()


def _phone() -> str:
    return f"+91{uuid.uuid4().int % 10**10:010d}"


def _campaign(s, name, tmpl, state, district, category, at, sent, replied, applying, leads):
    c = WhatsAppCampaign(campaign_id=uuid.uuid4().hex, name=name, template_id=tmpl.template_id,
                         data_source_type="scraped", status="COMPLETED", total_contacts=sent,
                         successful_count=sent, created_at=at)
    s.add(c)
    for i in range(sent):
        phone = _phone()
        bid = uuid.uuid4().hex[:16]
        s.add(Business(business_id=bid, job_id="J", name="b", phone=phone, category=category, state=state,
                       district=district, source_query="q", dedup_key=bid))
        s.add(WhatsAppCampaignRecipient(recipient_id=uuid.uuid4().hex, campaign_id=c.campaign_id, business_id=bid,
                                        phone=phone, status="SENT", sent_at=at))
        if i < replied:
            s.add(WhatsAppConversation(phone=phone, bot_data={"education": "12th pass"} if i < applying else {},
                                       documents_submitted_at=at + timedelta(hours=2) if i < leads else None))
            s.add(WhatsAppMessage(message_id=uuid.uuid4().hex, phone=phone, direction="IN", kind="text",
                                  body="hi", created_at=at + timedelta(hours=1)))
    return c


def _seed(s):
    templates = {}
    for name in ("gujarat-101", "punjab-hindi", "hinglish-offer"):
        templates[name] = WhatsAppTemplate(template_id=uuid.uuid4().hex, name=name, body="Namaste ji " * 20,
                                           status="APPROVED", header_type="IMAGE", buttons=[])
        s.add(templates[name])
    s.flush()
    for name, tmpl, *rest in PLANTED:
        _campaign(s, name, templates[tmpl], *rest)
    # A test campaign (under 10 people) to the team's own numbers: its lead must never count.
    _campaign(s, "team test", templates["gujarat-101"], "Gujarat", "Ahmedabad", "Kirana Store", SUN, 3, 1, 1, 1)
    s.commit()


# --- A separate count over the same facts -------------------------------------------------------

STAGE = {"lead": "lead", "qualified": "qualified", "interested": "interested", "engaged": "engaged", "sent": "sent",
         "read": "read", "delivered": "delivered", "failed": "failed"}


def independent(s, dim, measure, first_day=None, state=None):
    """{name: (value, sent)} counted straight from campaign_insights.load_facts."""
    names = {c.campaign_id: c.name for c in s.query(WhatsAppCampaign)}
    made = {c.campaign_id: c.created_at for c in s.query(WhatsAppCampaign)}
    dup = {n for n in names.values() if list(names.values()).count(n) > 1}

    def label(cid):
        n = names[cid]
        return f"{n} ({made[cid].astimezone(dcl.IST).strftime('%d %b')})" if n in dup else n
    out = defaultdict(lambda: [0, 0])
    for f in ci.load_facts(s):
        day = datetime.fromisoformat(f["sent_time"]).astimezone(dcl.IST).date().isoformat()
        if first_day and day < first_day:
            continue
        if state and f["state"] != state:
            continue
        key = {"campaign": label(f["campaign_id"]), "pair": f"{label(f['campaign_id'])} · {f['template']}",
               "district": f"{f['district']}, {f['state']}"}.get(dim) or f[dim]
        out[key][0] += f[STAGE[measure]]
        out[key][1] += f["sent"]
    return {k: tuple(v) for k, v in out.items()}


def _ask(s, q, user=ADMIN):
    card = dc.instant(s, q, user)
    assert card is not None, q
    return card


def _rows(card):
    return {r["name"]: (r["value"], r.get("sent")) for r in card["rank"]["rows"]}


# --- Her own questions ----------------------------------------------------------------------------

HER = [
    ("सबसे ज़्यादा लीड्स किस कैंपेन से आई हैं?", "campaign", GUJ1),
    ("सबसे ज़्यादा लीड्स किस टेम्पलेट से आई हैं?", "template", "gujarat-101"),
    ("सबसे ज़्यादा लीड्स किस कैंपेन के टेम्पलेट से आई हैं?", "pair", f"{GUJ1} · gujarat-101"),
    ("अभी तक की सबसे ज्यादा लीड्स कौन सा टेम्पलेट यूज करके आई है", "template", "gujarat-101"),
]


@pytest.mark.parametrize("q,dim,winner", HER)
def test_her_questions_get_the_planted_winner_at_once(db, q, dim, winner):
    card = _ask(db, q)
    assert card["tier"] == "instant" and card["intent"] == f"rank_{dim}", card["intent"]
    assert card["lang"] == "hi"
    top = card["rank"]["rows"][0]
    assert top["name"] == winner and top["value"] == 3 and top["sent"] == 40   # 3 leads of 40 sent; the test campaign's lead is left out
    assert winner in card["text"] and "**3**" in card["text"]
    assert _rows(card) == independent(db, dim, "lead")
    assert card["stat"]["value"] == 3
    assert card["rank"]["funnel"]["values"] == [40, 6, 4, 3, 3]    # sent, replied, applying, qualified, leads
    # Next best, and how many of all leads came through campaigns (5: 3 + 1 + the test campaign's).
    assert "punjab" in card["text"].lower() or "Punjab Dec" in card["text"]
    assert "कुल 5 लीड्स में से 4 कैंपेन से आईं" in card["text"]


# --- Every kind: which thing x by what x three languages --------------------------------------------

BATTERY = [
    # (question, dim, measure, winner, value)
    ("which template brought the most leads?", "template", "lead", "gujarat-101", 3),
    ("sabse zyada leads kis template se aaye", "template", "lead", "gujarat-101", 3),
    ("top campaign by qualified leads", "campaign", "qualified", GUJ1, 3),
    ("kis campaign se sabse zyada qualified leads aaye", "campaign", "qualified", GUJ1, 3),
    ("which campaign's template got the most leads", "pair", "lead", f"{GUJ1} · gujarat-101", 3),
    ("which template got the most replies", "template", "engaged", "punjab-hindi", 10),
    ("kis template pe sabse zyada reply aaye", "template", "engaged", "punjab-hindi", 10),
    ("किस टेम्पलेट पर सबसे ज़्यादा जवाब आए", "template", "engaged", "punjab-hindi", 10),
    ("which campaign had the most people start applying", "campaign", "interested", GUJ1, 4),
    ("kis campaign se sabse zyada applications aayi", "campaign", "interested", GUJ1, 4),
    ("which state brought the most leads", "state", "lead", "Gujarat", 3),
    ("kis state se sabse zyada replies aaye", "state", "engaged", "Punjab", 10),
    ("किस राज्य से सबसे ज़्यादा लीड्स आईं", "state", "lead", "Gujarat", 3),
    ("where do most leads come from", "state", "lead", "Gujarat", 3),
    ("which district gave the most replies", "district", "engaged", "Ludhiana, Punjab", 10),
    ("kis jile se sabse zyada leads aaye", "district", "lead", "Ahmedabad, Gujarat", 3),
    ("which category of business replies the most", "category", "engaged", "Mobile Shop", 10),
    ("which kind of shops brought the most leads", "category", "lead", "Kirana Store", 3),
    ("what time of day gets the most replies", "time_of_day", "engaged", "Late afternoon (15–18)", 10),
    ("kis time sabse zyada reply aate hain", "time_of_day", "engaged", "Late afternoon (15–18)", 10),
    ("किस समय सबसे ज़्यादा जवाब आते हैं", "time_of_day", "engaged", "Late afternoon (15–18)", 10),
    ("kis din sabse zyada reply aaye", "weekday", "engaged", "Monday", 10),
    ("which day of the week brought the most leads", "weekday", "lead", "Sunday", 3),
    ("which template was sent the most", "template", "sent", "gujarat-101", 40),
    ("kaunsa template sabse zyada bheja gaya", "template", "sent", "gujarat-101", 40),
    ("which message got the most replies", "template", "engaged", "punjab-hindi", 10),
]


@pytest.mark.parametrize("q,dim,measure,winner,value", BATTERY)
def test_every_kind_of_ranking_question(db, q, dim, measure, winner, value):
    card = _ask(db, q)
    assert card["intent"] == f"rank_{dim}", (q, card["intent"], card["text"][:120])
    assert card["live"]["measure"] == measure, (q, card["live"])
    top = card["rank"]["rows"][0]
    assert (top["name"], top["value"]) == (winner, value), (q, top)
    assert _rows(card) == independent(db, dim, measure), q
    assert winner in card["text"]


def test_best_with_no_measure_is_judged_on_the_stage_nearest_a_lead(db):
    # 4 leads in all: under 10, so not enough to judge on; 6 applying, also under 10; 17 replies: judged on replies.
    for q in ("which campaign performed best", "kaunsa template sabse accha chala", "best time to send",
              "which template should I use", "compare campaigns"):
        card = _ask(db, q)
        assert card["live"]["measure"] == "engaged", (q, card["live"])
        assert "Judged on" in card["text"] or "par parkha" in card["text"], q


def test_rate_and_worst_compare_only_those_with_enough_sent(db):
    card = _ask(db, "which template has the best reply rate")
    assert card["rank"]["order"] == "rate"
    assert card["rank"]["rows"][0]["name"] == "punjab-hindi"            # 10 of 35 = 28.6%
    assert "28.6%" in card["text"]
    card = _ask(db, "worst template by reply rate")
    assert card["rank"]["order"] == "worst"
    assert card["rank"]["rows"][0]["name"] == "gujarat-101"             # 15.0%; hinglish-offer (12 sent) is not compared
    assert "15.0%" in card["text"] and "30" in card["text"]
    card = _ask(db, "sabse kam reply kis template pe aaye")
    assert card["rank"]["order"] == "worst" and card["rank"]["rows"][0]["name"] == "gujarat-101"
    # By count gujarat-101 leads; by rate it also leads (7.5% against 2.9%): no "by rate" line needed.
    card = _ask(db, "which template got the most replies")
    assert "By rate" not in card["text"]                                # punjab-hindi wins both


def test_a_window_and_a_state_narrow_it(db):
    card = _ask(db, "kal sabse zyada replies kis template pe aaye")
    assert card["live"]["window"] == "yesterday" and card["rank"]["window"].startswith("Yesterday")
    assert _rows(card) == {"hinglish-offer": (1, 12)}
    card = _ask(db, "aaj sabse zyada leads kis template se aaye")
    assert card["live"]["window"] == "today" and "rank" not in card       # nothing went out today
    assert "nahi gaya" in card["text"]
    card = _ask(db, "which template got the most replies in the last 7 days")
    assert card["live"]["window"] == "week"
    assert _rows(card) == independent(db, "template", "engaged", first_day="2026-12-18")
    card = _ask(db, "Punjab mein kaunsa template sabse zyada reply laaya")
    assert card["rank"]["window"].endswith("Punjab") and _rows(card) == {"punjab-hindi": (10, 35)}


def test_no_lead_yet_says_so_and_shows_the_furthest_stage(db):
    card = _ask(db, "kal sabse zyada leads kis template se aaye")
    assert "koi lead nahi hai" in card["text"]                         # yesterday's campaign got 1 reply, no lead
    assert card["live"]["measure"] == "lead"
    assert card["rank"]["rows"][0]["name"] == "hinglish-offer"
    assert "hinglish-offer" in card["text"] and "**1**" in card["text"]


def test_businesses_found_are_counted_from_the_businesses(db):
    card = _ask(db, "which state has the most businesses")
    found = defaultdict(int)
    for (st,) in db.query(Business.state):
        found[st] += 1
    assert card["live"]["measure"] == "found"
    assert {r["name"]: r["value"] for r in card["rank"]["rows"]} == dict(found)
    assert card["rank"]["rows"][0]["name"] == "Gujarat" and card["rank"]["rows"][0]["value"] == 55   # 40 + 12 + 3
    card = _ask(db, "kis category mein sabse zyada businesses mile")
    assert card["rank"]["rows"][0]["name"] == "Kirana Store" and card["rank"]["rows"][0]["value"] == 43


def test_an_account_that_cannot_open_campaign_insights_is_not_shown_them(db):
    member = SimpleNamespace(role="member", allowed_tabs=["dashboard"], user_id="u-m", email="m@eko.co.in", full_name="M")
    card = _ask(db, "which template brought the most leads?", member)
    assert "rank" not in card and card["live"].get("hidden")
    assert "gujarat-101" not in card["text"]


NOT_RANKINGS = [
    "which templates are pending", "last campaign se kitne leads", "what is a lead", "which table has the most rows",
    "kahan dekhu kaunsa template best hai", "campaign performance dikhao", "campaign chala do",
    "accha, which templates are approved", "state wise businesses", "aaj kitne leads aaye", "zyada leads kaise laaye",
    "templates zyada kyun reject ho rahe", "kis state mein scraping chal rahi hai", "Kitne agents hain?",
    "Template Writer band karo", "kitne templates approved hain", "how do I send a campaign",
]


@pytest.mark.parametrize("q", NOT_RANKINGS)
def test_other_questions_keep_their_own_answers(db, q):
    ws = dc.words(q)
    assert rank.wants_rank(dcl.fix(ws, dcl.VOCAB, dc.KNOWN), q) is None, q
    card = dc.instant(db, q, ADMIN)
    assert card is None or not (card.get("intent") or "").startswith("rank_"), (q, card and card.get("intent"))


def test_claude_gets_the_campaign_results_too(db):
    prompt, _ = dc.build_prompt(db, "kis template ka message sabse accha hai, kyun?", "en", ADMIN)
    assert "[campaign results" in prompt
    assert "gujarat-101 leads 3" in prompt and "punjab-hindi leads 1" in prompt
    assert "+91" not in prompt                                          # counts and names only, never a number


def test_rankings_are_quick(db):
    _ask(db, HER[0][0])                                                  # the index is built once
    started = time.perf_counter()
    for q, *_ in HER:
        _ask(db, q)
    assert (time.perf_counter() - started) / len(HER) < 0.3


def test_businesses_found_say_businesses_not_sent(db):
    card = _ask(db, "which state has the most businesses")
    assert card["rank"]["measure"] == "Businesses"
    assert card["stat"]["label"].startswith("businesses · Gujarat")


def test_two_campaigns_with_one_name_on_one_day_stay_apart(db):
    tmpl = db.query(WhatsAppTemplate).filter_by(name="punjab-hindi").one()
    for _ in range(2):
        _campaign(db, "Same Day", tmpl, "Punjab", "Patiala", "Mobile Shop", MON, 10, 2, 0, 0)
    db.commit()
    labels = ci.campaign_labels(db, [c.campaign_id for c in db.query(WhatsAppCampaign).filter_by(name="Same Day")])
    assert len(set(labels.values())) == 2
    assert all(v.startswith("Same Day (21 Dec) #") for v in labels.values())
    card = _ask(db, "which campaign got the most replies")
    same = [r for r in card["rank"]["rows"] if r["name"].startswith("Same Day")]
    assert len(same) == 2 and all(r["value"] == 2 for r in same)


def test_links_open_screens_that_exist(db):
    from src.services import disha_chat_index as dci
    tabs = {t["id"] for t in dci.get()["tabs"]}
    card = _ask(db, HER[2][0])
    assert card["links"] and all(link["tab"] in tabs for link in card["links"])
