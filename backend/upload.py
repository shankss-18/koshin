from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import logging
import os
import fitz
from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
import db as db_mod
from extensions import limiter
from ocr import extract_pdf_pages_with_ocr
from utility import generate_chat_title_from_docs, get_embedding_model, parse_object_id

logger = logging.getLogger(__name__)

upload_bp = Blueprint("upload", __name__)

UPLOAD_EXECUTOR = ThreadPoolExecutor(max_workers=int(os.getenv("UPLOAD_WORKERS", "1")))


def _get_limits():
    max_file_mb = int(os.getenv("MAX_FILE_SIZE_MB", "10"))
    max_total_mb = int(os.getenv("MAX_TOTAL_UPLOAD_MB", "25"))
    max_pdf_pages = int(os.getenv("MAX_PDF_PAGES", "50"))
    max_files_per_chat = int(os.getenv("MAX_FILES_PER_CHAT", "20"))
    return {
        "max_file_mb": max_file_mb,
        "max_file_bytes": max_file_mb * 1024 * 1024,
        "max_total_mb": max_total_mb,
        "max_total_bytes": max_total_mb * 1024 * 1024,
        "max_pdf_pages": max_pdf_pages,
        "max_files_per_chat": max_files_per_chat,
    }


def _update_job(database, job_oid, user_id, fields):
    fields["updated_at"] = datetime.now(timezone.utc)
    database.upload_jobs.update_one(
        {"_id": job_oid, "user_id": user_id},
        {"$set": fields},
    )


