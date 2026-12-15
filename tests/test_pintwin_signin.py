"""
pinTwin as the second sign-in step, through the real routes, against a fake pinTwin
that answers the way the integration guide says the legacy server does: HTTP 200 on
failure, the OTP inside the verification reply, keys 1 and 2 for setpin, and the key
fault right after an assign.

What must never happen is checked as carefully as what must: no session before the
PIN, no OTP / key id / id_token in anything the browser gets, no PIN, OTP or key
in the log, and no PIN stored.
"""
import json
import logging
import random
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.database import Base, get_db
from src.main import app
from src.models import User
from src.services import auth_service as auth
from src.services import pintwin_client as pt
from src.services import pintwin_signin as signin

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

PASSWORD = "correct-horse-7"
MOBILE = "9000000001"
PIN = "4821"


# --------------------------------------------------------------------------
# A fake pinTwin legacy server
# --------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakePinTwin:
    def __init__(self):
        self.otp = {}            # number -> pending OTP
        self.verified = set()
        self.booklets = {}       # number -> {"keys": [...], "next": 0, "pin": None}
        self.calls = []
        self.key_fault = False   # the guide's fault: a key call straight after an assign repeats key_id 1
        self.fault_cured_by_settle = True
        self._just_assigned = None

    def _new_key(self):
        digits = list("0123456789")
        random.shuffle(digits)
        return "".join(digits)

    def form(self, method, url, data=None, headers=None, timeout=None):
        path = url.split("/pintwin/v1", 1)[1]
        assert data["org_id"] == "1"
        self.calls.append(path)
        just_assigned, self._just_assigned = self._just_assigned, None
        if path.endswith("0000000000/keys") and not self.fault_cured_by_settle:
            self._just_assigned = just_assigned
        if path == "/customers/verification":
            n = data["customer_id"]
            if data.get("id") != f"mobile_number:{n}":
                return FakeResponse({"response_type_id": 2, "response_status_id": 1, "message": "Failed! Exception", "status": 1})
            self.otp.setdefault(n, f"{random.randint(0, 9999):04d}")
            return FakeResponse({"response_status_id": 0, "response_type_id": 1, "status": 0,
                                 "data": {"otp": self.otp[n], "id_type": "mobile_number", "id": n}})
        m = re.match(r"/customers/verification/otp:(\d+)$", path)
        if m:
            n = data["customer_id"]
            if n not in self.otp:
                return FakeResponse({"response_type_id": 12, "response_status_id": 1, "status": 12})
            if m.group(1) != self.otp[n]:
                return FakeResponse({"response_type_id": 13, "response_status_id": 1, "status": 13})
            del self.otp[n]
            self.verified.add(n)
            return FakeResponse({"response_type_id": 11, "response_status_id": 0, "status": 0,
                                 "data": {"id_token": "eyJ.secret.token", "state": "2"}})
        m = re.match(r"/customers/mobile_number:(\d+)/keys$", path)
        if m:
            n = m.group(1)
            b = self.booklets.get(n)
            if not b or data.get("customer_token") != n:
                return FakeResponse({"response_type_id": 10, "response_status_id": 1, "status": 10})
            if self.key_fault and just_assigned == n:
                self.key_fault = False
                # stale read: a key_id 1 that does not count, so the next call is key_id 1 again
                return FakeResponse({"response_type_id": 2, "response_status_id": 0, "status": 0,
                                     "data": {"key_id": 1, "pintwin_key": self._new_key(), "customer_id": n}})
            b["next"] += 1
            while len(b["keys"]) < b["next"]:
                b["keys"].append(self._new_key())
            return FakeResponse({"response_type_id": 2, "response_status_id": 0, "status": 0,
                                 "data": {"key_id": b["next"], "pintwin_key": b["keys"][b["next"] - 1],
                                          "customer_id": n}})
        if path == "/customers/setpin":
            n = data["customer_id"]
            b = self.booklets[n]
            first = pt.decode(data["pin1"], b["keys"][0])
            if first != pt.decode(data["pin2"], b["keys"][1]):
                return FakeResponse({"response_type_id": 19, "response_status_id": 1, "status": 19})
            b["pin"] = first
            return FakeResponse({"response_type_id": 18, "response_status_id": 0, "status": 0, "data": {}})
        raise AssertionError(path)

    def json_post(self, url, json=None, timeout=None, headers=None):
        self.calls.append(f"assign:{json['assignNewBooklet']}")
        n = json["cellNumber"]
        if json["assignNewBooklet"] == 0:
            if n in self.booklets:
                return FakeResponse({"description": "Booklet Assigned", "status": "1", "bookNumber": "7001"})
            return FakeResponse({"description": "Failed to get booklet", "status": "0", "uid": "0"})
        self.booklets[n] = {"keys": [], "next": 0, "pin": None}
        self._just_assigned = n
        return FakeResponse({"description": "Registered", "status": "1", "bookNumber": "7002"})


