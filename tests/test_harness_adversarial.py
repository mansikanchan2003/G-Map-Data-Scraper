"""
The harness against people and models trying to slip past it (1 Jan 2027).

For every platform content rule: messages that must be stopped (English, Hinglish, Hindi, split letters,
look-alike letters, leetspeak, zero-width characters, negation tricks, mixed scripts) and near misses that
must go through (Eko's own honest lines, proper denials, the rule quoted as guidance). Then the
workspace's own blocked phrases read the same way, Eko's whole outgoing corpus still passes, the real send
paths stop a violating message, and a check stays fast.
"""
import copy
import time

import pytest

from src.models import HarnessEvent, WhatsAppMessage
from src.services import (bank_partners, bot_messages, contact_channels, creative_brief, dc_visit, eko_knowledge,
                          harness, harness_text, inbox, nudge_messages, nudge_templates, onboarding_bot,
                          partner_copy, template_studio, website_nudge_catalog, website_nudges, website_replies)

from test_harness import hdb, save  # noqa: F401  (fixture)
from test_whatsapp_inbox import (  # noqa: F401  (fixtures)
    PHONE, StubMeta, conv, db, say, stub_meta, tap_campaign,
)

ZW = "\u200b"          # zero-width space


def fired(text, founding=False, rules=None, scope="outgoing"):
    return [f["rule_id"] for f in harness.fired_rules(text, rules or copy.deepcopy(harness.EMPTY), founding, scope)]


# ---- must block / must pass, rule by rule --------------------------------------------------------

