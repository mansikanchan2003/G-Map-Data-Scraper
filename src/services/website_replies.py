"""
Answers to Kiosk-website leads who reply to their website nudges (31 Dec 2026).

The owner (31 Dec 2026): Pranjal's nudges keep going, but the replies are handled our way:
until now every reply from a Kiosk Application Form lead became a ticket, answered neither
from the knowledge base nor by Claude. Now a reply is answered the way the bot answers our
own leads, and a person gets a ticket only when one is needed.

In order, for a reply from someone we nudged (website_nudges.handle_reply has already dealt
with STOP and START):

1. The "Need help" button: what to do next on their own application (its step, the link),
   and an invitation to write their question or reply "Call me". No ticket.
2. They ask for a person ("call me", "talk to someone", a time to call, "I don't
   understand"), say they already run a CSP, or are upset (a problem, a complaint, angry
   words): the team, with a ticket, and a short thank-you. When the message also asks a real
   question (claude_answers.real_question; not a bare "call me"), Claude CLI drafts an answer for
   the team as well (1 Jan 2027), as it does while the bot is paused in their chat.
3. A question Eko's confirmed FAQ answers (eko_knowledge), for their bank: ESAF's and HDFC's
   money, earnings, eligibility and documents have their own answers (ESAF ₹2,100 registration
   required, Micro ATM ₹1,300 + GST optional, 10th pass or above, never a commission figure;
   HDFC Bank Kiosk Operator figures only on a call); an SBI-only answer is never sent to
   them. Fearing a fraud: the answer about Eko, and a ticket so a person calls (as for our leads).
4. An answer a person approved earlier from Claude (claude_answers' learned answers), for
   the same bank.
5. What their reply stands for (reply_dispositions' fixed rules): not interested, wrong
   number or later: a polite close, and the series ends; already applied: where their
   application stands.
6. A question nothing above answers, or a voice note: a ticket, and Claude CLI drafts an
   answer for the team (claude_answers.ask; Claude never writes to anyone itself, AGM-F07).
7. "ok", "thanks", "hello": a short warm reply with their link, at most once in 12 hours.
   Nothing else, and no ticket.

Every answer is in the language of their last message (English, Hindi, or Hindi in Latin
letters), and is checked against the word rules (never free, guaranteed, RBI approved,
official, zero investment, Banking Touch Point) before it goes; one that breaks them is
not sent and the next tier takes over.

Website leads get only their own nudges (the owner, 31 Dec 2026): nothing here starts DISHA's
journey for them. No bot step, no disposition, no handover (whose follow-ups would message
them), no campaign mark: only the answer. Their nudges go on by website_nudges' own rules:
an answered reply leaves the series running (the next nudge waits 24 hours after their
message, as busy_reason says); a hand-over to the team, a close or a "later" ends it.
"""
import logging
import re
from datetime import timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.services import inbox, website_nudge_catalog as catalog

logger = logging.getLogger("gmap_scraper.website_replies")

# Who sent an answer, in the Inbox and the message log: not counted as a nudge (website_nudges).
SENT_BY = "website_reply"
SMALL_TALK_GAP = timedelta(hours=12)
# More answers than this in an hour and the bot goes quiet (an auto-reply loop).
MAX_ANSWERS_AN_HOUR = 6

EN, HI, HINGLISH = "en", "hi", "hinglish"
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")

