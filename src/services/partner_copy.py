"""
What the template agents and the poster write for each bank (29 Dec 2026): SBI, HDFC Bank
and ESAF Small Finance Bank. The banks themselves, and which one the work in hand is for,
are in bank_partners.

SBI is what everything was written for, and its profile points at the very constants the
template agents always read (creative_brief), so an SBI template comes out exactly as it
did. HDFC and ESAF carry their own offer, facts, angles, signboard and colours.

The bank a piece of work is for is set once, where it starts (`with bank_partners.using(key):`), and
read wherever SBI used to be written in (`current()`): the prompts, the poster's sign
band, the photo prompt. Nothing else needs to pass it along.

Rules from the team (29 Dec 2026):
- HDFC: Customer Service Points in Himachal villages; Hindi; no rupee figures, no
  investment amount and no education level in templates until the team confirms them.
- ESAF: banking agent, all over India, the state's language; ₹2,100 registration is
  required, a Micro ATM is ₹1,300 + GST only for those who take one; 10th pass or above;
  never commission figures; never "zero investment" ("no big investment" instead).
"""
import base64
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from src.services import bank_partners, creative_brief
from src.services.bank_partners import ESAF, HDFC, SBI

_ASSETS = bank_partners.ASSETS
# What every bank's copy must avoid, on top of creative_brief's own rules.
_COMMON_AVOID = (
    "Never call it a job (naukri, vacancy, bharti, joining) or promise a salary, fixed, guaranteed or "
    "'pakka' income; no 'zero investment', 'limited seats' or pressure to pay; the operator runs their "
    "own business with Eko, not a bank employee; write Eko as 'Eko'."
)


@dataclass(frozen=True)
class Profile:
    key: str
    short: str                      # "SBI", "HDFC Bank", "ESAF Bank": in team-facing text
    bank_en: str                    # "State Bank of India"
    bank_caps: str                  # the English line under the sign band
    brand_word: str                 # the Latin brand word coloured in a subline
    offer: str                      # "an SBI Kiosk (Customer Service Point)", in prompts
    offer_short: str                # "an SBI Kiosk"
    operators: str                  # "SBI Kiosk Operators"
    service: str                    # what the person opens, in English: "SBI Customer Service Point"
    facts: List[str]
    copy_rules: List[str]
    angles: Dict[str, str]
    # The bank's own knowledge section; None for SBI, whose is eko_knowledge.agent_section() (the caller's).
    knowledge: Optional[str]
    poster_labels: Dict[str, Dict[str, str]]
    sign_en: str                    # the English line of the signboard
    badge_en: str                   # the spotlight layout's badge
    subline_names: str              # what the poster's subline must name
    sign_title_hint: str
    bank_name_hint: str
    band_colour: str                # sign band background; "" keeps the stylesheet's
    accent: str                     # the bank's second colour
    logo_file: str                  # under src/assets/partners; "" draws SBI's mark
    logo_tile: bool                 # the logo sits on a white tile (a white-background logo)
    place_phrase: str               # the photo prompt's "State Bank of India customer service point"
    csp_setting: str                # the photo prompt's wall and counter
    latin_words: str                # words that may stay in Latin letters
    default_language: Optional[str]  # None: the state's language
    use_real_photos: bool           # real CSP photos show SBI's signage
    forbidden: List[re.Pattern] = field(default_factory=list)
    forbidden_why: List[str] = field(default_factory=list)

    @property
    def is_sbi(self) -> bool:
        return self.key == SBI

    def problems(self, text: str) -> List[str]:
        """What this bank's copy must never say, found in `text`."""
        out = []
        for pattern, why in zip(self.forbidden, self.forbidden_why):
            m = pattern.search(text or "")
            if m:
                out.append(f"{why}: “{m.group(0)}”")
        return out

    def logo_uri(self) -> str:
        if not self.logo_file:
            return ""
        path = os.path.join(_ASSETS, self.logo_file)
        mime = "image/png" if path.endswith(".png") else "image/jpeg"
        with open(path, "rb") as fh:
            return f"data:{mime};base64,{base64.b64encode(fh.read()).decode()}"


