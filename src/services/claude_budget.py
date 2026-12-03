"""
DISHA's share of Mansi's Claude CLI plan (2 Dec 2026).

Her plan's usage limit is shared: her own coding, DISHA, and soon NADIA all run on the same
Claude login, and the limit resets on a rolling 5-hour window. So DISHA keeps to a budget of
its own, in calls and in tokens (3 Dec 2026), whichever runs out first:
at most MAX_PER_5H calls and MAX_TOKENS_PER_5H tokens in any 5 hours, and MAX_PER_DAY calls and
MAX_TOKENS_PER_DAY tokens in a day (an IST day, midnight to midnight). All four from .env:
CLAUDE_CLI_MAX_PER_5H, CLAUDE_CLI_MAX_PER_DAY, CLAUDE_CLI_MAX_TOKENS_PER_5H,
CLAUDE_CLI_MAX_TOKENS_PER_DAY. A question that does not fit waits for the next run, or stays
with the team as before. The scripts ask Sonnet.

Every call is logged here (app_settings "claude_cli_calls", the last 48 hours) with what it
was for and the tokens Claude reported, so `python -m src.services.claude_budget` shows what
DISHA really used.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

KEY = "claude_cli_calls"
KEEP = timedelta(hours=48)
WINDOW = timedelta(hours=5)


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


MAX_PER_5H = _int_env("CLAUDE_CLI_MAX_PER_5H", 15)
MAX_PER_DAY = _int_env("CLAUDE_CLI_MAX_PER_DAY", 40)
# Tokens Claude read and wrote (cached reads included). The bot coach's daily brief is the
# biggest single call (about 50,000); a question is a few thousand.
MAX_TOKENS_PER_5H = _int_env("CLAUDE_CLI_MAX_TOKENS_PER_5H", 120_000)
MAX_TOKENS_PER_DAY = _int_env("CLAUDE_CLI_MAX_TOKENS_PER_DAY", 250_000)
IST = timezone(timedelta(hours=5, minutes=30))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(db) -> list:
    from src.models import AppSetting
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    try:
        calls = json.loads(row.value) if row and row.value else []
    except ValueError:
        calls = []
    cut = _now() - KEEP
    return [c for c in calls if _at(c) and _at(c) >= cut]


def _at(c: dict) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(c.get("at") or "")
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _usage(claude_output: str) -> dict:
    """The tokens and cost in `claude -p --output-format json`'s answer, where it gives them."""
    try:
        data = json.loads(claude_output)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    u = data.get("usage") or {}
    out = {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                           "cache_creation_input_tokens") if u.get(k)}
    if data.get("total_cost_usd") is not None:
        out["cost_usd"] = round(float(data["total_cost_usd"]), 4)
    if data.get("duration_ms") is not None:
        out["seconds"] = round(float(data["duration_ms"]) / 1000, 1)
    return out


def record(db, kind: str, claude_output: str = "") -> None:
    """One call made (an answer to a question, the bot coach), with what Claude said it used."""
    from src.models import AppSetting
    calls = _load(db)
    calls.append({"at": _now().isoformat(), "kind": kind, **_usage(claude_output)})
    row = db.query(AppSetting).filter(AppSetting.key == KEY).first()
    if row is None:
        row = AppSetting(key=KEY)
        db.add(row)
    row.value = json.dumps(calls)
    db.commit()


def _tokens(c: dict) -> int:
    return (c.get("input_tokens", 0) + c.get("cache_read_input_tokens", 0)
            + c.get("cache_creation_input_tokens", 0) + c.get("output_tokens", 0))


def _today(c: dict, now: datetime) -> bool:
    return _at(c).astimezone(IST).date() == now.astimezone(IST).date()


def room(db, now: Optional[datetime] = None) -> int:
    """How many more calls DISHA may make now: within the 5-hour and the day's budget, in calls
    and in tokens. Out of tokens is no room at all, however few calls were made."""
    now = now or _now()
    calls = _load(db)
    window = [c for c in calls if _at(c) > now - WINDOW]
    today = [c for c in calls if _today(c, now)]
    if sum(_tokens(c) for c in window) >= MAX_TOKENS_PER_5H or sum(_tokens(c) for c in today) >= MAX_TOKENS_PER_DAY:
        return 0
    return max(0, min(MAX_PER_5H - len(window), MAX_PER_DAY - len(today)))


def can_call(db, now: Optional[datetime] = None) -> bool:
    """Whether one more call fits now (the bot coach asks before its daily run)."""
    return room(db, now) > 0


def summary(db) -> dict:
    """What DISHA used: calls and tokens in the last 5 hours and today, and what is left."""
    now = _now()
    calls = _load(db)

    def total(cs):
        return {"calls": len(cs), "tokens": sum(_tokens(c) for c in cs),
                "input_tokens": sum(c.get("input_tokens", 0) + c.get("cache_read_input_tokens", 0)
                                    + c.get("cache_creation_input_tokens", 0) for c in cs),
                "output_tokens": sum(c.get("output_tokens", 0) for c in cs),
                "by_kind": {k: sum(1 for c in cs if c.get("kind") == k) for k in sorted({c.get("kind") for c in cs})}}

    return {"limits": {"per_5h": MAX_PER_5H, "per_day": MAX_PER_DAY,
                       "tokens_per_5h": MAX_TOKENS_PER_5H, "tokens_per_day": MAX_TOKENS_PER_DAY},
            "last_5h": total([c for c in calls if _at(c) > now - WINDOW]),
            "today_ist": total([c for c in calls if _today(c, now)]),
            "room_now": room(db, now)}


def main() -> int:
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        sys.stdout.write(json.dumps(summary(db), indent=2) + "\n")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
