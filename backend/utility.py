from groq import Groq
import os, math, time, re, struct
from bson import ObjectId
from langchain_core.embeddings import Embeddings
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Cache the embedding model so it's loaded only once per process (not per request)
_embedding_model = None


class ChromaONNXEmbeddings(Embeddings):
    """Local ONNX all-MiniLM-L6-v2 embeddings via ChromaDB (no PyTorch, no paid API)."""

    def __init__(self, batch_size=32):
        self._ef = DefaultEmbeddingFunction()
        self._batch_size = batch_size

    def embed_documents(self, texts):
        if not texts:
            return []
        embeddings = []
        for i in range(0, len(texts), self._batch_size):
            batch = texts[i:i + self._batch_size]
            embeddings.extend([float(x) for x in vec] for vec in self._ef(batch))
        return embeddings

    def embed_query(self, text):
        return [float(x) for x in self._ef([text])[0]]


def get_vectorstore_dir(chat_id):
    return os.path.join(BASE_DIR, "vectorstores", str(chat_id))


def parse_object_id(value):
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        return None
    return ObjectId(value)


def get_embedding_model():
    global _embedding_model
    if _embedding_model is None:
        # Uses ChromaDB's built-in ONNX all-MiniLM-L6-v2 (384-dim, no PyTorch, no API credits required)
        _embedding_model = ChromaONNXEmbeddings()
    return _embedding_model


def sanitize_metadata(meta):
    clean = {}
    for k, v in (meta or {}).items():
        if isinstance(v, (str, int, float, bool)):
            clean[str(k)] = v
        elif v is not None:
            clean[str(k)] = str(v)
    return clean


def pack_embedding(vec):
    return struct.pack(f"{len(vec)}f", *vec)


def unpack_embedding(val):
    if isinstance(val, (bytes, bytearray)):
        return list(struct.unpack(f"{len(val) // 4}f", val))
    if isinstance(val, list):
        return val
    return None


def save_chunks_to_db(db, chat_id, chunks, embeddings):
    db.chunks.delete_many({"chat_id": chat_id})
    docs = [
        {
            "chat_id": chat_id,
            "idx": idx,
            "text": chunk.page_content,
            "metadata": sanitize_metadata(chunk.metadata),
            "embedding": pack_embedding(emb),
        }
        for idx, (chunk, emb) in enumerate(zip(chunks, embeddings))
    ]
    if docs:
        db.chunks.insert_many(docs)


def build_vectorstore(chat_id, embedding_model, texts, metadatas, embeddings):
    from langchain_chroma import Chroma

    persist_dir = get_vectorstore_dir(chat_id)
    os.makedirs(persist_dir, exist_ok=True)
    collection_name = f"chat_{chat_id}"

    vector_store = Chroma(
        embedding_function=embedding_model,
        persist_directory=persist_dir,
        collection_name=collection_name,
    )
    vector_store.reset_collection()

    batch_size = 200
    for start in range(0, len(texts), batch_size):
        end = start + batch_size
        batch_ids = [str(i) for i in range(start, min(end, len(texts)))]
        vector_store._collection.add(
            ids=batch_ids,
            documents=texts[start:end],
            metadatas=metadatas[start:end],
            embeddings=embeddings[start:end],
        )
    return vector_store


def has_chat_documents(db, chat_id):
    persist_dir = get_vectorstore_dir(chat_id)
    if os.path.exists(persist_dir) and len(os.listdir(persist_dir)) > 0:
        return True
    return db.chunks.find_one({"chat_id": chat_id}) is not None


