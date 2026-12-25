"""
Chat with DISHA's question battery (25 Dec 2026): what the team really asks, in English, Hindi
(Devanagari) and Hinglish, with what a right answer looks like. Used by
tests/test_disha_chat_coverage.py, and by hand to measure the chat:

    python tests/chat_battery.py        # one line per question, then the totals

Each entry is (question, expected), where expected is one of
  ("live", metric)    a live-number card: intent "live_<metric>"
  ("tab", tab_id)     an answer that links to (or is) that screen
  ("define", term)    a definition card: intent "define_<term>"
  ("intent", name)    one of the code-index intents (count_tables, which_table, agent, ...)
"""
from datetime import datetime, timedelta, timezone
from typing import List, Tuple

BATTERY: List[Tuple[str, Tuple[str, str]]] = [
    # --- Live numbers ------------------------------------------------------------------------
    ("How many leads today?", ("live", "leads")),
    ("leads this week", ("live", "leads")),
    ("aaj kitne leads aaye?", ("live", "leads")),
    ("इस हफ्ते कितनी लीड्स आईं?", ("live", "leads")),
    ("How many documents were submitted today?", ("live", "documents")),
    ("aaj kitne logon ne documents jama kiye", ("live", "documents")),
    ("आज कितने डॉक्यूमेंट जमा हुए?", ("live", "documents")),
    ("How many Kiosk form applications this week?", ("live", "applications")),
    ("kiosk form pe kitni applications aayi", ("live", "applications")),
    ("कितने आवेदन आए?", ("live", "applications")),
    ("How did the last campaign do?", ("live", "campaigns")),
    ("campaign ke results batao", ("live", "campaigns")),
    ("How many replies did we get on WhatsApp today?", ("live", "replies")),
    ("kitne logon ne reply kiya", ("live", "replies")),
    ("How many templates are approved?", ("live", "templates")),
    ("kitne template approve hue hain", ("live", "templates")),
    ("कितने टेम्पलेट अप्रूव हुए?", ("live", "templates")),
    ("scraping progress by state", ("live", "scraping")),
    ("kis state mein kitne business mile", ("live", "scraping")),
    ("Punjab mein kitni dukaan scrape hui?", ("live", "scraping")),
    ("राज्य के हिसाब से स्क्रैपिंग कितनी हुई?", ("live", "scraping")),
    ("Which agents are on right now?", ("intent", "agents")),
    ("kaunse agents band hain", ("intent", "agents")),
    ("Are the workers healthy?", ("live", "workers")),
    ("worker health kaisi hai", ("live", "workers")),
    ("Is anything stuck in the queue?", ("live", "workers")),
    ("How much Claude budget is left today?", ("live", "claude")),
    ("claude ke kitne sawal bache hain aaj", ("live", "claude")),
    ("How many qualified leads do we have?", ("live", "qualified")),
    ("qualified leads kitne hain is mahine", ("live", "qualified")),
    ("How many messages did the campaign send this week?", ("live", "sent")),
    ("How many messages were sent today?", ("live", "sent")),
    ("Aaj kitne messages bheje gaye?", ("live", "sent")),
    ("How many messages did we send yesterday?", ("live", "sent")),
    ("कल कितने मैसेज भेजे गए?", ("live", "sent")),
    ("How many messages were delivered this week?", ("live", "sent")),
    ("kitne campaign bheje gaye", ("live", "campaigns")),
    ("how many chats need attention?", ("live", "attention")),
    ("kitne chats handover pe hain", ("live", "attention")),
    ("How many businesses have we found in total?", ("live", "scraping")),
    ("leds today", ("live", "leads")),
    ("how many aplications this week", ("live", "applications")),
    ("tempalte approved count", ("live", "templates")),
    # --- How to ------------------------------------------------------------------------------
    ("How do I start a campaign?", ("tab", "whatsapp-campaign")),
    ("campaign kaise bhejte hain", ("tab", "whatsapp-campaign")),
    ("कैंपेन कैसे शुरू करें?", ("tab", "whatsapp-campaign")),
    ("How do I add a new template?", ("tab", "whatsapp-studio")),
    ("naya template kaise banaye", ("tab", "whatsapp-studio")),
    ("How can I see a lead's documents?", ("tab", "applications")),
    ("lead ke documents kaise dekhe", ("tab", "applications")),
    ("लीड के डॉक्यूमेंट कहाँ देखें?", ("tab", "applications")),
    ("How do I give someone access?", ("intent", "howto")),   # a manager: the admin does it
    ("What can a member role do?", ("define", "roles")),
    ("roles kya kya hain", ("define", "roles")),
    ("demo account kya kar sakta hai", ("define", "roles")),
    ("How do I teach the bot a new FAQ?", ("tab", "whatsapp-inbox")),
    ("how do I export businesses to excel", ("tab", "businesses")),
    ("How do I stop scraping?", ("tab", "dashboard")),
    # --- Where is X ----------------------------------------------------------------------------
    ("Where is the growth plan?", ("tab", "whatsapp-insights")),
    ("inbox kahan hai", ("tab", "whatsapp-inbox")),
    ("dispositions kahan dekhu", ("tab", "dispositions")),
    ("where can I see SBI branches", ("tab", "config")),
    ("DC data kahan hai", ("tab", "dc-data")),
    ("डैशबोर्ड कहाँ है?", ("tab", "dashboard")),
    ("where do I see campaign history", ("tab", "whatsapp-history")),
    ("Where are partner API keys?", ("tab", "partners")),
    ("kaha dekhu kaunsa template approve hua", ("tab", "whatsapp-templates")),
    # --- Why ---------------------------------------------------------------------------------
    ("Why are leads not showing?", ("tab", "applications")),
    ("leads kyun nahi dikh rahe", ("tab", "applications")),
    ("Why was my template rejected?", ("tab", "whatsapp-templates")),
    ("template reject kyun hua?", ("tab", "whatsapp-templates")),
    ("टेम्पलेट रिजेक्ट क्यों हुआ?", ("tab", "whatsapp-templates")),
    ("Why did the campaign fail for some numbers?", ("tab", "whatsapp-history")),
    ("why is scraping stopped", ("tab", "dashboard")),
    ("bot ne reply kyun nahi kiya", ("tab", "whatsapp-inbox")),
    # --- Definitions -------------------------------------------------------------------------
    ("What is a qualified lead?", ("define", "qualified")),
    ("qualified lead ka matlab kya hai", ("define", "qualified")),
    ("What is a CSP?", ("define", "csp")),
    ("CSP kya hota hai", ("define", "csp")),
    ("सीएसपी क्या है?", ("define", "csp")),
    ("What is ESAF?", ("define", "esaf")),
    ("ESAF offer kya hai", ("define", "esaf")),
    ("What is a disposition?", ("tab", "dispositions")),
    ("What counts as a lead?", ("define", "lead")),
    ("strongly qualified ka matlab", ("define", "qualified")),
    # --- The project and its code --------------------------------------------------------------
    ("How many tables are there?", ("intent", "count_tables")),
    ("Leads kaunsi table mein hain?", ("intent", "which_table")),
    ("What does the Template Writer do?", ("intent", "agent")),
    ("Template Writer band karo", ("intent", "switch")),
    ("Worker agents dikhao", ("intent", "workers")),
    ("kitne API routes hain", ("intent", "count_routes")),
    ("Which table stores documents?", ("intent", "which_table")),
    ("What does the reminder bot do?", ("intent", "agent")),
    ("where is send_message defined", ("intent", "search")),
    ("कितने एजेंट हैं?", ("intent", "agents")),
]


