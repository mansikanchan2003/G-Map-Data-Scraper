"""
"Agent ne kya seekha": what each agent learned, one item at a time (the user, 23 Dec 2026).

Built from the learning loop's own record (learning_loop.py, app_settings
"learning_loop"): every lesson, rule, reminder version, reminder timing, FAQ
link and learned answer that was accepted, undone or dismissed, with

- its source: the agent run(s) a person corrected, what the agent wrote and what
  the person changed it to, shortened, with names, numbers and emails taken out;
- who accepted it and when, the golden set's result (rules only), and if it was
  undone or dismissed, when and by whom;
- its impact: the agent's KPIs (agent_telemetry) in a window before and after it
  was accepted, or "too little data" when either side has fewer than MIN_RUNS runs;
- its use since: drafts given the lesson (each run's context records it), replies
  read by the rule (each run's evaluation records it; older runs are matched by the
  rule's words), reminders sent in the new version (from the messages), and for
  reminder timings and learned answers, a counter kept since the timeline came in.

Read-only: nothing here writes.
"""
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional

from sqlalchemy.orm import Session, load_only

from src.models.agent_runs import AgentRun
from src.services import agent_telemetry, learning_loop

# Fewer runs than this on either side of an acceptance: no before/after figures.
MIN_RUNS = 5
SNIPPET = 240

# The agents whose learning is shown, in the order of the picker.
AGENTS = [
    {"key": "template_writer", "label": "Template Writer", "icon": "edit_note"},
    {"key": "business_agent", "label": "Sheet-to-Template Agent", "icon": "table_view"},
    {"key": "bot_reply_disposition", "label": "Reply Reader", "icon": "quick_phrases"},
    {"key": "bot_faq", "label": "FAQ Answer Bot", "icon": "quiz"},
    {"key": "bot_nudges", "label": "Reminder Bot", "icon": "notifications_active"},
    {"key": "claude_answers", "label": "Claude answers", "icon": "auto_awesome"},
]
_LABEL = {a["key"]: a["label"] for a in AGENTS} | dict(agent_telemetry.AGENTS) | {"bot_coach": "Bot coach (Claude)"}

# What each kind of learning is, which agents it changes, and what one use of it is.
KINDS = {
    "copy_lesson": {"family": "lesson", "label": "Lesson", "agents": ["template_writer", "business_agent"],
                    "unit": "drafts"},
    "rule_phrase": {"family": "rule", "label": "Rule", "agents": ["bot_reply_disposition"], "unit": "replies"},
    "nudge_variant": {"family": "variant", "label": "Reminder version", "agents": ["bot_nudges"], "unit": "reminders"},
    "nudge_timing": {"family": "timing", "label": "Reminder timing", "agents": ["bot_nudges"], "unit": "reminders"},
    "faq_link": {"family": "faq", "label": "FAQ link", "agents": ["bot_faq"], "unit": "answers"},
    "faq_review": {"family": "faq", "label": "FAQ review", "agents": ["bot_faq"], "unit": None},
    "claude_answer": {"family": "faq", "label": "Learned answer", "agents": ["claude_answers"], "unit": "answers"},
}
_UNKNOWN = {"family": "other", "label": "Change", "agents": [], "unit": None}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    if isinstance(v, datetime):
        return agent_telemetry._aware(v)
    try:
        return agent_telemetry._aware(datetime.fromisoformat(str(v)))
    except ValueError:
        return None


def _iso(d: Optional[datetime]) -> Optional[str]:
    return d.isoformat() if d else None


def _clean(text, names: Iterable[str] = ()) -> str:
    """Names, numbers and emails out (bot_coach.redact, as the coach and Claude answers do), shortened."""
    from src.services import bot_coach
    t = bot_coach.redact(str(text or ""), list(names))
    return t if len(t) <= SNIPPET else t[:SNIPPET - 1] + "…"


# --- The items -----------------------------------------------------------------------

