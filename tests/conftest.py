"""
Shared test setup.

Every API route now sits behind a session. The suites that existed before
that are about their own endpoints, not about the gate, so they are given a
signed-in caller rather than being rewritten to log in — one place to change
if the gate ever changes again.

`tests/test_auth.py` opts out: it is the suite that exercises the real thing,
and a bypass would make it pass no matter what.
"""
import json
import os
import uuid

import pytest

# People's settings live in .env, not the code (26 Nov 2026): the tests use made-up
# addresses. Set before any app module is imported, since some read them at import.
os.environ.setdefault("BOOTSTRAP_ADMIN_EMAIL", "admin.test@eko.co.in")
os.environ.setdefault("NOTIFY_ALSO", "team.member@eko.co.in")
os.environ.setdefault("DC_VISIT_NOTIFY", "dc.lead@eko.co.in")
os.environ.setdefault("EMAIL_LANGUAGES", "dc.lead@eko.co.in:hi,team.member@eko.co.in:hinglish")
os.environ.setdefault("USER_UI_PREFS", json.dumps({
    "team.member@eko.co.in": {"home_tab": "applications", "simple_view": True},
    "dc.lead@eko.co.in": {"home_tab": "dc-data", "simple_view": True},
}))

from src.models import User


@pytest.fixture(autouse=True)
def signed_in_by_default(request, monkeypatch):
    """
    Answers the middleware's session lookup with an admin.

    Patching the lookup rather than disabling the middleware keeps the real
    code path in play: routes are still resolved through it, so a route that
    forgets its dependencies still fails here the way it would in production.
    """
    if request.node.fspath.basename in ("test_auth.py", "test_pintwin_signin.py", "test_pintwin_live.py"):
        yield
        return

    admin = User(
        user_id=uuid.uuid4().hex,
        email="test-admin@eko.co.in",
        full_name="Test Admin",
        password_hash="!",
        role="admin",
        status="APPROVED",
    )

    import src.services.auth_service as auth_service
    monkeypatch.setattr(auth_service, "user_from_token", lambda db, token: admin)

    # No cookie is set: several suites build their TestClient at import time,
    # before any fixture runs, so anything done to the client here would come
    # too late. The lookup is consulted for every request regardless, which is
    # what makes patching it sufficient.
    yield


@pytest.fixture(autouse=True)
def no_call_transcription(monkeypatch):
    """Call recordings are not written out with Whisper in tests (call_recordings.transcribe_in_background)."""
    monkeypatch.setenv("TRANSCRIBE_CALLS", "0")


@pytest.fixture(autouse=True)
def no_gemini_api(monkeypatch):
    """Tests never reach Google's Gemini API with a real key (gemini_client); a test sets its own."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DOCUMENTS_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODELS", raising=False)


@pytest.fixture(autouse=True)
def no_insights_cache(monkeypatch):
    """Every Campaign Insights request works its parts out afresh in tests (insights_cache)."""
    monkeypatch.setenv("INSIGHTS_CACHE_SECONDS", "0")
