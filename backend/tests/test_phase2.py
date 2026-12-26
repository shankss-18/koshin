import io
import os
import sys
import types

import fitz
import pytest
from bson import ObjectId
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-at-least-32-bytes-long!!")
os.environ.setdefault("GROQ_API_KEY", "test-groq-key")
os.environ.setdefault("SKIP_INDEX_INIT", "true")

import app as app_mod
import db as db_mod
import utility as utility_mod
from tests.test_phase1 import FakeCollection, make_pdf_bytes, register_and_login, wait_for_job


class FakeGridOut:
    def __init__(self, data, filename):
        self._data = data
        self.filename = filename

    def read(self):
        return self._data


class FakeGridFS:
    def __init__(self):
        self.files = {}

    def put(self, data, filename="file.pdf", **kwargs):
        fid = ObjectId()
        self.files[fid] = {"data": bytes(data), "filename": filename, "meta": kwargs}
        return fid

    def get(self, file_id):
        if file_id not in self.files:
            raise KeyError(file_id)
        entry = self.files[file_id]
        return FakeGridOut(entry["data"], entry["filename"])

    def delete(self, file_id):
        self.files.pop(file_id, None)


def make_scanned_pdf_bytes(text_lines):
    """Render text onto an image and wrap it in a PDF with zero selectable text."""
    img = Image.new("RGB", (1200, 400), color="white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 36)
    except OSError:
        font = ImageFont.load_default()

    y = 40
    for line in text_lines:
        draw.text((40, y), line, fill="black", font=font)
        y += 60

    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_bytes = img_buf.getvalue()

    pdf_doc = fitz.open()
    page = pdf_doc.new_page(width=600, height=200)
    page.insert_image(fitz.Rect(0, 0, 600, 200), stream=img_bytes)
    out = pdf_doc.tobytes()
    pdf_doc.close()
    return out


@pytest.fixture
def phase2_env(monkeypatch):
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
    fake_fs = FakeGridFS()
    db_mod.ensure_indexes(fake_db)
    monkeypatch.setattr(db_mod, "db", fake_db)
    monkeypatch.setattr(db_mod, "get_gridfs", lambda _database: fake_fs)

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
            return FakeResp("Scanned document answer.")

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
    return flask_app.test_client(), fake_db, fake_fs


def test_gridfs_storage_streaming_isolation_and_cleanup(phase2_env):
    client, fake_db, fake_fs = phase2_env
    _, headers_a = register_and_login(client, "gridfs_a@example.com")
    _, headers_b = register_and_login(client, "gridfs_b@example.com")

    chat_a = client.post("/chats", headers=headers_a, json={"title": "GridFS"}).get_json()["chat_id"]
    pdf_bytes = make_pdf_bytes(["Koshin stores original PDFs in GridFS safely."])

    up = client.post(
        f"/chats/{chat_a}/upload",
        headers=headers_a,
        data={"files": (io.BytesIO(pdf_bytes), "gridfs_doc.pdf")},
    )
    assert up.status_code == 202
    job = wait_for_job(client, chat_a, up.get_json()["job_id"], headers_a)
    assert job["status"] == "ready"
    file_id = job["files"][0]["file_id"]

    # GridFS stores original bytes and streams them back to owner
    assert len(fake_fs.files) == 1
    pdf_res = client.get(f"/chats/{chat_a}/files/{file_id}/pdf", headers=headers_a)
    assert pdf_res.status_code == 200
    assert pdf_res.mimetype == "application/pdf"
    assert pdf_res.data == pdf_bytes

    # Native page word bounding boxes saved
    page_res = client.get(f"/chats/{chat_a}/files/{file_id}/pages/1", headers=headers_a)
    assert page_res.status_code == 200
    page_data = page_res.get_json()
    assert page_data["ocr_used"] is False
    assert len(page_data["words"]) > 0
    for w in page_data["words"]:
        assert 0.0 <= w["x0"] <= w["x1"] <= 1.0
        assert 0.0 <= w["y0"] <= w["y1"] <= 1.0

    # User B cannot access GridFS PDF or page positions
    assert client.get(f"/chats/{chat_a}/files/{file_id}/pdf", headers=headers_b).status_code == 404
    assert client.get(f"/chats/{chat_a}/files/{file_id}/pages/1", headers=headers_b).status_code == 404

    # Deleting file deletes GridFS blob and page records
    assert client.delete(f"/chats/{chat_a}/files/{file_id}", headers=headers_a).status_code == 200
    assert len(fake_fs.files) == 0
    assert len(fake_db.pages.docs) == 0


def test_scanned_pdf_triggers_tesseract_ocr_and_word_positions(phase2_env):
    client, fake_db, _ = phase2_env
    _, headers = register_and_login(client, "ocr_user@example.com")
    chat_id = client.post("/chats", headers=headers, json={"title": "OCR Chat"}).get_json()["chat_id"]

    scanned_pdf = make_scanned_pdf_bytes(["KOSHIN SCANNED INVOICE 4500"])
    # Verify PDF truly has no native selectable text before upload
    raw_doc = fitz.open(stream=scanned_pdf, filetype="pdf")
    assert raw_doc[0].get_text("text").strip() == ""
    raw_doc.close()

    up = client.post(
        f"/chats/{chat_id}/upload",
        headers=headers,
        data={"files": (io.BytesIO(scanned_pdf), "scanned_invoice.pdf")},
    )
    assert up.status_code == 202
    job = wait_for_job(client, chat_id, up.get_json()["job_id"], headers)
    assert job["status"] == "ready", job

    file_meta = job["files"][0]
    assert file_meta["ocr_pages"] == [1]
    assert isinstance(file_meta["ocr_confidence"], float)
    assert file_meta["ocr_confidence"] > 0

    page_res = client.get(f"/chats/{chat_id}/files/{file_meta['file_id']}/pages/1", headers=headers)
    assert page_res.status_code == 200
    page_data = page_res.get_json()
    assert page_data["ocr_used"] is True
    assert "INVOICE" in page_data["text"].upper() or "KOSHIN" in page_data["text"].upper()
    assert len(page_data["words"]) > 0
    assert "conf" in page_data["words"][0]

    # Query succeeds against OCR-extracted chunks
    q_res = client.post(f"/chats/{chat_id}/query", headers=headers, json={"query": "What is the invoice amount?"})
    assert q_res.status_code == 200


def test_low_ocr_confidence_warning_surfaced(phase2_env, monkeypatch):
    client, _, _ = phase2_env
    _, headers = register_and_login(client, "lowconf@example.com")
    chat_id = client.post("/chats", headers=headers, json={"title": "Low Conf"}).get_json()["chat_id"]

    # Force low-confidence warning threshold above 100 to verify warning propagation cleanly
    monkeypatch.setenv("OCR_LOW_CONFIDENCE_THRESHOLD", "101")
    scanned_pdf = make_scanned_pdf_bytes(["Sample scanned contract text"])

    up = client.post(
        f"/chats/{chat_id}/upload",
        headers=headers,
        data={"files": (io.BytesIO(scanned_pdf), "blurry.pdf")},
    )
    assert up.status_code == 202
    job = wait_for_job(client, chat_id, up.get_json()["job_id"], headers)
    assert job["status"] == "ready"
    assert len(job["warnings"]) == 1

    file_meta = job["files"][0]
    assert file_meta["low_confidence"] is True
    assert file_meta["low_confidence_pages"] == [1]
    assert "Low OCR confidence" in file_meta["ocr_warning"]

    chat_res = client.get(f"/chats/{chat_id}", headers=headers).get_json()
    assert chat_res["files"][0]["low_confidence"] is True


def test_dockerfile_contains_tesseract():
    dockerfile_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "Dockerfile"))
    with open(dockerfile_path, "r", encoding="utf-8") as f:
        content = f.read()
    assert "tesseract-ocr" in content
    assert "requirements.txt" in content
    assert "gunicorn" in content
