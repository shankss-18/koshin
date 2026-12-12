from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from utility import askQuery, get_or_restore_vectorstore, parse_object_id
from db import db
from datetime import datetime, timezone

query_bp = Blueprint("query", __name__)


@query_bp.route("/chats/<chat_id>/query", methods=["POST"])
@jwt_required()
def query(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    data = request.get_json(silent=True) or {}
    raw_query = data.get("query")
    user_query = raw_query.strip() if isinstance(raw_query, str) else ""
    if not user_query:
        return jsonify({"error": "Query cannot be empty"}), 400

    try:
        vector_store = get_or_restore_vectorstore(db, chat_id)
        if vector_store is None:
            return jsonify({"error": "No documents uploaded. Please attach a PDF first."}), 404

        past_messages = list(
            db.messages.find({"chat_id": chat_id}).sort("created_at", -1).limit(12)
        )
        past_messages.reverse()
        chat_history = [{"role": m["role"], "content": m["content"]} for m in past_messages]

        answer, _time_taken, sources = askQuery(user_query, chat_history, vector_store)

        now = datetime.now(timezone.utc)
        db.messages.insert_many([
            {"chat_id": chat_id, "role": "user", "content": user_query, "created_at": now},
            {"chat_id": chat_id, "role": "assistant", "content": answer, "sources": sources, "created_at": now}
        ])
        return jsonify({"answer": answer, "sources": sources}), 200
    except Exception as e:
        print(e)
        return jsonify({"error": str(e)}), 500