def get_or_restore_vectorstore(db, chat_id):
    from langchain_chroma import Chroma

    persist_dir = get_vectorstore_dir(chat_id)
    collection_name = f"chat_{chat_id}"

    if os.path.exists(persist_dir) and len(os.listdir(persist_dir)) > 0:
        embedding_model = get_embedding_model()
        vector_store = Chroma(
            embedding_function=embedding_model,
            persist_directory=persist_dir,
            collection_name=collection_name,
        )
        if vector_store._collection.count() > 0:
            return vector_store

    chunk_docs = list(db.chunks.find({"chat_id": chat_id}).sort("idx", 1))
    if not chunk_docs:
        return None

    embedding_model = get_embedding_model()
    texts = [d["text"] for d in chunk_docs]
    metadatas = [sanitize_metadata(d.get("metadata")) for d in chunk_docs]
    embeddings = [unpack_embedding(d.get("embedding")) for d in chunk_docs]

    if any(e is None for e in embeddings):
        embeddings = embedding_model.embed_documents(texts)

    return build_vectorstore(chat_id, embedding_model, texts, metadatas, embeddings)


def _get_groq_client():
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY is not configured")
    return Groq(api_key=api_key)


def decompose_query(query):
    groq_client = _get_groq_client()
    model = os.getenv("GROQ_DECOMPOSE_MODEL", "openai/gpt-oss-20b")
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content":
            f"Split this question into a numbered list of simple, independent sub-questions. "
            f"If it's already a single simple question, just return it as-is.\n\nQuestion: {query}"}],
        "temperature": 0,
    }
    if "gpt-oss" in model:
        kwargs["reasoning_effort"] = "low"

    try:
        resp = groq_client.chat.completions.create(**kwargs)
    except Exception:
        return [query]

    content = resp.choices[0].message.content or ""
    lines = content.split("\n")
    sub_qs = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        cleaned = re.sub(r"^\s*(?:\d+[.)]\s+|[-*•]\s+)", "", stripped).strip()
        if cleaned and not cleaned.lower().startswith("here are"):
            sub_qs.append(cleaned)
    return sub_qs or [query]


def retrieve_for_query(query, vector_store, k=4):
    sub_questions = decompose_query(query)
    seen = set()
    all_chunks = []
    for sq in sub_questions:
        results = vector_store.similarity_search(sq, k=k)
        for r in results:
            key = r.page_content[:120]
            if key not in seen:
                seen.add(key)
                all_chunks.append(r)
    return all_chunks


def askQuery(query, chatHistory, vector_store):
    start = time.time()
    groq_client = _get_groq_client()
    retrived_chunks = retrieve_for_query(query, vector_store)
    context_text = "\n\n".join(
        f"[Source: {doc.metadata.get('source')} | Page: {(doc.metadata.get('page') + 1) if isinstance(doc.metadata.get('page'), int) else doc.metadata.get('page')}]\n{doc.page_content}"
        for doc in retrived_chunks
    )
    history_text = "\n\n".join(chatHistory[-12:])

    prompt = f"""You are Koshin, an AI assistant built by Zeroprof — a company that specialises in building AI-powered support tools grounded in user-uploaded documents.

    Your role is to answer questions based solely on the documents the user has uploaded. You are helpful, precise, and conversational.

    Guidelines:
    - Introduce yourself as Koshin when asked who you are. You may mention that Koshin is a product by Zeroprof.
    - Answer conversationally, like a knowledgeable colleague, not like a formal report.
    - Use markdown formatting where it helps readability: **bold** for key terms, bullet points or numbered lists for multiple items, short paragraphs instead of dense blocks of text.
    - Never reveal internal file paths, system details, or anything about how documents are stored — only refer to documents by their filename.
    - If the context doesn't contain enough information to answer, say so clearly instead of guessing.
    - Keep answers focused and avoid unnecessary repetition of the question.

    Context from documents:
    {context_text}

    Recent conversation:
    {history_text}

    Question: {query}

    Answer:"""

    chat_model = os.getenv("GROQ_CHAT_MODEL", "openai/gpt-oss-120b")
    response = groq_client.chat.completions.create(
        model=chat_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3
    )

    answer = response.choices[0].message.content or ""
    end = time.time()
    timeTaken = math.floor((end - start) * 10) / 10
    return answer, timeTaken