def _raw_items(db: Session, data: dict) -> List[dict]:
    """Every decision, newest record first: in force, undone (kept whole, or rebuilt from the log), dismissed."""
    items: List[dict] = []
    for e in data.get("accepted", []):
        items.append({"entry": e, "status": "in_force"})
    for e in data.get("undone", []):
        items.append({"entry": e, "status": "undone"})

    log = data.get("log", [])
    kept = {(e["id"], e.get("undone_at")) for e in data.get("undone", [])}
    known: Dict[str, dict] = {}

    def details(pid: str) -> Optional[dict]:
        # An old decision kept no copy of what it was about: found again from the
        # corrections (60 days) or the coach's proposals, when still there.
        if not known:
            for p in data.get("coach", {}).get("pending", []):
                known.setdefault(p["id"], p)
            try:
                for p in learning_loop.proposals(db, include_decided=True):
                    known.setdefault(p["id"], p)
            except Exception:
                pass
            known.setdefault("", {})
        return known.get(pid)

    for i, e in enumerate(log):
        if e.get("what") != "undone" or (e.get("id"), e.get("at")) in kept:
            continue
        acc = next((a for a in log[i + 1:] if a.get("id") == e.get("id") and a.get("what") in ("accepted", "learned")),
                   None)
        base = dict(details(e["id"]) or {"id": e["id"], "lesson": e.get("lesson")})
        base.pop("weight", None)
        base.update({"accepted_by": acc.get("by") if acc else None, "accepted_at": acc.get("at") if acc else None,
                     "undone_by": e.get("by"), "undone_at": e.get("at"),
                     "details_missing": "kind" not in base})
        items.append({"entry": base, "status": "undone"})

    for pid, d in (data.get("dismissed") or {}).items():
        base = dict(d.get("item") or details(pid) or {"id": pid})
        base.pop("weight", None)
        if not base.get("lesson"):
            base["lesson"] = next((e.get("lesson") for e in log if e.get("id") == pid and e.get("lesson")), None)
        base.update({"dismissed_by": d.get("by"), "dismissed_at": d.get("at"), "details_missing": "kind" not in base})
        items.append({"entry": base, "status": "dismissed"})
    return items


def _agents_of(e: dict) -> List[str]:
    kind = KINDS.get(e.get("kind"), _UNKNOWN)
    agents = list(kind["agents"])
    src = (e.get("evidence") or {}).get("agent")
    # A lesson is given to both template agents; the one corrected comes first.
    if src in agents:
        agents.remove(src)
        agents.insert(0, src)
    return agents


def _event_at(e: dict, status: str) -> Optional[datetime]:
    return _dt(e.get("dismissed_at") if status == "dismissed" else e.get("accepted_at"))


# --- Sources ---------------------------------------------------------------------------

def _source_runs(db: Session, entries: List[dict]) -> Dict[str, List[AgentRun]]:
    """The corrected runs each item came from: its own, and for a rule, others the team corrected the same way."""
    ids = {(e.get("evidence") or {}).get("run_id") for e in entries} - {None}
    runs = {r.run_id: r for r in db.query(AgentRun).filter(AgentRun.run_id.in_(ids)).all()} if ids else {}
    out: Dict[str, List[AgentRun]] = {}
    rules = [e for e in entries if e.get("kind") == "rule_phrase" and e.get("phrase")]
    same: List[AgentRun] = []
    if rules:
        same = (db.query(AgentRun).filter(AgentRun.agent == "bot_reply_disposition", AgentRun.outcome == "edited")
                .order_by(AgentRun.created_at.desc()).limit(2000).all())
    for e in entries:
        rid = (e.get("evidence") or {}).get("run_id")
        found = [runs[rid]] if rid in runs else []
        if e.get("kind") == "rule_phrase" and e.get("phrase"):
            found += [r for r in same if r.run_id != rid and r.final_output == e.get("key")
                      and e["phrase"] in learning_loop._norm(r.prompt or "")][:4]
        out[e["id"]] = found
    return out


def _names(db: Session, runs: Iterable[AgentRun]) -> Dict[str, List[str]]:
    """The names to take out of each chat's text: what they call themselves on WhatsApp, and their lead's name."""
    from src.models.inbox import LeadJourney, WhatsAppConversation
    phones = {r.subject_id for r in runs if r.subject_type == "chat"}
    if not phones:
        return {}
    out: Dict[str, List[str]] = {p: [] for p in phones}
    for phone, name in db.query(WhatsAppConversation.phone, WhatsAppConversation.profile_name).filter(
            WhatsAppConversation.phone.in_(phones)).all():
        if name:
            out[phone].append(name)
    for phone, name in db.query(LeadJourney.phone, LeadJourney.name).filter(LeadJourney.phone.in_(phones)).all():
        if name:
            out[phone].append(name)
    return out


