from flask import Blueprint, request, jsonify
from flask_jwt_extended import (
    create_access_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
)
from pymongo.errors import DuplicateKeyError
import bcrypt
import os
import re
from datetime import datetime, timezone
import db as db_mod
from extensions import limiter
from utility import parse_object_id

auth_bp = Blueprint("auth", __name__)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_password(password):
    if not isinstance(password, str) or not password:
        return "Password is required"
    if len(password) < 8:
        return "Password must be at least 8 characters"
    if len(password.encode("utf-8")) > 72:
        return "Password must be 72 bytes or fewer"
    if not re.search(r"[A-Z]", password):
        return "Password must include at least one uppercase letter"
    if not re.search(r"[a-z]", password):
        return "Password must include at least one lowercase letter"
    if not re.search(r"\d", password):
        return "Password must include at least one number"
    return None


@auth_bp.route("/register", methods=["POST"])
@limiter.limit(lambda: os.getenv("RATE_LIMIT_REGISTER", "10 per minute"))
def register():
    data = request.get_json(silent=True) or {}
    raw_email = data.get("email")
    password = data.get("password")
    raw_name = data.get("name")

    if not isinstance(raw_email, str) or not isinstance(password, str):
        return jsonify({"error": "Missing email or password"}), 400

    email = raw_email.strip().lower()
    name = raw_name.strip() if isinstance(raw_name, str) else ""

    if not email or not EMAIL_REGEX.match(email):
        return jsonify({"error": "Please provide a valid email address"}), 400

    pw_error = validate_password(password)
    if pw_error:
        return jsonify({"error": pw_error}), 400

    if db_mod.db.users.find_one({"email": {"$regex": f"^{re.escape(email)}$", "$options": "i"}}):
        return jsonify({"error": "Email already exists"}), 409

    hashed_password = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())

    user_doc = {
        "email": email,
        "password": hashed_password,
        "created_at": datetime.now(timezone.utc),
    }
    if name:
        user_doc["name"] = name

    try:
        db_mod.db.users.insert_one(user_doc)
    except DuplicateKeyError:
        return jsonify({"error": "Email already exists"}), 409

    return jsonify({"success": True, "message": "User registered successfully"}), 201


@auth_bp.route("/login", methods=["POST"])
@limiter.limit(lambda: os.getenv("RATE_LIMIT_LOGIN", "10 per minute"))
def login():
    data = request.get_json(silent=True) or {}
    raw_email = data.get("email")
    password = data.get("password")

    if not isinstance(raw_email, str) or not isinstance(password, str) or not raw_email.strip() or not password:
        return jsonify({"error": "Missing email or password"}), 400

    trimmed_email = raw_email.strip()
    normalized_email = trimmed_email.lower()
    user = (
        db_mod.db.users.find_one({"email": normalized_email})
        or db_mod.db.users.find_one({"email": trimmed_email})
    )

    stored_pw = user.get("password") if user else None
    if isinstance(stored_pw, str):
        stored_pw = stored_pw.encode("utf-8")

    try:
        pw_matches = bool(user and stored_pw and bcrypt.checkpw(password.encode("utf-8"), stored_pw))
    except ValueError:
        pw_matches = False

    if not pw_matches:
        return jsonify({"error": "Invalid credentials"}), 401

    access_token = create_access_token(identity=str(user["_id"]))
    return jsonify({"success": True, "message": "Logged in", "token": access_token}), 200


@auth_bp.route("/logout", methods=["POST"])
@jwt_required(optional=True)
def logout():
    claims = get_jwt()
    jti = claims.get("jti") if claims else None
    exp = claims.get("exp") if claims else None
    if jti:
        expires_at = datetime.fromtimestamp(exp, tz=timezone.utc) if exp else datetime.now(timezone.utc)
        try:
            db_mod.db.revoked_tokens.insert_one({
                "jti": jti,
                "expires_at": expires_at,
                "revoked_at": datetime.now(timezone.utc),
            })
        except DuplicateKeyError:
            pass

    return jsonify({"success": True, "message": "Logged out"}), 200


@auth_bp.route("/me", methods=["GET"])
@jwt_required()
def get_current_user():
    user_id = get_jwt_identity()
    oid = parse_object_id(user_id)
    if oid is None:
        return jsonify({"error": "Invalid authentication token"}), 401

    user = db_mod.db.users.find_one({"_id": oid})
    if not user:
        return jsonify({"error": "User not found"}), 401

    return jsonify({
        "user_id": user_id,
        "email": user.get("email", ""),
        "name": user.get("name", ""),
    }), 200
