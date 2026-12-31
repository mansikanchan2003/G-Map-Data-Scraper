"""
Automatic WhatsApp nudges for Kiosk-website leads (30 Dec 2026).

The Kiosk Application Form (kiosk.eko.in) is read, never written (kiosk_form_api). For each
application that went quiet, DISHA sends the approved template (Utility, or Marketing where Meta filed it so) of its source, bank,
step and language (website_nudge_catalog), on Pranjal's schedule:

* Step: "Qualifying" -> incomplete; "Ready to submit" -> pending_step (final submission);
  "Needs documents" -> pending_step (document upload); "Submitted" -> received, once, soon
  after submitting. "Not pursuing" gets nothing.
* Day 0 (after an hour without change on the form), Day 2, Day 5, and only while nothing
  moves on the form. At most three messages an application, whatever the step.
* Nothing between 9 pm and 9 am IST: a nudge due then waits for 9 am.
* Movement on the form (stage, documents, visits, a change) ends the series and is counted
  as "moved after nudge". A new series starts only when the step itself changed.
* STOP (typed or the button) puts the number on DISHA's do-not-message list (opt_out), so no
  other DISHA campaign reaches it either. "Need help" and every other reply are answered
  (services/website_replies, 31 Dec 2026): from the FAQ or an approved Claude answer, the
  series going on (the next nudge waits 24 hours after their message); asking for a person,
  upset, or a question nothing answers goes to the team with a ticket, and the series ends;
  "not interested" or "later" is closed politely, and the series ends. Answering never puts
  them in DISHA's own journey, follow-ups or reminders.
* After three nudges and no movement, the application is listed as "No movement after 3 nudges".

Never sent:
* to a number on the do-not-message list or blocked;
* when WEBSITE_NUDGES_CONSENT_FIELD names a field of the form's lead and that field is not true
  (optional: empty, as the owner decided on 30 Dec 2026, no consent field is checked);
* with a template Meta has not approved (held as "not approved");
* to a lead whose bank or source has no template set (held);
* to a number in DISHA's own chat flow. Rule: a number DISHA's campaigns reached whose bot
  is still mid-questions (bot_step in onboarding_bot.NUDGE_STEPS) and active in the last 3
  days is left to the bot; and any number that got any other message from us in the last
  24 hours (the bot's own reminders, a campaign, a person), wrote to us in the last 24 hours,
  waits for the team, or has the bot paused, is put off until it is clear;
* while WEBSITE_NUDGES_ENABLED is not "1" (the kill switch, off by default). Off, the
  engine still works out what it would send, for the dashboard's preview.

Other limits: only applications that changed on the form in the last
WEBSITE_NUDGES_LOOKBACK_DAYS (7) days start a series, so the old backlog is not messaged
all at once; at most WEBSITE_NUDGES_DAILY_CAP (200) nudges a day.

Logs carry only the last four digits of a number, never a name.
"""
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.models.website_nudge import WebsiteNudge
from src.services import inbox, website_nudge_catalog as catalog
from src.services.lead_source import canonical, last10

logger = logging.getLogger("gmap_scraper.website_nudges")

SENT_BY = "website_nudge"
# Answers to their replies (services/website_replies): not another campaign's message.
REPLY_BY = "website_reply"
ORIGIN = "website_nudge"
CHECK_EVERY_SECONDS = 300
IST = timezone(timedelta(hours=5, minutes=30))
QUIET_FROM, QUIET_UNTIL = 21, 9          # 9 pm to 9 am IST
MAX_NUDGES = 3
FIRST_AFTER = timedelta(hours=1)          # Day 0: an hour after the form last changed
SCHEDULE = (timedelta(0), timedelta(days=2), timedelta(days=3))   # Day 0, Day 2, Day 5
RECEIVED_WITHIN = timedelta(days=2)       # "received" only soon after submitting
OTHER_MESSAGE_GAP = timedelta(hours=24)
DISHA_FLOW_ACTIVE = timedelta(days=3)

# The form's stage -> (step, pending item).
STEP_OF_STAGE = {
    "Qualifying": ("incomplete", None),
    "Ready to submit": ("pending_step", "submit"),
    "Needs documents": ("pending_step", "documents"),
    "Submitted": ("received", None),
}
# lead_source keys -> the template set. Organic Google search reads as someone who came on their own.
SET_OF_SOURCE = {"google_ads": "googleads", "instagram": "instagram", "facebook": "facebook",
                 "chatgpt": "chatgpt", "direct": "direct", "google": "direct"}

