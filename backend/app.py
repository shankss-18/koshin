from flask import Flask, jsonify
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from dotenv import load_dotenv
from datetime import timedelta
import os
from query import query_bp
from upload import upload_bp
from auth import auth_bp
from chats import chats_bp

load_dotenv()

app = Flask(__name__)

# Allow all Vercel preview deployments + production + localhost
CORS(app, supports_credentials=True, origins=[
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    r"https://.*\.vercel\.app",
    "https://koshin.vercel.app"
])

app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(days=1)
app.config['JWT_SECRET_KEY'] = os.getenv("JWT_SECRET_KEY")
# Accept JWT from both cookies AND Authorization header for cross-origin compatibility
app.config['JWT_TOKEN_LOCATION'] = ['cookies', 'headers']
app.config['JWT_COOKIE_SECURE'] = os.getenv("JWT_COOKIE_SECURE", "true").lower() == "true"
app.config['JWT_COOKIE_CSRF_PROTECT'] = False
app.config['JWT_COOKIE_SAMESITE'] = 'None' if app.config['JWT_COOKIE_SECURE'] else 'Lax'
app.config['JWT_HEADER_NAME'] = 'Authorization'
app.config['JWT_HEADER_TYPE'] = 'Bearer'
jwt = JWTManager(app)

app.register_blueprint(query_bp)
app.register_blueprint(upload_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(chats_bp)


@app.route("/", methods=["GET", "HEAD"])
@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)