_SBI = Profile(
    key=SBI, short="SBI", bank_en="State Bank of India", bank_caps="STATE BANK OF INDIA", brand_word="SBI",
    offer="an SBI Kiosk (Customer Service Point)", offer_short="an SBI Kiosk", operators="SBI Kiosk Operators",
    service="SBI Customer Service Point",
    facts=creative_brief.FACTS, copy_rules=creative_brief.COPY_RULES, angles=creative_brief.ANGLES,
    knowledge=None, poster_labels=creative_brief.POSTER_LABELS,
    sign_en="Customer Service Point", badge_en="SBI CUSTOMER SERVICE POINT",
    subline_names="Eko, SBI and Kiosk Operator / CSP",
    sign_title_hint="'Customer Service Point' as written on SBI signboards in {language_name}",
    bank_name_hint="'State Bank of India' as written in {language_name}",
    band_colour="", accent="#29A8E0", logo_file="", logo_tile=False,
    place_phrase="State Bank of India customer service point", csp_setting="",
    latin_words="Eko, SBI, Kiosk, CSP, Customer Service Point, WhatsApp, PMJDY, PMJJBY, PMSBY, APY",
    default_language=None, use_real_photos=True,
)

# --- HDFC Bank ---------------------------------------------------------------------------

_HDFC_FACTS = [
    "Eko offers the chance to run an HDFC Bank Customer Service Point (CSP) — a banking agent point "
    "of HDFC Bank, with Eko — in your own village or area.",
    "Services the point offers customers: opening a new HDFC Bank account, cash withdrawal and balance "
    "enquiry with Aadhaar (AEPS), deposits, money transfer, and referrals for loans and insurance.",
    "The point can also help customers enrol in government schemes: APY, PMJJBY, PMSBY.",
    "Earning: an OPPORTUNITY to earn a commission on every transaction. Always phrase it as an "
    "opportunity, never as a guarantee. Give no rupee amounts.",
    "Eko gives training and live support, sets up the devices and runs the processes with the operator.",
    "Eko Bharat Ventures Private Limited has been a National Business Correspondent since 2009.",
    f"Contact by call or WhatsApp: {creative_brief.PHONE}.",
    f"Apply online: {creative_brief.SIGNUP_URL}.",
]
_HDFC_RULES = [
    "Write every piece of customer-facing text in the language and script asked for. Only brand "
    "and product words stay in Latin: Eko, HDFC, HDFC Bank, CSP, Customer Service Point, AEPS, WhatsApp, "
    "APY, PMJJBY, PMSBY, and the phone number.",
    "Use only the facts listed. Do not invent numbers, offers, deadlines, fees or partner names.",
    "Write no rupee amount or other figure about money: no earnings figure, no investment amount, no fee. "
    "Do not mention an education level or qualification.",
    "Never guarantee income; earning is always an opportunity.",
    "The message body carries no URL — the Apply button holds the tracked link.",
    "The body is a WhatsApp message: short paragraphs, *bold* for emphasis, a few emojis, a "
    "respectful greeting and a thank-you. At most 900 characters.",
    "Each variant tests one clear idea (its angle) so its results can be compared with others.",
    _COMMON_AVOID,
]
_HDFC_ANGLES = {
    "extra_income": "Extra income alongside the shop or work you already have: a commission on every transaction",
    "community_respect": "Respect and standing from serving your own village",
    "trust_in_hdfc": "The trust of being associated with HDFC Bank, one of India's best-known banks",
    "government_schemes": "Helping neighbours join APY, PMJJBY and PMSBY",
    "easy_start": "Easy application, training and live support — no banking background needed",
    "area_banker_pride": "Becoming the village's trusted banker: where the bank's name is, your name is",
    "many_earning_lines": "Many ways to earn from one counter: accounts, AEPS, deposits, transfers, loan and insurance referrals",
    "convenience_for_locals": "Saving village people the trip to a distant bank branch",
    "network_advantage": "Your existing customers and contacts become your first customers",
}
_HDFC_KNOWLEDGE = """WHAT TO KNOW ABOUT HDFC BANK'S CUSTOMER SERVICE POINT (from the team, 29 Dec 2026):
- HDFC Bank works with Eko to open Customer Service Points in villages of Himachal Pradesh first.
- The operator runs the point from their own shop or space, with Eko's training and support.
- Customers come for an account, AEPS cash withdrawal, deposits and money transfer; loans and insurance are referrals.
- Write simple, respectful Hindi, as people in Himachal villages speak it. Say "HDFC बैंक" or "HDFC Bank".
- Not decided yet, so never written: any rupee figure, the investment, a fee, an education level."""
_HDFC_LABELS = {
    "hi": {"sign_title": "ग्राहक सेवा केंद्र", "bank_name": "एचडीएफसी बैंक",
           "phone_label": "कॉल / WhatsApp:", "web_label": "ऑनलाइन आवेदन:"},
    "en_US": {"sign_title": "Customer Service Point", "bank_name": "HDFC Bank",
              "phone_label": "Call / WhatsApp:", "web_label": "Apply online:"},
    "pa": {"sign_title": "ਗਾਹਕ ਸੇਵਾ ਕੇਂਦਰ", "bank_name": "ਐਚਡੀਐਫਸੀ ਬੈਂਕ",
           "phone_label": "ਕਾਲ / WhatsApp:", "web_label": "ਆਨਲਾਈਨ ਅਪਲਾਈ:"},
}
_HDFC_SETTING = (
    "The kiosk operator looks like a professional: neatly groomed, in professional attire — a man "
    "in a collared shirt or a plain T-shirt, a woman in a saree, kurti or salwar suit — seated "
    "behind the counter with a laptop or desktop computer, a fingerprint scanner and a small "
    "printer. Not a sage, monk, priest or holy man: no saffron robe or turban, no tilak, no long "
    "ascetic beard. The customers are ordinary local people in everyday clothes, standing at a "
    "wooden or laminated counter. The wall behind the operator is covered, as in a real bank customer "
    "service point, with large dark-blue banners with a red accent, colourful posters for account "
    "opening, money transfer and Aadhaar cash withdrawal, printed notices of rules, and framed "
    "training certificates."
)
_MONEY = re.compile(r"(?:₹|\bRs\.?\s?|\bINR\b|रु\.?\s?\d|रुपये|रुपए|\blakh\b|\blac\b|लाख|हज़ार|हजार|\d[\d,]*\s?(?:/-|k\b))",
                    re.IGNORECASE)
