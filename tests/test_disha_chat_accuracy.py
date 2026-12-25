"""
Chat with DISHA's accuracy battery (25 Dec 2026): 164 questions the team asks, in English,
Hindi (Devanagari) and Hinglish. A live-number answer must be the right card AND carry the
right number: its headline (stat.value) is counted here again, independently, over the same
IST window (today from IST midnight, yesterday, the last 7 and 30 days, or everything so far).

Each entry is (question, expected):
  ("live", metric, window, field)  the live card of `metric` whose headline is `field` counted over
                                   `window` (None = the card's own default)
  ("tab", tab) / ("define", term) / ("intent", name)   as in tests/chat_battery.py
  ("not_live",)                     anything but a live number (a how / why / what question)

The live server is checked against the same questions, read-only, by hand.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.services import disha_chat as dc
from tests import chat_battery as cb

IST = ZoneInfo("Asia/Kolkata")

T, Y, W, M, A = "today", "yesterday", "week", "month", "total"

ACCURACY = [
    # --- Leads (documents submitted) ------------------------------------------------------------
    ("How many leads today?", ("live", "leads", T, None)),
    ("how many leads did we get yesterday", ("live", "leads", Y, None)),
    ("leads in the last 7 days", ("live", "leads", W, None)),
    ("How many leads this week?", ("live", "leads", W, None)),
    ("How many leads this month?", ("live", "leads", M, None)),
    ("total leads so far", ("live", "leads", A, None)),
    ("How many leads do we have in total?", ("live", "leads", A, None)),
    ("aaj kitne leads aaye?", ("live", "leads", T, None)),
    ("kal kitne leads aaye the", ("live", "leads", Y, None)),
    ("is hafte kitni leads aayi", ("live", "leads", W, None)),
    ("is mahine kitne lead aaye", ("live", "leads", M, None)),
    ("ab tak kitne leads hain", ("live", "leads", A, None)),
    ("kul kitne leads hue", ("live", "leads", A, None)),
    ("आज कितनी लीड आईं?", ("live", "leads", T, None)),
    ("कल कितनी लीड आई थीं?", ("live", "leads", Y, None)),
    ("इस हफ्ते कितनी लीड्स आईं?", ("live", "leads", W, None)),
    ("इस महीने कितनी लीड आईं?", ("live", "leads", M, None)),
    ("अब तक कुल कितनी लीड हैं?", ("live", "leads", A, None)),
    ("how many leds today", ("live", "leads", T, None)),
    ("aaj kitne lead aye", ("live", "leads", T, None)),
    ("leads count", ("live", "leads", None, None)),
    ("Leads today?", ("live", "leads", T, None)),
    ("today's leads", ("live", "leads", T, None)),
    ("aaj ki leads", ("live", "leads", T, None)),
    ("kitne leads aaye aaj tak", ("live", "leads", A, None)),
    # --- Documents ----------------------------------------------------------------------------
    ("How many documents were submitted today?", ("live", "documents", T, None)),
    ("How many people submitted documents yesterday?", ("live", "documents", Y, None)),
    ("documents uploaded this week", ("live", "documents", W, None)),
    ("kitne logon ne is mahine documents bheje", ("live", "documents", M, None)),
    ("aaj kitne documents aaye", ("live", "documents", T, None)),
    ("kal kitne documents upload hue", ("live", "documents", Y, None)),
    ("आज कितने डॉक्यूमेंट जमा हुए?", ("live", "documents", T, None)),
    ("इस हफ्ते कितने लोगों ने डॉक्यूमेंट जमा किए?", ("live", "documents", W, None)),
    ("total documents submitted", ("live", "documents", A, None)),
    ("documnets today", ("live", "documents", T, None)),
    ("how many docs today", ("live", "documents", T, None)),
    # --- Applications -------------------------------------------------------------------------
    ("How many applications today?", ("live", "applications", T, None)),
    ("applications this week", ("live", "applications", W, None)),
    ("kitni applications aayi is mahine", ("live", "applications", M, None)),
    ("total applications", ("live", "applications", A, None)),
    ("how many aplications this week", ("live", "applications", W, None)),
    ("आज कितने आवेदन आए?", ("live", "applications", T, None)),
    ("इस हफ्ते कितने आवेदन आए?", ("live", "applications", W, None)),
    ("kal kitni applications aayi", ("live", "applications", Y, None)),
    # --- Qualified ----------------------------------------------------------------------------
    ("How many qualified leads do we have?", ("live", "qualified", None, None)),
    ("qualified leads this week", ("live", "qualified", W, None)),
    ("qualified leads today", ("live", "qualified", T, None)),
    ("is mahine kitne qualified leads", ("live", "qualified", M, None)),
    ("How many strongly qualified leads?", ("live", "qualified", None, "strongly")),
    ("strongly qualified kitne hain", ("live", "qualified", None, "strongly")),
    ("aaj kitne leads qualify hue", ("live", "qualified", T, None)),
    ("कितनी क्वालिफाइड लीड हैं?", ("live", "qualified", None, None)),
    ("qualifed leads count", ("live", "qualified", None, None)),
    # --- Templates ----------------------------------------------------------------------------
    ("How many templates are approved?", ("live", "templates", None, "approved")),
    ("how many templates are pending?", ("live", "templates", None, "pending")),
    ("How many templates were rejected?", ("live", "templates", None, "rejected")),
    ("kitne template reject hue", ("live", "templates", None, "rejected")),
    ("kitne template pending hain", ("live", "templates", None, "pending")),
    ("कितने टेम्पलेट अप्रूव हुए?", ("live", "templates", None, "approved")),
    ("कितने टेम्पलेट रिजेक्ट हुए?", ("live", "templates", None, "rejected")),
    ("templates status", ("live", "templates", None, "approved")),
    ("tempalte approved count", ("live", "templates", None, "approved")),
    ("how many templates do we have", ("live", "templates", None, "approved")),
    # --- Messages sent ------------------------------------------------------------------------
    ("How many messages were sent today?", ("live", "sent", T, None)),
    ("messages sent yesterday", ("live", "sent", Y, None)),
    ("how many messages went out this week", ("live", "sent", W, None)),
    ("aaj kitne messages gaye", ("live", "sent", T, None)),
    ("aaj kitne message bheje", ("live", "sent", T, None)),
    ("कल कितने मैसेज भेजे गए?", ("live", "sent", Y, None)),
    ("आज कितने मैसेज गए?", ("live", "sent", T, None)),
    ("is mahine kitne message deliver hue", ("live", "sent", M, "delivered")),
    ("How many messages were delivered this week?", ("live", "sent", W, "delivered")),
    ("how many messages failed today", ("live", "sent", T, "failed")),
    ("how many messages were read yesterday", ("live", "sent", Y, "read")),
    ("kal kitne message fail hue", ("live", "sent", Y, "failed")),
    ("How many WhatsApp messages did we send this month?", ("live", "sent", M, None)),
    ("total messages sent", ("live", "sent", A, None)),
    # --- Campaigns ----------------------------------------------------------------------------
    ("How did the last campaign do?", ("live", "campaigns", None, "last_sent")),
    ("last campaign ka result", ("live", "campaigns", None, "last_sent")),
    ("pichla campaign kaisa gaya", ("live", "campaigns", None, "last_sent")),
    ("पिछला कैंपेन कैसा रहा?", ("live", "campaigns", None, "last_sent")),
    ("how many campaigns this month", ("live", "campaigns", M, "count")),
    ("how many campaigns have we run", ("live", "campaigns", A, "count")),
    ("kitne campaign bheje gaye", ("live", "campaigns", A, "count")),
    ("is hafte kitne campaign chale", ("live", "campaigns", W, "count")),
    ("campaign results", ("live", "campaigns", None, "last_sent")),
    ("latest campaign status", ("live", "campaigns", None, "last_sent")),
    # --- Replies ------------------------------------------------------------------------------
    ("How many people replied today?", ("live", "replies", T, None)),
    ("replies yesterday", ("live", "replies", Y, None)),
    ("how many replies yesterday", ("live", "replies", Y, None)),
    ("kitne logon ne is hafte reply kiya", ("live", "replies", W, None)),
    ("आज कितने लोगों ने जवाब दिया?", ("live", "replies", T, None)),
    ("how many messages did we receive today", ("live", "replies", T, "messages")),
    ("how many people wrote to us this month", ("live", "replies", M, None)),
    ("kal kitne logon ne reply kiya", ("live", "replies", Y, None)),
    ("kitne reply aaye aaj", ("live", "replies", T, None)),
    # --- Attention ----------------------------------------------------------------------------
    ("how many chats need attention?", ("live", "attention", None, None)),
    ("kitne chats handover pe hain", ("live", "attention", None, None)),
    ("Which chats need attention?", ("live", "attention", None, None)),
    ("कितनी चैट को ध्यान चाहिए?", ("live", "attention", None, None)),
    ("how many unanswered chats", ("live", "attention", None, None)),
    ("kitni chats escalated hain", ("live", "attention", None, None)),
    # --- Scraping -----------------------------------------------------------------------------
    ("How many businesses have we found in total?", ("live", "scraping", A, None)),
    ("Punjab mein kitne business mile", ("live", "scraping", None, "Punjab")),
    ("Gujarat ke kitne shops scrape hue", ("live", "scraping", None, "Gujarat")),
    ("पंजाब में कितने बिजनेस मिले?", ("live", "scraping", None, "Punjab")),
    ("गुजरात में कितनी दुकानें मिलीं?", ("live", "scraping", None, "Gujarat")),
    ("how many businesses found today", ("live", "scraping", T, None)),
    ("how many businesses were scraped this week", ("live", "scraping", W, None)),
    ("scraping progress by state", ("live", "scraping", None, None)),
    ("Haryana mein kitni dukaan scrape hui?", ("live", "scraping", None, "Haryana")),
    ("businesses in haryana", ("live", "scraping", None, "Haryana")),
    ("Ahmedabad mein kitni dukaan mili", ("live", "scraping", None, "district:Ahmedabad")),
    ("how many shops in Surat", ("live", "scraping", None, "district:Surat")),
    ("kitne business scrape hue", ("live", "scraping", A, None)),
    # --- Workers / Claude ---------------------------------------------------------------------
    ("Are the workers healthy?", ("live", "workers", None, None)),
    ("is anything stuck?", ("live", "workers", None, None)),
    ("queue mein kuch atka hai kya", ("live", "workers", None, None)),
    ("How many Claude questions are left today?", ("live", "claude", None, None)),
    ("claude budget kitna bacha hai", ("live", "claude", None, None)),
    ("Is Claude working?", ("live", "claude", None, None)),
    # --- Must NOT be a live number ------------------------------------------------------------
    ("How do I see today's leads?", ("tab", "applications")),
    ("What is a lead?", ("define", "lead")),
    ("lead kise kehte hain", ("define", "lead")),
    ("Why are leads low today?", ("tab", "applications")),
    ("leads kam kyun aa rahe hain", ("tab", "applications")),
    ("How is a lead counted?", ("define", "lead")),
    ("What does qualified mean?", ("define", "qualified")),
    ("How do I send a campaign?", ("tab", "whatsapp-campaign")),
    ("campaign kaise bheju", ("tab", "whatsapp-campaign")),
    ("Where can I see campaign results?", ("tab", "whatsapp-history")),
    ("Where do I see replies?", ("tab", "whatsapp-inbox")),
    ("reply kahan dikhte hain", ("tab", "whatsapp-inbox")),
    ("How do I approve a template?", ("tab", "whatsapp-studio")),
    ("Why did my template get rejected?", ("tab", "whatsapp-templates")),
    ("How do I start scraping in Punjab?", ("tab", "dashboard")),
    ("Where are the documents of a lead?", ("tab", "applications")),
    ("What is DISHA?", ("not_live",)),
    ("What can you do?", ("not_live",)),
    ("hi", ("not_live",)),
    ("thank you", ("not_live",)),
    ("What is the Agent Quality tab?", ("tab", "agent-quality")),
    ("What is the growth plan?", ("tab", "whatsapp-insights")),
    ("how does the bot qualify a lead", ("not_live",)),
    ("What happens after documents are submitted?", ("not_live",)),
    ("What is ESAF?", ("define", "esaf")),
    ("What is a CSP?", ("define", "csp")),
    ("dispositions kya hain", ("tab", "dispositions")),
    ("Who can see the Partners tab?", ("not_live",)),
    ("How do I mask an Aadhaar?", ("tab", "applications")),
    ("aadhaar kaise mask kare", ("tab", "applications")),
    ("How do I file a document from a chat?", ("tab", "whatsapp-inbox")),
    ("Where do I see SBI branches?", ("tab", "config")),
    ("how to add a DC", ("tab", "dc-data")),
    ("Where are the worker agents?", ("tab", "agent-quality")),
    ("What does the Daily Brief agent do?", ("intent", "agent")),
    ("Lead Priority Agent kya karta hai", ("intent", "agent")),
    ("How many agents are there?", ("intent", "agents")),
    ("kitne tables hain", ("intent", "count_tables")),
    ("chat ki photo ko document mein file kaise karu?", ("tab", "whatsapp-inbox")),
    ("Inbox mein aayi PDF ko PAN card mark kaise kare", ("tab", "whatsapp-inbox")),
    ("Can I save a WhatsApp photo as their Aadhaar?", ("tab", "whatsapp-inbox")),
    ("How many files are there?", ("intent", "count_files")),
    ("Where do I see a lead's documents?", ("tab", "applications")),
]


def aware(t):
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc))


def windows():
    now = datetime.now(timezone.utc)
    mid = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return {"today": (mid, None), "yesterday": (mid - timedelta(days=1), mid), "week": (now - timedelta(days=7), None),
            "month": (now - timedelta(days=30), None), "total": (None, None)}


def inw(t, w):
    t = aware(t)
    if t is None:
        return False
    a, b = windows()[w]
    return (a is None or t >= a) and (b is None or t < b)


def seed_more(db):
    from src.models import Business
    from src.models.application import QualifiedLead
    from src.models.inbox import WhatsAppConversation, WhatsAppMessage
    from src.models.whatsapp import WhatsAppCampaign
    now = datetime.now(timezone.utc)
    mid = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    late_yday = mid - timedelta(hours=1)
    for i, (district, st) in enumerate([("Ahmedabad", "Gujarat"), ("Ahmedabad", "Gujarat"), ("Surat", "Gujarat")]):
        db.add(Business(business_id=f"bx{i}", job_id="j1", name=f"Shop x{i}", category="Kirana", source_query="q", state=st,
                        district=district, dedup_key=f"kx{i}", discovered_at=late_yday))
    db.add(WhatsAppConversation(phone="910000000099", documents_submitted_at=late_yday, created_at=late_yday))
    for i in range(2):
        db.add(WhatsAppMessage(message_id=f"my{i}", phone=f"91000000008{i}", direction="IN", kind="text", body="t",
                               created_at=late_yday))
    db.add(QualifiedLead(phone="910000000019", level="strong", state="Punjab", qualified_at=now - timedelta(days=2),
                         strongly_qualified_at=now - timedelta(days=2), created_at=now - timedelta(days=2)))
    db.add(WhatsAppCampaign(campaign_id="c0", name="Older campaign", template_id="t0", data_source_type="businesses",
                            status="COMPLETED", total_contacts=10, successful_count=9, failed_count=1, skipped_count=0,
                            pending_count=0, created_at=now - timedelta(days=20), completed_at=now - timedelta(days=20)))
    db.commit()


def truth(db, metric, window, field, question):
    """The headline number counted again, straight from the tables."""
    from src.models import Business, WhatsAppTemplate
    from src.models.application import QualifiedLead
    from src.models.inbox import WhatsAppConversation as C, WhatsAppMessage as Msg
    from src.models.whatsapp import WhatsAppCampaign as K, WhatsAppCampaignRecipient as R
    from src.services import applications as apps
    if metric in ("leads", "documents"):
        w = window or "today"
        return sum(1 for (t,) in db.query(C.documents_submitted_at) if inw(t, w))
    if metric == "applications":
        w = window or "today"
        return sum(1 for c in db.query(C) if apps.is_application(c) and inw(c.created_at, w))
    if metric == "qualified":
        if field == "strongly":
            return db.query(QualifiedLead).filter(QualifiedLead.strongly_qualified_at.isnot(None)).count()
        w = window or "total"
        return sum(1 for (t,) in db.query(QualifiedLead.qualified_at) if inw(t, w))
    if metric == "templates":
        st = [(s or "").upper() for (s,) in db.query(WhatsAppTemplate.status)]
        groups = {"approved": {"APPROVED", "ACTIVE"}, "pending": {"PENDING", "SUBMITTED", "IN_APPEAL"}, "rejected": {"REJECTED"}}
        return sum(1 for s in st if s in groups[field or "approved"])
    if metric == "sent":
        w = window or "today"
        rows = db.query(R.sent_at, R.delivered_at, R.read_at, R.failed_at).all()
        if field == "failed":
            return sum(1 for r in rows if inw(r[3], w))
        if field == "delivered":
            return sum(1 for r in rows if inw(r[0], w) and r[1] is not None)
        if field == "read":
            return sum(1 for r in rows if inw(r[0], w) and r[2] is not None)
        return sum(1 for r in rows if inw(r[0], w))
    if metric == "campaigns":
        if field == "count":
            return sum(1 for (t,) in db.query(K.created_at) if inw(t, window or "total"))
        last = db.query(K).order_by(K.created_at.desc()).first()
        return last.successful_count
    if metric == "replies":
        w = window or "today"
        rows = [(p, t) for p, t in db.query(Msg.phone, Msg.created_at).filter(Msg.direction == "IN") if inw(t, w)]
        return len(rows) if field == "messages" else len({p for p, _ in rows})
    if metric == "attention":
        return db.query(C).filter(C.needs_attention.is_(True)).count()
    if metric == "scraping":
        rows = db.query(Business.state, Business.district, Business.discovered_at).all()
        if field and field.startswith("district:"):
            d = field.split(":", 1)[1].lower()
            return sum(1 for s, di, t in rows if (di or "").lower() == d)
        if field:
            return sum(1 for s, di, t in rows if s == field)
        w = window or "total"
        return sum(1 for s, di, t in rows if inw(t, w))
    return None   # workers / claude: intent only


@pytest.fixture(scope="module")
def acc():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    cb.seed(db)
    seed_more(db)
    dc._put_setting(db, dc.BRIDGE_KEY, dc._now().isoformat())
    user = SimpleNamespace(role="manager", user_id="u-acc", email="m@x.test", full_name="Acc", allowed_tabs=None)
    dc.instant(db, "warm up", user)
    yield db, user
    db.close()
    engine.dispose()


def test_the_battery_is_big_and_covers_every_live_number():
    assert len(ACCURACY) >= 160
    metrics = {e[1] for _, e in ACCURACY if e[0] == "live"}
    assert metrics >= {"leads", "documents", "applications", "qualified", "templates", "sent", "campaigns", "replies",
                       "attention", "scraping"}
    windows_ = {e[2] for _, e in ACCURACY if e[0] == "live"}
    assert windows_ >= {"today", "yesterday", "week", "month", "total"}


@pytest.mark.parametrize("question,expected", ACCURACY, ids=[q[:60] for q, _ in ACCURACY])
def test_the_answer_is_the_right_card_with_the_right_number(acc, question, expected):
    db, user = acc
    card = dc.instant(db, question, user)
    if expected[0] == "not_live":
        assert card is None or not str(card.get("intent")).startswith("live_"), card.get("text")
        return
    assert card is not None, "went to Claude"
    intent = card.get("intent")
    if expected[0] == "live":
        _, metric, window, field = expected
        assert intent == f"live_{metric}", card.get("text")
        want = truth(db, metric, window, field, question)
        if want is not None:
            assert (card.get("stat") or {}).get("value") == want, card.get("text")
    else:
        assert cb.correct(card, expected), (intent, [l.get("tab") for l in card.get("links") or [] if l], card.get("text"))
