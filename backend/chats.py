from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from db import db
from utility import get_vectorstore_dir, has_chat_documents, parse_object_id
from datetime import datetime, timezone
import os
import shutil

chats_bp = Blueprint("chats", __name__)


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
        "created_at": datetime.now(timezone.utc)
    }
    result = db.chats.insert_one(chat)

    return jsonify({
        "chat_id": str(result.inserted_id),
        "title": title
    }), 201


@chats_bp.route("/chats", methods=["GET"])
@jwt_required()
def get_chats():
    user_id = get_jwt_identity()
    chats = db.chats.find({"user_id": user_id}).sort("created_at", -1)

    result = [
        {
            "chat_id": str(chat["_id"]),
            "title": chat["title"],
            "created_at": chat["created_at"].isoformat()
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

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    messages = db.messages.find({"chat_id": chat_id}).sort("created_at", 1)
    result = [
        {
            "role": m["role"],
            "content": m["content"],
            "sources": m.get("sources", []),
            "created_at": m["created_at"].isoformat()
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

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    has_documents = has_chat_documents(db, chat_id)

    return jsonify({
        "chat_id": str(chat["_id"]),
        "title": chat["title"],
        "has_documents": has_documents,
        "files": chat.get("files", []) if has_documents else []
    }), 200


@chats_bp.route("/chats/<chat_id>", methods=["DELETE"])
@jwt_required()
def delete_chat(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    db.chats.delete_one({"_id": oid})
    db.messages.delete_many({"chat_id": chat_id})
    db.chunks.delete_many({"chat_id": chat_id})

    persist_dir = get_vectorstore_dir(chat_id)
    if os.path.exists(persist_dir):
        try:
            shutil.rmtree(persist_dir)
        except OSError as e:
            print(f"Warning: could not remove vectorstore dir {persist_dir}: {e}")

    return jsonify({"message": "Chat deleted"}), 200


@chats_bp.route("/chats/<chat_id>", methods=["PATCH"])
@jwt_required()
def rename_chat(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    data = request.get_json(silent=True) or {}
    raw_title = data.get("title")
    new_title = raw_title.strip() if isinstance(raw_title, str) else ""
    if not new_title:
        return jsonify({"error": "Title cannot be empty"}), 400

    db.chats.update_one({"_id": oid}, {"$set": {"title": new_title}})
    return jsonify({"message": "Title updated", "title": new_title}), 200