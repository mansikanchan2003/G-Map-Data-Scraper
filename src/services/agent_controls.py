"""
The admin's guardrails over AutoGMap's agents (the team's blueprint, phase 3,
2026-10-26): a one-click switch per agent that takes away its automatic
action, and switches for each piece of context the template agents are given.

Kept in app_settings under agent_controls, with who changed what and when.
Everything is on until the admin turns it off. Only an admin can change these
(routers/agents.py); every agent reads them each time it acts.
"""
import json
from datetime import datetime, timezone
from typing import Dict, Optional

from sqlalchemy.orm import Session

from src.models.app_setting import AppSetting

KEY = "agent_controls"

# What each switch stops when it is off. Every agent has a plain name and one line on what it
# does (3 Dec 2026: the Controls card names them for people, not by their code), and the AI model it
# uses, with the open-source ones named apart ("No AI model" where it runs on rules alone).
AGENTS: Dict[str, dict] = {
    "bot_reply_disposition": {"label": "Reply Reader", "does": "Reads each lead's WhatsApp reply and records where they stand: busy, call later, not interested and the like.", "model": "No AI model: fixed rules", "open_models": [],
                              "on": "Records a disposition when a reply says where the lead stands",
                              "off": "Replies are left as they are; the team records dispositions by hand"},
    "bot_faq": {"label": "FAQ Answer Bot", "does": "Answers leads' questions from Eko's confirmed FAQ, in the lead's own language.", "model": "No AI model for the answers: Eko's FAQ, matched by rules. Voice notes are first turned into text by Whisper, running on our own server", "open_models": ["Whisper (OpenAI)"],
                "on": "Answers questions from Eko's confirmed FAQ, trust concerns included",
                "off": "Every question goes to the team with a ticket; the bot only acknowledges it"},
    "template_writer": {"label": "Template Writer", "does": "Writes new WhatsApp template drafts for a state in Template Studio.", "model": "Text: Google Gemini API (gemini-flash-latest, then gemini-3.5-flash-lite and gemini-flash-lite-latest); nothing else. Pictures: FLUX.1 (dev, then schnell) on Hugging Face", "open_models": ["Llama 3.3 70B (Meta)", "FLUX.1 (Black Forest Labs)"],
                        "on": "Writes template drafts for a state when asked",
                        "off": "New rounds are refused; drafts already written stay for review"},
    "business_agent": {"label": "Sheet-to-Template Agent", "does": "Turns an uploaded business sheet into WhatsApp template drafts.", "model": "Text: Google Gemini API (gemini-flash-latest, then gemini-3.5-flash-lite and gemini-flash-lite-latest); nothing else. Pictures: FLUX.1 (dev, then schnell) on Hugging Face", "open_models": ["Llama 3.3 70B (Meta)", "FLUX.1 (Black Forest Labs)"],
                       "on": "Writes template drafts from an uploaded sheet when asked",
                       "off": "New rounds are refused; drafts already written stay for review"},
    "inbox_ready_reply": {"label": "Reply Suggester", "does": "Suggests a ready reply for the team in each chat's summary.", "model": "No AI model: fixed rules, built from the chat itself", "open_models": [],
                          "on": "Suggests a ready reply in the chat summary",
                          "off": "The summary suggests nothing; the team writes every reply"},
    # Everything else that messages people or fetches their data by itself
    # (the standards review, 1 Nov 2026: a kill switch for every automatic action).
    "campaign_sending": {"label": "Campaign Sender", "does": "Sends approved WhatsApp campaigns to their recipients, batch by batch.", "model": "No AI model", "open_models": [],
                         "on": "Campaigns send to their recipients",
                         "off": "No campaign sends: running ones stop before their next batch and can be "
                                "resumed later; new ones cannot be launched or approved"},
    "bot_coach": {"label": "Bot Coach (Claude)", "does": "Once a day, Claude studies how the chats went and proposes better reminder times, wording and answers.", "model": "Claude Sonnet (Anthropic), through Claude CLI on the server, within DISHA's own usage limit", "open_models": [],
                  "on": "Claude reads how the chats went once a day and proposes reminder timings, new versions of "
                        "reminders and answers for questions; nothing changes until the admin accepts it",
                  "off": "Claude's daily proposals are not taken in"},
    "bot_nudges": {"label": "Reminder Bot", "does": "Reminds leads who went quiet in the middle of the bot's questions.", "model": "No AI model: fixed rules", "open_models": [],
                   "on": "Reminds people who went quiet in the bot's questions, an hour later (or the timing accepted)",
                   "off": "No reminders; people answer when they come back"},
    "followups": {"label": "Follow-up Planner", "does": "Carries out each disposition's next steps: WhatsApp nudges, callbacks and the hand-over to Acquisition.", "model": "No AI model: fixed rules", "open_models": [],
                  "on": "Sends the follow-ups dispositions plan (nudges, callbacks, hand-over to Acquisition)",
                  "off": "Nothing is sent or handed over automatically; due follow-ups wait until it is back on"},
    "auto_replies": {"label": "Auto-reply Greeter", "does": "Greets shops whose only answer was their own automatic WhatsApp reply.", "model": "No AI model: fixed rules", "open_models": [],
                     "on": "Greets chats whose only answer was their shop's automatic reply",
                     "off": "Those chats are left for the team"},
    "invest_video": {"label": "Investment Video Sender", "does": "Sends the ₹3–5 lakh explainer video to leads from Gujarat, Haryana and Punjab.", "model": "No AI model", "open_models": [],
                     "on": "Gujarat, Haryana and Punjab campaign leads (and anyone writing in Punjabi) get the "
                           "₹3–5 lakh video of their state instead of the text breakdown",
                     "off": "Everyone gets the text breakdown"},
    "claude_answers": {"label": "Claude Answer Helper", "does": "Drafts answers to the questions the FAQ cannot, using Claude CLI. A person reads each draft in the Inbox and sends or discards it; the bot learns what they send.", "model": "Claude Sonnet (Anthropic), through Claude CLI on the server, within DISHA's own usage limit", "open_models": [],
                       "on": "A question the bot cannot answer also goes to Claude CLI; its answer waits in the Inbox as a draft until a person sends it",
                       "off": "Such questions go only to the team"},
    "digilocker": {"label": "DigiLocker Fetcher", "does": "Lets applicants fetch their documents from DigiLocker on the document upload page. The switches below pick which documents.", "model": "No AI model: DigiLocker's own service", "open_models": [],
                   "on": "People can fetch the documents switched on below from DigiLocker; each fetch is billed",
                   "off": "The upload page offers uploads only; nothing is fetched or billed"},
    # One switch per document DigiLocker can give (11 Dec 2026), so one that misbehaves can be turned off alone.
    "digilocker_aadhaar": {"label": "Aadhaar Fetch (DigiLocker)", "does": "Fetches the applicant's Aadhaar details from DigiLocker; only the last four digits are kept.", "model": "No AI model: DigiLocker through Eko's platform", "open_models": [],
                           "on": "The upload page offers Aadhaar from DigiLocker (billed Rs 2.50 + GST a fetch)",
                           "off": "Aadhaar is uploaded only, never fetched"},
    "digilocker_pan": {"label": "PAN Fetch (DigiLocker)", "does": "Fetches the applicant's PAN from DigiLocker. Off by default: on 30 Oct 2026 Eko answered PAN fetches with success (200) but no name or PAN number.", "model": "No AI model: DigiLocker through Eko's platform", "open_models": [],
                       "default": False,
                       "on": "The upload page offers PAN from DigiLocker (billed per fetch, even when the reply has no PAN)",
                       "off": "PAN is uploaded only, never fetched"},
    "digilocker_dl": {"label": "Driving Licence Fetch (DigiLocker)", "does": "Fetches the applicant's driving licence from DigiLocker.", "model": "No AI model: DigiLocker through Eko's platform", "open_models": [],
                      "on": "The upload page offers the licence from DigiLocker (billed per fetch)",
                      "off": "The licence is uploaded only, never fetched"},
    "chat_documents": {"label": "Chat Document Reader", "does": "Reads photos and PDFs people send in the WhatsApp chat (Tesseract, on DISHA's server) and files the ones it recognises as their documents.", "model": "No AI model: Tesseract OCR on DISHA's own server", "open_models": ["Tesseract"],
                       "on": "A PAN, Aadhaar or other document sent in the chat is filed with the person's documents",
                       "off": "Files sent in the chat stay in the chat only; people use the upload page"},
    # Chat with DISHA (23 Dec 2026): the team's own questions about the project. Instant answers
    # come from the project index without any model; only the rest go to Claude.
    "disha_chat_claude": {"label": "Chat with DISHA (Claude)", "does": "Answers the team's open questions about the project in Chat with DISHA, when the instant answers cannot. It only answers or proposes a switch; a person confirms every change.", "model": "Claude Haiku (Anthropic), through Claude CLI on the server, within DISHA's own usage limit", "open_models": [],
                          "on": "Questions the instant answers cannot settle go to Claude CLI, with only the relevant part of the project index",
                          "off": "Chat with DISHA gives instant answers only"},
    # DISHA's daily agents (24 Dec 2026): fixed rules, no AI model. Each only shows or proposes;
    # nothing reaches a lead until a person approves it.
    "lead_priority": {"label": "Lead Priority Agent", "does": "Every morning ranks which leads to call first, with a short reason for each: reply, intent, disposition, documents, stage and SBI branch distance.", "model": "No AI model: fixed rules", "open_models": [],
                      "on": "A ranked call list is made every morning; the team marks each lead called or not useful",
                      "off": "No new ranking; the last list stays as it was"},
    "dropoff_rescuer": {"label": "Drop-off Rescuer", "does": "Finds leads stuck at a step (PIN, education, investment, documents) for days and proposes a nudge in their language or a call. Nothing is sent until a person approves it.", "model": "No AI model: fixed rules", "open_models": [],
                        "on": "Proposes rescues every morning; each approved one goes through the Follow-up Planner's checks",
                        "off": "No new proposals; ones already approved go on as planned"},
    "campaign_planner": {"label": "Campaign Planner", "does": "Proposes the next campaigns: which district and category, when and how many messages, from the number's capacity, past replies and leads, businesses not yet messaged and SBI coverage. A person creates every campaign.", "model": "No AI model: fixed rules", "open_models": [],
                         "on": "Proposes campaigns every morning, with the evidence behind each",
                         "off": "No new proposals"},
    "daily_brief": {"label": "Daily Brief Agent", "does": "Every morning sums up yesterday (messages, replies, documents, applications, agent actions) against the day before, and lists what to do today.", "model": "No AI model: fixed rules", "open_models": [],
                    "on": "A brief is on the Dashboard every morning",
                    "off": "No new brief; the last one stays"},
}
# Which switch decides each document DigiLocker can give (eko_digilocker.DOCUMENT_TYPES).
DIGILOCKER_SWITCH = {"AADHAAR": "digilocker_aadhaar", "PAN": "digilocker_pan", "DRIVING_LICENSE": "digilocker_dl"}
# The template agents' context, piece by piece (template_studio.prompt_context's sources).
CONTEXT: Dict[str, dict] = {
    "approved_example": {"label": "Approved examples", "about": "Meta-approved templates in the same language"},
    "performance": {"label": "Past performance", "about": "How earlier templates did: sends, reads, taps"},
    "rejected_draft": {"label": "Rejected drafts", "about": "Drafts a reviewer rejected, and why"},
    "past_mistake": {"label": "Past mistakes", "about": "Wording reviewers corrected before"},
    "growth_goal": {"label": "Growth goal", "about": "This month's lead goal and the funnel's weak step"},
    "accepted_lesson": {"label": "Accepted lessons", "about": "Patches the admin accepted from reviewers' corrections"},
    "reference_poster": {"label": "Reference posters", "about": "Posters the team uploaded as style references"},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(db: Session) -> dict:
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    try:
        return json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}