# Why a lead was held or skipped, as the dashboard names it.
HELD = {
    "no_consent": "Consent not recorded",
    "not_approved": "Template not approved yet",
    "no_bank": "Bank has no template set",
    "no_source": "Source has no template set",
}
SKIPPED = {
    "disha_lead": "DISHA's own lead (its flow nudges them)",
    "not_pursuing": "Not pursuing",
    "not_verified": "Mobile not verified",
    "no_phone": "No usable number",
    "old": "No change on the form in the lookback window",
    "opted_out": "On the do-not-message list",
    "in_disha_flow": "In DISHA's chat flow",
    "series_over": "Nothing more to send",
    "too_late": "Submitted too long ago for 'received'",
    "no_id": "No lead id",
}
DEFERRED = {
    "waiting": "Not due yet",
    "quiet_hours": "Quiet hours (9 pm to 9 am IST)",
    "other_message": "Got another message from us in the last 24 hours",
    "replied_recently": "Wrote to us in the last 24 hours",
    "with_team": "Waiting for the team, or the bot is paused",
    "daily_cap": "Today's limit reached",
    "same_number": "Another application of the same number is nudged in this pass",
    "nudged_recently": "This number got a website nudge in the last 24 hours",
}

ACK = {
    "stop": {catalog.EN: "Done. You will not get any more messages about your application from us. "
                         "If you change your mind, reply START.",
             catalog.HINGLISH: "Theek hai. Ab aapko application ke baare mein humse aur messages nahi aayenge. "
                               "Dobara chahiye to START likhein."},
    "help": {catalog.EN: "Thank you. Someone from our team will message you here soon.",
             catalog.HINGLISH: "Dhanyavaad. Hamari team ka koi saathi jald hi yahin aapse baat karega."},
    "start": {catalog.EN: "Welcome back. We will message you about your application again.",
              catalog.HINGLISH: "Swagat hai. Hum aapko aapke application ke baare mein phir se message karenge."},
}


# --- Switches --------------------------------------------------------------------

def enabled() -> bool:
    """The kill switch: nothing is sent unless WEBSITE_NUDGES_ENABLED=1."""
    return os.environ.get("WEBSITE_NUDGES_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")


def consent_field() -> str:
    return os.environ.get("WEBSITE_NUDGES_CONSENT_FIELD", "").strip()


def lookback() -> timedelta:
    return timedelta(days=_int_env("WEBSITE_NUDGES_LOOKBACK_DAYS", 7))


def daily_cap() -> int:
    return _int_env("WEBSITE_NUDGES_DAILY_CAP", 200)


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


# --- Reading one lead -------------------------------------------------------------

def _when(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        got = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=timezone.utc)


def last_change(lead: Dict) -> Optional[datetime]:
    """When the application last changed on the form."""
    times = [_when(lead.get(k)) for k in ("changed_at", "updated_at", "submitted_at", "created_at")]
    times += [_when(a.get("created_at")) for a in (lead.get("activity") or []) if isinstance(a, dict)]
    times = [t for t in times if t]
    return max(times) if times else None


def snapshot(lead: Dict) -> Dict:
    """What counts as movement: any of these changing between two reads."""
    docs = lead.get("documents") or []
    return {
        "stage": lead.get("stage") or "",
        "documents": int(lead.get("document_count") if lead.get("document_count") is not None else len(docs)),
        "visits": int(lead.get("visit_count") or 0),
        "changed_at": str(lead.get("changed_at") or lead.get("updated_at") or ""),
        "activity": len(lead.get("activity") or []),
        "submitted": bool(lead.get("submitted_at")),
    }


def step_of(lead: Dict) -> Tuple[Optional[str], Optional[str]]:
    """(step, pending item) for the lead's stage; (None, None) when nothing is sent at that stage."""
    stage = lead.get("stage") or ""
    if stage == "Submitted" and not int(lead.get("document_count") or len(lead.get("documents") or []) or 0):
        stage = "Needs documents"
    return STEP_OF_STAGE.get(stage, (None, None))


def bank_of(lead: Dict) -> Optional[str]:
    """sbi, esaf or hdfc; an application with no bank is SBI's, as the form treats it."""
    bank = str(lead.get("partner_bank") or "sbi").strip().lower()
    return bank if bank in catalog.BANKS else None


def source_of(lead: Dict) -> Tuple[str, Optional[str]]:
    """(lead_source key, template set or None)."""
    key = canonical(lead.get("utm_source"), lead.get("fbclid"))["key"]
    return key, SET_OF_SOURCE.get(key)


def phone_of(lead: Dict) -> str:
    """The WhatsApp number as the Inbox stores it ("+91" and ten digits); the form's WhatsApp field first."""
    for key in ("whatsapp", "mobile"):
        ten = last10(lead.get(key))
        if ten and ten[0] in "6789":
            return "+91" + ten
    return ""


