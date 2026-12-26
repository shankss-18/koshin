# Koshin (更)

**Koshin** (*by Zeroprof*) is a multi-user Retrieval-Augmented Generation (RAG) document Q&A and claim-checking system with verifiable, page-highlighted PDF citations.

- **Live App:** [koshin.vercel.app](https://koshin.vercel.app)

---

## Features

- **Multi-User Isolation & Security:**
  - Exact-origin CORS policy (`ALLOWED_ORIGINS`, no wildcard regexes).
  - Bearer-only JWT authentication (`Authorization: Bearer <token>`) with server-side token revocation on logout (`db.revoked_tokens`), `bcrypt` password hashing, and strong password rules (8+ characters with uppercase, lowercase, and digit).
  - Every chat, file, page, chunk, message, upload job, and claim-check record is strictly scoped by `user_id` and `chat_id`.
  - Per-endpoint rate limiting (`Flask-Limiter`), upload size & page limits, safe JSON error responses, and prompt-injection defenses treating PDF text strictly as inert `<document_data>`.
- **Background PDF Ingestion + GridFS + Tesseract OCR:**
  - Additive multi-PDF uploads processed asynchronously (`queued` → `processing` → `ready` | `failed`) with single-file deletion.
  - Original PDFs stored in MongoDB GridFS and streamed securely via ownership-checked endpoints.
  - Page-by-page extraction via `PyMuPDF`, falling back to **Tesseract OCR** (`pytesseract`) on scanned pages, storing normalized word bounding boxes (`db.pages`) and surfacing low-confidence OCR warnings.
- **Hybrid Retrieval, Reranking & Verified Citations:**
  - Follow-up question rewriting using chat history (`openai/gpt-oss-20b`).
  - Hybrid search combining MongoDB Atlas `$vectorSearch` (with `user_id` + `chat_id` pre-filtering) and BM25 keyword search via Reciprocal Rank Fusion (RRF), followed by semantic + lexical reranking.
  - Structured JSON answers with verbatim quote verification in Python (`Verified` / `Unverified` badges), `"Not found in your documents"` fallback when evidence is insufficient, numbered inline citations (`[1]`, `[2]`), and an in-app **`pdfjs-dist` PDF viewer** highlighting the exact cited quote on the page.
- **Draft Claim Checking:**
  - Paste any draft in **Check Claims** mode to split it into atomic claims, label each `Supported`, `Contradicted`, or `Not found` with verified evidence, and run deterministic Python checks on numbers and dates.
- **Evaluation Harness:**
  - CLI evaluation script (`backend/eval.py`) reporting accuracy per label, citation correctness, retrieval hit rate, OCR coverage, and latency (mean / p50 / p95) on labelled JSON/JSONL test suites including scanned pages and unanswerable questions.

---

## Tech Stack

### Frontend (`/frontend`)
- **Framework:** React `19.2.7` + Vite `8.1.4`
- **Styling:** Tailwind CSS `4.3.2` + `@tailwindcss/typography`
- **Routing & Rendering:** `react-router-dom` `7.18.1`, `react-markdown` `10.1.0`, `remark-gfm` `4.0.1`
- **PDF Viewer:** `pdfjs-dist` `6.5.438`

### Backend (`/backend`)
- **API & Security:** Flask `3.1.2`, `flask-cors` `6.0.2`, `Flask-JWT-Extended` `4.7.4`, `Flask-Limiter` `4.1.1`, `bcrypt` `5.0.0`, `gunicorn` `27.0.1`
- **Database & Storage:** MongoDB Atlas (`pymongo[srv]` `4.17.0`) + GridFS + Atlas Vector Search
- **PDF & OCR:** `PyMuPDF` `1.27.2`, `pypdf` `6.10.2`, `pytesseract` `0.3.13`, `pillow` `12.1.1`, Tesseract OCR (`tesseract-ocr`)
- **Embeddings & LLM:** Local ONNX `all-MiniLM-L6-v2` (`onnxruntime` `1.27.0`, `tokenizers` `0.22.2`, `numpy` `2.4.2`), `groq` `0.37.1` (`openai/gpt-oss-20b` & `openai/gpt-oss-120b`)

---

## Architecture & Data Flow

1. **Auth & Isolation:** Clients log in via `POST /login` and receive a Bearer JWT (`db.revoked_tokens` blocks logged-out tokens). Every DB read/write filters by `user_id`.
2. **Async Ingestion & OCR:** `POST /chats/<chat_id>/upload` validates limits (`MAX_FILE_SIZE_MB`, `MAX_TOTAL_UPLOAD_MB`, `MAX_PDF_PAGES`, `MAX_FILES_PER_CHAT`), queues a job in `db.upload_jobs` (`202 Accepted`), runs `extract_pdf_pages_with_ocr` (PyMuPDF + Tesseract fallback), stores original PDF bytes in GridFS, saves word boxes in `db.pages`, saves file metadata in `db.files`, and stores chunk embeddings in `db.chunks`.
3. **Hybrid Retrieval & Quote Verification:** `POST /chats/<chat_id>/query` rewrites follow-ups from `db.messages` (sorted deterministically by `created_at, seq`), fuses Atlas `$vectorSearch` + BM25 via RRF, reranks candidates, asks `openai/gpt-oss-120b` for structured JSON (`chunk_id` + `quote`), and verifies every quote verbatim in Python before returning numbered citations and `Verified`/`Unverified` badges.
4. **Claim Checking:** `POST /chats/<chat_id>/check-claims` splits a draft into single claims, retrieves evidence per claim, verifies quotes, runs deterministic Python number/date comparison (`check_numbers_and_dates`), and persists results in `db.claim_checks`.

---

## MongoDB Atlas Vector Search Index Setup

Create a Vector Search index on `ragchatbot.chunks` (default name `vector_index`, configurable via `ATLAS_VECTOR_INDEX_NAME`):

```json
{
  "fields": [
    {
      "type": "vector",
      "path": "embedding",
      "numDimensions": 384,
      "similarity": "cosine"
    },
    {
      "type": "filter",
      "path": "user_id"
    },
    {
      "type": "filter",
      "path": "chat_id"
    }
  ]
}
```

---

## API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :---: | :--- |
| `GET`, `HEAD` | `/`, `/health` | No | Health check |
| `POST` | `/register`, `/login`, `/logout` | `/logout` | User registration, Bearer JWT login, token revocation |
| `GET` | `/me` | Yes | Current user profile |
| `POST`, `GET` | `/chats` | Yes | Create / list user's chats |
| `GET`, `PATCH`, `DELETE` | `/chats/<chat_id>` | Yes | Get chat + files + active jobs, rename, or cascade-delete |
| `GET` | `/chats/<chat_id>/messages` | Yes | Ordered chat messages (`created_at, seq`) with verified sources |
| `POST` | `/chats/<chat_id>/upload` | Yes | Enqueue additive PDF upload (`202` + `job_id`) |
| `GET` | `/chats/<chat_id>/upload/<job_id>` | Yes | Poll upload job (`queued` / `processing` / `ready` / `failed`) |
| `GET`, `DELETE` | `/chats/<chat_id>/files`, `.../<file_id>` | Yes | List chat files or delete one file + its GridFS/pages/chunks |
| `GET` | `/chats/<chat_id>/files/<file_id>/pdf` | Yes | Stream original PDF from GridFS |
| `GET` | `/chats/<chat_id>/files/<file_id>/pages/<page_num>` | Yes | Get page word bounding boxes & OCR confidence metadata |
| `POST` | `/chats/<chat_id>/query` | Yes | Run hybrid RAG Q&A with verified citations |
| `POST`, `GET` | `/chats/<chat_id>/check-claims`, `/claim-checks` | Yes | Split & verify draft claims + list saved reports |

---

## Local Setup & Docker

### Environment Variables (`backend/.env`)

```env
MONGO_URL=mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
MONGO_DB_NAME=ragchatbot
JWT_SECRET_KEY=replace-with-random-secret-at-least-32-chars
GROQ_API_KEY=gsk_your_groq_api_key
ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,https://koshin.vercel.app
ATLAS_VECTOR_INDEX_NAME=vector_index

# Optional limits & overrides
MAX_FILE_SIZE_MB=10
MAX_TOTAL_UPLOAD_MB=25
MAX_PDF_PAGES=50
MAX_FILES_PER_CHAT=20
OCR_MIN_NATIVE_CHARS=40
OCR_DPI=200
OCR_LOW_CONFIDENCE_THRESHOLD=65
GROQ_DECOMPOSE_MODEL=openai/gpt-oss-20b
GROQ_CHAT_MODEL=openai/gpt-oss-120b
```

### Run Locally

```bash
# Backend (requires Tesseract OCR installed for scanned PDFs)
cd backend
pip install -r requirements.txt
python app.py

# Frontend
cd frontend
npm install
npm run dev
```

### Run Backend with Docker (Includes Tesseract OCR)

```bash
cd backend
docker build -t koshin-backend .
docker run -p 10000:10000 --env-file .env koshin-backend
```

---

## Evaluation (`backend/eval.py`)

Run against the included sample dataset (`backend/eval_sample.json`, containing native + scanned pages, unanswerable questions, and claims) or your own labelled JSON/JSONL file:

```bash
# With live Groq API (requires GROQ_API_KEY in backend/.env or environment)
python backend/eval.py --dataset backend/eval_sample.json --output eval_report.json

# Offline deterministic smoke test
python backend/eval.py --dataset backend/eval_sample.json --mock
```

### Running Tests

```bash
python -m pytest -v backend/tests
cd frontend && npm run lint && npm run build
```