def seed(db) -> None:
    """A few rows of everything the live answers count (made-up, no real person)."""
    from src.models import Business, WhatsAppTemplate
    from src.models.application import QualifiedLead
    from src.models.inbox import WhatsAppConversation, WhatsAppMessage
    from src.models.whatsapp import WhatsAppCampaign, WhatsAppCampaignRecipient
    now = datetime.now(timezone.utc)
    for i, state in enumerate(["Gujarat"] * 5 + ["Punjab"] * 3 + ["Haryana"] * 2):
        db.add(Business(business_id=f"b{i}", job_id="j1", name=f"Shop {i}", category="Kirana", source_query="q", state=state, district="D", dedup_key=f"k{i}",
                        discovered_at=now - timedelta(days=i)))
    for i in range(4):
        db.add(WhatsAppConversation(phone=f"91000000000{i}", documents_submitted_at=now - timedelta(days=i * 3),
                                    needs_attention=(i == 0), created_at=now - timedelta(days=i * 3)))
        db.add(WhatsAppMessage(message_id=f"m{i}", phone=f"91000000000{i}", direction="IN", kind="text",
                               body="test", created_at=now - timedelta(hours=i * 30)))
    for i, st in enumerate(["APPROVED", "APPROVED", "REJECTED", "PENDING", "Draft"]):
        db.add(WhatsAppTemplate(template_id=f"t{i}", name=f"tmpl_{i}", status=st, body="Hello", created_at=now))
    db.add(WhatsAppCampaign(campaign_id="c1", name="Test campaign", template_id="t0", data_source_type="businesses", status="COMPLETED",
                            total_contacts=100, successful_count=90, failed_count=6, skipped_count=4,
                            pending_count=0, created_at=now - timedelta(days=1), completed_at=now - timedelta(days=1)))
    # Messages by when they went out: today 2 (2 delivered, 1 read), yesterday 2 sent + 1 that failed.
    for i, (sent, dlv, read, failed) in enumerate([(now, now, now, None), (now, now, None, None),
                                                   (now - timedelta(days=1), now - timedelta(days=1), None, None),
                                                   (now - timedelta(days=1), now - timedelta(days=1), None, None),
                                                   (None, None, None, now - timedelta(days=1))]):
        db.add(WhatsAppCampaignRecipient(recipient_id=f"r{i}", campaign_id="c1", phone=f"91000000002{i}",
                                         status="FAILED" if failed else ("READ" if read else "DELIVERED"),
                                         sent_at=sent, delivered_at=dlv, read_at=read, failed_at=failed))
    for i in range(3):
        db.add(QualifiedLead(phone=f"91000000001{i}", level="qualified", state="Gujarat",
                             qualified_at=now - timedelta(days=i * 10), created_at=now - timedelta(days=i * 10)))
    db.commit()


