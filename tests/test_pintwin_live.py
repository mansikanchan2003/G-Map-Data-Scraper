"""
The same checks against the real pinTwin server (PINTWIN_BASE_URL, the guide's dev
server by default). Skipped unless PINTWIN_LIVE=1: each run registers two fresh
test numbers (9000000xxx) and so uses two booklets from the server's stock.

    PINTWIN_LIVE=1 python -m pytest tests/test_pintwin_live.py -v

The OTP is read from pinTwin's own reply, as the guide does on its test server
(no phone here). Nothing secret is printed: a failing assert shows step names and
type numbers only.
"""
import os
import random

import pytest
import requests

from src.services import pintwin_client as pt

pytestmark = pytest.mark.skipif(os.environ.get("PINTWIN_LIVE") != "1", reason="talks to the real pinTwin server")

from tests.test_pintwin_signin import (  # noqa: E402  (the routes' fixture, minus the fake)
    PASSWORD, TestingSessionLocal, sign_in, stored, type_through,
)


def fresh_number() -> str:
    return f"9000000{random.randint(100, 999)}"


def peek_otp(number: str) -> str:
    """Call 1 again: pinTwin answers a pending OTP with the same one (guide 3). Test numbers only."""
    r = requests.post(pt.base_url() + "/customers/verification", timeout=15,
                      headers={"Accept": "application/json"},
                      data={"org_id": "1", "id": f"mobile_number:{number}", "customer_id": number,
                            "is_server_initiated": "true"})
    return str(r.json()["data"]["otp"])


def test_the_guides_flow_with_the_client():
    n = fresh_number()
    while pt.has_booklet(n):
        n = fresh_number()
    assert pt.send_otp(n)
    otp = peek_otp(n)
    assert pt.verify_otp(n, "0000" if otp != "0000" else "1111") == "wrong"
    assert pt.verify_otp(n, otp) == "ok"
    assert pt.assign_new_booklet(n)
    k1, id1 = pt.next_key(n)
    k2, id2 = pt.next_key(n)
    assert (id1, id2) == (1, 2), "keys 1 and 2 of the new booklet"
    # The guide says type 19; the dev server answers "Failed! Exception" (type 2, status 1).
    # DISHA never sends a mismatch (it checks first); what matters is that the right one still sets.
    assert pt.set_pin(n, pt.encode("4821", k1), pt.encode("7305", k2)) in ("mismatch", "error")
    assert pt.set_pin(n, pt.encode("4821", k1), pt.encode("4821", k2)) == "set"
    assert pt.has_booklet(n)
    _, id3 = pt.next_key(n)
    assert id3 == 3, "the one-time key after set-up"


@pytest.fixture
def client(monkeypatch, tmp_path):
    # The routes' fixture from the offline suite, with pinTwin real.
    import uuid
    from fastapi.testclient import TestClient
    from src.database import get_db
    from src.main import app
    from src.models import User
    from src.services import auth_service as auth
    from src.services import pintwin_signin as signin

    def override_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("src.database.SessionLocal", TestingSessionLocal)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-secret-long-enough-for-hs256")
    monkeypatch.setenv("PINTWIN_ENABLED", "1")
    # Plain http, as the test client is: an https PUBLIC_BASE_URL left by another suite
    # would make the cookies Secure, and they would never come back.
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    monkeypatch.setenv("PINTWIN_PIN_SECRET", "p" * 40)
    auth._failed.clear()
    signin._challenges.clear()
    db = TestingSessionLocal()
    db.add(User(user_id=uuid.uuid4().hex, email="person@eko.co.in", password_hash=auth.hash_password(PASSWORD),
                role="operator", status="APPROVED"))
    db.commit()
    db.close()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.pop(get_db, None)
    db = TestingSessionLocal()
    db.query(User).delete()
    db.commit()
    db.close()


def test_disha_sign_in_end_to_end(client):
    n = fresh_number()
    while pt.has_booklet(n):
        n = fresh_number()
    # First sign-in: set-up through DISHA's routes, every pinTwin call made by the server.
    assert sign_in(client)["two_step"] == "setup"
    assert client.get("/api/v1/auth/me").status_code == 401
    r = client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": n})
    assert r.status_code == 200, r.json()
    r = client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": peek_otp(n)})
    assert r.status_code == 200 and r.json()["step"] == "pin1", r.json()
    s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)}).json()["step"] == "pin2"
    s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)})
    assert r.status_code == 200 and r.json()["email"] == "person@eko.co.in"
    assert client.get("/api/v1/auth/me").status_code == 200
    assert stored().pintwin_mobile == n

    # Next sign-in: one-time key, a wrong PIN, then the right one.
    client.post("/api/v1/auth/logout")
    assert sign_in(client)["two_step"] == "verify"
    strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip, "7305")})
    assert r.status_code == 401
    strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip)})
    assert r.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200


def test_disha_set_up_without_sms(client, monkeypatch):
    """PINTWIN_SKIP_SMS against the real server: the number verified from pinTwin's own reply."""
    monkeypatch.setenv("PINTWIN_SKIP_SMS", "1")
    n = fresh_number()
    while pt.has_booklet(n):
        n = fresh_number()
    assert sign_in(client)["two_step"] == "setup"
    r = client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": n})
    assert r.status_code == 200 and r.json()["step"] == "pin1", r.json()
    s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
    s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
    assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)}).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200