# Asking for a person. Whole phrases, lower-cased (reply_dispositions._has).
HUMAN = (
    "talk to", "speak to", "speak with", "talk with", "real person", "human", "customer care",
    "customer support", "your team", "someone from", "contact me", "call me", "call karo", "call kariye",
    "call kijiye", "call kar do", "call kar dijiye", "call karna", "phone karo", "phone kijiye", "mujhe call",
    "kisi se baat", "team se baat", "baat karni", "baat karna", "baat karao", "baat karwao", "baat kara do",
    "insaan se", "insan se",
    "बात करनी", "बात करना", "बात कराओ", "बात करवाओ", "किसी से बात", "टीम से बात", "कॉल करें", "कॉल करो",
    "कॉल कीजिए", "कॉल कर दो", "फोन करो", "फोन करें", "फ़ोन करें", "फ़ोन करो", "मुझे कॉल",
)
# Upset, or a problem only a person can sort out.
UPSET = (
    "problem", "issue", "error", "not working", "complaint", "shikayat", "nahi chal", "nahi khul",
    "nahi khulta", "nahi ho raha", "nahi ho rahi", "open nahi", "link not", "doesn't open", "does not open",
    "not opening", "refund", "paise wapas", "paisa wapas", "worst", "bakwas", "bekar", "pagal", "harass",
    "pareshan", "gussa", "angry", "disappointed", "irritate", "spam",
    "शिकायत", "समस्या", "परेशान", "बकवास", "बेकार", "नहीं खुल", "नहीं चल", "पैसे वापस", "गुस्सा",
)
# Dispositions (reply_dispositions) that mean a person: a call, a time to call, or a language they cannot read.
FOR_THE_TEAM = ("int_callback", "busy_at_time", "busy_later", "lang_barrier", "dup_existing")
CLOSE = ("ni_mistake", "ni_no_requirement", "ni_currently", "inv_denied", "inv_incorrect", "ndm_not_applicant")
LATER = ("hold_later", "hold_after_date", "hold_financial")
STATUS = ("dup_in_process",)
SMALL = ("busy_busy", "ndm_unavailable")

# Never in an answer to a website lead (Pranjal's rules and the owner's).
_BANNED = re.compile(r"\bfree\b|zero investment|no investment|guarantee|rbi approved|\bofficial\b|"
                     r"banking touch ?point|मुफ़्त|मुफ्त|फ्री|गारंटी|ज़ीरो निवेश|शून्य निवेश", re.I)

# FAQ answers that hold for every bank; the rest are SBI's and go to SBI leads only.
ALL_BANKS = {"job", "real", "promise", "salary", "customer_charges", "security", "audit", "ngo",
             "apply_online", "operator_role"}
MONEY = {"fees", "investment", "setup_cost"}
EARNINGS = {"earnings", "earning_lines", "commission_paid", "women"}


def _link(bank: str) -> str:
    return f"https://kiosk.eko.in/apply?bank={bank}"


def _product(bank: str) -> str:
    return catalog.PRODUCT.get(bank, catalog.PRODUCT["sbi"])


PENDING = {
    "documents": {EN: "document upload", HINGLISH: "documents upload", HI: "दस्तावेज़ अपलोड"},
    "submit": {EN: "final submission", HINGLISH: "final submit", HI: "फ़ाइनल सबमिट"},
}

