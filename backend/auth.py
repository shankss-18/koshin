from flask_jwt_extended.utils import create_access_token, set_access_cookies, unset_jwt_cookies
from flask import Blueprint, request, jsonify
import bcrypt
import re
from db import db
from datetime import datetime, timezone
from flask_jwt_extended import jwt_required, get_jwt_identity

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    raw_email = data.get("email")
    password = data.get("password")
    raw_name = data.get("name")

    if not isinstance(raw_email, str) or not isinstance(password, str):
        return jsonify({"error": "Missing email or password"}), 400

    email = raw_email.strip().lower()
    name = raw_name.strip() if isinstance(raw_name, str) else ""

    if not email or "@" not in email or not password:
        return jsonify({"error": "Missing or invalid email or password"}), 400

    if len(password) < 3:
        return jsonify({"error": "Password must be at least 3 characters"}), 400

    if len(password.encode("utf-8")) > 72:
        return jsonify({"error": "Password must be 72 bytes or fewer"}), 400

    if db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}):
        return jsonify({"error": "Email already exists"}), 409

    hashed_password = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())

    user_doc = {
        "email": email,
        "password": hashed_password,
        "created_at": datetime.now(timezone.utc)
    }
    if name:
        user_doc["name"] = name

    db.users.insert_one(user_doc)

    return jsonify({"success": True, "message": "User registered successfully"}), 201


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    raw_email = data.get("email")
    password = data.get("password")

    if not isinstance(raw_email, str) or not isinstance(password, str) or not raw_email.strip() or not password:
        return jsonify({"error": "Missing email or password"}), 400

    trimmed_email = raw_email.strip()
    normalized_email = trimmed_email.lower()
    user = (
        db.users.find_one({"email": normalized_email})
        or db.users.find_one({"email": trimmed_email})
    )

    stored_pw = user.get("password") if user else None
    if isinstance(stored_pw, str):
        stored_pw = stored_pw.encode("utf-8")

    try:
        pw_matches = bool(user and stored_pw and bcrypt.checkpw(password.encode('utf-8'), stored_pw))
    except ValueError:
        pw_matches = False

    if not pw_matches:
        return jsonify({"error": "Invalid credentials"}), 401

    access_token = create_access_token(identity=str(user["_id"]))
    response = jsonify({"success": True, "message": "Logged in", "token": access_token})
    set_access_cookies(response, access_token)

    return response, 200


@auth_bp.route("/logout", methods=["POST"])
def logout():
    response = jsonify({"success": True, "message": "Logged out"})
    unset_jwt_cookies(response)

    return response, 200


@auth_bp.route("/me", methods=["GET"])
@jwt_required()
def get_current_user():
    user_id = get_jwt_identity()
    return jsonify({"user_id": user_id}), 200