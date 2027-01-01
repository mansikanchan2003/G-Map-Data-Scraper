"""
Gentle reminders for people who stopped answering the bot part-way.

Someone may tap Interested, answer a question or two and then get called
away. An hour after the bot's last unanswered question (the user's choice,
2026-10-14) they get one short, kind message, in their language, that says
it understands they were busy and asks the same question again, with its
buttons, so they can carry on with a tap.

One reminder per pause: when they reply and later go quiet again, the next
one is due an hour after that. Never while the conversation is waiting for
a person (attention needed or the bot paused), never to people no AutoGMap
campaign reached, and never once Meta's 24-hour window is closing, since a
free-form message cannot be sent after it.

The closure (Mansi, 20 Nov 2026), in place of the 20-hour reminder: when the reminder too has
gone unanswered and 20 hours have passed since their last reply, one kind closing message
(nudge_messages.QUIET_CLOSE) says we will not disturb them and that their application waits for
them. After it the bot sends nothing more in that pause; a reply carries the flow on as before.

A daemon thread in the backend process, like the photo queue; it relies on
there being one backend process.
"""
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from src.models.inbox import WhatsAppConversation, WhatsAppMessage
from src.services import harness, inbox
from src.services import onboarding_bot as bot
from src.services import template_workers

logger = logging.getLogger("gmap_scraper.nudges")

AFTER = timedelta(hours=1)
CLOSE_AFTER = timedelta(hours=20)
# Left before the 24-hour window closes, so the reminder is still accepted.
WINDOW_MARGIN = timedelta(minutes=10)
CHECK_EVERY_SECONDS = 300


def _last_message(db: Session, phone: str) -> Optional[WhatsAppMessage]:
    return (db.query(WhatsAppMessage).filter(WhatsAppMessage.phone == phone)
            .order_by(WhatsAppMessage.created_at.desc()).first())


def _pause_key(last_in: datetime) -> str:
    return inbox.aware(last_in).isoformat()


def _marked(data: dict, kind: str, last_in: datetime) -> Optional[str]:
    """
    The reminder or closure sent in THIS pause (since their last reply), else None.

    Each marker carries the reply it answers ("nudge_for"/"closure_for"). Markers
    from an older pause, or saved before this field existed, do not count: the old
    code never cleared them, so they can belong to a reply long gone.
    """
    if data.get(f"{kind}_for") != _pause_key(last_in):
        return None
    return data.get(f"{kind}_message_id")