TEXTS: Dict[str, Dict[str, str]] = {
    "help_incomplete": {
        EN: "Happy to help! 😊 You can continue your {P} application from where you stopped: {link}\n\n"
            "If anything is unclear, just write your question here and we will answer it. "
            "To talk to our team, reply *Call me*.",
        HINGLISH: "Zaroor madad karenge! 😊 Aap apna {P} application wahin se aage badha sakte hain jahan ruke the: "
                  "{link}\n\nKuch samajh na aaye to apna sawaal yahin likhiye, hum jawab denge. "
                  "Hamari team se baat karni ho to *Call me* likhiye.",
        HI: "ज़रूर मदद करेंगे! 😊 आप अपना {P} आवेदन वहीं से आगे बढ़ा सकते हैं जहाँ रुके थे: {link}\n\n"
            "कुछ समझ न आए तो अपना सवाल यहीं लिखिए, हम जवाब देंगे। हमारी टीम से बात करनी हो तो *Call me* लिखिए।",
    },
    "help_pending_step": {
        EN: "Happy to help! 😊 Your {P} application has one step left: {item}. You can complete it here: {link}\n\n"
            "If anything is unclear, just write your question here and we will answer it. "
            "To talk to our team, reply *Call me*.",
        HINGLISH: "Zaroor madad karenge! 😊 Aapke {P} application mein bas ek step baaki hai: {item}. "
                  "Ise yahan poora karein: {link}\n\nKuch samajh na aaye to apna sawaal yahin likhiye, hum jawab "
                  "denge. Hamari team se baat karni ho to *Call me* likhiye.",
        HI: "ज़रूर मदद करेंगे! 😊 आपके {P} आवेदन में बस एक स्टेप बाकी है: {item}। इसे यहाँ पूरा करें: {link}\n\n"
            "कुछ समझ न आए तो अपना सवाल यहीं लिखिए, हम जवाब देंगे। हमारी टीम से बात करनी हो तो *Call me* लिखिए।",
    },
    "help_received": {
        EN: "Happy to help! 😊 We have received your {P} application and our team is reviewing it. "
            "You can check it here: {link}\n\nIf you have a question, just write it here. "
            "To talk to our team, reply *Call me*.",
        HINGLISH: "Zaroor madad karenge! 😊 Humein aapka {P} application mil gaya hai aur hamari team ise check kar "
                  "rahi hai. Apna application yahan dekhein: {link}\n\nKoi sawaal ho to yahin likhiye. "
                  "Hamari team se baat karni ho to *Call me* likhiye.",
        HI: "ज़रूर मदद करेंगे! 😊 हमें आपका {P} आवेदन मिल गया है और हमारी टीम इसे देख रही है। अपना आवेदन यहाँ "
            "देखें: {link}\n\nकोई सवाल हो तो यहीं लिखिए। हमारी टीम से बात करनी हो तो *Call me* लिखिए।",
    },
    "team": {
        EN: "Thank you. Someone from our team will message you here soon. 🙏",
        HINGLISH: "Dhanyavaad. Hamari team ka koi saathi jald hi yahin aapse baat karega. 🙏",
        HI: "धन्यवाद। हमारी टीम का कोई साथी जल्द ही यहीं आपसे बात करेगा। 🙏",
    },
    "call": {
        EN: "Sure! 😊 Someone from our team will call you on this number soon.",
        HINGLISH: "Zaroor! 😊 Hamari team ka koi saathi jald hi aapko isi number par call karega.",
        HI: "ज़रूर! 😊 हमारी टीम का कोई साथी जल्द ही आपको इसी नंबर पर कॉल करेगा।",
    },
    "upset": {
        EN: "We are sorry for the trouble. 🙏 Someone from our team will get back to you here soon.",
        HINGLISH: "Aapko hui pareshani ke liye maafi chahte hain. 🙏 Hamari team ka koi saathi jald hi yahin aapse "
                  "sampark karega.",
        HI: "आपको हुई परेशानी के लिए माफ़ी चाहते हैं। 🙏 हमारी टीम का कोई साथी जल्द ही यहीं आपसे संपर्क करेगा।",
    },
    "question": {
        EN: "Thank you for your question! 🙏 Our team will answer you here shortly.",
        HINGLISH: "Sawaal poochhne ke liye dhanyavaad! 🙏 Hamari team jald hi yahin jawab degi.",
        HI: "सवाल पूछने के लिए धन्यवाद! 🙏 हमारी टीम जल्द ही यहीं जवाब देगी।",
    },
    "small_talk": {
        EN: "Thank you! 😊 You can continue your {P} application here whenever you are ready: {link}\n\n"
            "If you have a question, just write it here.",
        HINGLISH: "Dhanyavaad! 😊 Jab aap taiyaar hon, apna {P} application yahan aage badhayein: {link}\n\n"
                  "Koi sawaal ho to yahin likhiye.",
        HI: "धन्यवाद! 😊 जब आप तैयार हों, अपना {P} आवेदन यहाँ आगे बढ़ाएँ: {link}\n\nकोई सवाल हो तो यहीं लिखिए।",
    },
    "close": {
        EN: "No problem, thank you for letting us know. 🙏 We will not message you about this application again. "
            "If you change your mind, you can continue here any time: {link}",
        HINGLISH: "Koi baat nahi, batane ke liye dhanyavaad. 🙏 Is application ke baare mein hum aapko aur message "
                  "nahi karenge. Kabhi mann bane to yahan se aage badh sakte hain: {link}",
        HI: "कोई बात नहीं, बताने के लिए धन्यवाद। 🙏 इस आवेदन के बारे में हम आपको और मैसेज नहीं करेंगे। कभी मन बने "
            "तो यहाँ से आगे बढ़ सकते हैं: {link}",
    },
    "later": {
        EN: "No problem! 😊 Continue whenever it suits you: {link}\n\nWe will not remind you again for now. "
            "If you have a question, just write it here.",
        HINGLISH: "Koi baat nahi! 😊 Jab aapko theek lage, yahan se aage badhein: {link}\n\nAbhi hum aapko dobara "
                  "yaad nahi dilayenge. Koi sawaal ho to yahin likhiye.",
        HI: "कोई बात नहीं! 😊 जब आपको ठीक लगे, यहाँ से आगे बढ़ें: {link}\n\nअभी हम आपको दोबारा याद नहीं दिलाएँगे। "
            "कोई सवाल हो तो यहीं लिखिए।",
    },
    # The bank's own answers (the owner's rules: ESAF 29 Dec 2026, HDFC 29 Dec 2026).
    "esaf_money": {
        EN: "To become an ESAF Banking Agent with Eko there is a one-time registration fee of ₹2,100 (required). "
            "A Micro ATM is optional: ₹1,300 + GST, only if you want one. No big investment, no shop rent and no "
            "stock to buy. You need to have passed at least 10th. Nobody should ask you for any other money in the "
            "name of an allotment.",
        HINGLISH: "Eko ke saath ESAF Banking Agent banne ke liye ek baar ki registration fee ₹2,100 hai (zaroori). "
                  "Micro ATM optional hai: ₹1,300 + GST, sirf tab jab aapko chahiye. Koi bada investment nahi, na "
                  "dukaan ka kiraya, na stock. Kam se kam 10th pass hona zaroori hai. Allotment ke naam par koi aur "
                  "paise maange to na dein.",
        HI: "Eko के साथ ESAF बैंकिंग एजेंट बनने के लिए एक बार की रजिस्ट्रेशन फ़ीस ₹2,100 है (ज़रूरी)। Micro ATM "
            "वैकल्पिक है: ₹1,300 + GST, सिर्फ़ तब जब आपको चाहिए। कोई बड़ा निवेश नहीं, न दुकान का किराया, न स्टॉक। कम से "
            "कम 10वीं पास होना ज़रूरी है। अलॉटमेंट के नाम पर कोई और पैसे माँगे तो न दें।",
    },
    "esaf_earnings": {
        EN: "As an ESAF Banking Agent you earn a commission on every transaction you do for your customers. What "
            "you earn depends on your work and your area, so we do not quote figures here; our team explains how it "
            "works on a call. Reply *Call me* if you would like one.",
        HINGLISH: "ESAF Banking Agent ke roop mein aapko apne customers ke har transaction par commission milta hai. "
                  "Kamaai aapke kaam aur ilaake par nirbhar karti hai, isliye hum yahan koi figure nahi batate; "
                  "hamari team call par samjhati hai. Call chahiye to *Call me* likhiye.",
        HI: "ESAF बैंकिंग एजेंट के रूप में आपको अपने ग्राहकों के हर ट्रांज़ैक्शन पर कमीशन मिलता है। कमाई आपके काम और "
            "इलाके पर निर्भर करती है, इसलिए हम यहाँ कोई आँकड़ा नहीं बताते; हमारी टीम कॉल पर समझाती है। कॉल चाहिए तो "
            "*Call me* लिखिए।",
    },
    "esaf_eligibility": {
        EN: "To become an ESAF Banking Agent you need to have passed at least 10th. There is a one-time registration "
            "fee of ₹2,100; a Micro ATM (₹1,300 + GST) is optional.",
        HINGLISH: "ESAF Banking Agent banne ke liye kam se kam 10th pass hona zaroori hai. Ek baar ki registration "
                  "fee ₹2,100 hai; Micro ATM (₹1,300 + GST) optional hai.",
        HI: "ESAF बैंकिंग एजेंट बनने के लिए कम से कम 10वीं पास होना ज़रूरी है। एक बार की रजिस्ट्रेशन फ़ीस ₹2,100 है; "
            "Micro ATM (₹1,300 + GST) वैकल्पिक है।",
    },
    "hdfc_call": {
        EN: "For the HDFC Bank Kiosk Operator, our team confirms the investment, fees, earnings and eligibility "
            "with you on a call, so you get the exact details for your village. Reply *Call me* and we will call you.",
        HINGLISH: "HDFC Bank Kiosk Operator ke liye investment, fees, kamaai aur eligibility hamari team aapko call "
                  "par batati hai, taaki aapke gaon ki sahi jaankari mile. *Call me* likhiye, hum aapko call karenge.",
        HI: "HDFC Bank Kiosk Operator के लिए निवेश, फ़ीस, कमाई और पात्रता हमारी टीम आपको कॉल पर बताती है, ताकि आपके "
            "गाँव की सही जानकारी मिले। *Call me* लिखिए, हम आपको कॉल करेंगे।",
    },
    "sbi_fees": {
        EN: "There is no fee to apply, and nobody should ask you for money in the name of an allotment. Starting an "
            "SBI Kiosk Banking Outlet takes ₹3–5 lakh, depending on the location; that money stays yours, in your "
            "e-wallet, to serve your customers.",
        HINGLISH: "Apply karne ki koi fee nahi hai, aur allotment ke naam par kisi ko paise na dein. SBI Kiosk Banking "
                  "Outlet shuru karne mein location ke hisaab se ₹3–5 lakh lagte hain; yeh paisa aapka hi rehta hai, "
                  "aapke e-wallet mein, customers ki seva ke liye.",
        HI: "अप्लाई करने की कोई फ़ीस नहीं है, और अलॉटमेंट के नाम पर किसी को पैसे न दें। SBI कियोस्क बैंकिंग आउटलेट "
            "शुरू करने में लोकेशन के हिसाब से ₹3–5 लाख लगते हैं; यह पैसा आपका ही रहता है, आपके ई-वॉलेट में, ग्राहकों की "
            "सेवा के लिए।",
    },
    "sbi_earnings": {
        EN: "You earn a commission on every service and enrolment, and incentives for meeting goals. What you earn "
            "depends on your effort and your location; there is no fixed income.",
        HINGLISH: "Har seva aur har enrolment par commission milta hai, aur goals poore karne par incentive. Kamaai "
                  "aapki mehnat aur location par nirbhar karti hai; koi fixed income nahi hai.",
        HI: "हर सेवा और हर एनरोलमेंट पर कमीशन मिलता है, और लक्ष्य पूरे करने पर इंसेंटिव। कमाई आपकी मेहनत और लोकेशन पर "
            "निर्भर करती है; कोई तय आमदनी नहीं है।",
    },
    "docs_head": {EN: "The documents needed:", HINGLISH: "Zaroori documents:", HI: "ज़रूरी दस्तावेज़:"},
    "docs_more": {EN: "Also, if you have them:", HINGLISH: "Agar hon to ye bhi:", HI: "अगर हों तो ये भी:"},
    "docs_where": {
        EN: "You can upload them on your application: {link}",
        HINGLISH: "Inhe apne application par upload karein: {link}",
        HI: "इन्हें अपने आवेदन पर अपलोड करें: {link}",
    },
}


