import gridfs
from pymongo import MongoClient, ASCENDING, DESCENDING, TEXT
from dotenv import load_dotenv
import os

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

uri = os.getenv("MONGO_URL")
db_name = os.getenv("MONGO_DB_NAME", "ragchatbot")

client = MongoClient(uri) if uri else MongoClient("mongodb://localhost:27017", serverSelectionTimeoutMS=2000)
db = client.get_database(db_name)


def get_gridfs(database):
    """Return a GridFS instance bound to the given database."""
    return gridfs.GridFS(database)


def ensure_indexes(database):
    """Create database indexes idempotently for isolation, query speed, and uniqueness."""
    database.users.create_index([("email", ASCENDING)], unique=True, name="uniq_users_email")
    database.chats.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)], name="idx_chats_user_created")
    database.files.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("created_at", ASCENDING)],
        name="idx_files_user_chat_created",
    )
    database.pages.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("file_id", ASCENDING), ("page", ASCENDING)],
        name="idx_pages_user_chat_file_page",
    )
    database.chunks.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("file_id", ASCENDING), ("chunk_index", ASCENDING)],
        name="idx_chunks_user_chat_file",
    )
    database.chunks.create_index([("text", TEXT)], name="idx_chunks_text")
    database.messages.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("created_at", ASCENDING), ("seq", ASCENDING)],
        name="idx_messages_user_chat_order",
    )
    database.upload_jobs.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_jobs_user_chat_created",
    )
    database.claim_checks.create_index(
        [("user_id", ASCENDING), ("chat_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_claim_checks_user_chat_created",
    )
    database.revoked_tokens.create_index([("jti", ASCENDING)], unique=True, name="uniq_revoked_jti")
    database.revoked_tokens.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0, name="ttl_revoked_tokens")


if uri and os.getenv("SKIP_INDEX_INIT", "false").lower() != "true":
    try:
        ensure_indexes(db)
    except Exception as exc:
        print(f"Warning: could not initialize MongoDB indexes at startup: {exc}")