def _save(db: Session, data: dict) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    if row is None:
        row = AppSetting(key=KEY)
        db.add(row)
    row.value = json.dumps(data)
    db.commit()


def _default(agent: str) -> bool:
    return AGENTS.get(agent, {}).get("default", True)


def is_on(db: Session, agent: str) -> bool:
    return (_load(db).get("agents") or {}).get(agent, {}).get("on", _default(agent))


def digilocker_types(db: Session) -> tuple:
    """The documents the upload page may fetch from DigiLocker now, by their switches."""
    from src.services import eko_digilocker
    return tuple(t for t in eko_digilocker.DOCUMENT_TYPES if is_on(db, DIGILOCKER_SWITCH[t]))


def context_on(db: Session, source: str) -> bool:
    return (_load(db).get("context") or {}).get(source, {}).get("on", True)


def state(db: Session) -> dict:
    data = _load(db)
    agents, context = data.get("agents") or {}, data.get("context") or {}
    return {
        "agents": [{"key": k, **meta, "enabled": agents.get(k, {}).get("on", _default(k)),
                    "changed_by": agents.get(k, {}).get("by"), "changed_at": agents.get(k, {}).get("at")}
                   for k, meta in AGENTS.items()],
        "context": [{"key": k, **meta, "enabled": context.get(k, {}).get("on", True),
                     "changed_by": context.get(k, {}).get("by"), "changed_at": context.get(k, {}).get("at")}
                    for k, meta in CONTEXT.items()],
        "history": (data.get("history") or [])[:20],
    }


def _set(db: Session, group: str, key: str, on: bool, by: str) -> dict:
    data = _load(db)
    data.setdefault(group, {})[key] = {"on": bool(on), "by": by, "at": _now()}
    label = (AGENTS if group == "agents" else CONTEXT)[key]["label"]
    data["history"] = [{"what": label, "on": bool(on), "by": by, "at": _now()}] + (data.get("history") or [])[:49]
    _save(db, data)
    return state(db)


def set_agent(db: Session, key: str, on: bool, by: str) -> dict:
    if key not in AGENTS:
        raise KeyError(key)
    return _set(db, "agents", key, on, by)


def set_context(db: Session, key: str, on: bool, by: str) -> dict:
    if key not in CONTEXT:
        raise KeyError(key)
    return _set(db, "context", key, on, by)


def refuse_if_off(db: Session, agent: str) -> Optional[str]:
    """Why an agent may not act now, or None."""
    if is_on(db, agent):
        return None
    return f"{AGENTS[agent]['label']} is turned off by the admin (Agent quality → Controls)."