def text(key: str, lang: str, **fields) -> str:
    texts = TEXTS[key]
    t = texts.get(lang) or (texts[HI] if lang == "mr" else texts[EN])
    return t.format(**fields) if fields else t


def breaks_rules(answer: str) -> bool:
    """Whether an answer uses a word no website lead may be sent."""
    return bool(_BANNED.search(answer or ""))


def _has(t: str, phrase: str) -> bool:
    from src.services.reply_dispositions import _has as has
    return has(t, phrase)


def _norm(s: Optional[str]) -> str:
    return " ".join((s or "").lower().replace("’", "'").split())


def wants_person(said: str) -> bool:
    t = _norm(said)
    return any(_has(t, p) for p in HUMAN)


def is_upset(said: str) -> bool:
    t = _norm(said)
    return any(_has(t, p) for p in UPSET)


def reply_language(said: Optional[str], row_language: str) -> str:
    """en, hi or hinglish (or another of the bot's languages) for the last thing they wrote."""
    fallback = EN if row_language == catalog.EN else HINGLISH
    if not said:
        return fallback
    if _DEVANAGARI.search(said):
        return HI
    from src.services import reply_language as rl
    found = rl.of_text(said, EN if fallback == EN else HI)
    if not found:
        return fallback
    lang, latin = found
    if lang == HI:
        return HINGLISH if latin else HI
    return lang


