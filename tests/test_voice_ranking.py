"""DISHA's voice (2 Jan 2027): Indian English over British, real Hindi voices only (never Gujarati), HDFC and SBI
said as letters. The ranking lives in frontend/src/components/avatar/voices.ts; tests/js/voice_ranking_check.cjs
checks it with Node and the frontend's own TypeScript."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tests" / "js" / "voice_ranking_check.cjs"


@pytest.mark.skipif(shutil.which("node") is None or not (ROOT / "frontend" / "node_modules" / "typescript").exists(),
                    reason="needs Node and the frontend's node_modules")
def test_voice_ranking_and_spoken_brand_names():
    out = subprocess.run(["node", str(CHECK)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert "voice ranking ok" in out.stdout
