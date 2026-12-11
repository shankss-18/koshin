from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from langchain_chroma import Chroma
from utility import askQuery, get_embedding_model, get_vectorstore_dir, parse_object_id
from db import db
from datetime import datetime, timezone
import os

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

    persist_dir = get_vectorstore_dir(chat_id)
    if not os.path.exists(persist_dir) or len(os.listdir(persist_dir)) == 0:
        return jsonify({"error": "No documents uploaded. Please attach a PDF first."}), 404

    try:
        embedding_model = get_embedding_model()
        vector_store = Chroma(
            embedding_function=embedding_model,
            persist_directory=persist_dir,
            collection_name=f"chat_{chat_id}"
        )

        past_messages = list(
            db.messages.find({"chat_id": chat_id}).sort("created_at", -1).limit(12)
        )
        past_messages.reverse()
        chat_history = [f"{m['role']}: {m['content']}\n" for m in past_messages]

        answer, _time_taken = askQuery(user_query, chat_history, vector_store)

        now = datetime.now(timezone.utc)
        db.messages.insert_many([
            {"chat_id": chat_id, "role": "user", "content": user_query, "created_at": now},
            {"chat_id": chat_id, "role": "assistant", "content": answer, "created_at": now}
        ])
        return jsonify({"answer": answer}), 200
    except Exception as e:
        print(e)
        return jsonify({"error": str(e)}), 500