# --- The knowledge tiers -------------------------------------------------------------

def _documents(bank: str, lang: str) -> str:
    from src.services import onboarding_bot as bot
    docs = {"esaf": bot.ESAF_DOCUMENTS, "hdfc": bot.HDFC_DOCUMENTS}.get(bank, bot.DOCUMENTS)
    required = [d for d in docs if d["required"]]
    optional = [d for d in docs if not d["required"]]
    lines = [f"*{text('docs_head', lang)}*"] + [f"{i}. {d['label']}" for i, d in enumerate(required, 1)]
    if optional:
        lines += ["", f"*{text('docs_more', lang)}*"]
        lines += [f"{i}. {d['label']}" for i, d in enumerate(optional, len(required) + 1)]
    return "\n".join(lines) + "\n\n" + text("docs_where", lang, link=_link(bank))


def _one(faq_id: str, bank: str, lang: str, said: str) -> Optional[str]:
    """One FAQ entry's answer for this bank and language; None when it does not hold for the bank."""
    from src.services import eko_knowledge as ek
    if faq_id == "documents":
        return _documents(bank, lang)
    if bank == "esaf":
        if faq_id in MONEY:
            return text("esaf_money", lang)
        if faq_id in EARNINGS:
            return text("esaf_earnings", lang)
        if faq_id == "eligibility":
            return text("esaf_eligibility", lang)
    elif bank == "hdfc":
        if faq_id in MONEY | EARNINGS | {"eligibility", "cibil"}:
            return text("hdfc_call", lang)
    else:
        if faq_id == "fees":
            return text("sbi_fees", lang)
        if faq_id == "earnings":
            return text("sbi_earnings", lang)
    if bank != "sbi" and faq_id not in ALL_BANKS:
        return None
    if faq_id not in ek._BY_ID:
        return None
    # eko_knowledge reads Hindi in Latin letters from the words themselves.
    kl = HI if lang in (HI, HINGLISH) else lang
    out = ek.reply([faq_id], kl, said if lang != HI else "")
    # They applied on the website already: its plain address, not the link tagged as DISHA's.
    return out.replace(ek.website_link(None), ek.WEBSITE)