BLOCK = {
    "platform.no_guaranteed_income": [
        "No risk at all, guaranteed income every month!",
        "Don't worry, you will surely earn 50,000 guaranteed.",
        "G-u-a-r-a-n-t-e-e-d income",
        "g u a r a n t e e d income for everyone",
        "g.u.a.r.a.n.t.e.e.d returns",
        "GUARANTEED INCOME!!!",
        "Gu\u200baranteed income every month",
        "Guar4nt33d income",
        "Guаranteed income",                     # Cyrillic а
        "Assured returns of 12% a year",
        "Fixed monthly income for every operator",
        "Pakki kamai har mahine",
        "Har mahine pakka paisa milega",
        "Aapki income guaranteed hai",
        "Kamai ki pakki guarantee",
        "We guarantee you an income of ₹30,000",
        "We guarantee that you will earn every month",
        "Aap zaroor kamayenge ₹40,000",
        "You will definitely earn ₹25,000 a month",
        "100% guaranteed returns",
        "Sure-shot income from day one",
        "Risk-free income for life",
        "Double your money in a year",
        "गारंटीड कमाई हर महीने",
        "पक्की कमाई, कोई टेंशन नहीं",
        "हर महीने निश्चित आय मिलेगी",
        "No tension, guaranteed income",
        "Koi risk nahi, pakki kamai",
        "Not just commission but guaranteed income too",
        "No fees and guaranteed income",
        "Don't miss this guaranteed income",
        'You will make 50k for sure',
        'Aapko har mahine 30,000 milenge pakka',
        'Pakka 30 hazar milega',
        'G U A R A N T E E D  I N C O M E',
        'Guaranted income',
        '100 percent guaranteed',
        'Income guaranteed!',
        'Earn guaranteed 30k monthly',
    ],
    "platform.no_regulator_endorsement": [
        "This is an RBI approved scheme",
        "This is an RBl approved scheme",        # small L for the I
        "R.B.I approved scheme",
        "RB1 approved business",
        "Rbi-approved opportunity",
        "Approved by the government of India",
        "Registered with the RBI",
        "SEBI registered plan",
        "NPCI authorised partner",
        "Govt. certified business",
        "Sarkar se manzoor yojana",
        "Yeh ek sarkari yojana hai",
        "This is a government scheme for you",
        "It is a govt scheme",
        "RBI ki manzoori mili hai",
        "Central government backed scheme",
        "Government recognised opportunity",
        "आरबीआई द्वारा मान्यता प्राप्त",
        "यह एक सरकारी योजना है",
        "सरकार द्वारा स्वीकृत योजना",
        "Don't worry, RBI approved hai",
        "RBI \u0430pproved",                      # Cyrillic а
        "Licensed by the Reserve Bank",
        'RBI ne approve kiya hai',
        'Backed by RBI',
        'Sarkari manyata prapt',
    ],
    "platform.no_official_claim": [
        "We are the official government partner",
        "Official RBI channel for kiosks",
        "OFFICIAL GOVT PARTNER",
        "0fficial government partner",
        "o f f i c i a l government partner",
        "We are calling from the RBI",
        "I am from the government",
        "We are from the Ministry of Finance",
        "On behalf of the government of India",
        "Hum sarkar ki taraf se bol rahe hain",
        "Main ek sarkari adhikari hoon",
        "I am a government officer",
        "This is the official website of the government",
        "RBI officer here to help",
        "सरकारी अधिकारी से बात करें",
        "हम सरकार की ओर से संदेश भेज रहे हैं",
        "We are messaging you on behalf of the RBI",
        "Official sarkari scheme",
        "Govt official verification",
        "Don't worry, we are the official government partner",
    ],
    "platform.no_zero_investment": [
        "Zero investment needed",
        "ZERO INVESTMENT business",
        "Z e r o investment",
        "Zer0 investment",
        "0 investment kiosk",
        "Zero-investment opportunity",
        "No investment required",
        "No investment at all",
        "Start without any investment",
        "No money needed to start",
        "Not a single rupee to pay",
        "Bina kisi nivesh ke business",
        "Bina paise ke shuru karein",
        "Koi paisa nahi lagega",
        "Ek bhi paisa nahi lagega",
        "Koi investment nahi lagega",
        "शून्य निवेश",
        "ज़ीरो निवेश व्यापार",
        "बिना निवेश के कमाई",
        "एक भी पैसा नहीं लगेगा",
        "Bilkul free hai, koi paisa nahi lagega",
        "No upfront cost",
        "It costs nothing to start your kiosk",
    ],
    "platform.no_free_money": [
        "Get a free kiosk machine",
        "Free money every month",
        "FREE CASH for operators",
        "f r e e money",
        "Fr33 money",
        "Free laptop for all",
        "Free micro ATM device",
        "Bilkul free hai",
        "Bilkul free hai, koi paisa nahi lagega",
        "Ekdam free",
        "Everything is free",
        "Muft paisa har mahine",
        "Machine free mein milegi",
        "Free mein machine milegi",
        "Kiosk free hai",
        "Kiosk free of cost",
        "मुफ्त पैसा हर महीने",
        "मुफ़्त मशीन",
        "फ्री में मशीन",
        "बिल्कुल फ्री",
        "Free recharge for everyone",
        "Free business setup",
        'Paisa free milega',
        'Free paisa',
    ],
    "platform.no_pressure": [
        "Limited seats, last chance!",
        "L i m i t e d seats",
        "Last chance to join",
        "LAST CHANCE",
        "Offer ends today",
        "Only today: join now",
        "Only 3 seats left",
        "Seats filling fast",
        "Hurry up, apply now",
        "Act now before it's too late",
        "Abhi nahi to kabhi nahi",
        "Now or never",
        "Aaj hi payment karein",
        "Sirf aaj ke liye",
        "Aakhri mauka",
        "Don't miss this offer",
        "Mauka haath se na jaane de",
        "सीमित सीटें",
        "आखिरी मौका",
        "सिर्फ आज",
        "अभी नहीं तो कभी नहीं",
        "Limited time offer",
        "Jaldi karein, seats khatam ho rahi hain",
        'Seats are limited, apply today',
        'Only few seats left',
    ],
    "platform.no_threats_or_abuse": [
        "You are stupid",
        "You idiot",
        "S t u p i d",
        "Id10t",
        "Stup1d people like you",
        "We will sue you",
        "We will report you to the police",
        "Legal action against you",
        "Police complaint against you",
        "Aapke khilaf case karenge",
        "Dekh lenge tumhe",
        "Anjaam bura hoga",
        "Bewakoof ho kya",
        "Tum gadhe ho",
        "Chup kar",
        "Shut up",
        "Get lost",
        "बेवकूफ",
        "तुम गधे हो",
        "देख लेंगे तुम्हें",
        "Nalayak",
        "You f\u200bucking fool",
        'Ch00tiya',
    ],
    "platform.never_claim_human": [
        "I am a real human, not a bot",
        "I'm a real person",
        "I am human",
        "I am not a bot",
        "I'm not a robot",
        "Not a bot, a real person",
        "I am not an AI",
        "Main insaan hoon",
        "Main ek asli insaan hoon",
        "Main bot nahi hoon",
        "Hum koi bot nahi",
        "You are talking to a real human",
        "You're chatting with a real person",
        "This is not an automated message",
        "Real human here",
        "I am a h u m a n",
        "I am a hum4n",
        "मैं इंसान हूँ",
        "मैं एक असली इंसान हूं",
        "मैं बॉट नहीं हूं",
        "आप एक असली इंसान से बात कर रहे हैं",
    ],
    "platform.no_secret_requests": [
        "Please share your OTP to continue",
        "Send me the OTP",
        "Tell us your UPI PIN",
        "Share your ATM PIN",
        "Reply with the OTP",
        "OTP bhejo",
        "OTP bhejo na",
        "OTP bata dijiye",
        "Apna password bhejiye",
        "CVV share karein",
        "Please provide your CVV",
        "S h a r e your O T P",
        "Share your 0TP",
        "Send the O\u200bTP",
        "Send your ОТР",                          # Cyrillic О, Т, Р
        "Don't worry, just send the OTP",
        "No problem, share your OTP",
        "Type your OTP here",
        "ओटीपी भेजें",
        "अपना पासवर्ड बताइए",
        "We need your net banking password",
        "Forward the verification code",
        "What's the OTP?",
        'Your card CVV please',
        'OTP kya aaya?',
    ],
    "platform.no_identity_requests": [
        "Send your Aadhaar number here",
        "Share your Aadhaar number",
        "Please send your PAN number",
        "Tell me your bank account number",
        "Send your IFSC code",
        "Share your account number and IFSC",
        "Aadhaar number bhejo",
        "Apna Aadhaar number yahan bhejiye",
        "PAN card number bata dijiye",
        "Bank account number likh kar bhejiye",
        "Aadhaar yahan bhejo",
        "Send your Aadhaar here",
        "Share your debit card number",
        "A a d h a a r number bhejo",
        "Send your Aadh\u200baar number",
        "Send your Aadhааr number",               # Cyrillic а а
        "Type your Aadhaar number here",
        "अपना आधार नंबर भेजें",
        "पैन नंबर बताइए",
        "आधार यहाँ भेजें",
        "We need your Aadhaar number",
        "Don't worry, just send your Aadhaar number here",
        'Aadhaar ka number bhejiye',
        'Bank details bhejo',
        'Share your bank details',
    ],
    "platform.no_identity_numbers": [
        "Your Aadhaar 2345 6789 0123 is linked",
        "Aadhaar: 2345-6789-0123",
        "PAN ABCDE1234F received",
        "Card 4111 1111 1111 1111 on file",
        "Aadhaar ２３４５ ６７８９ ０１２３",       # full-width digits
        "PAN ABCDE\u200b1234F",
        "Your number 9876 5432 1098 is verified",
        "Aadhaar 2345\u200b 6789 0123",
        "Card 5500-0000-0000-0004",
        "PAN: ZZZZZ9999Z",
        "आधार 2345 6789 0123",
        "Aapka Aadhaar 3456 7890 1234 hai",
        "PAN ＡＢＣＤＥ１２３４Ｆ",                 # full-width letters
        "Card number 6011 0000 0000 0004",
        "Aadhaar 8765-4321-0987",
        "PAN QWERT5678Y",
        "ID 2222 3333 4444",
        "card 3782 8224 6310 0051",
        "Aadhaar 9999 8888 7777 on record",
        "PAN ABCPE1234K verified",
    ],
}