_EDUCATION = re.compile(r"(?:\b(?:10|12)\s?(?:th\b|वीं|वी)|दसवीं|बारहवीं|\bmatric|\bgraduat|ग्रेजुएट|\b(?:10|12)(?:th)?\s+pass\b)",
                        re.IGNORECASE)
_HDFC = Profile(
    key=HDFC, short="HDFC Bank", bank_en="HDFC Bank", bank_caps="HDFC BANK", brand_word="HDFC",
    offer="an HDFC Bank Customer Service Point (CSP)",
    offer_short="an HDFC Bank Customer Service Point", operators="HDFC Bank Customer Service Point operators",
    service="HDFC Bank Customer Service Point",
    facts=_HDFC_FACTS, copy_rules=_HDFC_RULES, angles=_HDFC_ANGLES, knowledge=_HDFC_KNOWLEDGE,
    poster_labels=_HDFC_LABELS,
    sign_en="Customer Service Point", badge_en="HDFC BANK CUSTOMER SERVICE POINT",
    subline_names="Eko, HDFC Bank and Customer Service Point / CSP",
    sign_title_hint="'Customer Service Point' as written on bank signboards in {language_name}",
    bank_name_hint="'HDFC Bank' as written in {language_name}",
    band_colour="#004C8F", accent="#ED232A", logo_file="hdfc-logo.png", logo_tile=False,
    place_phrase="HDFC Bank customer service point", csp_setting=_HDFC_SETTING,
    latin_words="Eko, HDFC, HDFC Bank, CSP, Customer Service Point, AEPS, WhatsApp, APY, PMJJBY, PMSBY",
    default_language="hi", use_real_photos=False,
    forbidden=[_MONEY, _EDUCATION],
    forbidden_why=["HDFC copy carries no rupee figure or investment amount",
                   "HDFC copy names no education level"],
)

# --- ESAF Small Finance Bank -------------------------------------------------------------

