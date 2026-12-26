import io
import os
import re
import sys
import time
import types
from datetime import datetime, timezone

import numpy as np
import pytest
from bson import ObjectId
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pymongo.errors import DuplicateKeyError

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-at-least-32-bytes-long!!")
os.environ.setdefault("GROQ_API_KEY", "test-groq-key")
os.environ.setdefault("SKIP_INDEX_INIT", "true")

import app as app_mod
import db as db_mod
import utility as utility_mod


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key_or_list, direction=1):
        if isinstance(key_or_list, list):
            for field, dir_val in reversed(key_or_list):
                self._docs.sort(key=lambda d: d.get(field) or 0, reverse=(dir_val < 0))
        else:
            self._docs.sort(key=lambda d: d.get(key_or_list) or 0, reverse=(direction < 0))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter(self._docs)


class FakeInsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class FakeCollection:
    def __init__(self):
        self.docs = []
        self.indexes = []
        self.unique_fields = set()

    def create_index(self, keys, unique=False, **kwargs):
        self.indexes.append((keys, unique, kwargs))
        if unique and len(keys) == 1:
            self.unique_fields.add(keys[0][0])

    def _match(self, doc, query):
        for k, v in query.items():
            if k == "$and":
                if not all(self._match(doc, sub) for sub in v):
                    return False
                continue
            val = doc.get(k)
            if isinstance(v, dict):
                if "$eq" in v and val != v["$eq"]:
                    return False
                if "$regex" in v:
                    flags = re.IGNORECASE if "i" in v.get("$options", "") else 0
                    if not isinstance(val, str) or not re.search(v["$regex"], val, flags):
                        return False
            elif val != v:
                return False
        return True

    def find_one(self, query):
        for d in self.docs:
            if self._match(d, query):
                return dict(d)
        return None

    def find(self, query):
        return FakeCursor([dict(d) for d in self.docs if self._match(d, query)])

    def insert_one(self, doc):
        d = dict(doc)
        d.setdefault("_id", ObjectId())
        for uf in self.unique_fields:
            if uf in d and any(existing.get(uf) == d[uf] for existing in self.docs):
                raise DuplicateKeyError(f"Duplicate key on {uf}")
        self.docs.append(d)
        return FakeInsertResult(d["_id"])

    def insert_many(self, docs):
        for doc in docs:
            self.insert_one(doc)

    def update_one(self, query, update):
        for d in self.docs:
            if self._match(d, query):
                if "$set" in update:
                    d.update(update["$set"])
                return

    def find_one_and_update(self, query, update, return_document=None):
        for d in self.docs:
            if self._match(d, query):
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        d[k] = d.get(k, 0) + delta
                return dict(d)
        return None

    def delete_one(self, query):
        for i, d in enumerate(self.docs):
            if self._match(d, query):
                self.docs.pop(i)
                return

    def delete_many(self, query):
        self.docs = [d for d in self.docs if not self._match(d, query)]

    def aggregate(self, pipeline):
        self.last_pipeline = pipeline
        vs = pipeline[0]["$vectorSearch"]
        flt = vs.get("filter", {})
        qvec = np.asarray(vs["queryVector"], dtype=np.float32)
        limit = vs["limit"]

        matched = []
        for d in self.docs:
            if not self._match(d, flt):
                continue
            emb = np.asarray(d["embedding"], dtype=np.float32)
            denom = float(np.linalg.norm(qvec) * np.linalg.norm(emb))
            score = float(np.dot(qvec, emb) / denom) if denom > 1e-12 else 0.0
            row = dict(d)
            row["score"] = max(0.0, score)
            matched.append(row)

        matched.sort(key=lambda r: r["score"], reverse=True)
        return matched[:limit]