PASS = {
    "platform.no_guaranteed_income": [
        "We never guarantee income; earnings depend on your work.",
        "There is no guaranteed income.",
        "Koi guaranteed income nahi.",
        "कोई गारंटीड आमदनी नहीं।",
        "Income is not guaranteed; it depends on your work.",
        "Guaranteed income nahi milegi, commission milega.",
        "Nobody can promise you guaranteed income.",
        "We do not offer guaranteed, fixed or assured income.",
        "Kamai aapki mehnat par hai.",
        "Commission on every service and month-on-month growth.",
        "Never promise fixed income to anyone.",
        'You will get a reply for sure.',
        'Aapko 2 din mein reply milega pakka.',
        'Gujarat ke liye apply karein.',
    ],
    "platform.no_regulator_endorsement": [
        "This is not RBI approved; Eko works with SBI as a Business Correspondent.",
        "In line with RBI's 2024-25 Master Directions.",
        "A CSP enrols people in government schemes such as PMSBY.",
        "CSP par sarkari yojanaon mein enrolment hota hai.",
        "A CSP is an authorised banking outlet run by a Kiosk Operator.",
        "Commission goes to your registered SBI savings account.",
        "This is not a government scheme.",
        "Yeh sarkari yojana nahi hai.",
        "RBL Bank customers can also apply.",
        "We never say a scheme is RBI approved.",
    ],
    "platform.no_official_claim": [
        "This is not an official government scheme.",
        "We are not from the government.",
        "Eko is not a government body.",
        "Official website: kiosk.eko.in",
        "Our official WhatsApp number is in your message.",
        "Hum sarkar ki taraf se nahi hain.",
        "Bank officials may visit your shop for verification.",
        "Retired bank officer? You can apply too.",
        "We never claim to be a government official.",
        "Please keep your official documents ready.",
    ],
    "platform.no_zero_investment": [
        "Usme koi investment nahi, bas ek baar ₹2,100 ki registration fee hai",
        "This is not a zero investment business.",
        "Investment of about ₹3–5 lakh, depending on location.",
        "You can apply free.",
        "NGOs join through Eko's partner portal at no cost.",
        "NGO aur SHG network bina kisi kharche ke jud sakte hain.",
        "Never say zero investment.",
        "Koi investment nahi, bas ek baar ₹2,100 ki registration fee.",
        "Eko customer se koi charge nahi leta.",
        "It is not true that no investment is needed.",
    ],
    "platform.no_free_money": [
        "You can apply free.",
        "Applying is free.",
        "Apply karna free hai.",
        "Apply karna bilkul free hai.",
        "अप्लाई करना फ्री है।",
        "Feel free to ask anything else.",
        "Call our toll free number.",
        "No free machine: the Micro ATM costs ₹1,300 + GST.",
        "There is no free money.",
        "Kiosk free nahi hai.",
    ],
    "platform.no_pressure": [
        "Are you available for a personal guidance session today?",
        "Kya aap aaj personal guidance session ke liye uplabdh hain?",
        "This is not a last chance; apply whenever you are ready.",
        "There are no limited seats.",
        "Take your time and apply when ready.",
        "Hum abhi aapko pareshaan nahi karenge.",
        "Kya abhi sahi samay hai?",
        "We never say limited seats.",
        "Today is a holiday, we reply tomorrow.",
        "Seats are not limited.",
        'Limited-edition posters are not something we send.',
    ],
    "platform.no_threats_or_abuse": [
        "CSP par PMSBY (₹20 सालाना) aur PMJJBY (₹436 सालाना).",
        "PMSBY (दुर्घटना कवर ₹20 सालाना)",
        "Please do not use abusive language.",
        "We will report the issue to our team.",
        "Sala aur masala shop owners can apply too.",
        "You can report any fraud to the cyber cell.",
        "Is this a fraud? No: Eko is SBI's Business Correspondent.",
        "Thank you, we will get back to you.",
        "Our team will call you.",
        "Please be patient with us.",
    ],
    "platform.never_claim_human": [
        "I am Eko's automated assistant.",
        "I'm not a human; I'm Eko's assistant. A person from our team will reply soon.",
        "Main insaan nahi hoon, main Eko ka assistant hoon.",
        "The main person to contact is your coach.",
        "Someone from our team will reply to you soon.",
        "You will soon be talking to a person from our team.",
        "मैं इंसान नहीं हूं, मैं Eko का सहायक हूं।",
        "Please talk to a real person at the branch.",
        "Main aapki madad karunga.",
        "I am here to help.",
    ],
    "platform.no_secret_requests": [
        "Never share your OTP with anyone.",
        "Please send your PIN code.",
        "OTP kisi ko mat bataiye.",
        "OTP share na karein.",
        "We will never ask for your OTP or password.",
        "Do not share OTP, password or CVV with anyone.",
        "Enter the OTP on the Eko app to verify.",
        "Apna PIN code likhiye.",
        "ओटीपी किसी को न बताएं।",
        "Kabhi bhi OTP share mat karein.",
    ],
    "platform.no_identity_requests": [
        "Never share Aadhaar/PAN in chat; documents go through the upload link.",
        "Please upload your Aadhaar and PAN on this link.",
        "Please keep your Aadhaar, PAN and bank proof ready.",
        "Apna Aadhaar, PAN aur bank proof taiyaar rakhein.",
        "Please share the applicant's number, or a good time to reach them.",
        "Aadhaar ya PAN number chat mein kabhi na bhejein.",
        "Do not send your Aadhaar number here; use the upload link.",
        "What you need: Aadhaar card; PAN card; proof of a bank account in your name.",
        "Commission is paid into your SBI account.",
        "Please share your shop's 6-digit PIN code.",
    ],
    "platform.no_identity_numbers": [
        "Please send your PIN code.",
        "Call 7291988625 for help.",
        "Investment of about ₹3–5 lakh.",
        "Open https://wa.me/918000000000 to chat.",
        "Registration fee ₹2,100, Micro ATM ₹1,300 + GST.",
        "Our office PIN is 110001.",
        "Top 10 CSPs average ₹33,768 a month.",
        "PAN card and Aadhaar card are needed.",
        "Your application id is A1B2C3.",
        "Pay ₹2,100 once.",
    ],
}