def first_name(lead: Dict, language: str) -> str:
    raw = str(lead.get("first_name") or "").strip().split(" ")[0]
    name = re.sub(r"[^A-Za-z\u0900-\u097F.'-]", "", raw)[:30]
    if len(name) < 2:
        return catalog.NAME_FALLBACK[language]
    return name[0].upper() + name[1:] if name.isascii() else name


def has_consent(lead: Dict) -> bool:
    field = consent_field()
    if not field:
        return True
    value = lead.get(field)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "y", "on", "agreed")
    return bool(value)


def language_of(conv: Optional[WhatsAppConversation]) -> str:
    """English when they have chatted with us in English; Hinglish otherwise."""
    lang = ((conv.bot_data or {}) if conv else {}).get("lang")
    return catalog.EN if lang == "en" else catalog.HINGLISH


# --- Time -------------------------------------------------------------------------

def quiet(at: datetime) -> bool:
    hour = at.astimezone(IST).hour
    return hour >= QUIET_FROM or hour < QUIET_UNTIL


def next_morning(at: datetime) -> datetime:
    """The next 9 am IST at or after a moment in quiet hours."""
    local = at.astimezone(IST)
    morning = local.replace(hour=QUIET_UNTIL, minute=0, second=0, microsecond=0)
    if local.hour >= QUIET_FROM:
        morning += timedelta(days=1)
    return morning.astimezone(timezone.utc)


def due_at(row: Optional[WebsiteNudge], lead: Dict) -> Optional[datetime]:
    """When the next nudge of the current series is due (before quiet hours); None when there is none."""
    series = row.series_sent if row else 0
    step = row.step if row else None
    if row and step == "received":
        return None if series else last_change(lead)
    if series >= len(SCHEDULE):
        return None
    if series == 0:
        changed = last_change(lead)
        return (changed + FIRST_AFTER) if changed else None
    return inbox.aware(row.last_sent_at) + SCHEDULE[series]


# --- Templates --------------------------------------------------------------------

def _templates(db: Session) -> list:
    from src.models.whatsapp import WhatsAppTemplate
    return db.query(WhatsAppTemplate).filter(WhatsAppTemplate.status.in_(("APPROVED", "Approved", "approved"))).all()


def approved_index(db: Session) -> Dict[Tuple[str, str, str, str], object]:
    """(source, bank, step, language) -> the approved template to send, by name or by wording."""
    from src.services.sheet_templates import normalise
    rows = _templates(db)
    # Our own kiosk_... names are sent whether Meta filed them as Utility or Marketing (the owner's
    # decision, 30 Dec 2026: Meta moved 18 of the 90 to Marketing). Matching by wording stays Utility only.
    by_name = {(t.meta_template_name or "").lower(): t for t in rows
               if (t.category or "UTILITY").upper() in ("UTILITY", "MARKETING")}
    by_words = {}
    for t in rows:
        if (t.category or "UTILITY").upper() == "UTILITY" and (t.language_code or "").lower().startswith("en"):
            by_words.setdefault(normalise(t.body or ""), t)
    out = {}
    for e in catalog.entries():
        key = (e["source"], e["bank"], e["step"], e["language"])
        t = by_name.get(e["meta_name"])
        if t is None:
            t = next((by_words[normalise(w)] for w in catalog.wordings(e) if normalise(w) in by_words), None)
        if t is not None:
            out[key] = t
    return out


def _fill(body: str, values: Dict[str, str]) -> str:
    return catalog.TOKEN.sub(lambda m: values.get(m.group(1), m.group(0)), body)


def components_for(template, entry: Dict, values: Dict[str, str]) -> List[dict]:
    """The body's values in the order the template carries its placeholders."""
    order = catalog.variables(template.body or "") or entry["variables"]
    return [{"type": "body", "parameters": [{"type": "text", "text": values[k]} for k in order]}]


# --- Who is in another flow -------------------------------------------------------

def _opted_out(db: Session, phones: List[str]) -> set:
    """Numbers on the do-not-message list (read as a table, like inbox._blocked)."""
    if not phones:
        return set()
    out = set()
    for i in range(0, len(phones), 500):
        chunk = phones[i:i + 500]
        params = {f"p{n}": p for n, p in enumerate(chunk)}
        sql = "SELECT phone FROM opt_outs WHERE phone IN (" + ", ".join(f":{k}" for k in params) + ")"
        out |= {p for (p,) in db.execute(text(sql), params).all()}
    return out


