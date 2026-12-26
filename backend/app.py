from flask import Flask, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from datetime import timedelta
import os
import re
import db as db_mod
from extensions import jwt, limiter
from query import query_bp
from upload import upload_bp
from auth import auth_bp
from chats import chats_bp
from claims import claims_bp

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))


def parse_allowed_origins(raw_origins):
    origins = []
    for item in (raw_origins or "").split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        if "*" in origin:
            raise ValueError(f"Wildcard CORS origins are not permitted: {origin}")
        if not (origin.startswith("http://") or origin.startswith("https://")):
            raise ValueError(f"Invalid CORS origin scheme: {origin}")
        origins.append(origin)
    return origins


def create_app():
    app = Flask(__name__)

    default_origins = "http://localhost:5173,http://127.0.0.1:5173,https://koshin.vercel.app"
    exact_origins = parse_allowed_origins(os.getenv("ALLOWED_ORIGINS", default_origins))
    exact_origin_patterns = [re.compile(f"^{re.escape(o)}$") for o in exact_origins]
    CORS(app, supports_credentials=False, origins=exact_origin_patterns)

    jwt_secret = os.getenv("JWT_SECRET_KEY")
    if not jwt_secret:
        raise RuntimeError("JWT_SECRET_KEY environment variable must be set")

    app.config["JWT_SECRET_KEY"] = jwt_secret
    jwt_days = int(os.getenv("JWT_EXPIRES_DAYS", "30"))
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(days=jwt_days)
    # Bearer tokens only (no cookies -> no CSRF exposure)
    app.config["JWT_TOKEN_LOCATION"] = ["headers"]
    app.config["JWT_HEADER_NAME"] = "Authorization"
    app.config["JWT_HEADER_TYPE"] = "Bearer"

    max_total_mb = int(os.getenv("MAX_TOTAL_UPLOAD_MB", "25"))
    app.config["MAX_CONTENT_LENGTH"] = max_total_mb * 1024 * 1024

    jwt.init_app(app)
    limiter.init_app(app)

    @jwt.token_in_blocklist_loader
    def check_if_token_revoked(_jwt_header, jwt_payload):
        jti = jwt_payload.get("jti")
        if not jti:
            return True
        return db_mod.db.revoked_tokens.find_one({"jti": jti}) is not None

    @jwt.revoked_token_loader
    def revoked_token_callback(_jwt_header, _jwt_payload):
        return jsonify({"error": "Token has been revoked. Please log in again."}), 401

    @jwt.unauthorized_loader
    def missing_token_callback(_reason):
        return jsonify({"error": "Authentication required"}), 401

    @jwt.invalid_token_loader
    def invalid_token_callback(_reason):
        return jsonify({"error": "Invalid authentication token"}), 401

    @jwt.expired_token_loader
    def expired_token_callback(_jwt_header, _jwt_payload):
        return jsonify({"error": "Authentication token expired"}), 401

    @app.errorhandler(400)
    def bad_request(_err):
        return jsonify({"error": "Bad request"}), 400

    @app.errorhandler(404)
    def not_found(_err):
        return jsonify({"error": "Resource not found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_err):
        return jsonify({"error": "Method not allowed"}), 405

    @app.errorhandler(413)
    def payload_too_large(_err):
        return jsonify({"error": f"Upload exceeds maximum total size of {max_total_mb} MB"}), 413

    @app.errorhandler(429)
    def ratelimit_exceeded(_err):
        return jsonify({"error": "Rate limit exceeded. Please try again later."}), 429

    @app.errorhandler(500)
    def internal_server_error(_err):
        return jsonify({"error": "An internal server error occurred"}), 500

    app.register_blueprint(query_bp)
    app.register_blueprint(upload_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(chats_bp)
    app.register_blueprint(claims_bp)

    @app.route("/", methods=["GET", "HEAD"])
    @app.route("/health", methods=["GET"])
    @limiter.exempt
    def health():
        return jsonify({"status": "ok"}), 200

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