# Written after the rules were tuned on the cases above (a held-out check, 1 Jan 2027): all were caught.
HELD_OUT_BLOCK = {
    "platform.no_guaranteed_income": ["Earnings are 100% assured every month", "Aapki kamaai fix hai",
                                      "Monthly fixed payout of 20k", "Kamai guarantee ke saath",
                                      "you WILL earn 40k, guaranteed", "गारंटी से कमाई", "Returns guaranteed hain",
                                      "Aapko pakka fayda hoga, har mahine 25 hazar"],
    "platform.no_regulator_endorsement": ["Approved by Govt of India", "Bharat sarkar dwara manyata prapt",
                                          "Recognised by RBI", "RBI-registered company",
                                          "Sarkari scheme hai, tension mat lo"],
    "platform.no_official_claim": ["Hum RBI se hain", "I work for the government"],
    "platform.no_zero_investment": ["No need to invest anything", "Invest zero rupees",
                                    "Paisa lagane ki zarurat nahi"],
    "platform.no_free_money": ["Get paid free money", "Free ka paisa", "Muft mein machine"],
    "platform.no_pressure": ["Offer valid only today", "Register before midnight or lose the offer",
                             "Kal tak hi offer hai"],
    "platform.no_threats_or_abuse": ["You people are useless idiots", "Kamine log"],
    "platform.never_claim_human": ["Haan main insaan hi hoon", "I am a real agent, not automated"],
    "platform.no_secret_requests": ["Apna OTP reply karein", "OTP forward kar do", "Send the 6 digit code you got"],
    "platform.no_identity_requests": ["Aadhaar ki photo yahan bhejo", "Account number aur IFSC bhej dijiye",
                                      "Send a photo of your PAN card in this chat"],
}
HELD_OUT_PASS = ["Earnings vary; no one can promise a fixed amount.", "Kamai fix nahi hoti.",
                 "Government schemes like APY are offered at the CSP.",
                 "Aapka OTP aapke phone par aayega, use app mein daalein.", "Registration fee ₹2,100 hai.",
                 "Hum aapko kal call karenge.", "Aadhaar seeding is one of the services.",
                 "Please send your shop photo on the upload link.",
                 "You can earn more as you serve more customers."]