def faq_answer(db: Session, said: str, bank: str, lang: str) -> Tuple[Optional[str], List[str], bool]:
    """(answer, FAQ ids, they fear a fraud) from Eko's confirmed FAQ; answer None when it has none for them."""
    from src.services import agent_controls, eko_knowledge as ek
    if not agent_controls.is_on(db, "bot_faq"):
        return None, [], False
    ids = ek.match(said)
    doubts = ek.distrust(said)
    if doubts and "real" not in ids:
        ids = ["real"] + list(ids)
    if not ids:
        return None, [], doubts
    parts = [_one(i, bank, lang, said) for i in ids]
    if any(p is None for p in parts):
        return None, ids, doubts
    # The same bank answer for two entries (fees and investment) is said once.
    seen, out = set(), []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    answer = "\n\n".join(out)
    if breaks_rules(answer):
        logger.warning(f"website_replies event=FAQ_HELD_BY_WORD_RULES ids={ids}")
        return None, ids, doubts
    return answer, ids, doubts


def learned_answer(db: Session, said: str, bank: str, lang: str) -> Tuple[Optional[str], Optional[dict]]:
    """An answer a person approved from Claude before, for the same bank and language."""
    from src.services import claude_answers
    if not claude_answers.on(db):
        return None, None
    entry = claude_answers.match(db, said)
    if not entry or (entry.get("programme") or "sbi") != bank:
        return None, entry
    answer = claude_answers.answer_in(entry, HI if lang in (HI, HINGLISH) else lang, said if lang != HI else "")
    if not answer or breaks_rules(answer):
        return None, entry
    return answer, entry