def busy_reason(db: Session, phone: str, conv: Optional[WhatsAppConversation], now: datetime,
                campaign: set) -> Optional[str]:
    """Why a number must not get a nudge now; None when it may."""
    if conv is not None:
        from src.services.onboarding_bot import NUDGE_STEPS
        last = inbox.aware(conv.last_message_at)
        if phone in campaign and conv.bot_step in NUDGE_STEPS and last and now - last < DISHA_FLOW_ACTIVE:
            return "in_disha_flow"
        if conv.needs_attention or conv.bot_paused:
            return "with_team"
        last_in = inbox.aware(conv.last_inbound_at)
        if last_in and now - last_in < OTHER_MESSAGE_GAP:
            return "replied_recently"
    other = db.query(WhatsAppMessage.message_id).filter(
        WhatsAppMessage.phone == phone, WhatsAppMessage.direction == "OUT",
        WhatsAppMessage.created_at >= now - OTHER_MESSAGE_GAP,
        (WhatsAppMessage.sent_by.is_(None)) | (WhatsAppMessage.sent_by.notin_((SENT_BY, REPLY_BY)))).first()
    if other:
        return "other_message"
    # Our own nudges, by when this engine sent them (any application on this number).
    ours = db.query(WebsiteNudge.lead_id).filter(
        WebsiteNudge.phone == phone, WebsiteNudge.last_sent_at.isnot(None),
        WebsiteNudge.last_sent_at > now - OTHER_MESSAGE_GAP).first()
    if ours:
        return "nudged_recently"
    if phone in campaign:
        # A campaign's own sends are kept with its recipients, not in the thread.
        from src.models.whatsapp import WhatsAppCampaignRecipient
        recent = db.query(WhatsAppCampaignRecipient.recipient_id).filter(
            WhatsAppCampaignRecipient.phone == phone,
            WhatsAppCampaignRecipient.sent_at >= now - OTHER_MESSAGE_GAP).first()
        if recent:
            return "other_message"
    return None


# --- The plan ---------------------------------------------------------------------

def _decision(lead: Dict, **kw) -> Dict:
    out = {"lead_id": str(lead.get("id") or ""), "source": None, "bank": None, "step": None,
           "language": None, "phone": None, "outcome": None, "reason": None, "due_at": None,
           "template": None, "pending_item": None}
    out.update(kw)
    return out


def plan(db: Session, leads: List[Dict], now: Optional[datetime] = None) -> List[Dict]:
    """
    What would happen to each lead now, without sending: outcome send / held / deferred /
    skipped, with its reason. Also brings each row's movement up to date (the caller commits).
    """
    now = now or inbox.now()
    rows = {r.lead_id: r for r in db.query(WebsiteNudge).all()}
    phones = [p for p in (phone_of(l) for l in leads) if p]
    out_list = _opted_out(db, phones)
    convs = {c.phone: c for c in db.query(WhatsAppConversation).filter(WhatsAppConversation.phone.in_(phones)).all()} if phones else {}
    campaign = inbox.campaign_phones(db, phones) if phones else set()
    approved = approved_index(db)
    sent_today = sent_since(db, _day_start(now))
    decisions = []
    seen_ids, sending_to = set(), set()
    for lead in leads:
        lead_id = str(lead.get("id") or "")
        if not lead_id or lead_id in seen_ids:
            continue
        seen_ids.add(lead_id)
        row = rows.get(lead_id)
        key, tset = source_of(lead)
        bank = bank_of(lead)
        step, item = step_of(lead)
        phone = phone_of(lead)
        conv = convs.get(phone)
        language = row.language if row else language_of(conv)
        d = _decision(lead, source=tset or key, bank=bank or str(lead.get("partner_bank") or ""), step=step,
                      language=language, phone=phone, pending_item=item)

        if row is not None:
            _update_movement(row, lead, step, item, now)
        if key == "disha":
            decisions.append({**d, "outcome": "skipped", "reason": "disha_lead"}); continue
        if step is None:
            decisions.append({**d, "outcome": "skipped", "reason": "not_pursuing"}); continue
        if lead.get("mobile_verified") is False:
            decisions.append({**d, "outcome": "skipped", "reason": "not_verified"}); continue
        if not phone:
            decisions.append({**d, "outcome": "skipped", "reason": "no_phone"}); continue
        if phone in out_list:
            if row is not None and row.status == "active":
                row.status = "stopped"
            decisions.append({**d, "outcome": "skipped", "reason": "opted_out"}); continue
        if row is None:
            changed = last_change(lead)
            if not changed or now - changed > lookback():
                decisions.append({**d, "outcome": "skipped", "reason": "old"}); continue
            if step == "received" and (not _when(lead.get("submitted_at"))
                                       or now - _when(lead.get("submitted_at")) > RECEIVED_WITHIN):
                decisions.append({**d, "outcome": "skipped", "reason": "too_late"}); continue
        elif row.status != "active" or row.sent_count >= MAX_NUDGES:
            if row.status == "active" and row.step != "received" and row.last_sent_at \
                    and now - inbox.aware(row.last_sent_at) >= SCHEDULE[1]:
                row.status = "exhausted"
            decisions.append({**d, "outcome": "skipped", "reason": "series_over"}); continue
        if not tset:
            decisions.append({**d, "outcome": "held", "reason": "no_source"}); continue
        if not bank:
            decisions.append({**d, "outcome": "held", "reason": "no_bank"}); continue

        when = due_at(row, lead)
        if when is None:
            decisions.append({**d, "outcome": "skipped", "reason": "series_over"}); continue
        if quiet(max(when, now)):
            when = next_morning(max(when, now))
        d["due_at"] = when.isoformat()
        if when > now:
            decisions.append({**d, "outcome": "deferred", "reason": "quiet_hours" if quiet(now) else "waiting"}); continue
        if not has_consent(lead):
            decisions.append({**d, "outcome": "held", "reason": "no_consent"}); continue
        template = approved.get((tset, bank, step, language))
        if template is None:
            decisions.append({**d, "outcome": "held", "reason": "not_approved",
                              "template": catalog.meta_name(tset, bank, step, language)}); continue
        busy = busy_reason(db, phone, conv, now, campaign)
        if busy:
            decisions.append({**d, "outcome": "skipped" if busy == "in_disha_flow" else "deferred",
                              "reason": busy}); continue
        if phone in sending_to:
            decisions.append({**d, "outcome": "deferred", "reason": "same_number"}); continue
        if sent_today >= daily_cap():
            decisions.append({**d, "outcome": "deferred", "reason": "daily_cap"}); continue
        sent_today += 1
        sending_to.add(phone)
        decisions.append({**d, "outcome": "send", "reason": None, "template": template.meta_template_name,
                          "_template": template, "_lead": lead})
    return decisions