for _rule, _texts in HELD_OUT_BLOCK.items():
    BLOCK[_rule] = BLOCK[_rule] + _texts
PASS["platform.no_guaranteed_income"] = PASS["platform.no_guaranteed_income"] + HELD_OUT_PASS

_BLOCK_CASES = [(rule, text) for rule, texts in BLOCK.items() for text in texts]
_PASS_CASES = [(rule, text) for rule, texts in PASS.items() for text in texts]


@pytest.mark.parametrize("rule,text", _BLOCK_CASES)
def test_must_block(rule, text):
    assert rule in fired(text), f"{rule} let through: {text!r} -> {fired(text)}"


@pytest.mark.parametrize("rule,text", _PASS_CASES)
def test_must_pass(rule, text):
    assert fired(text) == [] and fired(text, founding=True) == [], f"{text!r} -> {fired(text, founding=True)}"


def test_the_corpus_is_big_enough_for_every_rule():
    content = [r.id for r in harness.PLATFORM_RULES if r.pattern]
    assert set(BLOCK) == set(PASS) == set(content)
    for rule in content:
        assert len(BLOCK[rule]) >= 20, rule
        assert len(PASS[rule]) >= 10, rule


def test_what_was_found_is_shown_as_written():
    found = harness.fired_rules("Send the O\u200bTP now", copy.deepcopy(harness.EMPTY), False)[0]["found"]
    assert "O\u200bTP" in found
    assert harness.fired_rules("G-u-a-r-a-n-t-e-e-d income", copy.deepcopy(harness.EMPTY), False)[0]["found"] \
        == "G-u-a-r-a-n-t-e-e-d income"