def due(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    """Whether this conversation should get its reminder now."""
    if conv.bot_step not in bot.NUDGE_STEPS or conv.bot_paused or conv.needs_attention:
        return False
    last_in = inbox.aware(conv.last_inbound_at)
    if not last_in or now >= last_in + inbox.REPLY_WINDOW - WINDOW_MARGIN:
        return False
    data = conv.bot_data or {}
    # Keep one reminder/closure per pause even if SQLite ties message times
    # and orders the earlier bot question after the nudge. A newer inbound
    # clears these ids when it opens the next pause.
    if _marked(data, "nudge", last_in) or _marked(data, "closure", last_in):
        return False
    # Their last reply said where they stand ("busy, call at 5", "not interested"): that
    # disposition's own follow-ups take it from here, not the bot's question again.
    from src.services import dispositions as dz
    told = inbox.aware(conv.disposition_at)
    if conv.disposition and told and told >= last_in and dz.group(conv.disposition) != "positive":
        return False
    last = _last_message(db, conv.phone)
    # The bot spoke last and nobody has answered for an hour.
    if not last or last.direction != "OUT" or last.sent_by != "bot":
        return False
    # One per pause: if the bot's last word is already the reminder, wait for
    # them. Recognised by the message itself rather than by times, which Meta
    # gives only to the second.
    if last.message_id in ((conv.bot_data or {}).get("nudge_message_id"), (conv.bot_data or {}).get("closure_message_id")):
        return False
    # An hour, unless the admin accepted another timing for this question from the bot coach.
    from src.services import learning_loop
    return now - inbox.aware(last.created_at) >= learning_loop.nudge_delay(db, conv.bot_step)


def _due_worker(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    """Run the existing read-only eligibility rule as a typed logical worker."""
    task = template_workers.WorkerTask(
        parent_id="nudges-tick",
        parent_agent="nudges",
        worker_type=template_workers.WorkerType.NUDGE_ELIGIBILITY,
        input={"phone": conv.phone, "bot_step": conv.bot_step, "checked_at": now},
    )

    def check(data):
        if data.phone != conv.phone or data.bot_step != conv.bot_step:
            raise ValueError("nudge eligibility context changed before execution")
        return {"phone": data.phone, "eligible": due(db, conv, data.checked_at)}

    return template_workers.execute(task, check).output.eligible


def nudge(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    from src.services import opt_out
    if opt_out.is_out(db, conv.phone):
        return False  # asked not to be messaged
    asked = bot.pending_question(db, conv)
    if not asked:
        return False
    question, options = asked
    if _capped(db, conv, now):
        return False
    # The opener in turn with its accepted versions (bot_coach), fixed for each person and reminder.
    from src.services import learning_loop
    lang = bot._lang(db, conv)
    key = "hinglish" if lang == "hi" and (conv.bot_data or {}).get("script") == "latin" else lang
    opener = learning_loop.pick(db, "bot_nudge", key, bot._t(db, conv, "nudge"), (conv.bot_data or {}).get("nudges", 0))
    body = f"{opener}\n\n{question}"
    msg = inbox.send(db, conv.phone, body, sent_by="bot", **options)
    # Sent at an accepted timing (bot coach): counted for the learning timeline.
    timing = learning_loop.timing_for(db, conv.bot_step)
    if timing:
        learning_loop.note_use(db, timing["id"])
    data = dict(conv.bot_data or {})
    data["nudged_at"] = now.isoformat()
    data["nudge_message_id"] = msg.message_id
    if conv.last_inbound_at:
        data["nudge_for"] = _pause_key(conv.last_inbound_at)
    data["nudges"] = data.get("nudges", 0) + 1
    _log_sent(db, data, now)
    conv.bot_data = data
    logger.info(f"nudges event=NUDGED phone=...{conv.phone[-4:]} step={conv.bot_step} status={msg.status}")
    return True


def closure_due(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    """Whether their reminder went unanswered and 20 hours have passed since their last reply."""
    if conv.bot_step not in bot.NUDGE_STEPS or conv.bot_paused or conv.needs_attention:
        return False
    last_in = inbox.aware(conv.last_inbound_at)
    if not last_in or now - last_in < CLOSE_AFTER or now >= last_in + inbox.REPLY_WINDOW - WINDOW_MARGIN:
        return False
    data = conv.bot_data or {}
    if _marked(data, "closure", last_in):
        return False
    from src.services import dispositions as dz
    told = inbox.aware(conv.disposition_at)
    if conv.disposition and told and told >= last_in and dz.group(conv.disposition) != "positive":
        return False
    # A reminder sent in this pause (marked with this reply) is still unanswered.
    # Not inferred from timestamp order: SQLite can place the question after the
    # reminder when both share a timestamp.
    if _marked(data, "nudge", last_in):
        return True
    # A marker saved before "nudge_for" existed: trust it only if the bot's last
    # word is that reminder, as the old code did.
    last = _last_message(db, conv.phone)
    return bool(not data.get("nudge_for") and data.get("nudge_message_id") and last
                and last.direction == "OUT" and last.sent_by == "bot"
                and last.message_id == data.get("nudge_message_id"))


def close(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    from src.services import nudge_messages, opt_out
    if opt_out.is_out(db, conv.phone):
        return False
    lang = bot._lang(db, conv)
    key = "hinglish" if lang == "hi" and (conv.bot_data or {}).get("script") == "latin" else lang
    body = nudge_messages.QUIET_CLOSE.get(key) or nudge_messages.QUIET_CLOSE["en"]
    if _capped(db, conv, now):
        return False
    msg = inbox.send(db, conv.phone, body, sent_by="bot")
    data = dict(conv.bot_data or {})
    _log_sent(db, data, now)
    data["closed_at"] = now.isoformat()
    data["closure_message_id"] = msg.message_id
    if conv.last_inbound_at:
        data["closure_for"] = _pause_key(conv.last_inbound_at)
    conv.bot_data = data
    logger.info(f"nudges event=CLOSED phone=...{conv.phone[-4:]} step={conv.bot_step} status={msg.status}")
    return True


def _recent_sends(data: dict, now: datetime) -> list:
    out = []
    for at in data.get("nudge_log") or []:
        try:
            when = inbox.aware(datetime.fromisoformat(at))
        except (TypeError, ValueError):
            continue
        if when and now - when < timedelta(hours=24):
            out.append(at)
    return out


def _capped(db: Session, conv: WhatsAppConversation, now: datetime) -> bool:
    """The harness's reminder cap (services/harness.nudge_cap): reached for this lead in the last 24 hours.
    None until Eko sets one (Eko's reminders keep their timing: harness.founding_exempt)."""
    cap = harness.nudge_cap(db)
    if cap is None:
        return False
    if len(_recent_sends(conv.bot_data or {}, now)) >= cap:
        harness.note_held(db, "workspace.max_nudges_per_day")
        return True
    return False


def _log_sent(db: Session, data: dict, now: datetime) -> None:
    """Kept only where a cap applies, so a chat with none carries nothing new."""
    if harness.nudge_cap(db) is not None:
        data["nudge_log"] = _recent_sends(data, now)[-10:] + [now.isoformat()]


def tick(db: Session, now: Optional[datetime] = None) -> int:
    """Send every reminder that is due. Returns how many were sent."""
    now = now or datetime.now(timezone.utc)
    if not bot.get_settings(db)["enabled"]:
        return 0
    from src.services import agent_controls
    if not agent_controls.is_on(db, "bot_nudges"):
        return 0  # turned off by the admin
    if harness.quiet_now(db, now):
        return 0  # Eko's own quiet hours in the harness (none until Eko sets them): they go once these end
    sent = 0
    candidates = (db.query(WhatsAppConversation)
                  .filter(WhatsAppConversation.bot_step.in_(bot.NUDGE_STEPS)).all())
    for conv in candidates:
        try:
            if _due_worker(db, conv, now) and inbox.from_campaign(db, conv.phone) and nudge(db, conv, now):
                sent += 1
            elif closure_due(db, conv, now) and inbox.from_campaign(db, conv.phone) and close(db, conv, now):
                sent += 1
            db.commit()
        except Exception:
            db.rollback()
            logger.exception(f"nudges event=NUDGE_FAILED phone=...{conv.phone[-4:]}")
    return sent


_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def _loop() -> None:
    from src.database import SessionLocal

    while not _stop.is_set():
        db = SessionLocal()
        try:
            tick(db)
        except Exception:
            db.rollback()
            logger.exception("nudges event=TICK_FAILED")
        finally:
            db.close()
        _stop.wait(CHECK_EVERY_SECONDS)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="bot-nudges", daemon=True)
    _thread.start()
    logger.info("nudges event=THREAD_STARTED")


def stop() -> None:
    _stop.set()
