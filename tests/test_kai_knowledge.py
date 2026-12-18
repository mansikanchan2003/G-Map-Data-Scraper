"""
Kiosk KAI's pack on DISHA (knowledge/autogmap-lead-flow.md) must not drift from
the code: every file it cites exists with that many lines, every function or
class it names is defined in that file, and its stage list is lead_journeys'.
And each deploy's note to Kiosk KAI (src/services/kai_notify.py) says what changed.
"""
import re
from pathlib import Path

from src.models.inbox import LeadJourney
from src.services import kai_notify

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "knowledge" / "autogmap-lead-flow.md"
# path:line, optionally followed by a `symbol` it names.
CITE = re.compile(r"((?:src|scripts|tests)/[\w/.]+\.py|LEAD_JOURNEY\.md):(\d+)(?:\s+`(\w+)`)?")


def test_every_citation_points_at_code_that_is_there():
    text = PACK.read_text(encoding="utf-8")
    cites = CITE.findall(text)
    assert len(cites) >= 8
    for path, line, symbol in cites:
        f = ROOT / path
        assert f.is_file(), f"{path} is gone: update knowledge/autogmap-lead-flow.md"
        lines = f.read_text(encoding="utf-8").splitlines()
        assert int(line) <= len(lines), f"{path}:{line} is past the end of the file"
        if symbol and symbol not in ("FALLBACK_URL",):
            assert re.search(rf"^\s*(def|class|async def) {symbol}\b", "\n".join(lines), re.M), \
                f"{symbol} is no longer defined in {path}"
        if symbol:
            near = "\n".join(lines[max(0, int(line) - 3):int(line) + 2])
            assert symbol in near, f"{path}:{line} no longer points at {symbol}: fix the line number"


def test_the_stage_list_is_the_lead_journeys_table():
    stages = [c.name[:-3] for c in LeadJourney.__table__.columns
              if c.name.endswith("_at") and c.name not in ("last_activity_at", "updated_at")]
    text = PACK.read_text(encoding="utf-8")
    assert ", ".join(stages) in text, f"knowledge/autogmap-lead-flow.md must list the stages {stages}"


def test_the_deploy_note_names_commits_and_the_files_kai_cares_about():
    note = kai_notify.message(
        "FROM 13fd2cc0000\nTO 600795f1111\n"
        "C 600795f Qualified leads: call 9876543210 back\n"
        "F knowledge/autogmap-lead-flow.md\nF src/models/inbox.py\nF frontend/src/App.tsx\n")
    question, changed = note
    assert "13fd2cc -> 600795f" in question
    assert "knowledge/autogmap-lead-flow.md, src/models/inbox.py" in changed
    assert "frontend/src/App.tsx" not in changed
    assert "re-read knowledge/" in changed
    assert "9876543210" not in changed and "<num>" in changed
    assert len(question) <= 1000 and len(changed) <= 1000


def test_nothing_deployed_sends_nothing():
    assert kai_notify.message("FROM abc\nTO abc\n") is None


def test_a_long_deploy_note_is_cut_to_kais_limit():
    text = "FROM a\nTO b\n" + "".join(f"C {i:07d} {'x' * 80}\n" for i in range(40))
    _, changed = kai_notify.message(text)
    assert len(changed) <= 1000


def test_without_the_app_key_the_deploy_is_not_held_up(monkeypatch, capsys):
    monkeypatch.delenv("KIOSK_KAI_APP_KEY", raising=False)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("FROM a\nTO b\nC b one\n"))
    assert kai_notify.main() == 0
    assert "not set" in capsys.readouterr().out