@pytest.fixture
def fake(monkeypatch):
    f = FakePinTwin()
    monkeypatch.setattr(pt.requests, "request", f.form)
    monkeypatch.setattr(pt.requests, "post", f.json_post)
    return f


@pytest.fixture
def client(monkeypatch, tmp_path, fake):
    app.dependency_overrides[get_db] = lambda: (yield TestingSessionLocal()) or None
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
    monkeypatch.setattr(signin, "OTP_RESEND_GAP", 0)
    auth._failed.clear()
    signin._challenges.clear()
    db = TestingSessionLocal()
    db.add(User(user_id=uuid.uuid4().hex, email="person@eko.co.in", password_hash=auth.hash_password(PASSWORD),
                role="operator", status="APPROVED"))
    db.add(User(user_id=uuid.uuid4().hex, email="admin@eko.co.in", password_hash=auth.hash_password(PASSWORD),
                role="admin", status="APPROVED"))
    db.commit()
    db.close()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.pop(get_db, None)
    db = TestingSessionLocal()
    db.query(User).delete()
    db.commit()
    db.close()


def sign_in(c, email="person@eko.co.in"):
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()


def type_through(strip, pin=PIN):
    """What the person does: for each PIN digit, the number under that position on the strip."""
    return pt.encode(pin, strip)


def set_up(c, fake, pin=PIN, mobile=MOBILE):
    assert sign_in(c)["two_step"] == "setup"
    r = c.post("/api/v1/auth/pintwin/send-otp", json={"mobile": mobile})
    assert r.status_code == 200, r.text
    r = c.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[mobile]})
    assert r.json()["step"] == "pin1", r.text
    strip1 = c.post("/api/v1/auth/pintwin/key").json()["strip"]
    assert c.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip1, pin)}).json()["step"] == "pin2"
    strip2 = c.post("/api/v1/auth/pintwin/key").json()["strip"]
    return c.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip2, pin)})


def stored(email="person@eko.co.in"):
    db = TestingSessionLocal()
    u = db.query(User).filter(User.email == email).first()
    db.close()
    return u


# --------------------------------------------------------------------------
# The client: the guide's own numbers
# --------------------------------------------------------------------------

class TestClientRules:
    def test_encode_matches_the_guide(self):
        assert pt.encode("4821", "1864930725") == "9268"
        assert pt.encode("4821", "8769204531") == "2367"
        assert pt.decode("9268", "1864930725") == "4821"

    def test_status_1_is_a_failure_even_with_the_expected_type(self):
        assert not pt.Reply(2, True, {}).ok(2)          # "Failed! Exception" reuses type 2
        assert pt.Reply(2, False, {}).ok(2)
        assert not pt.Reply(13, True, {}).ok(11)

    def test_send_otp_never_hands_the_otp_on(self, fake):
        assert pt.send_otp(MOBILE) is True             # a yes or no, not pinTwin's body

    def test_mobile_must_be_ten_digits(self):
        assert pt.valid_mobile("9000000001")
        assert not pt.valid_mobile("+919000000001")
        assert not pt.valid_mobile("900000001")

    @pytest.mark.parametrize("pin", ["1111", "1234", "4321", "0123", "1212", "1990", "2005"])
    def test_weak_pins(self, pin):
        assert signin.weak_pin(pin)

    @pytest.mark.parametrize("pin", ["4821", "7305", "0429"])
    def test_ordinary_pins(self, pin):
        assert not signin.weak_pin(pin)