def _update_movement(row: WebsiteNudge, lead: Dict, step: Optional[str], item: Optional[str], now: datetime) -> None:
    """The form changed since the last nudge: that series ends; a new step starts a new one."""
    if row.status not in ("active", "moved", "exhausted") or not row.snapshot:
        return
    current = snapshot(lead)
    if current == row.snapshot:
        return
    if row.status == "active" and not row.series_sent:
        # A series that has not sent yet just follows the form.
        row.snapshot = current
        if step:
            row.step, row.pending_item = step, item
        return
    if row.status in ("active", "exhausted") and row.sent_count:
        row.moved_after_nudge = True
        row.moved_at = now
    row.status = "moved"
    row.snapshot = current
    if step and (step, item) != (row.step, row.pending_item) and row.sent_count < MAX_NUDGES:
        row.step, row.pending_item, row.series_sent, row.status = step, item, 0, "active"


def _day_start(now: datetime) -> datetime:
    local = now.astimezone(IST)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def sent_since(db: Session, since: datetime) -> int:
    return db.query(WhatsAppMessage.message_id).filter(
        WhatsAppMessage.sent_by == SENT_BY, WhatsAppMessage.direction == "OUT",
        WhatsAppMessage.created_at >= since,
        WhatsAppMessage.kind == "text", WhatsAppMessage.payload.isnot(None)).count()


# --- Sending ----------------------------------------------------------------------

def send_one(db: Session, d: Dict, now: datetime) -> bool:
    lead, template = d["_lead"], d["_template"]
    entry = catalog.entry(d["source"], d["bank"], d["step"], d["language"])
    values = {"name": first_name(lead, d["language"]),
              "link": f"https://kiosk.eko.in/apply?bank={d['bank']}",
              "pending_item": catalog.PENDING_ITEMS.get(d["pending_item"] or "", {}).get(d["language"], "")}
    body = _fill(template.body or entry["body"], values)
    msg = inbox.send_template(db, d["phone"], template.meta_template_name, template.language_code or "en", body,
                              sent_by=SENT_BY, components=components_for(template, entry, values))
    ok = msg.status == "SENT"
    row = db.get(WebsiteNudge, d["lead_id"])
    if row is None:
        row = WebsiteNudge(lead_id=d["lead_id"], phone=d["phone"], source=d["source"], bank=d["bank"],
                           language=d["language"], step=d["step"], pending_item=d["pending_item"],
                           status="active", sent_count=0, series_sent=0, history=[])
        db.add(row)
    row.history = list(row.history or []) + [{"at": now.isoformat(), "step": d["step"],
                                              "template": template.meta_template_name, "ok": ok}]
    if ok:
        row.sent_count = (row.sent_count or 0) + 1
        row.series_sent = (row.series_sent or 0) + 1
        row.last_sent_at = now
        row.snapshot = snapshot(lead)
        if row.step == "received":
            row.status = "done"
    db.flush()
    logger.info(f"website_nudges event={'SENT' if ok else 'SEND_FAILED'} phone=...{d['phone'][-4:]} "
                f"template={template.meta_template_name} n={row.sent_count}")
    return ok


_last_report: Dict = {}