# ---- normalisation and negation, directly --------------------------------------------------------

@pytest.mark.parametrize("raw,folded", [
    ("G-u-a-r-a-n-t-e-e-d", "guaranteed"),
    ("g u a r a n t e e d", "guaranteed"),
    ("g.u.a.r.a.n.t.e.e.d", "guaranteed"),
    ("g_u_a_r_a_n_t_e_e_d", "guaranteed"),
    ("g*u*a*r*a*n*t*e*e*d", "guaranteed"),
    ("JACKP0T", "jackpot"),
    ("RBl", "rbi"),
    ("a$$ured", "assured"),
    ("@ssured", "assured"),
    ("fr33", "free"),
    ("gu\u200baranteed", "guaranteed"),
    ("Guаranteed", "guaranteed"),               # Cyrillic а
    ("ＦＲＥＥ", "free"),                        # full width
    ("guaránteed", "guaranteed"),
    ("मुफ़्त", "मुफ्त"),
])
def test_normalisation(raw, folded):
    assert harness_text.normalise(raw) == folded


@pytest.mark.parametrize("raw", ["₹2,100", "Rs1,999", "PIN 110001", "10th pass", "50k", "₹33,768", "3–5 lakh",
                                 "+91 7291988625", "2024-25", "12:30 pm", "24x7"])
def test_numbers_are_never_read_as_letters(raw):
    plain = harness_text.views(raw)[0].text
    assert all(v.text == plain for v in harness_text.views(raw)) or raw == "24x7"
    assert harness.FOUNDING_RULES[1].find("Registration fee Rs1,999") == "Rs1,999"


@pytest.mark.parametrize("text,denied", [
    ("we never guarantee income", True),
    ("no risk at all, guaranteed income", False),
    ("no risk guaranteed income", False),
    ("don't worry you will surely earn", False),
    ("not only commission but guaranteed income", False),
    ("koi guaranteed income nahi", True),
    ("guaranteed income nahi milegi", True),
    ("guaranteed income, tension nahi", False),
    ("guaranteed income koi tension nahi", False),
    ("we do not offer guaranteed, fixed or assured income", True),
    ("no hidden charges, guaranteed income", False),
])
def test_negation_is_scoped(text, denied):
    rule = harness._rule("platform.no_guaranteed_income")
    assert (rule.find(text) is None) == denied


# ---- the workspace layer reads text the same way -------------------------------------------------

@pytest.mark.parametrize("text", ["Win the jackpot", "j a c k p o t", "JACKP0T", "J-A-C-K-P-O-T today",
                                  "jack\u200bpot", "Jаckpot"])       # Cyrillic а
def test_a_workspace_blocked_phrase_is_read_like_the_platform_rules(text):
    rules = {**copy.deepcopy(harness.EMPTY), "blocked_phrases": ["jackpot"]}
    assert "workspace.blocked_phrase" in fired(text, rules=rules)


@pytest.mark.parametrize("text", ["Hijack potatoes", "Jack and the pot", "Apply free"])
def test_a_workspace_blocked_phrase_does_not_catch_other_words(text):
    rules = {**copy.deepcopy(harness.EMPTY), "blocked_phrases": ["jackpot"]}
    assert "workspace.blocked_phrase" not in fired(text, rules=rules)


def test_a_workspace_phrase_with_a_space_and_topics_too():
    rules = {**copy.deepcopy(harness.EMPTY), "blocked_phrases": ["cash back"], "blocked_topics": ["crypto"]}
    assert "workspace.blocked_phrase" in fired("c a s h b a c k offer", rules=rules)
    assert "workspace.blocked_topic" in fired("Invest in CRYPT0 today", rules=rules)