# --------------------------------------------------------------------------
# Off by default
# --------------------------------------------------------------------------

def test_off_signs_in_with_the_password_alone(client, monkeypatch, fake):
    monkeypatch.setenv("PINTWIN_ENABLED", "0")
    body = sign_in(client)
    assert body["email"] == "person@eko.co.in"
    assert client.get("/api/v1/auth/me").status_code == 200
    assert fake.calls == []
    assert client.post("/api/v1/auth/pintwin/key").status_code == 404


# --------------------------------------------------------------------------
# First sign-in: set-up
# --------------------------------------------------------------------------

class TestSetUp:
    def test_password_alone_gives_no_session(self, client):
        body = sign_in(client)
        assert body == {"two_step": "setup", "step": "mobile", "mobile_hint": None}
        assert auth.COOKIE_NAME not in client.cookies
        assert client.get("/api/v1/auth/me").status_code == 401

    def test_the_second_step_cookie_is_not_a_session(self, client):
        sign_in(client)
        token = client.cookies.get(signin.COOKIE_NAME)
        client.cookies.set(auth.COOKIE_NAME, token)
        assert client.get("/api/v1/auth/me").status_code == 401

    def test_full_set_up_signs_in_and_stores_no_pin(self, client, fake):
        r = set_up(client, fake)
        assert r.status_code == 200, r.text
        assert r.json()["email"] == "person@eko.co.in"
        assert client.get("/api/v1/auth/me").status_code == 200
        u = stored()
        assert u.pintwin_mobile == MOBILE and u.pintwin_set_at
        assert u.pintwin_pin_hash and PIN not in u.pintwin_pin_hash and len(u.pintwin_pin_hash) == 64
        assert fake.booklets[MOBILE]["pin"] == PIN          # pinTwin has it set too
        # the order the guide asks for
        assert fake.calls[:4] == ["/customers/verification", "/customers/verification/otp:" + fake.calls[1].split(":")[-1],
                                  "assign:0", "assign:1"]

    def test_the_browser_never_gets_the_otp_a_key_id_or_the_token(self, client, fake):
        sign_in(client)
        seen = [client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE}).text]
        otp = fake.otp[MOBILE]
        seen.append(client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": otp}).text)
        k = client.post("/api/v1/auth/pintwin/key").json()
        seen.append(json.dumps(k))
        assert set(k) == {"two_step", "step", "mobile_hint", "strip", "expires_in"}
        for text in seen:
            assert otp not in text.replace(k["strip"], "")
            assert "key_id" not in text and "id_token" not in text and "eyJ" not in text and MOBILE not in text

    def test_wrong_code_then_right_code(self, client, fake):
        sign_in(client)
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        wrong = "0000" if fake.otp[MOBILE] != "0000" else "1111"
        r = client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": wrong})
        assert r.status_code == 400 and r.json()["detail"]["code"] == "otp"
        assert client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[MOBILE]}).status_code == 200

    def test_bad_mobile_is_refused_before_pintwin(self, client, fake):
        sign_in(client)
        r = client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": "12345"})
        assert r.status_code == 400
        assert fake.calls == []

    def test_plus91_is_accepted_and_dropped(self, client, fake):
        sign_in(client)
        assert client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": "+91 90000 00001"}).status_code == 200
        assert MOBILE in fake.otp

    def test_no_booklet_before_the_otp(self, client, fake):
        sign_in(client)
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        assert client.post("/api/v1/auth/pintwin/key").status_code == 400
        assert not any(c.startswith("assign") for c in fake.calls)

    def test_weak_pin_is_refused_before_setpin(self, client, fake):
        sign_in(client)
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[MOBILE]})
        strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip, "1234")})
        assert r.status_code == 400 and "harder to guess" in r.json()["detail"]["message"]
        assert "/customers/setpin" not in fake.calls

    def test_mismatch_keeps_the_same_keys(self, client, fake):
        sign_in(client)
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[MOBILE]})
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
        s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2, "7305")})
        assert r.status_code == 400 and r.json()["detail"]["code"] == "mismatch"
        assert client.post("/api/v1/auth/pintwin/key").json()["strip"] == s2      # no new key call
        assert "/customers/setpin" not in fake.calls                                # never a doomed setpin
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)}).status_code == 200

    def test_the_settle_request_avoids_the_key_fault(self, client, fake):
        fake.key_fault = True
        assert set_up(client, fake).status_code == 200
        i = fake.calls.index("assign:1")
        assert fake.calls[i + 1] == "/customers/mobile_number:0000000000/keys"
        assert fake.calls.count("assign:1") == 1

    def test_key_fault_anyway_means_a_new_booklet_not_a_broken_setpin(self, client, fake):
        fake.key_fault, fake.fault_cured_by_settle = True, False
        sign_in(client)
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[MOBILE]})
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
        r = client.post("/api/v1/auth/pintwin/key")
        assert r.status_code == 400 and r.json()["detail"]["code"] == "pin1"
        assert "/customers/setpin" not in fake.calls
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
        s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)}).status_code == 200
        assert fake.calls.count("assign:1") == 2

    def test_number_already_on_pintwin_gets_no_new_booklet(self, client, fake):
        fake.booklets[MOBILE] = {"keys": ["0123456789"], "next": 1, "pin": "9999"}
        r = set_up(client, fake)
        assert r.status_code == 200, r.text
        assert "assign:1" not in fake.calls and "/customers/setpin" not in fake.calls
        assert stored().pintwin_pin_hash


