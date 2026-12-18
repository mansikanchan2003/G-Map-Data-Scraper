"""
Tell Kiosk KAI what a deploy changed in DISHA (the user, 18 Dec 2026).

Kiosk KAI copies this repository's code every night, but its own knowledge
of DISHA (how leads flow, what a table means) is written by people. So the
last step of scripts/deploy.sh sends Kiosk KAI one note per deploy: the
commits it shipped and the files that most likely change its answers (the
knowledge/ pack, models, migrations, the lead journey). The note goes to
core.report_gap, Kiosk KAI's only way in for a client; it reaches the Kiosk
KAI team, who refresh their context from it.

It signs in with the app's own key (KIOSK_KAI_APP_KEY, src/services/kiosk_kai.py),
never a person's. Without the key it does nothing. It never fails a deploy.

    printf 'FROM <sha>\nTO <sha>\nC <sha> <subject>\nF <path>\n' | python -m src.services.kai_notify
"""
import re
import sys
from typing import List, Optional, Tuple

from src.services import kiosk_kai

SKILL = "autogmap-deploy-notice"
LIMIT = 1000  # core.report_gap takes 1 to 1,000 characters a field
# Files whose change most likely makes Kiosk KAI's picture of DISHA out of date.
WATCH = ("knowledge/", "src/models/", "alembic/versions/", "LEAD_JOURNEY.md",
         "src/services/lead_journey", "src/services/acquisition_handover.py",
         "src/services/qualified_leads.py", "src/services/onboarding_bot.py", "src/routers/tracking.py")
_DIGITS = re.compile(r"\d{10,}")


def parse(text: str) -> Tuple[str, str, List[str], List[str]]:
    before = after = ""
    commits, files = [], []
    for line in text.splitlines():
        tag, _, rest = line.partition(" ")
        rest = rest.strip()
        if tag == "FROM":
            before = rest[:7]
        elif tag == "TO":
            after = rest[:7]
        elif tag == "C" and rest:
            commits.append(rest)
        elif tag == "F" and rest:
            files.append(rest)
    return before, after, commits, files


def message(text: str) -> Optional[Tuple[str, str]]:
    """(question, what changed) for core.report_gap, or None when nothing was deployed."""
    before, after, commits, files = parse(text)
    if not after or not (commits or files):
        return None
    question = (f"DISHA (AUTOGMAP) deployed {before or '?'} -> {after} at /home/mansi/AUTOGMAP. "
                "Is Kiosk KAI's AUTOGMAP context (knowledge/autogmap-lead-flow.md, the code snapshot, "
                "the autogmap connector) still right?")
    watched = [f for f in files if f.startswith(WATCH)]
    lines = [f"{len(commits)} commit(s), {len(files)} file(s) changed."]
    if watched:
        lines.append("Files that may change Kiosk KAI's answers: " + ", ".join(watched[:15])
                     + (f" and {len(watched) - 15} more" if len(watched) > 15 else "") + ".")
    if any(f.startswith("knowledge/") for f in watched):
        lines.append("The knowledge pack changed: please re-read knowledge/ from the snapshot.")
    lines.append("Commits: " + " | ".join(commits))
    body = _DIGITS.sub("<num>", " ".join(lines))
    if len(body) > LIMIT:
        body = body[:LIMIT - 1] + "…"
    return question[:LIMIT], body


def main() -> int:
    note = message(sys.stdin.read())
    if not note:
        print("Kiosk KAI: nothing deployed, nothing to tell.")
        return 0
    if not kiosk_kai.configured():
        print("Kiosk KAI: KIOSK_KAI_APP_KEY is not set, so it was not told about this deploy.")
        return 0
    question, changed = note
    try:
        body = kiosk_kai._call("core.report_gap", {"question": question, "what_was_missing": changed},
                               skill=SKILL)
    except Exception as e:
        print(f"Kiosk KAI was not told about this deploy: {type(e).__name__}: {str(e)[:200]}")
        return 0
    gap = ((body or {}).get("data") or {}).get("gap_id")
    print(f"Kiosk KAI told about this deploy (gap {gap or '?'}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