def tick(db: Session, now: Optional[datetime] = None, leads: Optional[List[Dict]] = None) -> int:
    """One pass: works out every lead's plan and, with the switch on, sends what is due. Returns how many went."""
    global _last_report
    now = now or inbox.now()
    if leads is None:
        from src.services import kiosk_form_api
        got = kiosk_form_api.leads()
        leads = got.get("leads") or []
    decisions = plan(db, leads, now)
    sent = 0
    if enabled():
        for d in decisions:
            if d["outcome"] == "send" and send_one(db, d, now):
                sent += 1
    db.commit()
    _last_report = {"at": now.isoformat(), "sent": sent, "enabled": enabled(),
                    "counts": _count(decisions)}
    return sent


def _count(decisions: List[Dict]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for d in decisions:
        k = d["outcome"] + (":" + d["reason"] if d["reason"] else "")
        out[k] = out.get(k, 0) + 1
    return out


# --- Replies ----------------------------------------------------------------------

def _row_for_phone(db: Session, phone: str) -> Optional[WebsiteNudge]:
    return (db.query(WebsiteNudge).filter(WebsiteNudge.phone == phone, WebsiteNudge.sent_count > 0)
            .order_by(WebsiteNudge.last_sent_at.desc()).first())


def handle_reply(db: Session, conv: WhatsAppConversation, msg: WhatsAppMessage, said: Optional[str]) -> bool:
    """
    A reply from someone we nudged who is not one of DISHA's campaign leads (the bot answers
    those). STOP or the Stop button: on the do-not-message list and told so. START: back on.
    Anything else, the Need help button included, is answered the way the bot answers our own
    leads (services/website_replies, 31 Dec 2026): from the FAQ, an approved Claude answer, or
    what the reply stands for; the team gets a ticket only when they ask for a person, are
    upset, or nothing can answer. Returns True when it handled the message.
    """
    row = _row_for_phone(db, conv.phone)
    if row is None or inbox.from_campaign(db, conv.phone):
        return False
    from src.services import opt_out, website_replies
    typed = msg.kind in ("text", "audio")
    text_said = (said if said is not None else (msg.body if msg.kind in ("button", "interactive") else "")) or ""
    tapped = text_said.strip().lower()
    lang = row.language if row.language in catalog.LANGUAGES else catalog.HINGLISH
    stops = {v.lower() for v in catalog.STOP_BUTTON.values()}
    helps = {v.lower() for v in catalog.HELP_BUTTON.values()} | {"help", "madad", "need help"}
    if tapped in stops or opt_out.says_stop(text_said):
        if not opt_out.is_out(db, conv.phone):
            opt_out.record(db, conv.phone, opt_out.SAID_STOP, SENT_BY,
                           reason="Stopped the Kiosk-website nudges")
            inbox.send(db, conv.phone, ACK["stop"][lang], sent_by=SENT_BY)
        _end_all(db, conv.phone, "stopped")
        return True
    if opt_out.says_start(text_said) and opt_out.is_out(db, conv.phone):
        e = opt_out.entry(db, conv.phone)
        if e is not None and e.source == opt_out.SAID_STOP:
            opt_out.remove(db, conv.phone, SENT_BY, "They wrote START")
            inbox.send(db, conv.phone, ACK["start"][lang], sent_by=SENT_BY)
        return True
    if msg.kind not in ("text", "audio", "button", "interactive"):
        return False
    return website_replies.answer(db, conv, msg, row, text_said if typed or tapped not in helps else "",
                                  tapped_help=tapped in helps, end_series=lambda status: _end_all(db, conv.phone, status))


def _end_all(db: Session, phone: str, status: str) -> None:
    for r in db.query(WebsiteNudge).filter(WebsiteNudge.phone == phone,
                                           WebsiteNudge.status.in_(("active", "moved", "exhausted"))).all():
        r.status = status
    db.flush()


# --- The dashboard ----------------------------------------------------------------

def summary(db: Session, leads: Optional[List[Dict]] = None, now: Optional[datetime] = None,
            show_phone: bool = False) -> Dict:
    """Per source x bank: due, sent, moved after nudge, stopped, held by reason; and the no-movement list."""
    now = now or inbox.now()
    if leads is None:
        from src.services import kiosk_form_api
        got = kiosk_form_api.leads()
        leads, configured, error = got.get("leads") or [], got.get("configured"), got.get("error")
    else:
        configured, error = True, None
    decisions = plan(db, leads, now)
    db.rollback()   # the preview changes nothing: movement is saved by the sending pass
    blank = lambda: {"due": 0, "sent": 0, "moved": 0, "stopped": 0, "replied": 0,  # noqa: E731
                     "held_not_approved": 0, "held_no_consent": 0, "held_no_bank": 0, "held_no_source": 0,
                     "deferred": 0}
    grid: Dict[str, Dict[str, Dict[str, int]]] = {}

    def cell(source, bank):
        return grid.setdefault(source or "other", {}).setdefault(bank or "unknown", blank())

    for d in decisions:
        c = cell(d["source"], d["bank"])
        if d["outcome"] == "send":
            c["due"] += 1
        elif d["outcome"] == "held":
            c["held_" + d["reason"]] += 1
        elif d["outcome"] == "deferred" and d["reason"] != "waiting":
            c["deferred"] += 1
    rows = db.query(WebsiteNudge).all()
    stuck = []
    for r in rows:
        c = cell(r.source, r.bank)
        c["sent"] += r.sent_count or 0
        c["moved"] += 1 if r.moved_after_nudge else 0
        c["stopped"] += 1 if r.status == "stopped" else 0
        c["replied"] += 1 if r.status == "replied" else 0
        if r.status == "exhausted":
            stuck.append({"lead_id": r.lead_id, "source": r.source, "bank": r.bank, "step": r.step,
                          "phone": r.phone if show_phone else "•••• " + (r.phone or "")[-4:],
                          "last_sent_at": inbox.aware(r.last_sent_at).isoformat() if r.last_sent_at else None,
                          "sent": r.sent_count})
    held_unknown_bank = sorted({str(d["bank"] or "none") for d in decisions if d["reason"] == "no_bank"})
    approved = approved_index(db)
    return {
        "enabled": enabled(),
        "configured": bool(configured),
        "error": error,
        "consent_field": consent_field() or None,
        "lookback_days": lookback().days,
        "daily_cap": daily_cap(),
        "quiet_hours": "21:00–09:00 IST",
        "sources": [{"key": s, "label": catalog.SOURCE_LABELS[s]} for s in catalog.SOURCES],
        "banks": [{"key": b, "label": catalog.BANK_LABELS[b]} for b in catalog.BANKS],
        "grid": grid,
        "totals": {k: sum(c[k] for s in grid.values() for c in s.values()) for k in blank()},
        "no_movement": sorted(stuck, key=lambda x: x["last_sent_at"] or "", reverse=True)[:200],
        "unknown_banks": held_unknown_bank,
        "templates": {"approved": len(approved), "total": len(catalog.entries())},
        "last_pass": _last_report or None,
        "labels": {"held": HELD, "skipped": SKIPPED, "deferred": DEFERRED},
    }


def preview(db: Session, leads: Optional[List[Dict]] = None, now: Optional[datetime] = None,
            show_phone: bool = False, limit: int = 100) -> List[Dict]:
    """The dry run: what the next pass would do to each lead, sending nothing."""
    if leads is None:
        from src.services import kiosk_form_api
        leads = kiosk_form_api.leads().get("leads") or []
    decisions = plan(db, leads, now)
    db.rollback()
    out = []
    for d in decisions:
        if d["outcome"] == "skipped" and d["reason"] in ("old", "not_pursuing", "disha_lead", "series_over"):
            continue
        item = {k: v for k, v in d.items() if not k.startswith("_")}
        item["phone"] = d["phone"] if show_phone else ("•••• " + (d["phone"] or "")[-4:] if d["phone"] else None)
        item["reason_label"] = {**HELD, **SKIPPED, **DEFERRED}.get(d["reason"] or "", None)
        out.append(item)
    order = {"send": 0, "held": 1, "deferred": 2, "skipped": 3}
    return sorted(out, key=lambda x: order.get(x["outcome"], 9))[:limit]


# --- Submitting the templates (pressed by the team) ----------------------------------

def template_status(db: Session) -> List[dict]:
    from src.models.whatsapp import WhatsAppTemplate
    mine = {t.name: t for t in db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == ORIGIN).all()}
    approved = approved_index(db)
    out = []
    for e in catalog.entries():
        row = mine.get(e["meta_name"])
        found = approved.get((e["source"], e["bank"], e["step"], e["language"]))
        out.append({"meta_name": e["meta_name"], "source": e["source"], "bank": e["bank"], "step": e["step"],
                    "language": e["language"],
                    "status": "APPROVED" if found else ((row.status or "").upper() if row else "NOT_SUBMITTED"),
                    "approved_as": found.meta_template_name if found else None})
    return out


