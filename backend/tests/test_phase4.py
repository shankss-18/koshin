import io
import json
import os
import re
import sys
import types

import pytest
from bson import ObjectId

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-at-least-32-bytes-long!!")
os.environ.setdefault("GROQ_API_KEY", "test-groq-key")
os.environ.setdefault("SKIP_INDEX_INIT", "true")

import app as app_mod
import claims as claims_mod
import db as db_mod
import utility as utility_mod
from tests.test_phase1 import FakeCollection, make_pdf_bytes, register_and_login, wait_for_job


@pytest.fixture
def phase4_env(monkeypatch):
    class _FakeGridOut:
        def __init__(self, data):
            self._data = data
        def read(self):
            return self._data

    class _FakeGridFS:
        def __init__(self):
            self.files = {}
        def put(self, data, **_kw):
            fid = ObjectId()
            self.files[fid] = bytes(data)
            return fid
        def get(self, fid):
            return _FakeGridOut(self.files[fid])
        def delete(self, fid):
            self.files.pop(fid, None)

    fake_db = types.SimpleNamespace(
        users=FakeCollection(),
        chats=FakeCollection(),
        files=FakeCollection(),
        pages=FakeCollection(),
        chunks=FakeCollection(),
        messages=FakeCollection(),
        upload_jobs=FakeCollection(),
        claim_checks=FakeCollection(),
        revoked_tokens=FakeCollection(),
    )
    fake_fs = _FakeGridFS()
    db_mod.ensure_indexes(fake_db)
    monkeypatch.setattr(db_mod, "db", fake_db)
    monkeypatch.setattr(db_mod, "get_gridfs", lambda _db: fake_fs)
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_REGISTER", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_UPLOAD", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_CLAIMS", "100 per minute")
    return fake_db


def test_deterministic_number_and_date_checker():
    res_ok = claims_mod.check_numbers_and_dates(
        "The discount is 15% and expires on October 15, 2026 for orders over $1,200.",
        ["Customers receive 15% off orders above $1200 before 2026-10-15."],
    )
    assert res_ok["status"] == "passed"
    assert res_ok["mismatches"] == []

    res_num_bad = claims_mod.check_numbers_and_dates(
        "The restocking fee is 25%.",
        ["A restocking fee of 10% applies to returns."],
    )
    assert res_num_bad["status"] == "mismatch"
    assert any("25%" in m for m in res_num_bad["mismatches"])

    res_date_bad = claims_mod.check_numbers_and_dates(
        "The contract renews in March 2025.",
        ["Contract renewal is scheduled for March 10, 2026."],
    )
    assert res_date_bad["status"] == "mismatch"
    assert any("2025" in m for m in res_date_bad["mismatches"])


def test_check_claims_endpoint_splitting_labeling_override_and_isolation(phase4_env, monkeypatch):
    class FakeMsg:
        def __init__(self, c):
            self.content = c

    class FakeChoice:
        def __init__(self, c):
            self.message = FakeMsg(c)

    class FakeResp:
        def __init__(self, c):
            self.choices = [FakeChoice(c)]

    class FakeCompletions:
        def create(self, **kw):
            msgs = kw["messages"]
            sys_msg = msgs[0]["content"]
            user_msg = msgs[-1]["content"]

            if "Split the user's draft text" in sys_msg:
                return FakeResp(json.dumps({
                    "claims": [
                        "Returns are accepted within 30 days until October 15, 2026.",
                        "The restocking fee is 25%.",
                        "The headquarters is located on Mars.",
                    ]
                }))

            if "Break this question" in sys_msg:
                return FakeResp(user_msg)

            claim_part = user_msg.split("Claim to verify:")[-1]
            m = re.search(r"\[chunk_id:\s*([^\s|\]]+)[^\]]*\]\n([^\n<]+)", user_msg)
            cid = m.group(1) if m else ""
            quote = m.group(2).strip() if m else ""

            if "30 days" in claim_part:
                return FakeResp(json.dumps({
                    "label": "Supported",
                    "explanation": "Document confirms 30 day returns until 2026-10-15.",
                    "evidence": [{"chunk_id": cid, "quote": quote}],
                }))

            if "25%" in claim_part:
                # Deliberately simulate LLM mistakenly returning Supported; deterministic code check must override to Contradicted
                return FakeResp(json.dumps({
                    "label": "Supported",
                    "explanation": "Mentions restocking fee.",
                    "evidence": [{"chunk_id": cid, "quote": quote}],
                }))

            return FakeResp(json.dumps({
                "label": "Not found",
                "explanation": "No mention of headquarters location.",
                "evidence": [],
            }))

    class FakeGroq:
        def __init__(self, **kw):
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(utility_mod, "Groq", FakeGroq)
    monkeypatch.setattr(claims_mod, "_get_groq_client", lambda: FakeGroq())

    flask_app = app_mod.create_app()
    flask_app.config["TESTING"] = True
    client = flask_app.test_client()

    _, headers_a = register_and_login(client, "claims_a@example.com")
    _, headers_b = register_and_login(client, "claims_b@example.com")

    chat_id = client.post("/chats", headers=headers_a, json={"title": "Policy Claims"}).get_json()["chat_id"]
    pdf = make_pdf_bytes([
        "Refunds are accepted within 30 days through 2026-10-15, and a 10% restocking fee applies."
    ])
    up = client.post(f"/chats/{chat_id}/upload", headers=headers_a, data={"files": (io.BytesIO(pdf), "policy.pdf")})
    assert wait_for_job(client, chat_id, up.get_json()["job_id"], headers_a)["status"] == "ready"

    res = client.post(
        f"/chats/{chat_id}/check-claims",
        headers=headers_a,
        json={"draft": "Returns are accepted within 30 days until October 15, 2026. The restocking fee is 25%. The headquarters is located on Mars."},
    )
    assert res.status_code == 200, res.get_json()
    data = res.get_json()

    assert data["summary"] == {"total": 3, "Supported": 1, "Contradicted": 1, "Not found": 1}
    c0, c1, c2 = data["claims"]
    assert c0["label"] == "Supported"
    assert c0["numeric_date_check"]["status"] == "passed"
    assert c0["evidence"][0]["verified"] is True

    # Deterministic code check caught 25% vs 10% and overrode label to Contradicted
    assert c1["label"] == "Contradicted"
    assert c1["numeric_date_check"]["status"] == "mismatch"

    assert c2["label"] == "Not found"

    # Saved history & cross-user isolation
    hist = client.get(f"/chats/{chat_id}/claim-checks", headers=headers_a)
    assert hist.status_code == 200 and len(hist.get_json()) == 1
    assert client.post(f"/chats/{chat_id}/check-claims", headers=headers_b, json={"draft": "test"}).status_code == 404
    assert client.get(f"/chats/{chat_id}/claim-checks", headers=headers_b).status_code == 404