def _shown(agent: str, value: Optional[str]) -> Optional[str]:
    """A reply reading is a disposition key: shown by its label."""
    if value is None:
        return None
    return learning_loop.reading_label(value) if agent == "bot_reply_disposition" else value


def _source(r: AgentRun, names: List[str]) -> dict:
    return {"run_id": r.run_id, "agent": r.agent, "agent_label": _LABEL.get(r.agent, r.agent),
            "at": _iso(_dt(r.created_at)), "corrected_at": _iso(_dt(r.finalized_at)),
            "by": r.finalized_by, "edit_ratio": r.edit_ratio,
            "asked": _clean(r.prompt, names) if r.subject_type == "chat" and r.prompt else None,
            "wrote": _clean(_shown(r.agent, r.output), names),
            "changed_to": _clean(_shown(r.agent, r.final_output), names)}


# --- Impact ----------------------------------------------------------------------------

def _kpis(rows: List[tuple]) -> dict:
    """rows: (created_at, outcome, edit_ratio)."""
    n = len(rows)
    failed = sum(1 for _, o, _ in rows if o == "failed")
    decided = [o for _, o, _ in rows if o in ("accepted", "edited", "rejected")]
    judged = [e for _, o, e in rows if o in ("accepted", "edited") and e is not None]
    return {"runs": n,
            "acceptance_rate": round(decided.count("accepted") / len(decided), 4) if decided else None,
            "avg_edit_ratio": round(sum(judged) / len(judged), 4) if judged else None,
            "completion_rate": round((n - failed) / n, 4) if n else None}


def _verdict(before: Optional[float], after: Optional[float], lower_is_better: bool = False) -> Optional[dict]:
    if before is None or after is None:
        return None
    d = round(after - before, 4)
    better = d < -0.005 if lower_is_better else d > 0.005
    worse = d > 0.005 if lower_is_better else d < -0.005
    return {"change": d, "direction": "better" if better else "worse" if worse else "same"}


def impact(rows: List[tuple], at: datetime, end: datetime, window: int) -> dict:
    """The agent's KPIs in `window` days before `at` and after it (up to `end`: now, or when it was undone)."""
    w = timedelta(days=window)
    stop = min(at + w, end)
    before = [r for r in rows if at - w <= r[0] < at]
    after = [r for r in rows if at <= r[0] < stop]
    b, a = _kpis(before), _kpis(after)
    too_little = b["runs"] < MIN_RUNS or a["runs"] < MIN_RUNS
    return {"window_days": window, "after_days": max(0, round((stop - at).total_seconds() / 86400, 1)),
            "before": b, "after": a, "min_runs": MIN_RUNS, "too_little_data": too_little,
            "delta": None if too_little else {
                "acceptance_rate": _verdict(b["acceptance_rate"], a["acceptance_rate"]),
                "avg_edit_ratio": _verdict(b["avg_edit_ratio"], a["avg_edit_ratio"], lower_is_better=True),
                "completion_rate": _verdict(b["completion_rate"], a["completion_rate"])}}


# --- Use since -------------------------------------------------------------------------

def _in(at: datetime, start: datetime, end: datetime) -> bool:
    return start <= at < end