_ESAF_FACTS = [
    "Eko offers the chance to become a banking agent of ESAF Small Finance Bank, with Eko, and serve "
    "customers from your own shop.",
    "Services the agent offers customers: cash withdrawal with Aadhaar (AEPS), cash withdrawal with a "
    "card on a Micro ATM, money transfer (DMT / IMPS), bill payments.",
    "Earning: an OPPORTUNITY to earn a commission on every transaction. Always phrase it as an "
    "opportunity, never as a guarantee. Never give a commission figure.",
    "No shop rent, no stock to buy, no big investment (say 'no big investment', never 'zero investment').",
    "A one-time registration fee of ₹2,100 is required. A Micro ATM device, for those who want one, "
    "costs ₹1,300 + GST; it is optional.",
    "Who can apply: 10th pass or above.",
    "Eko gives training and live support.",
    "Eko Bharat Ventures Private Limited has been a National Business Correspondent since 2009.",
    f"Contact by call or WhatsApp: {creative_brief.PHONE}.",
    f"Apply online: {creative_brief.SIGNUP_URL}.",
]
_ESAF_RULES = [
    "Write every piece of customer-facing text in the state's language and script. Only brand "
    "and product words stay in Latin: Eko, ESAF, ESAF Small Finance Bank, AEPS, Micro ATM, DMT, IMPS, "
    "WhatsApp, GST, and the phone number.",
    "Use only the facts listed. Do not invent numbers, offers, deadlines, fees or partner names.",
    "Never write a commission or earnings figure. The only rupee amounts allowed are the ₹2,100 "
    "registration and the optional Micro ATM at ₹1,300 + GST.",
    "Never say 'zero investment', 'free' or 'no investment': say 'no big investment' (koi bada investment nahi).",
    "Never guarantee income; earning is always an opportunity.",
    "The message body carries no URL — the Apply button holds the tracked link.",
    "The body is a WhatsApp message: short paragraphs, *bold* for emphasis, a few emojis, a "
    "respectful greeting and a thank-you. At most 900 characters.",
    "Each variant tests one clear idea (its angle) so its results can be compared with others.",
    _COMMON_AVOID,
]
_ESAF_ANGLES = {
    "extra_income": "Extra income alongside the shop you already have: a commission on every transaction",
    "no_big_investment": "No shop rent, no stock, no big investment: just a one-time ₹2,100 registration",
    "trust_in_esaf": "The trust of being a banking agent of ESAF Small Finance Bank, the 'Joy of Banking' bank",
    "many_services": "Many services from one counter: AEPS, Micro ATM, money transfer, bill payments",
    "easy_start": "Easy start for anyone 10th pass or above, with Eko's training and support",
    "community_respect": "Respect from serving your own neighbourhood's banking needs",
    "convenience_for_locals": "Saving local people the trip to a distant bank branch or ATM",
    "network_advantage": "Your existing customers become your first banking customers",
}
_ESAF_KNOWLEDGE = """WHAT TO KNOW ABOUT ESAF SMALL FINANCE BANK'S BANKING AGENT (from the team, 29 Dec 2026):
- ESAF Small Finance Bank ("Joy of Banking") works with Eko to appoint banking agents all over India.
- The agent serves customers from their own shop: AEPS, Micro ATM, money transfer (DMT / IMPS), bill payments.
- Commission on every transaction; never give a figure.
- No shop rent, no stock, no big investment ("koi bada investment nahi"); never "zero investment".
- ₹2,100 registration (required); Micro ATM ₹1,300 + GST only for those who take one.
- 10th pass or above.
- Write ESAF as "ESAF" in Latin letters."""
_ESAF_SIGN = {
    "hi": "बैंकिंग एजेंट", "mr": "बँकिंग एजंट", "gu": "બેંકિંગ એજન્ટ", "pa": "ਬੈਂਕਿੰਗ ਏਜੰਟ",
    "bn": "ব্যাঙ্কিং এজেন্ট", "or": "ବ୍ୟାଙ୍କିଙ୍ଗ ଏଜେଣ୍ଟ", "ta": "வங்கி முகவர்", "te": "బ్యాంకింగ్ ఏజెంట్",
    "kn": "ಬ್ಯಾಂಕಿಂಗ್ ಏಜೆಂಟ್", "ml": "ബാങ്കിംഗ് ഏജന്റ്", "en_US": "Banking Agent",
}
_ESAF_BANK = {
    "hi": "ESAF बैंक", "mr": "ESAF बँक", "gu": "ESAF બેંક", "pa": "ESAF ਬੈਂਕ", "bn": "ESAF ব্যাঙ্ক",
    "or": "ESAF ବ୍ୟାଙ୍କ", "ta": "ESAF வங்கி", "te": "ESAF బ్యాంక్", "kn": "ESAF ಬ್ಯಾಂಕ್", "ml": "ESAF ബാങ്ക്",
    "en_US": "ESAF Bank",
}
_ESAF_LABELS = {
    code: {"sign_title": _ESAF_SIGN[code], "bank_name": _ESAF_BANK[code],
           **{k: v for k, v in creative_brief.POSTER_LABELS.get(code, {}).items() if k in ("phone_label", "web_label")}}
    for code in _ESAF_SIGN
}
_ESAF_LABELS["en_US"].update({"phone_label": "Call / WhatsApp:", "web_label": "Apply online:"})
_ESAF_SETTING = _HDFC_SETTING.replace("large dark-blue banners with a red accent",
                                      "large navy-blue banners with a red accent")
