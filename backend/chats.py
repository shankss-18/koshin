from datetime import datetime, timezone
import re
from flask import Blueprint, Response, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pymongo import ASCENDING, DESCENDING
import db as db_mod
from utility import parse_object_id

chats_bp = Blueprint("chats", __name__)


def _serialize_file(file_doc):
    created = file_doc.get("created_at")
    return {
        "file_id": str(file_doc["_id"]),
        "filename": file_doc["filename"],
        "page_count": file_doc.get("page_count", 0),
        "size_bytes": file_doc.get("size_bytes", 0),
        "ocr_pages": file_doc.get("ocr_pages", []),
        "ocr_confidence": file_doc.get("ocr_confidence"),
        "low_confidence": bool(file_doc.get("low_confidence", False)),
        "low_confidence_pages": file_doc.get("low_confidence_pages", []),
        "ocr_warning": file_doc.get("ocr_warning"),
        "created_at": created.isoformat() if created else None,
    }


@chats_bp.route("/chats", methods=["POST"])
@jwt_required()
def create_chat():
    user_id = get_jwt_identity()
    data = request.get_json(silent=True) or {}
    raw_title = data.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else "New Chat"

    chat = {
        "user_id": user_id,
        "title": title,
        "message_seq": 0,
        "created_at": datetime.now(timezone.utc),
    }
    result = db_mod.db.chats.insert_one(chat)

    return jsonify({
        "chat_id": str(result.inserted_id),
        "title": title,
    }), 201


@chats_bp.route("/chats", methods=["GET"])
@jwt_required()
def get_chats():
    user_id = get_jwt_identity()
    chats = db_mod.db.chats.find({"user_id": user_id}).sort("created_at", DESCENDING)

    result = [
        {
            "chat_id": str(chat["_id"]),
            "title": chat["title"],
            "created_at": chat["created_at"].isoformat(),
        }
        for chat in chats
    ]
    return jsonify(result), 200