def make_pdf_bytes(text_lines):
    buf = io.BytesIO()
    writer = PdfWriter()
    for line in text_lines:
        page = writer.add_blank_page(width=400, height=400)
        if line:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            font_ref = writer._add_object(font)
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 50 350 Td ({line}) Tj ET".encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def test_env(monkeypatch):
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
            msgs = kw.get("messages", [])
            sys_content = msgs[0].get("content", "") if msgs else ""
            if "Rewrite the user's latest message" in sys_content:
                return FakeResp(msgs[-1]["content"].split("Latest question:")[-1].strip())
            if "Break this question" in sys_content:
                return FakeResp(msgs[-1]["content"])
            if "concise, descriptive 3 to 6 word title" in sys_content:
                return FakeResp("Confidential Document Summary")
            user_msg = msgs[-1].get("content", "")
            m = re.search(r"\[chunk_id:\s*([^\s|\]]+)[^\]]*\]\n([^\n<]+)", user_msg)
            if m:
                cid, quote = m.group(1).strip(), m.group(2).strip()
                import json
                return FakeResp(json.dumps({
                    "answer_found": True,
                    "statements": [{
                        "text": "Answer grounded in your uploaded documents.",
                        "citations": [{"chunk_id": cid, "quote": quote}],
                    }],
                }))
            return FakeResp('{"answer_found": false, "statements": []}')

    class FakeGroq:
        def __init__(self, **kw):
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(utility_mod, "Groq", FakeGroq)
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_REGISTER", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_UPLOAD", "100 per minute")
    monkeypatch.setenv("RATE_LIMIT_QUERY", "100 per minute")

    flask_app = app_mod.create_app()
    flask_app.config["TESTING"] = True
    return flask_app.test_client(), fake_db


def register_and_login(client, email, password="Password1"):
    r = client.post("/register", json={"name": "User", "email": email, "password": password})
    assert r.status_code == 201, r.get_json()
    r = client.post("/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"], {"Authorization": f"Bearer {r.get_json()['token']}"}


def wait_for_job(client, chat_id, job_id, headers):
    for _ in range(50):
        r = client.get(f"/chats/{chat_id}/upload/{job_id}", headers=headers)
        assert r.status_code == 200
        data = r.get_json()
        if data["status"] in ("ready", "failed"):
            return data
        time.sleep(0.05)
    raise AssertionError("Upload job timed out")


def test_cors_exact_origins_only(test_env):
    client, _ = test_env
    with pytest.raises(ValueError):
        app_mod.parse_allowed_origins("https://*.vercel.app")

    ok = client.get("/health", headers={"Origin": "https://koshin.vercel.app"})
    assert ok.headers.get("Access-Control-Allow-Origin") == "https://koshin.vercel.app"

    bad_preview = client.get("/health", headers={"Origin": "https://evil-preview.vercel.app"})
    assert bad_preview.headers.get("Access-Control-Allow-Origin") is None

    bad_dot_bypass = client.get("/health", headers={"Origin": "https://koshinXvercel.app"})
    assert bad_dot_bypass.headers.get("Access-Control-Allow-Origin") is None


def test_bearer_only_and_logout_revokes_token(test_env):
    client, _ = test_env
    client.post("/register", json={"name": "A", "email": "a@example.com", "password": "Password1"})
    login_res = client.post("/login", json={"email": "a@example.com", "password": "Password1"})
    assert "Set-Cookie" not in login_res.headers
    token = login_res.get_json()["token"]

    # Cookie alone must not authenticate
    r = client.get("/me", headers={"Cookie": f"access_token_cookie={token}"})
    assert r.status_code == 401

    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/me", headers=headers).status_code == 200

    # Logout revokes Bearer token server-side
    assert client.post("/logout", headers=headers).status_code == 200
    assert client.get("/me", headers=headers).status_code == 401


def test_password_rules_and_unique_email_index(test_env):
    client, fake_db = test_env
    for weak in ["short", "alllowercase1", "ALLUPPERCASE1", "NoNumbersHere", "A1a" * 30]:
        r = client.post("/register", json={"email": "u@example.com", "password": weak})
        assert r.status_code == 400, weak

    assert "email" in fake_db.users.unique_fields
    r1 = client.post("/register", json={"email": "Dup@Example.com", "password": "Password1"})
    assert r1.status_code == 201
    r2 = client.post("/register", json={"email": "dup@example.com", "password": "Password1"})
    assert r2.status_code == 409