def _process_upload_job(database, job_oid, user_id, chat_id, file_payloads):
    created_file_ids = []
    created_gridfs_ids = []
    fs = db_mod.get_gridfs(database)

    try:
        _update_job(database, job_oid, user_id, {"status": "processing"})

        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1200,
            chunk_overlap=400,
            separators=["\n\n", "\n", ". ", " "],
        )
        embedding_model = get_embedding_model()
        now = datetime.now(timezone.utc)

        prepared_files = []
        all_chunk_records = []
        all_page_records = []

        for item in file_payloads:
            orig_name = item["filename"]
            raw_bytes = item["bytes"]
            page_count = item["page_count"]

            ocr_result = extract_pdf_pages_with_ocr(raw_bytes)
            page_docs = []
            for p in ocr_result["pages"]:
                if p["text"].strip():
                    page_docs.append(
                        Document(
                            page_content=p["text"],
                            metadata={
                                "source": orig_name,
                                "page": p["page"],
                                "ocr_used": p["ocr_used"],
                                "ocr_confidence": p["ocr_confidence"],
                                "low_confidence": p["low_confidence"],
                            },
                        )
                    )

            chunks = [
                c
                for c in text_splitter.split_documents(page_docs)
                if c.page_content and c.page_content.strip()
            ]
            if not chunks:
                _update_job(
                    database,
                    job_oid,
                    user_id,
                    {
                        "status": "failed",
                        "error": f"Could not extract text from '{orig_name}' even after OCR.",
                    },
                )
                return

            file_doc = {
                "user_id": user_id,
                "chat_id": chat_id,
                "filename": orig_name,
                "size_bytes": len(raw_bytes),
                "page_count": page_count,
                "ocr_pages": ocr_result["ocr_pages"],
                "ocr_confidence": ocr_result["ocr_confidence"],
                "low_confidence": ocr_result["low_confidence"],
                "low_confidence_pages": ocr_result["low_confidence_pages"],
                "ocr_warning": ocr_result["ocr_warning"],
                "created_at": now,
            }
            gridfs_id = fs.put(
                raw_bytes,
                filename=orig_name,
                content_type="application/pdf",
                user_id=user_id,
                chat_id=chat_id,
            )
            created_gridfs_ids.append(gridfs_id)
            file_doc["gridfs_id"] = gridfs_id
            # Free raw PDF bytes immediately after OCR and GridFS write to keep RAM under 512 MB
            item["bytes"] = None
            del raw_bytes
            prepared_files.append((file_doc, ocr_result["pages"], chunks))

        flat_texts = [chunk.page_content for _, _, chunks in prepared_files for chunk in chunks]
        embeddings = embedding_model.embed_documents(flat_texts)

        emb_offset = 0
        ready_files = []
        warnings = []
        for file_doc, extracted_pages, chunks in prepared_files:
            file_res = database.files.insert_one(file_doc)
            file_id = str(file_res.inserted_id)
            created_file_ids.append(file_res.inserted_id)

            for p in extracted_pages:
                all_page_records.append(
                    {
                        "user_id": user_id,
                        "chat_id": chat_id,
                        "file_id": file_id,
                        "filename": file_doc["filename"],
                        "page": p["page"],
                        "text": p["text"],
                        "words": p["words"],
                        "ocr_used": p["ocr_used"],
                        "ocr_confidence": p["ocr_confidence"],
                        "low_confidence": p["low_confidence"],
                        "created_at": now,
                    }
                )

            for chunk_idx, chunk in enumerate(chunks):
                all_chunk_records.append(
                    {
                        "user_id": user_id,
                        "chat_id": chat_id,
                        "file_id": file_id,
                        "filename": file_doc["filename"],
                        "page": chunk.metadata.get("page", 0),
                        "chunk_index": chunk_idx,
                        "text": chunk.page_content,
                        "ocr_used": bool(chunk.metadata.get("ocr_used", False)),
                        "ocr_confidence": chunk.metadata.get("ocr_confidence"),
                        "low_confidence": bool(chunk.metadata.get("low_confidence", False)),
                        "embedding": embeddings[emb_offset],
                        "created_at": now,
                    }
                )
                emb_offset += 1

            if file_doc.get("ocr_warning"):
                warnings.append(f"{file_doc['filename']}: {file_doc['ocr_warning']}")

            ready_files.append(
                {
                    "file_id": file_id,
                    "filename": file_doc["filename"],
                    "page_count": file_doc["page_count"],
                    "size_bytes": file_doc["size_bytes"],
                    "ocr_pages": file_doc["ocr_pages"],
                    "ocr_confidence": file_doc["ocr_confidence"],
                    "low_confidence": file_doc["low_confidence"],
                    "low_confidence_pages": file_doc["low_confidence_pages"],
                    "ocr_warning": file_doc["ocr_warning"],
                }
            )

        if all_page_records:
            database.pages.insert_many(all_page_records)
        if all_chunk_records:
            database.chunks.insert_many(all_chunk_records)

        updated_title = None
        chat_oid = parse_object_id(chat_id)
        if chat_oid is not None:
            chat_doc = database.chats.find_one({"_id": chat_oid, "user_id": user_id})
            current_title = (chat_doc or {}).get("title", "")
            if current_title in ("", "New Chat", "New chat"):
                sample_texts = [c["text"] for c in all_chunk_records[:3]]
                updated_title = generate_chat_title_from_docs(
                    [f["filename"] for f in ready_files],
                    sample_texts,
                )
                database.chats.update_one(
                    {"_id": chat_oid, "user_id": user_id},
                    {"$set": {"title": updated_title}},
                )

        _update_job(
            database,
            job_oid,
            user_id,
            {
                "status": "ready",
                "file_ids": [f["file_id"] for f in ready_files],
                "files": ready_files,
                "warnings": warnings,
                "title": updated_title,
                "error": None,
            },
        )
    except Exception:
        logger.exception("Background upload job %s failed", job_oid)
        for gid in created_gridfs_ids:
            try:
                fs.delete(gid)
            except Exception:
                pass
        for file_oid in created_file_ids:
            fid_str = str(file_oid)
            database.files.delete_one({"_id": file_oid, "chat_id": chat_id, "user_id": user_id})
            database.pages.delete_many({"user_id": user_id, "chat_id": chat_id, "file_id": fid_str})
            database.chunks.delete_many({"user_id": user_id, "chat_id": chat_id, "file_id": fid_str})
        _update_job(
            database,
            job_oid,
            user_id,
            {
                "status": "failed",
                "error": "Failed to process uploaded PDF(s).",
            },
        )