_ZERO = re.compile(r"(?:zero\s+investment|zero\s+invest|0\s+investment|ज़ीरो|जीरो|शून्य\s+निवेश|बिना\s+निवेश|"
                   r"no\s+investment|koi\s+investment\s+nahi|कोई\s+निवेश\s+नहीं|free\s+of\s+cost|फ्री)", re.IGNORECASE)
# Any rupee amount other than the registration and the Micro ATM.
_ESAF_MONEY = re.compile(r"(?:₹|\bRs\.?\s?|\bINR\s?)\s?(?!2,?100\b|1,?300\b)[\d,]+", re.IGNORECASE)
_ESAF = Profile(
    key=ESAF, short="ESAF Bank", bank_en="ESAF Small Finance Bank", bank_caps="ESAF SMALL FINANCE BANK",
    brand_word="ESAF",
    offer="an ESAF Small Finance Bank banking agent point",
    offer_short="an ESAF Small Finance Bank banking agent point", operators="ESAF Small Finance Bank banking agents",
    service="ESAF Bank Banking Agent",
    facts=_ESAF_FACTS, copy_rules=_ESAF_RULES, angles=_ESAF_ANGLES, knowledge=_ESAF_KNOWLEDGE,
    poster_labels=_ESAF_LABELS,
    sign_en="Banking Agent", badge_en="ESAF BANK BANKING AGENT",
    subline_names="Eko, ESAF Small Finance Bank and banking agent",
    sign_title_hint="'Banking Agent' as written in {language_name}",
    bank_name_hint="'ESAF Bank' as written in {language_name}, with ESAF in Latin letters",
    band_colour="#283F8C", accent="#C8202A", logo_file="esaf-logo.jpg", logo_tile=True,
    place_phrase="ESAF Small Finance Bank banking agent's shop", csp_setting=_ESAF_SETTING,
    latin_words="Eko, ESAF, ESAF Small Finance Bank, AEPS, Micro ATM, DMT, IMPS, WhatsApp, GST",
    default_language=None, use_real_photos=False,
    forbidden=[_ZERO, _ESAF_MONEY],
    forbidden_why=["ESAF copy never says zero, free or no investment (say 'no big investment')",
                   "ESAF copy carries no rupee figure but the ₹2,100 registration and the ₹1,300 + GST Micro ATM"],
)

PROFILES: Dict[str, Profile] = {SBI: _SBI, HDFC: _HDFC, ESAF: _ESAF}


def get(key: Optional[str]) -> Profile:
    return PROFILES[bank_partners.normalise(key)]


def current() -> Profile:
    """What the bank the work in hand is for (bank_partners.using) has written for it."""
    return PROFILES[bank_partners.current_key()]


def problems(text: str) -> List[str]:
    """What the current bank's copy must never say, found in `text`."""
    return current().problems(text)