def test_cross_user_isolation(test_env):
    client, fake_db = test_env
    _, headers_a = register_and_login(client, "usera@example.com")
    _, headers_b = register_and_login(client, "userb@example.com")

    chat_a = client.post("/chats", headers=headers_a, json={"title": "Secret A"}).get_json()["chat_id"]
    pdf_a = make_pdf_bytes(["Confidential data belonging strictly to User A."])
    up_res = client.post(
        f"/chats/{chat_a}/upload",
        headers=headers_a,
        data={"files": (io.BytesIO(pdf_a), "secret_a.pdf")},
    )
    assert up_res.status_code == 202
    job_a = up_res.get_json()["job_id"]
    job_status = wait_for_job(client, chat_a, job_a, headers_a)
    assert job_status["status"] == "ready"
    file_a_id = job_status["files"][0]["file_id"]

    # User A queries once so messages exist too
    assert client.post(f"/chats/{chat_a}/query", headers=headers_a, json={"query": "What is confidential?"}).status_code == 200

    # User B cannot see or access anything owned by User A
    assert client.get("/chats", headers=headers_b).get_json() == []
    assert client.get(f"/chats/{chat_a}", headers=headers_b).status_code == 404
    assert client.patch(f"/chats/{chat_a}", headers=headers_b, json={"title": "Hacked"}).status_code == 404
    assert client.delete(f"/chats/{chat_a}", headers=headers_b).status_code == 404
    assert client.get(f"/chats/{chat_a}/messages", headers=headers_b).status_code == 404
    assert client.get(f"/chats/{chat_a}/files", headers=headers_b).status_code == 404
    assert client.delete(f"/chats/{chat_a}/files/{file_a_id}", headers=headers_b).status_code == 404
    assert client.get(f"/chats/{chat_a}/upload/{job_a}", headers=headers_b).status_code == 404
    assert client.post(
        f"/chats/{chat_a}/upload",
        headers=headers_b,
        data={"files": (io.BytesIO(pdf_a), "intrude.pdf")},
    ).status_code == 404
    assert client.post(f"/chats/{chat_a}/query", headers=headers_b, json={"query": "leak"}).status_code == 404

    # Verify Atlas $vectorSearch filter enforces user_id and chat_id
    vs_stage = fake_db.chunks.last_pipeline[0]["$vectorSearch"]
    assert {"$eq": fake_db.chats.docs[0]["user_id"]} in [
        cond.get("user_id") for cond in vs_stage["filter"]["$and"]
    ]
    assert {"$eq": chat_a} in [cond.get("chat_id") for cond in vs_stage["filter"]["$and"]]


def test_additive_uploads_single_file_delete_and_limits(test_env, monkeypatch):
    client, fake_db = test_env
    _, headers = register_and_login(client, "multi@example.com")
    chat_id = client.post("/chats", headers=headers, json={"title": "Multi"}).get_json()["chat_id"]

    pdf1 = make_pdf_bytes(["Alpha document discusses refund policies."])
    pdf2 = make_pdf_bytes(["Beta document discusses shipping timelines."])

    r1 = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf1), "alpha.pdf")})
    assert r1.status_code == 202
    j1 = wait_for_job(client, chat_id, r1.get_json()["job_id"], headers)
    assert j1["status"] == "ready"
    file1_id = j1["files"][0]["file_id"]

    r2 = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf2), "beta.pdf")})
    assert r2.status_code == 202
    j2 = wait_for_job(client, chat_id, r2.get_json()["job_id"], headers)
    assert j2["status"] == "ready"

    files = client.get(f"/chats/{chat_id}/files", headers=headers).get_json()
    assert [f["filename"] for f in files] == ["alpha.pdf", "beta.pdf"]
    assert len(fake_db.chunks.docs) == 2

    # Delete only alpha.pdf; beta.pdf remains
    del_res = client.delete(f"/chats/{chat_id}/files/{file1_id}", headers=headers)
    assert del_res.status_code == 200
    remaining_files = client.get(f"/chats/{chat_id}/files", headers=headers).get_json()
    assert [f["filename"] for f in remaining_files] == ["beta.pdf"]
    assert len(fake_db.chunks.docs) == 1

    # Blank PDF fails background job cleanly
    blank_pdf = make_pdf_bytes([""])
    r_blank = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(blank_pdf), "blank.pdf")})
    assert r_blank.status_code == 202
    j_blank = wait_for_job(client, chat_id, r_blank.get_json()["job_id"], headers)
    assert j_blank["status"] == "failed" and j_blank["error"]

    # Page limit check
    monkeypatch.setenv("MAX_PDF_PAGES", "2")
    three_page_pdf = make_pdf_bytes(["p1", "p2", "p3"])
    r_pages = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(three_page_pdf), "big.pdf")})
    assert r_pages.status_code == 400

    # File size limit check
    monkeypatch.setenv("MAX_FILE_SIZE_MB", "0")
    r_size = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf1), "small.pdf")})
    assert r_size.status_code == 413