def classify(card: dict) -> str:
    """instant / claude / fallback / out_of_scope for one ask() result."""
    if card.get("pending"):
        return "claude"
    if card.get("intent") in ("no_claude", "busy"):
        return "fallback"
    if card.get("intent") == "out_of_scope":
        return "out_of_scope"
    return "instant"


def correct(card: dict, expected: Tuple[str, str]) -> bool:
    kind, value = expected
    intent = card.get("intent") or ""
    tabs = {l.get("tab") for l in card.get("links") or [] if l}
    if card.get("screen"):
        tabs.add(card["screen"].get("id"))
    if kind == "live":
        return intent == f"live_{value}"
    if kind == "define":
        return intent == f"define_{value}"
    if kind == "tab":
        return value in tabs
    return intent == value


def _main() -> None:   # pragma: no cover - a measuring tool, run by hand
    import os
    import sys
    from types import SimpleNamespace
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    os.environ.setdefault("BOOTSTRAP_ADMIN_EMAIL", "admin.test@eko.co.in")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    import src.models  # noqa: F401
    from src.database import Base
    from src.services import disha_chat as dc
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    seed(db)
    dc._put_setting(db, dc.BRIDGE_KEY, dc._now().isoformat())
    user = SimpleNamespace(role="manager", user_id="u-battery", email="m@x.test", full_name="Battery")
    totals = {}
    for q, exp in BATTERY:
        from src.models.chat import ChatQuestion
        db.query(ChatQuestion).delete()
        db.commit()
        card = dc.ask(db, user, q)
        cls = classify(card)
        ok = cls == "instant" and correct(card, exp)
        tag = "instant_ok" if ok else "instant_wrong" if cls == "instant" else cls
        totals[tag] = totals.get(tag, 0) + 1
        print(f"{tag:14} {card.get('intent', ''):16} {exp[0]}:{exp[1]:20} {q}")
    print(totals, "of", len(BATTERY))


if __name__ == "__main__":
    _main()