def _usage(db: Session, e: dict, start: Optional[datetime], end: datetime, runs: Dict[str, List[AgentRun]],
           counters: dict) -> Optional[dict]:
    kind = e.get("kind")
    unit = KINDS.get(kind, _UNKNOWN)["unit"]
    if not unit or start is None:
        return None
    if kind == "copy_lesson":
        lesson = (e.get("lesson") or "")[:agent_telemetry.CHUNK_CHARS]
        n = 0
        for r in runs.get("template", []):
            if _in(_dt(r.created_at), start, end) and any(
                    c.get("source") == "accepted_lesson" and (c.get("ref") == e["id"] or (not c.get("ref") and c.get("text") == lesson))
                    for c in (r.context or [])):
                n += 1
        return {"count": n, "unit": unit, "since": _iso(start), "method": "recorded",
                "note": "Drafts whose prompt carried this lesson (from each run's context)."}
    if kind == "rule_phrase":
        recorded = inferred = 0
        for r in runs.get("bot_reply_disposition", []):
            if not _in(_dt(r.created_at), start, end):
                continue
            ev = r.evaluation or {}
            if "learning" in ev:
                recorded += e["id"] in (ev.get("learning") or [])
            elif (r.output == e.get("key") and ev.get("confidence") == 0.95 and e.get("phrase")
                  and e["phrase"] in learning_loop._norm(r.prompt or "")):
                # Before runs recorded their rule: a reply with the rule's words, read as its disposition
                # with the confidence only an accepted rule gives.
                inferred += 1
        return {"count": recorded + inferred, "recorded": recorded, "inferred": inferred, "unit": unit,
                "since": _iso(start), "method": "recorded" if not inferred else "recorded+inferred",
                "note": "Replies the bot read by this rule." + (
                    f" {inferred} from before runs recorded their rule, matched by its words." if inferred else "")}
    if kind == "faq_link":
        from src.services import claude_answers
        q = e.get("question") or ""
        n = 0
        for r in runs.get("bot_faq", []):
            if (_in(_dt(r.created_at), start, end) and any(c.get("ref") == e.get("faq_id") for c in (r.context or []))
                    and claude_answers._share(r.prompt or "", q) >= 0.6):
                n += 1
        return {"count": n, "unit": unit, "since": _iso(start), "method": "estimated",
                "note": "FAQ answers given since to questions like the one taught (an estimate: "
                        "the bot does not record which taught question it matched)."}
    if kind == "nudge_variant":
        from src.models.inbox import WhatsAppMessage
        text = (e.get("text") or "").strip()[:80]
        if not text:
            return None
        like = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        n = (db.query(WhatsAppMessage).filter(WhatsAppMessage.direction == "OUT", WhatsAppMessage.sent_by == "bot",
                                              WhatsAppMessage.body.like(f"%{like}%", escape="\\"),
                                              WhatsAppMessage.created_at >= start,
                                              WhatsAppMessage.created_at < end).count())
        return {"count": n, "unit": unit, "since": _iso(start), "method": "from_messages",
                "note": "Reminders the bot sent in this version (from the messages)."}
    if kind in ("nudge_timing", "claude_answer"):
        since = _dt(counters.get("since")) or _dt(counters.get("_loop_since"))
        c = (counters.get("counts") or {}).get(e["id"]) or {}
        frm = max(start, since) if since else None
        return {"count": c.get("n", 0) if frm else None, "unit": unit, "since": _iso(frm or start),
                "last_at": c.get("last_at"), "method": "counting",
                "counting_since": _iso(since),
                "note": ("Reminders sent at this timing" if kind == "nudge_timing" else "Times the bot gave this answer")
                        + (f", counted since {since.date().isoformat()}." if since else
                           ": counting starts with the next decision in the learning loop.")}
    return None


# --- The timeline ----------------------------------------------------------------------