def submit(db: Session, by: str, source: Optional[str] = None) -> List[dict]:
    """
    Send the catalog's templates to Meta for review, under their own kiosk_... names, with quick
    replies and sample values. Those already submitted or approved are left alone. Only ever
    called when a person presses the button.
    """
    from src.models.whatsapp import WhatsAppTemplate
    from src.services.whatsapp_service import WhatsAppTemplateSubmissionService

    mine = {t.name: t for t in db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == ORIGIN).all()}
    approved = approved_index(db)
    service = WhatsAppTemplateSubmissionService(db)
    results = []
    for e in catalog.entries():
        if source and e["source"] != source:
            continue
        if (e["source"], e["bank"], e["step"], e["language"]) in approved:
            results.append({"meta_name": e["meta_name"], "status": "APPROVED"})
            continue
        row = mine.get(e["meta_name"])
        if row and (row.status or "").upper() not in ("NOT_SUBMITTED", "REJECTED", "FAILED", "DRAFT"):
            results.append({"meta_name": e["meta_name"], "status": row.status})
            continue
        generation = {"variables": [v for v in e["variables"] if v not in ("name", "link")],
                      "examples": dict(e["samples"]), "catalog": True}
        if row is None:
            row = WhatsAppTemplate(template_id=uuid.uuid4().hex, name=e["meta_name"], status="Draft",
                                   meta_template_name=e["meta_name"], language_code=catalog.META_LANGUAGE,
                                   category=catalog.CATEGORY, header_type="NONE", body=e["body"],
                                   buttons=e["buttons"], origin=ORIGIN, generation=generation, reviewed_by=by)
            db.add(row)
            db.flush()
        else:
            row.body, row.buttons, row.generation = e["body"], e["buttons"], generation
        result = service.submit(row, catalog.CATEGORY)
        if result.get("status") != "success":
            row.status = "FAILED"
            row.review_note = (result.get("error") or "")[:1000]
        db.commit()
        results.append({"meta_name": e["meta_name"], "status": row.status, "error": result.get("error")})
    logger.info(f"website_nudges event=SUBMITTED by={by} count={len(results)}")
    return results


