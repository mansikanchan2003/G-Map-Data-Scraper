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

RANDOM (2 Jan 2027) is the confusing and random side: small talk, thanks, rude words, jokes, off-topic, voice-typed
and misspelt questions, one word, Eko's offers asked every way, two questions in one. Its extra kinds:
  ("self", title)     one of DISHA's own answers (knowledge/disha-self.md, that section)
  ("eko", title)      Eko's pack answered, from the section whose title holds this text
  ("multi", "a+b")    two questions in one, both answered: the parts' intents
  ("claude", "")      nothing instant fits, it goes to Claude (with the chat before it, for a follow-up)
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

RANDOM: List[Tuple[str, Tuple[str, str]]] = [
    # --- Greetings and small talk, typed the way people type --------------------------------------
    ("hii", ("self", "Hello")),
    ("hlo", ("self", "Hello")),
    ("hellooo disha", ("self", "Hello")),
    ("gm", ("self", "Hello")),
    ("namaste didi", ("self", "Hello")),
    ("kaisi ho disha", ("self", "How are you")),
    ("how r u", ("self", "How are you")),
    ("हाउ आर यू", ("self", "How are you")),
    ("हू आर यू", ("self", "Who are you")),
    ("और हु आर यू", ("self", "Who are you")),          # asked on the live site, 2 Jan 2027
    ("tumhara naam kya hai", ("self", "Who are you")),
    ("who built u", ("self", "Who made you")),
    ("what can u do", ("self", "What can you do")),
    ("kya kar sakti ho", ("self", "What can you do")),
    ("what does disha mean", ("self", "What does DISHA stand for")),
    ("are you a robot", ("self", "Are you a robot")),
    ("are you human", ("self", "Are you a robot")),
    # --- Thanks, okay, praise, love, rude words, jokes, off-topic, bye ----------------------------
    ("thank you", ("self", "Thank you")),
    ("thanks disha", ("self", "Thank you")),
    ("shukriya", ("self", "Thank you")),
    ("धन्यवाद", ("self", "Thank you")),
    ("ok", ("self", "Okay")),
    ("hmm", ("self", "Okay")),
    ("you are smart", ("self", "You are great")),
    ("you are awesome", ("self", "You are great")),
    ("I love you", ("self", "Sweet words")),
    ("will you marry me", ("self", "Sweet words")),
    ("you are stupid", ("self", "Sorry")),
    ("bakwas", ("self", "Sorry")),
    ("useless bot", ("self", "Sorry")),
    ("tell me a joke", ("self", "Tell me a joke")),
    ("ek joke sunao", ("self", "Tell me a joke")),
    ("what is the weather today", ("self", "Off topic")),
    ("who is the prime minister", ("self", "Off topic")),
    ("cricket score", ("self", "Off topic")),
    ("bye", ("self", "Bye")),
    ("good night", ("self", "Bye")),
    # --- Eko, as voice typing and spelling bring it --------------------------------------------
    ("एक", ("eko", "What is Eko")),                     # voice typing writes Eko as "एक" (live, 2 Jan 2027)
    ("एक क्या है", ("eko", "What is Eko")),
    ("इको", ("eko", "What is Eko")),
    ("ऐको के बारे में बताओ", ("eko", "What is Eko")),
    ("wat is eko", ("eko", "What is Eko")),
    ("eko ka full form", ("eko", "What is Eko")),
    ("eko kaun si company hai", ("eko", "What is Eko")),
    # --- The offers, asked every way ---------------------------------------------------------------
    ("SBI kiosk me kitna paisa lagta hai", ("eko", "set-up cost")),
    ("SBI kiosk ka amount kitna hai", ("eko", "set-up cost")),
    ("what is the amount for sbi kiosk", ("eko", "set-up cost")),
    ("how much investment for sbi kiosk", ("eko", "set-up cost")),
    ("sbi kiosk me kamai kitni hoti hai", ("eko", "earnings")),
    ("sbi csp banne ke liye kya chahiye", ("eko", "who can apply")),
    ("SBI kiosk operator kaise bane", ("eko", "steps to start")),
    ("SBI kiosk kin states me hai", ("eko", "where")),
    ("esaf me kitne paise lagte hain", ("eko", "ESAF Banking Agent: cost")),
    ("esaf ka amount", ("eko", "ESAF Banking Agent: cost")),
    ("ESAF micro atm price", ("eko", "ESAF Banking Agent: cost")),
    ("ई-सैफ़ में कितना पैसा लगता है", ("eko", "ESAF Banking Agent: cost")),
    ("esaf commission kitna hai", ("eko", "ESAF Banking Agent: earnings")),
    ("ESAF ke documents", ("eko", "ESAF Banking Agent: documents")),
    ("HDFC kiosk kya hai", ("eko", "HDFC")),
    ("HDFC kahan available hai", ("eko", "HDFC")),
    ("एचडीएफसी के बारे में बताओ", ("eko", "HDFC")),
    ("SBI vs ESAF difference", ("eko", "side by side")),
    ("sbi aur esaf me kya fark hai", ("eko", "side by side")),
    ("is it free", ("eko", "Cost, certain income and trust")),
    ("zero investment hai kya", ("eko", "Cost, certain income and trust")),
    ("guaranteed income hai?", ("eko", "Cost, certain income and trust")),
    ("is eko rbi approved", ("eko", "Cost, certain income and trust")),
    ("ईसैफ क्या है", ("define", "esaf")),
    # --- Screens, words and how-to ----------------------------------------------------------------
    ("what is tara", ("define", "tara")),
    ("tara kya hai", ("define", "tara")),
    ("goal kitna hai", ("define", "goal")),
    ("what is the revenue goal", ("define", "goal")),
    ("target kya hai", ("define", "goal")),
    ("lead kab count hoti hai", ("define", "lead")),
    ("dispostion kya hai", ("define", "disposition")),
    ("password kaise badlu", ("intent", "howto_app")),
    ("तारा क्या है", ("define", "tara")),
    ("CSP kya hai", ("define", "csp")),
    ("what is a kiosk", ("define", "csp")),
    ("what are dispositions", ("define", "disposition")),
    ("what is dc data", ("define", "dc")),
    ("what is a qualified lead", ("define", "qualified")),
    ("campaign kaise bheju", ("tab", "whatsapp-campaign")),
    # --- Live numbers asked loosely ------------------------------------------------------------------
    ("aaj scraping kitne baje shuru hui", ("live", "scraping")),
    ("आज स्क्रैपिंग कितने बजे शुरू हुई", ("live", "scraping")),   # asked on the live site, 2 Jan 2027
    ("when did scraping start today", ("live", "scraping")),
    ("scraping chal rahi hai kya", ("live", "scraping")),
    ("scraaping status", ("live", "scraping")),
    ("aaj kitne log ne reply kiya", ("live", "replies")),
    ("kitne templates approved hain", ("live", "templates")),
    ("last campaign kaisa gaya", ("live", "campaigns")),
    ("aaj kitni dukaan mili", ("live", "scraping")),
    # --- Complaints ------------------------------------------------------------------------------------
    ("bot kaam nahi kar raha", ("intent", "why")),
    ("whatsapp bot reply nahi de raha", ("intent", "why")),
    # --- Two questions in one ----------------------------------------------------------------------------
    ("aaj kitne leads aaye aur kitne templates approved hain", ("multi", "live_leads+live_templates")),
    # --- Follow-ups and the unknowable go to Claude, with the chat before them --------------------------
    ("I am asking about the amount", ("claude", "")),  # asked on the live site, 2 Jan 2027
    ("pichla jawab fir se batao", ("claude", "")),
    ("what is 2+2", ("claude", "")),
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


# The same answer under another title: the product's self pack, and Eko's own version of it (knowledge/eko-kiosk.md).
SELF_SAME = {"Who are you": {"DISHA at Eko: who she is"}, "What can you do": {"DISHA at Eko: what she can do"},
             "What does DISHA stand for": {"What does DISHA mean"},
             "Are you a robot": {"Who are you", "DISHA at Eko: who she is"}}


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
    if kind == "self":
        titles = {value} | SELF_SAME.get(value, set())
        return intent == "self" and any(src.split(": ", 1)[-1] in titles for src in card.get("sources") or [])
    if kind == "eko":
        return intent == "eko" and value.lower() in (card.get("text") or "").lower()
    if kind == "multi":
        return intent == "multi" and "+".join(card.get("parts") or []) == value
    if kind == "claude":
        return False   # an instant card for a question only Claude can answer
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
    for q, exp in BATTERY + RANDOM:
        from src.models.chat import ChatQuestion
        db.query(ChatQuestion).delete()
        db.commit()
        card = dc.ask(db, user, q)
        cls = classify(card)
        ok = cls == "claude" if exp[0] == "claude" else cls == "instant" and correct(card, exp)
        tag = "instant_ok" if ok else "instant_wrong" if cls == "instant" else cls
        totals[tag] = totals.get(tag, 0) + 1
        print(f"{tag:14} {card.get('intent', ''):16} {exp[0]}:{exp[1]:20} {q}")
    print(totals, "of", len(BATTERY) + len(RANDOM))


if __name__ == "__main__":
    _main()