def build(db: Session, agent: Optional[str] = None, days: int = 365, window: int = 14,
          offset: int = 0, limit: int = 50) -> dict:
    data = learning_loop._load(db)
    now = _now()
    raw = _raw_items(db, data)
    horizon = now - timedelta(days=days)

    items = []
    for it in raw:
        e, status = it["entry"], it["status"]
        at = _event_at(e, status)
        if status != "in_force" and at is not None and at < horizon:
            continue
        items.append({"e": e, "status": status, "at": at, "agents": _agents_of(e)})

    counts = []
    for a in AGENTS:
        mine = [i for i in items if a["key"] in i["agents"]]
        counts.append({**a, "count": len(mine), "in_force": sum(i["status"] == "in_force" for i in mine),
                       "families": sorted({KINDS.get(i["e"].get("kind"), _UNKNOWN)["family"] for i in mine})})
    if agent:
        items = [i for i in items if agent in i["agents"]]
    items.sort(key=lambda i: i["at"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    total = len(items)
    page = items[offset:offset + limit]

    # Sources, impact and use, for this page only.
    entries = [i["e"] for i in page if i["e"].get("kind")]
    sources = _source_runs(db, entries)
    names = _names(db, [r for rs in sources.values() for r in rs])

    starts = [_dt(i["e"].get("accepted_at")) for i in page if i["status"] != "dismissed"]
    starts = [s for s in starts if s]
    first = min(starts) if starts else now
    need = {a for i in page if i["status"] != "dismissed" for a in i["agents"] if a in agent_telemetry.AGENTS}
    kpi_rows: Dict[str, List[tuple]] = {a: [] for a in need}
    if need:
        for a, at, outcome, ratio in (db.query(AgentRun.agent, AgentRun.created_at, AgentRun.outcome, AgentRun.edit_ratio)
                                      .filter(AgentRun.agent.in_(need),
                                              AgentRun.created_at >= first - timedelta(days=window)).all()):
            kpi_rows[a].append((_dt(at), outcome, ratio))
    kinds = {i["e"].get("kind") for i in page if i["status"] != "dismissed"}
    use_runs: Dict[str, List[AgentRun]] = {}
    # Only the columns the counts read: a template run's prompt alone can be many kilobytes.
    if "copy_lesson" in kinds:
        use_runs["template"] = (db.query(AgentRun).options(load_only(AgentRun.created_at, AgentRun.context))
                                .filter(AgentRun.agent.in_(agent_telemetry.TEMPLATE_AGENTS),
                                        AgentRun.created_at >= first).all())
    if "rule_phrase" in kinds:
        use_runs["bot_reply_disposition"] = (
            db.query(AgentRun).options(load_only(AgentRun.created_at, AgentRun.prompt, AgentRun.output, AgentRun.evaluation))
            .filter(AgentRun.agent == "bot_reply_disposition", AgentRun.created_at >= first).all())
    if "faq_link" in kinds:
        use_runs["bot_faq"] = (db.query(AgentRun).options(load_only(AgentRun.created_at, AgentRun.prompt, AgentRun.context))
                               .filter(AgentRun.agent == "bot_faq", AgentRun.created_at >= first).all())
    counters = {**learning_loop.usage_counts(db), "_loop_since": data.get("usage_counting_since")}

    out = []
    for i in page:
        e, status = i["e"], i["status"]
        kind = KINDS.get(e.get("kind"), _UNKNOWN)
        src = sources.get(e.get("id"), [])
        nm = [n for r in src for n in names.get(r.subject_id, [])]
        start = _dt(e.get("accepted_at")) if status != "dismissed" else None
        end = min(_dt(e.get("undone_at")) or now, now)
        ev = e.get("evidence") or {}
        coach = ev.get("agent") == "bot_coach"
        item = {
            "id": e.get("id"), "kind": e.get("kind") or "unknown", "family": kind["family"], "kind_label": kind["label"],
            "agent": i["agents"][0] if i["agents"] else None, "agents": i["agents"],
            "title": e.get("title"), "lesson": _clean(e.get("lesson"), nm) if e.get("lesson") else None,
            "status": status, "at": _iso(i["at"]),
            "change": {"before": _clean(e.get("before"), nm), "after": _clean(e.get("after"), nm)}
            if e.get("before") or e.get("after") else None,
            "accepted_by": e.get("accepted_by"), "accepted_at": e.get("accepted_at"),
            "undone_by": e.get("undone_by"), "undone_at": e.get("undone_at"),
            "dismissed_by": e.get("dismissed_by"), "dismissed_at": e.get("dismissed_at"),
            "gate": e.get("gate"),
            "gate_note": ("The golden set ran with this rule before it was accepted." if e.get("kind") == "rule_phrase"
                          else "No golden run needed: it does not change how the bot reads replies."),
            "proposed_by": ("Bot coach (Claude), from the chats" if coach else
                            (e.get("drafted_by") and f"{e['drafted_by']}, approved in the Inbox") or
                            ("A person's correction" if ev else None)),
            "sources": [_source(r, names.get(r.subject_id, [])) for r in src],
            "details_missing": bool(e.get("details_missing")),
            "impact": [], "usage": None,
        }
        if not src and ev.get("at"):
            item["sources_note"] = ("The bot coach read the last weeks' chats (names and numbers taken out) and proposed it."
                                    if coach else "The corrected run is no longer kept.")
        if e.get("kind") == "claude_answer":
            item["sources_note"] = "A question the bot could not answer; Claude drafted the answer and a person sent it."
        if status != "dismissed" and start:
            for a in i["agents"]:
                if a in kpi_rows:
                    item["impact"].append({"agent": a, "agent_label": _LABEL.get(a, a),
                                           **impact(kpi_rows[a], start, end, window)})
            item["usage"] = _usage(db, e, start, end, use_runs, counters)
            if not item["impact"]:
                item["impact_note"] = ("Reminders and learned answers are not scored by agent telemetry yet: "
                                       "their use is counted instead.")
        out.append(item)

    return {"agents": counts, "agent": agent, "days": days, "window": window, "min_runs": MIN_RUNS,
            "total": total, "offset": offset, "limit": limit, "items": out,
            "in_force": sum(1 for i in raw if i["status"] == "in_force"),
            "log_total": len(data.get("log", []))}