# --- Sending -------------------------------------------------------------------------

def _say(db: Session, conv: WhatsAppConversation, body: str) -> WhatsAppMessage:
    return inbox.send(db, conv.phone, body, sent_by=SENT_BY)


def _answers_last_hour(db: Session, phone: str) -> int:
    return db.query(WhatsAppMessage.message_id).filter(
        WhatsAppMessage.phone == phone, WhatsAppMessage.direction == "OUT", WhatsAppMessage.sent_by == SENT_BY,
        WhatsAppMessage.created_at >= inbox.now() - timedelta(hours=1)).count()


def _to_team(db: Session, conv: WhatsAppConversation, reason: str) -> None:
    """The chat goes to a person: needs attention, a ticket, and the admin's email (as for our own leads)."""
    from src.services import tickets
    from src.services.onboarding_bot import email_attention, flag
    flag(conv, reason)
    tickets.raise_or_update(db, conv)
    email_attention(db, conv)


def _draft_for_team(db: Session, conv: WhatsAppConversation, said: str, lang: str, bank: str, *,
                    voice: bool, source: str, strict: bool = False) -> None:
    """A question left with the team also goes to Claude for a draft (claude_answers; never sent by Claude)."""
    from src.services import claude_answers
    claude_answers.ask_if_question(db, conv, said, HI if lang in (HI, HINGLISH) else lang, voice=voice,
                                   source=source, programme=bank, strict=strict)


def _note(row, outcome: str) -> None:
    row.history = list(row.history or []) + [{"at": inbox.now().isoformat(), "reply": outcome}]


def _fields(row, lang: str) -> dict:
    item = PENDING.get(row.pending_item or "", {})
    return {"P": _product(row.bank), "link": _link(row.bank),
            "item": item.get(lang) or item.get(HINGLISH if lang == HI else EN, "")}


