"""The chat bridge (scripts/run_chat_bridge.sh) is a host loop that cron starts once a minute (a lock
lets one run). On 25 Dec 2026 it was still running the 23 Dec version of itself: deploys replaced
the file, but a running loop keeps the code it started with, so none of the bridge's fixes ever ran
and every question for Claude failed. A plain kill was no sure way out either: the trap only emptied
the loop's folder and the loop ran on without it, dying later on an error or, killed during its
pause, looping for good while holding the lock. These run the real script with stand-ins for docker,
flock and claude."""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_chat_bridge.sh"
SH = shutil.which("sh")
pytestmark = pytest.mark.skipif(not SH or not shutil.which("md5sum"), reason="needs a POSIX sh and md5sum")

STUBS = {
    # The app answers "nothing to ask" after a moment, as `pending --wait` does.
    "docker": "#!/bin/sh\nsleep 0.2\necho '[]'\n",
    "flock": "#!/bin/sh\nexit 0\n",
    "claude": "#!/bin/sh\ncase \"$1\" in\n  --version) echo '0.0.0 (stand-in)';;\n"
              "  --help) echo '  --tools --strict-mcp-config --disable-slash-commands"
              " --no-session-persistence --system-prompt';;\nesac\n",
}


def _posix(p: Path) -> str:
    """A path as sh sees it (Git Bash on Windows wants /c/..., and a PATH entry may not hold 'C:')."""
    s = str(p)
    if os.name == "nt" and len(s) > 1 and s[1] == ":":
        return "/" + s[0].lower() + s[2:].replace("\\", "/")
    return s


def _wait_for(check, timeout=30.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


@pytest.fixture
def bridge(tmp_path):
    home = tmp_path / "home"
    stubs = home / ".local" / "bin"
    stubs.mkdir(parents=True)
    for name, body in STUBS.items():
        (stubs / name).write_text(body, newline="\n")
        (stubs / name).chmod(0o755)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    script = tmp_path / "run_chat_bridge.sh"
    shutil.copyfile(SCRIPT, script)
    user = subprocess.run([SH, "-c", "id -un"], capture_output=True, text=True).stdout.strip()
    env = {**os.environ, "HOME": _posix(home), "TMPDIR": _posix(tmp), "ASK_USER": user,
           "CHAT_BRIDGE_POLL": "0.2"}
    log_path = tmp_path / "bridge.log"
    log = open(log_path, "w")
    proc = subprocess.Popen([SH, _posix(script)], stdout=log, stderr=subprocess.STDOUT, env=env)
    run = {"proc": proc, "script": script, "tmp": tmp, "log": lambda: log_path.read_text(errors="replace")}
    try:
        assert _wait_for(lambda: "chat bridge started" in run["log"]() or proc.poll() is not None), run["log"]()
        assert proc.poll() is None, run["log"]()
        yield run
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
        log.close()


def _work_dirs(tmp: Path) -> list:
    return [p.name for p in tmp.iterdir() if p.is_dir()]


def test_the_bridge_keeps_running_until_a_deploy_changes_its_file_then_stops(bridge):
    proc = bridge["proc"]
    time.sleep(2)   # several rounds of asking the app, with the file unchanged
    assert proc.poll() is None, bridge["log"]()
    assert "stopping" not in bridge["log"]()

    with open(bridge["script"], "a", newline="\n") as f:   # what a deploy does to it
        f.write("\n# a deploy changed this file\n")

    assert _wait_for(lambda: proc.poll() is not None), "the old loop kept running after the deploy"
    assert proc.returncode == 0
    assert "chat bridge stopping: a deploy changed this script" in bridge["log"]()
    assert _work_dirs(bridge["tmp"]) == []   # its folder went with it; cron starts the new version


@pytest.mark.skipif(sys.platform == "win32", reason="signals need a POSIX system")
def test_a_plain_kill_stops_the_bridge_and_clears_its_folder(bridge):
    proc = bridge["proc"]
    assert _work_dirs(bridge["tmp"]) != []
    proc.send_signal(signal.SIGTERM)
    assert _wait_for(lambda: proc.poll() is not None, 15), "a kill left the loop running and holding the lock"
    assert proc.returncode == 143
    assert _work_dirs(bridge["tmp"]) == []
