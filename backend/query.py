from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pymongo import DESCENDING, ReturnDocument
import logging
import os
from datetime import datetime, timezone
import db as db_mod
from extensions import limiter
from utility import askQuery, parse_object_id

logger = logging.getLogger(__name__)

query_bp = Blueprint("query", __name__)


@query_bp.route("/chats/<chat_id>/query", methods=["POST"])
@jwt_required()
@limiter.limit(lambda: os.getenv("RATE_LIMIT_QUERY", "30 per minute"))
def query(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db_mod.db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    data = request.get_json(silent=True) or {}
    raw_query = data.get("query")
    user_query = raw_query.strip() if isinstance(raw_query, str) else ""
    if not user_query:
        return jsonify({"error": "Query cannot be empty"}), 400
    if len(user_query) > 4000:
        return jsonify({"error": "Query exceeds maximum length of 4000 characters"}), 400

    has_chunks = db_mod.db.chunks.find_one({"user_id": user_id, "chat_id": chat_id}) is not None
    if not has_chunks:
        return jsonify({"error": "No documents uploaded. Please attach a PDF first."}), 404

    try:
        past_messages = list(
            db_mod.db.messages.find({"user_id": user_id, "chat_id": chat_id})
            .sort([("created_at", DESCENDING), ("seq", DESCENDING)])
            .limit(12)
        )
        past_messages.reverse()
        chat_history = [{"role": m["role"], "content": m["content"]} for m in past_messages]

        result = askQuery(db_mod.db, user_id, chat_id, user_query, chat_history)

        updated_chat = db_mod.db.chats.find_one_and_update(
            {"_id": oid, "user_id": user_id},
            {"$inc": {"message_seq": 2}},
            return_document=ReturnDocument.AFTER,
        )
        end_seq = (updated_chat or {}).get("message_seq", 2)
        user_seq = end_seq - 1
        assistant_seq = end_seq

        now = datetime.now(timezone.utc)
        db_mod.db.messages.insert_many([
            {
                "user_id": user_id,
                "chat_id": chat_id,
                "role": "user",
                "content": user_query,
                "seq": user_seq,
                "created_at": now,
            },
            {
                "user_id": user_id,
                "chat_id": chat_id,
                "role": "assistant",
                "content": result["answer"],
                "answer_found": result["answer_found"],
                "statements": result["statements"],
                "sources": result["sources"],
                "seq": assistant_seq,
                "created_at": now,
            },
        ])
        return jsonify({
            "answer": result["answer"],
            "answer_found": result["answer_found"],
            "statements": result["statements"],
            "sources": result["sources"],
        }), 200
    except Exception:
        logger.exception("Query failed for chat_id=%s", chat_id)
        return jsonify({"error": "Failed to process your question. Please try again."}), 500