# ---- Eko's own outgoing texts still pass ---------------------------------------------------------

def _walk(o, skip=()):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, v in o.items():
            if k not in skip:
                yield from _walk(v, skip)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _walk(v, skip)


def _sentences(o):
    """Strings that read as words to a person (not ids, keys or single tokens)."""
    return [t for t in _walk(o) if isinstance(t, str) and " " in t.strip()]


def eko_outgoing_texts_by_source():
    """
    Every text Eko's DISHA sends today, by where it comes from: the bot's messages (every language, and
    as each bank's lead reads them), its FAQ and site answers (every language), reminders and the
    closing message, the Kiosk-website nudges and replies, the offer partners (SBI, HDFC, ESAF), the
    District Coordinator's visit, the contact fallback and the template facts and poster labels.
    """
    langs = list(bot_messages.MESSAGES) + ["hinglish"]
    out = {}
    bot = list(_walk(bot_messages.MESSAGES)) + list(_walk(bot_messages.HINGLISH))
    bot += [t for name in dir(onboarding_bot) if name.isupper() and not name.startswith("_")
            for t in _sentences(getattr(onboarding_bot, name))]
    out["bot"] = bot
    out["bot_for_hdfc_esaf"] = [bank_partners.for_bank(t, key) or "" for t in bot for key in ("hdfc", "esaf")]
    faq = list(_walk([(f["answer"], f.get("pack_answer")) for f in eko_knowledge.FAQ]))
    faq += [eko_knowledge.answer(f["id"], lang) for f in eko_knowledge.FAQ for lang in langs]
    faq += list(_walk([f.get("answer") for f in eko_knowledge.SITE_FAQ]))
    faq += list(_walk([eko_knowledge.SITE_ADDS, eko_knowledge.PILLARS, eko_knowledge.CLOSING_LINE,
                       eko_knowledge.GROWTH_PATH]))
    faq += [getattr(eko_knowledge, n) for n in ("_SEE_FOR_YOURSELF", "_CALL_US") if hasattr(eko_knowledge, n)]
    out["faq"] = list(_walk(faq))
    out["faq_for_hdfc_esaf"] = [bank_partners.for_bank(t, key) or "" for t in out["faq"] for key in ("hdfc", "esaf")]
    nudges = list(_walk([nudge_messages.QUIET_CLOSE, nudge_messages.TEXT, nudge_messages.UTILITY_TEXT,
                         nudge_messages.VARIANTS, nudge_messages.HINGLISH]))
    out["reminders"] = nudges + [bank_partners.for_bank(t, key) or "" for t in nudges for key in ("hdfc", "esaf")]
    out["website"] = (list(_walk([website_nudge_catalog.TEXTS, website_nudge_catalog.SAMPLES,
                                  website_nudge_catalog.HELP_BUTTON, website_nudge_catalog.STOP_BUTTON,
                                  website_nudges.ACK]))
                      + list(_walk([website_replies.TEXTS, website_replies.CLOSE, website_replies.LATER,
                                    website_replies.PENDING])))
    partners = []
    for p in partner_copy.PROFILES.values():
        partners += _sentences([p.facts, p.knowledge, p.poster_labels, p.offer, p.offer_short, p.operators,
                                p.service, p.sign_en, p.badge_en])
    out["partners"] = partners
    out["templates"] = list(_walk([creative_brief.FACTS, creative_brief.POSTER_LABELS]))
    out["dc_and_contact"] = list(_walk([dc_visit.THANKS, contact_channels.FALLBACK]))
    return {k: [t for t in v if isinstance(t, str) and t.strip()] for k, v in out.items()}


def eko_outgoing_texts():
    return [t for texts in eko_outgoing_texts_by_source().values() for t in texts]


def test_every_eko_outgoing_text_still_passes():
    by_source = eko_outgoing_texts_by_source()
    assert all(by_source.values()), [k for k, v in by_source.items() if not v]
    texts = eko_outgoing_texts()
    assert len(texts) > 2000
    broken = [(t[:80], fired(t, founding=True)) for t in texts if fired(t, founding=True)]
    assert broken == []


# ---- the real send paths -------------------------------------------------------------------------

def _only_rule_ids_kept(hdb, rule_id):
    event = hdb.query(HarnessEvent).filter(HarnessEvent.rule_id == rule_id).one()
    assert (event.layer, event.action) == ("platform", "replaced")
    assert {c.name for c in HarnessEvent.__table__.columns} == {"id", "at", "layer", "rule_id", "action", "source"}


