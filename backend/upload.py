from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required, get_jwt_identity
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_chroma import Chroma
from werkzeug.utils import secure_filename
from utility import get_embedding_model, get_vectorstore_dir, parse_object_id
import os, shutil, tempfile
from db import db

upload_bp = Blueprint("upload", __name__)


@upload_bp.route("/chats/<chat_id>/upload", methods=["POST"])
@jwt_required()
def upload(chat_id):
    user_id = get_jwt_identity()
    oid = parse_object_id(chat_id)
    if oid is None:
        return jsonify({"error": "Invalid chat ID"}), 400

    chat = db.chats.find_one({"_id": oid, "user_id": user_id})
    if not chat:
        return jsonify({"error": "Chat not found"}), 404

    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        return jsonify({"error": "No files provided"}), 400

    for file in files:
        orig_name = os.path.basename(file.filename)
        if not orig_name.lower().endswith(".pdf"):
            return jsonify({"error": f"Unsupported file '{orig_name}'. Only PDF files are supported."}), 400

    temp_dir = tempfile.mkdtemp()
    try:
        all_pages = []
        filenames = []

        for idx, file in enumerate(files):
            orig_name = os.path.basename(file.filename)
            safe_name = secure_filename(orig_name) or f"document_{idx}.pdf"
            path = os.path.join(temp_dir, f"{idx}_{safe_name}")
            file.save(path)
            filenames.append(orig_name)

            try:
                loader = PyPDFLoader(path)
                pages = loader.load()
            except Exception as e:
                return jsonify({"error": f"Failed to read PDF '{orig_name}': {str(e)}"}), 400

            for page in pages:
                page.metadata["source"] = orig_name
            all_pages.extend(pages)

        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1200,
            chunk_overlap=400,
            separators=["\n\n", "\n", ". ", " "]
        )
        chunks = [c for c in text_splitter.split_documents(all_pages) if c.page_content and c.page_content.strip()]
        if not chunks:
            return jsonify({
                "error": "Could not extract any text from the uploaded PDF(s). Please ensure they contain selectable text."
            }), 400

        embedding_model = get_embedding_model()
        persist_dir = get_vectorstore_dir(chat_id)
        collection_name = f"chat_{chat_id}"

        if os.path.exists(persist_dir) and len(os.listdir(persist_dir)) > 0:
            vector_store = Chroma(
                embedding_function=embedding_model,
                persist_directory=persist_dir,
                collection_name=collection_name
            )
            vector_store.reset_collection()
            vector_store.add_documents(chunks)
        else:
            os.makedirs(os.path.dirname(persist_dir), exist_ok=True)
            Chroma.from_documents(
                embedding=embedding_model,
                documents=chunks,
                persist_directory=persist_dir,
                collection_name=collection_name
            )

        db.chats.update_one(
            {"_id": oid},
            {"$set": {"files": filenames}}
        )
        return jsonify({"message": "success", "files": filenames}), 200
    except Exception as e:
        print(e)
        return jsonify({"error": str(e)}), 500
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