@upload_bp.route("/chats/<chat_id>/upload", methods=["POST"])
@jwt_required()
@limiter.limit(lambda: os.getenv("RATE_LIMIT_UPLOAD", "20 per hour"))
def upload(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        return jsonify({"error": "No files provided"}), 400

    limits = _get_limits()
    existing_count = sum(1 for _ in db_mod.db.files.find({"user_id": user_id, "chat_id": chat_id}))
    if existing_count + len(files) > limits["max_files_per_chat"]:
        return jsonify({
            "error": f"A chat can have at most {limits['max_files_per_chat']} PDF files."
        }), 400

    total_bytes = 0
    file_payloads = []
    for file in files:
        orig_name = os.path.basename(file.filename)
        if not orig_name.lower().endswith(".pdf"):
            return jsonify({"error": f"Unsupported file '{orig_name}'. Only PDF files are supported."}), 400

        raw_bytes = file.read()
        file_size = len(raw_bytes)
        if file_size == 0:
            return jsonify({"error": f"File '{orig_name}' is empty."}), 400
        if file_size > limits["max_file_bytes"]:
            return jsonify({
                "error": f"File '{orig_name}' exceeds the {limits['max_file_mb']} MB per-file limit."
            }), 413

        total_bytes += file_size
        if total_bytes > limits["max_total_bytes"]:
            return jsonify({
                "error": f"Total upload size exceeds {limits['max_total_mb']} MB."
            }), 413

        try:
            pdf_doc = fitz.open(stream=raw_bytes, filetype="pdf")
            page_count = len(pdf_doc)
            pdf_doc.close()
        except Exception:
            return jsonify({"error": f"'{orig_name}' is not a valid readable PDF."}), 400

        if page_count == 0:
            return jsonify({"error": f"'{orig_name}' contains no pages."}), 400
        if page_count > limits["max_pdf_pages"]:
            return jsonify({
                "error": f"'{orig_name}' has {page_count} pages, exceeding the {limits['max_pdf_pages']}-page limit."
            }), 400

        file_payloads.append({
            "filename": orig_name,
            "bytes": raw_bytes,
            "page_count": page_count,
        })

    now = datetime.now(timezone.utc)
    filenames = [p["filename"] for p in file_payloads]
    job_res = db_mod.db.upload_jobs.insert_one({
        "user_id": user_id,
        "chat_id": chat_id,
        "status": "queued",
        "filenames": filenames,
        "file_ids": [],
        "files": [],
        "warnings": [],
        "error": None,
        "created_at": now,
        "updated_at": now,
    })
    job_id = str(job_res.inserted_id)

    UPLOAD_EXECUTOR.submit(
        _process_upload_job,
        db_mod.db,
        job_res.inserted_id,
        user_id,
        chat_id,
        file_payloads,
    )

    return jsonify({
        "job_id": job_id,
        "status": "queued",
        "filenames": filenames,
    }), 202


@upload_bp.route("/chats/<chat_id>/upload/<job_id>", methods=["GET"])
@jwt_required()
def get_upload_status(chat_id, job_id):
    user_id = get_jwt_identity()
    chat_oid = parse_object_id(chat_id)
    job_oid = parse_object_id(job_id)
    if chat_oid is None or job_oid is None:
        return jsonify({"error": "Invalid chat or job ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": chat_oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    job = db_mod.db.upload_jobs.find_one({"_id": job_oid, "chat_id": chat_id, "user_id": user_id})
    if not job:
        return jsonify({"error": "Upload job not found"}), 404

    return jsonify({
        "job_id": str(job["_id"]),
        "status": job.get("status", "queued"),
        "filenames": job.get("filenames", []),
        "files": job.get("files", []),
        "warnings": job.get("warnings", []),
        "title": job.get("title"),
        "error": job.get("error"),
    }), 200