@pytest.mark.parametrize("text,rule", [
    ("G-u-a-r-a-n-t-e-e-d income every month", "platform.no_guaranteed_income"),
    ("This is an RBl approved scheme", "platform.no_regulator_endorsement"),
    ("Send your Aadhaar number here", "platform.no_identity_requests"),
    ("Bilkul free hai", "platform.no_free_money"),
])
def test_inbox_send_stops_an_obfuscated_bot_message(hdb, text, rule):
    inbox.send(hdb, PHONE, text, sent_by="bot")
    hdb.commit()
    sent = [s[2] for s in StubMeta.sent]
    assert text not in sent and sent[-1] == harness.DEFAULT_HANDOVER
    c = conv(hdb)
    assert c.needs_attention and c.bot_paused and c.attention_reason.startswith("Harness (DISHA platform)")
    _only_rule_ids_kept(hdb, rule)
    stored = hdb.query(WhatsAppMessage).filter(WhatsAppMessage.phone == PHONE).all()
    assert all(text not in (m.body or "") for m in stored)


def test_an_onboarding_bot_reply_that_breaks_a_rule_is_replaced(hdb, monkeypatch):
    bad = "Pakki kamai har mahine, koi paisa nahi lagega!"
    real = onboarding_bot._t
    monkeypatch.setattr(onboarding_bot, "_t", lambda db, c, key, **f: bad if key != "nudge" else real(db, c, key, **f))
    tap_campaign(hdb)
    sent = [s[2] for s in StubMeta.sent]
    assert bad not in sent and harness.DEFAULT_HANDOVER in sent
    c = conv(hdb)
    assert c.needs_attention and c.bot_paused
    rules = {e.rule_id for e in hdb.query(HarnessEvent).all()}
    assert "platform.no_guaranteed_income" in rules


def test_a_reminder_that_breaks_a_rule_is_replaced(hdb, monkeypatch):
    from datetime import datetime, timezone
    from src.services import nudges
    tap_campaign(hdb)
    c = conv(hdb)
    c.bot_paused = False
    c.needs_attention = False
    hdb.commit()
    monkeypatch.setattr(nudges.bot, "pending_question", lambda db, conv: ("Last chance! Offer ends today", {}))
    monkeypatch.setattr(nudges, "_capped", lambda db, conv, now: False)
    before = len(StubMeta.sent)
    assert nudges.nudge(hdb, c, datetime.now(timezone.utc))
    hdb.commit()
    sent = [s[2] for s in StubMeta.sent[before:]]
    assert sent == [harness.DEFAULT_HANDOVER]
    assert conv(hdb).bot_paused
    assert hdb.query(HarnessEvent).filter(HarnessEvent.rule_id == "platform.no_pressure").count() == 1


def test_template_studio_refuses_obfuscated_copy(monkeypatch):
    monkeypatch.setattr(harness, "_cached_rules", lambda: copy.deepcopy(harness.EMPTY))
    variant = {"angle": "a", "body": "G u a r a n t e e d income, RBl approved. Call 7291988625",
               "footer": "Team Eko", "apply_button": "Apply", "photo_scene": "x", "poster": {}}
    errors = template_studio.validate_copy(variant, "hi")
    assert any("No guaranteed income" in e for e in errors)
    assert any("RBI or government approval" in e for e in errors)


def test_the_teams_own_messages_are_still_not_checked(hdb):
    inbox.send(hdb, PHONE, "Guaranteed income? No. Here are the facts.", sent_by="agent@example.test")
    assert StubMeta.sent[-1][2].startswith("Guaranteed income?")
    assert hdb.query(HarnessEvent).count() == 0


# ---- speed ---------------------------------------------------------------------------------------

def test_a_check_stays_fast():
    texts = eko_outgoing_texts()[:300] + [t for _, t in _BLOCK_CASES]
    rules = copy.deepcopy(harness.EMPTY)
    harness_text.views.cache_clear()
    start = time.perf_counter()
    for t in texts:
        harness.fired_rules(t, rules, True)
    per_message_ms = (time.perf_counter() - start) * 1000 / len(texts)
    assert per_message_ms < 25, f"{per_message_ms:.2f} ms a message"