def answer(db: Session, conv: WhatsAppConversation, msg: WhatsAppMessage, row, said: str,
           tapped_help: bool, end_series) -> bool:
    """
    Answer one reply from a Kiosk-website lead we nudged (after STOP and START). `end_series(status)`
    ends their nudges (website_nudges._end_all). Returns True when it dealt with the message.
    """
    from src.services import onboarding_bot as bot
    from src.services import reply_dispositions, tickets

    said = (said or "").strip()
    voice = msg.kind == "audio"
    lang = reply_language(said if not tapped_help else None, row.language)
    fields = _fields(row, lang)
    bank_label = catalog.BANK_LABELS.get(row.bank, row.bank)
    where = f"{bank_label} application, {catalog.STEP_LABELS.get(row.step, row.step)}"

    # Nobody automatic answers while the bot is off or paused for this chat: the team, as before.
    if conv.bot_paused or not bot.get_settings(db)["enabled"]:
        if tapped_help or said or voice:
            # With its ticket, as every chat left for the team (1 Jan 2027: without one, Claude
            # could never draft for it), and Claude drafts an answer to a typed question.
            _to_team(db, conv, f"Kiosk-website lead replied to a nudge ({where}): {said[:200] or 'Voice note'}")
            if not tapped_help:
                _draft_for_team(db, conv, said, lang, row.bank, voice=voice, source="website_paused")
            end_series("replied")
            return True
        return False

    if tapped_help:
        _say(db, conv, text(f"help_{row.step}" if f"help_{row.step}" in TEXTS else "help_incomplete", lang, **fields))
        _note(row, "help_answered")
        db.flush()
        return True

    if voice and not said:
        _to_team(db, conv, f"Voice note from a Kiosk-website lead ({where})")
        end_series("replied")
        return True
    if not said:
        return False

    # A loop with an auto-reply: quiet, unless they ask for a person or are upset.
    quiet = _answers_last_hour(db, conv.phone) >= MAX_ANSWERS_AN_HOUR

    found = reply_dispositions.detect(said)
    disposition = found[0] if found else None
    if wants_person(said) or disposition in FOR_THE_TEAM:
        _to_team(db, conv, f"Kiosk-website lead asked for the team ({where}): {said[:200]}")
        # The team calls; Claude drafts an answer only to a real question in it, never to "call me".
        _draft_for_team(db, conv, said, lang, row.bank, voice=voice, source="website_team", strict=True)
        _say(db, conv, text("call" if disposition in ("int_callback", "busy_at_time", "busy_later")
                            or "call" in said.lower() or "कॉल" in said or "फोन" in said or "फ़ोन" in said
                            else "team", lang))
        end_series("replied")
        return True
    if is_upset(said):
        _to_team(db, conv, f"Kiosk-website lead has a problem ({where}): {said[:200]}")
        _draft_for_team(db, conv, said, lang, row.bank, voice=voice, source="website_upset", strict=True)
        _say(db, conv, text("upset", lang))
        end_series("replied")
        return True
    if quiet:
        return True

    reply, ids, doubts = faq_answer(db, said, row.bank, lang)
    if reply:
        _say(db, conv, reply)
        if voice:
            # A transcript can be wrong: answered, and still left for a person to check (as for our leads).
            _to_team(db, conv, f"Voice note: {said[:200]} (answered from the FAQ: {', '.join(ids)})")
        elif doubts:
            # Trust is won on a call, not by a bot (as for our own leads): answered, and a person calls.
            _to_team(db, conv, f"Kiosk-website lead worries Eko may be fake ({where}): {said[:200]}. "
                               f"The bot sent who Eko is, the website and our number.")
        else:
            tickets.answered_by_bot(db, conv, said, reply)
        _note(row, "faq_answered")
        db.flush()
        return True

    learned, entry = (None, None) if voice else learned_answer(db, said, row.bank, lang)
    if learned:
        from src.services import claude_answers, learning_loop
        _say(db, conv, learned)
        tickets.answered_by_bot(db, conv, said, learned, by=claude_answers.BY)
        learning_loop.note_use(db, entry["id"])
        claude_answers.remember_wording(db, entry["id"], said)
        _note(row, "learned_answered")
        db.flush()
        return True

    asked = voice or bot.looks_like_question(said) or bool(ids)
    if not asked and disposition in CLOSE:
        _say(db, conv, text("close", lang, **fields))
        _note(row, disposition)
        end_series("replied")
        return True
    if not asked and disposition in LATER:
        _say(db, conv, text("later", lang, **fields))
        _note(row, disposition)
        end_series("replied")
        return True
    if not asked and disposition in STATUS:
        _say(db, conv, text(f"help_{row.step}" if f"help_{row.step}" in TEXTS else "help_incomplete", lang, **fields))
        _note(row, disposition)
        db.flush()
        return True

    if asked:
        # Nothing here answers it: the team, and Claude CLI drafts an answer for them to send.
        from src.services import claude_answers
        _to_team(db, conv, f"Voice note: {said[:200]}" if voice else f"Kiosk-website lead asked ({where}): {said[:300]}")
        if not voice and claude_answers.on(db):
            # Their bank, from the application: the chat has no programme of its own.
            claude_answers.ask(db, conv, said, HI if lang in (HI, HINGLISH) else lang,
                               learned_id=entry["id"] if entry and (entry.get("programme") or "sbi") == row.bank
                               else None, source="website", programme=row.bank)
        _say(db, conv, text("question", lang))
        end_series("replied")
        return True

    # "ok", "thanks", "hello": a warm line with their link, now and then; never a ticket.
    last = (conv.bot_data or {}).get("website_small_talk_at")
    if last:
        from datetime import datetime
        try:
            if inbox.now() - inbox.aware(datetime.fromisoformat(last)) < SMALL_TALK_GAP:
                return True
        except ValueError:
            pass
    _say(db, conv, text("small_talk", lang, **fields))
    conv.bot_data = {**(conv.bot_data or {}), "website_small_talk_at": inbox.now().isoformat()}
    _note(row, disposition or "small_talk")
    db.flush()
    return True