@chats_bp.route("/chats/<chat_id>/messages", methods=["GET"])
@jwt_required()
def get_messages(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    messages = db_mod.db.messages.find({"user_id": user_id, "chat_id": chat_id}).sort([
        ("created_at", ASCENDING),
        ("seq", ASCENDING),
    ])
    result = [
        {
            "role": m["role"],
            "content": m["content"],
            "answer_found": m.get("answer_found", True),
            "statements": m.get("statements", []),
            "sources": m.get("sources", []),
            "seq": m.get("seq", 0),
            "created_at": m["created_at"].isoformat(),
        }
        for m in messages
    ]
    return jsonify(result), 200


@chats_bp.route("/chats/<chat_id>", methods=["GET"])
@jwt_required()
def get_chat(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    file_docs = list(db_mod.db.files.find({"user_id": user_id, "chat_id": chat_id}).sort("created_at", ASCENDING))
    files = [_serialize_file(f) for f in file_docs]

    active_jobs = [
        {
            "job_id": str(j["_id"]),
            "status": j.get("status"),
            "filenames": j.get("filenames", []),
        }
        for j in db_mod.db.upload_jobs.find({"user_id": user_id, "chat_id": chat_id}).sort("created_at", DESCENDING)
        if j.get("status") in ("queued", "processing")
    ]

    return jsonify({
        "chat_id": str(chat["_id"]),
        "title": chat["title"],
        "has_documents": len(files) > 0,
        "files": files,
        "active_jobs": active_jobs,
    }), 200


@chats_bp.route("/chats/<chat_id>/files", methods=["GET"])
@jwt_required()
def get_chat_files(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    file_docs = list(db_mod.db.files.find({"user_id": user_id, "chat_id": chat_id}).sort("created_at", ASCENDING))
    return jsonify([_serialize_file(f) for f in file_docs]), 200


@chats_bp.route("/chats/<chat_id>/files/<file_id>/pdf", methods=["GET"])
@jwt_required()
def get_chat_file_pdf(chat_id, file_id):
    user_id = get_jwt_identity()
    chat_oid = parse_object_id(chat_id)
    file_oid = parse_object_id(file_id)
    if chat_oid is None or file_oid is None:
        return jsonify({"error": "Invalid chat or file ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": chat_oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    file_doc = db_mod.db.files.find_one({"_id": file_oid, "chat_id": chat_id, "user_id": user_id})
    if not file_doc:
        return jsonify({"error": "File not found"}), 404

    gridfs_id = file_doc.get("gridfs_id")
    if not gridfs_id:
        return jsonify({"error": "PDF binary not found"}), 404

    fs = db_mod.get_gridfs(db_mod.db)
    try:
        pdf_bytes = fs.get(gridfs_id).read()
    except Exception:
        return jsonify({"error": "PDF binary not found"}), 404

    safe_name = re.sub(r'[^A-Za-z0-9._-]', "_", file_doc.get("filename", "document.pdf"))
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@chats_bp.route("/chats/<chat_id>/files/<file_id>/pages/<int:page_num>", methods=["GET"])
@jwt_required()
def get_chat_file_page(chat_id, file_id, page_num):
    user_id = get_jwt_identity()
    chat_oid = parse_object_id(chat_id)
    file_oid = parse_object_id(file_id)
    if chat_oid is None or file_oid is None or page_num < 1:
        return jsonify({"error": "Invalid chat, file, or page parameter"}), 400

    chat = db_mod.db.chats.find_one({"_id": chat_oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    file_doc = db_mod.db.files.find_one({"_id": file_oid, "chat_id": chat_id, "user_id": user_id})
    if not file_doc:
        return jsonify({"error": "File not found"}), 404

    page_doc = db_mod.db.pages.find_one({
        "user_id": user_id,
        "chat_id": chat_id,
        "file_id": file_id,
        "page": page_num - 1,
    })
    if not page_doc:
        return jsonify({"error": "Page not found"}), 404

    return jsonify({
        "file_id": file_id,
        "filename": page_doc.get("filename"),
        "page": page_num,
        "text": page_doc.get("text", ""),
        "words": page_doc.get("words", []),
        "ocr_used": bool(page_doc.get("ocr_used", False)),
        "ocr_confidence": page_doc.get("ocr_confidence"),
        "low_confidence": bool(page_doc.get("low_confidence", False)),
    }), 200


@chats_bp.route("/chats/<chat_id>/files/<file_id>", methods=["DELETE"])
@jwt_required()
def delete_chat_file(chat_id, file_id):
    user_id = get_jwt_identity()
    chat_oid = parse_object_id(chat_id)
    file_oid = parse_object_id(file_id)
    if chat_oid is None or file_oid is None:
        return jsonify({"error": "Invalid chat or file ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": chat_oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    file_doc = db_mod.db.files.find_one({"_id": file_oid, "chat_id": chat_id, "user_id": user_id})
    if not file_doc:
        return jsonify({"error": "File not found"}), 404

    gridfs_id = file_doc.get("gridfs_id")
    if gridfs_id:
        fs = db_mod.get_gridfs(db_mod.db)
        try:
            fs.delete(gridfs_id)
        except Exception:
            pass

    db_mod.db.files.delete_one({"_id": file_oid, "chat_id": chat_id, "user_id": user_id})
    db_mod.db.pages.delete_many({"user_id": user_id, "chat_id": chat_id, "file_id": file_id})
    db_mod.db.chunks.delete_many({"user_id": user_id, "chat_id": chat_id, "file_id": file_id})

    return jsonify({"message": "File deleted", "file_id": file_id}), 200


@chats_bp.route("/chats/<chat_id>", methods=["DELETE"])
@jwt_required()
def delete_chat(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    fs = db_mod.get_gridfs(db_mod.db)
    for f in db_mod.db.files.find({"user_id": user_id, "chat_id": chat_id}):
        gid = f.get("gridfs_id")
        if gid:
            try:
                fs.delete(gid)
            except Exception:
                pass

    db_mod.db.chats.delete_one({"_id": oid, "user_id": user_id})
    db_mod.db.messages.delete_many({"user_id": user_id, "chat_id": chat_id})
    db_mod.db.files.delete_many({"user_id": user_id, "chat_id": chat_id})
    db_mod.db.pages.delete_many({"user_id": user_id, "chat_id": chat_id})
    db_mod.db.chunks.delete_many({"user_id": user_id, "chat_id": chat_id})
    db_mod.db.upload_jobs.delete_many({"user_id": user_id, "chat_id": chat_id})
    db_mod.db.claim_checks.delete_many({"user_id": user_id, "chat_id": chat_id})

    return jsonify({"message": "Chat deleted"}), 200


@chats_bp.route("/chats/<chat_id>", methods=["PATCH"])
@jwt_required()
def rename_chat(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    data = request.get_json(silent=True) or {}
    raw_title = data.get("title")
    new_title = raw_title.strip() if isinstance(raw_title, str) else ""
    if not new_title:
        return jsonify({"error": "Title cannot be empty"}), 400

    db_mod.db.chats.update_one({"_id": oid, "user_id": user_id}, {"$set": {"title": new_title}})
    return jsonify({"message": "Title updated", "title": new_title}), 200