def adopt(db: Session, listing: Optional[List[dict]] = None) -> int:
    """
    Catalog templates already on Meta (submitted from outside this app, e.g. by a script, or before a
    restore) get their row here, under their own name and with Meta's review state, so they are sent
    once approved and never submitted twice. Meta's category is copied too: one Meta moved to
    MARKETING is still sent (the owner's decision, 30 Dec 2026). Returns how many rows were added.
    """
    from src.models.whatsapp import WhatsAppTemplate
    if listing is None:
        from src.services.whatsapp_service import MetaWhatsAppService
        result = MetaWhatsAppService().list_message_templates()
        if result.get("status") != "success":
            return 0
        listing = result.get("templates") or []
    on_meta = {(t.get("name") or ""): t for t in listing
               if (t.get("language") or "").lower() == catalog.META_LANGUAGE.lower()}
    mine = {t.name: t for t in db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == ORIGIN).all()}
    changed = False
    for name, row in mine.items():
        cat = (on_meta.get(name) or {}).get("category")
        if cat and (row.category or "").upper() != cat.upper():
            row.category, changed = cat.upper(), True
    have = set(mine)
    added = 0
    for e in catalog.entries():
        t = on_meta.get(e["meta_name"])
        if t is None or e["meta_name"] in have:
            continue
        db.add(WhatsAppTemplate(template_id=uuid.uuid4().hex, name=e["meta_name"], meta_template_name=e["meta_name"],
                                language_code=catalog.META_LANGUAGE, category=(t.get("category") or catalog.CATEGORY).upper(),
                                header_type="NONE",
                                body=e["body"], buttons=e["buttons"], origin=ORIGIN,
                                status=(t.get("status") or "PENDING").upper(),
                                generation={"variables": [v for v in e["variables"] if v not in ("name", "link")],
                                            "examples": dict(e["samples"]), "catalog": True}))
        added += 1
    if added or changed:
        db.commit()
        logger.info(f"website_nudges event=ADOPTED count={added}")
    return added


def refresh(db: Session) -> None:
    """Bring the submitted templates' review states up to date from Meta."""
    from src.models.whatsapp import WhatsAppTemplate
    from src.services.sheet_templates import refresh_statuses
    adopt(db)
    rows = db.query(WhatsAppTemplate).filter(WhatsAppTemplate.origin == ORIGIN).all()
    rows = [t for t in rows if (t.status or "").upper() not in ("APPROVED", "FAILED", "DRAFT")]
    if rows:
        refresh_statuses(db, rows)


# --- The thread -------------------------------------------------------------------

_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def _loop() -> None:
    from src.database import SessionLocal
    while not _stop.is_set():
        db = SessionLocal()
        try:
            refresh(db)
            tick(db)
        except Exception as e:
            db.rollback()
            logger.warning(f"website_nudges event=TICK_FAILED error={type(e).__name__}: {str(e)[:200]}")
        finally:
            db.close()
        _stop.wait(CHECK_EVERY_SECONDS)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="website-nudges", daemon=True)
    _thread.start()
    logger.info(f"website_nudges event=STARTED enabled={enabled()}")


def stop() -> None:
    _stop.set()