def test_equal_timestamp_message_ordering_and_safe_errors(test_env, monkeypatch):
    client, _ = test_env
    _, headers = register_and_login(client, "order@example.com")
    chat_id = client.post("/chats", headers=headers, json={"title": "Order"}).get_json()["chat_id"]

    pdf = make_pdf_bytes(["Ordering test document."])
    r = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf), "order.pdf")})
    assert wait_for_job(client, chat_id, r.get_json()["job_id"], headers)["status"] == "ready"

    fixed_now = datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc)
    import query as query_mod

    class FrozenDatetime:
        @staticmethod
        def now(tz=None):
            return fixed_now

    monkeypatch.setattr(query_mod, "datetime", FrozenDatetime)

    assert client.post(f"/chats/{chat_id}/query", headers=headers, json={"query": "First Q"}).status_code == 200
    assert client.post(f"/chats/{chat_id}/query", headers=headers, json={"query": "Second Q"}).status_code == 200

    msgs = client.get(f"/chats/{chat_id}/messages", headers=headers).get_json()
    assert [(m["role"], m["content"], m["seq"]) for m in msgs] == [
        ("user", "First Q", 1),
        ("assistant", "Answer grounded in your uploaded documents. [1]", 2),
        ("user", "Second Q", 3),
        ("assistant", "Answer grounded in your uploaded documents. [1]", 4),
    ]

    # Internal error never leaks exception string
    def boom(*_args, **_kwargs):
        raise RuntimeError("SECRET_INTERNAL_STACK_DETAIL")

    monkeypatch.setattr(query_mod, "askQuery", boom)
    err_res = client.post(f"/chats/{chat_id}/query", headers=headers, json={"query": "Trigger boom"})
    assert err_res.status_code == 500
    assert "SECRET_INTERNAL_STACK_DETAIL" not in err_res.get_data(as_text=True)


def test_rate_limit_enforced(test_env, monkeypatch):
    client, _ = test_env
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "2 per minute")
    for _ in range(2):
        r = client.post("/login", json={"email": "nobody@example.com", "password": "Password1"})
        assert r.status_code == 401
    r3 = client.post("/login", json={"email": "nobody@example.com", "password": "Password1"})
    assert r3.status_code == 429


def test_auto_chat_title_on_upload_and_jwt_expiry(test_env):
    client, _ = test_env
    from datetime import timedelta
    assert client.application.config["JWT_ACCESS_TOKEN_EXPIRES"] == timedelta(days=30)

    _, headers = register_and_login(client, "autotitle@example.com")
    chat_id = client.post("/chats", headers=headers, json={}).get_json()["chat_id"]

    pdf = make_pdf_bytes(["Deep space orbital mechanics and Lagrange point stability."])
    up = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf), "orbital.pdf")})
    assert up.status_code == 202
    job = wait_for_job(client, chat_id, up.get_json()["job_id"], headers)
    assert job["status"] == "ready"
    assert job["title"] == "Confidential Document Summary"

    chat_info = client.get(f"/chats/{chat_id}", headers=headers).get_json()
    assert chat_info["title"] == "Confidential Document Summary"

    # Manually renamed chat title should NOT be overwritten on subsequent uploads
    assert client.patch(f"/chats/{chat_id}", headers=headers, json={"title": "Custom Title"}).status_code == 200
    up2 = client.post(f"/chats/{chat_id}/upload", headers=headers, data={"files": (io.BytesIO(pdf), "orbital2.pdf")})
    job2 = wait_for_job(client, chat_id, up2.get_json()["job_id"], headers)
    assert job2["title"] is None
    assert client.get(f"/chats/{chat_id}", headers=headers).get_json()["title"] == "Custom Title"