# --------------------------------------------------------------------------
# Every later sign-in
# --------------------------------------------------------------------------

class TestVerify:
    def test_right_pin_signs_in(self, client, fake):
        set_up(client, fake)
        client.post("/api/v1/auth/logout")
        body = sign_in(client)
        assert body["two_step"] == "verify" and body["step"] == "enter"
        assert body["mobile_hint"].endswith("0001") and MOBILE not in json.dumps(body)
        strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip)})
        assert r.status_code == 200 and r.json()["email"] == "person@eko.co.in"
        assert client.get("/api/v1/auth/me").status_code == 200

    def test_wrong_pin_then_a_new_key_and_the_right_one(self, client, fake):
        set_up(client, fake)
        client.post("/api/v1/auth/logout")
        sign_in(client)
        strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip, "7305")})
        assert r.status_code == 401 and r.json()["detail"]["code"] == "wrong"
        assert client.get("/api/v1/auth/me").status_code == 401
        strip2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]      # the old key is spent
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip2)}).status_code == 200

    def test_a_key_cannot_be_used_twice(self, client, fake):
        set_up(client, fake)
        client.post("/api/v1/auth/logout")
        sign_in(client)
        strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip, "7305")})
        r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip)})
        assert r.status_code == 400 and r.json()["detail"]["code"] == "expired"

    def test_five_wrong_pins_end_the_sign_in(self, client, fake):
        set_up(client, fake)
        client.post("/api/v1/auth/logout")
        sign_in(client)
        for i in range(5):
            strip = client.post("/api/v1/auth/pintwin/key").json()["strip"]
            r = client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(strip, "7305")})
        assert r.json()["detail"]["code"] == "restart"
        assert client.post("/api/v1/auth/pintwin/key").status_code == 401

    def test_old_password_only_sessions_stop_working(self, client):
        db = TestingSessionLocal()
        u = db.query(User).filter(User.email == "person@eko.co.in").first()
        client.cookies.set(auth.COOKIE_NAME, auth.issue_token(u))
        db.close()
        assert client.get("/api/v1/auth/me").status_code == 401

    def test_forgot_pin_sets_a_new_one(self, client, fake):
        set_up(client, fake)
        old = stored().pintwin_pin_hash
        client.post("/api/v1/auth/logout")
        sign_in(client)
        r = client.post("/api/v1/auth/pintwin/forgot")
        assert r.status_code == 200 and r.json()["step"] == "otp"
        client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp[MOBILE]})
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1, "7305")})
        s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2, "7305")}).status_code == 200
        assert stored().pintwin_pin_hash != old
        assert fake.booklets[MOBILE]["pin"] == "7305"

    def test_admin_reset_brings_back_set_up(self, client, fake):
        set_up(client, fake)
        uid = stored().user_id
        client.post("/api/v1/auth/logout")
        client.cookies.clear()
        sign_in(client, "admin@eko.co.in")   # the admin's own first sign-in: set-up with another number
        client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": "9000000002"})
        client.post("/api/v1/auth/pintwin/verify-otp", json={"otp": fake.otp["9000000002"]})
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
        s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)}).status_code == 200
        assert client.post(f"/api/v1/auth/users/{uid}/pintwin-reset").status_code == 200
        assert stored().pintwin_pin_hash is None
        client.post("/api/v1/auth/logout")
        client.cookies.clear()
        assert sign_in(client)["two_step"] == "setup"


def test_nothing_secret_reaches_the_log(client, fake, caplog):
    caplog.set_level(logging.DEBUG)
    set_up(client, fake)
    log = caplog.text
    assert "eyJ" not in log and "otp:" not in log.replace("call=verify_otp", "")
    for b in fake.booklets.values():
        for k in b["keys"]:
            assert k not in log
    assert "pin1" not in log and "pin2" not in log and f"={PIN}" not in log


# --------------------------------------------------------------------------
# PINTWIN_SKIP_SMS: no SMS service yet (15 Dec 2026)
# --------------------------------------------------------------------------

class TestSkipSms:
    def test_mobile_goes_straight_to_the_pin_and_the_code_stays_on_the_server(self, client, fake, monkeypatch, caplog):
        monkeypatch.setenv("PINTWIN_SKIP_SMS", "1")
        caplog.set_level(logging.DEBUG)
        sign_in(client)
        r = client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        assert r.status_code == 200 and r.json()["step"] == "pin1", r.text
        assert set(r.json()) == {"two_step", "step", "mobile_hint"}          # no code in the answer
        assert MOBILE in fake.verified                                         # verified by the server itself
        assert "SMS_SKIPPED" in caplog.text
        s1 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s1)})
        s2 = client.post("/api/v1/auth/pintwin/key").json()["strip"]
        assert client.post("/api/v1/auth/pintwin/pin", json={"digits": type_through(s2)}).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200

    def test_forgot_pin_skips_the_code_too(self, client, fake, monkeypatch):
        set_up(client, fake)
        monkeypatch.setenv("PINTWIN_SKIP_SMS", "1")
        client.post("/api/v1/auth/logout")
        sign_in(client)
        r = client.post("/api/v1/auth/pintwin/forgot")
        assert r.status_code == 200 and r.json()["step"] == "pin1"

    def test_off_still_asks_for_the_code(self, client, fake, monkeypatch):
        monkeypatch.setenv("PINTWIN_SKIP_SMS", "0")
        sign_in(client)
        r = client.post("/api/v1/auth/pintwin/send-otp", json={"mobile": MOBILE})
        assert r.json()["step"] == "otp"
