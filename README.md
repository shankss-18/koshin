# Koshin (更)

**Koshin** (*by Zeroprof*) is a multi-user Retrieval-Augmented Generation (RAG) document Q&A and claim-checking web application with verifiable, page-highlighted PDF citations.

- **Live App:** [koshin.vercel.app](https://koshin.vercel.app)

---

## Features

- **Multi-User Isolation & Security:**
  - Exact-origin CORS policy (`ALLOWED_ORIGINS`, no wildcard patterns).
  - Bearer-only JWT authentication (`Authorization: Bearer <token>`, default 30-day expiry via `JWT_EXPIRES_DAYS`) with server-side token revocation on logout (`db.revoked_tokens`), `bcrypt` password hashing, and strong password rules (8+ chars, uppercase, lowercase, digit).
  - Every chat, file, page, chunk, message, upload job, and claim-check record is scoped by `user_id` and `chat_id`.
  - Per-endpoint rate limiting (`Flask-Limiter`), upload size & page limits, safe JSON error responses, and prompt-injection protection treating PDF text strictly as passive `<document_data>`.
- **Background PDF Ingestion, GridFS & Tesseract OCR:**
  - Additive multi-PDF uploads processed in background jobs (`queued` → `processing` → `ready` | `failed`) with single-file removal and automatic chat title generation summarizing newly uploaded documents.
  - Original PDFs stored in MongoDB GridFS and streamed securely via ownership-checked endpoints.
  - Page-by-page extraction via `PyMuPDF` (`fitz`), running **Tesseract OCR** (`pytesseract`) one page at a time on scanned pages, saving normalized word bounding boxes (`db.pages`) and surfacing low-confidence OCR warnings.
  - Optimized to fit within **512 MB RAM** (`1` Gunicorn worker, single-loaded ONNX model with thread lock, per-page OCR cleanup).
- **Hybrid Retrieval, Reranking & Compact Verified Citations:**
  - Follow-up question rewriting using conversation history (`openai/gpt-oss-20b`).
  - Hybrid search combining MongoDB Atlas `$vectorSearch` (`user_id` + `chat_id` pre-filtered) and BM25 keyword search via Reciprocal Rank Fusion (RRF), followed by semantic + lexical reranking.
  - Structured JSON answers with verbatim quote verification in Python (`Verified` / `Unverified` status), `"Not found in your documents"` fallback when evidence is insufficient, clean clickable inline `[1]`, `[2]` citations, a collapsible `Sources` footer summary, and a compact in-app **`pdfjs-dist` PDF viewer** highlighting cited quotes on the exact page.
- **Draft Claim Checking:**
  - **Check Claims** mode splits pasted drafts into atomic claims, labels each `Supported`, `Contradicted`, or `Not found` with verified evidence, and runs deterministic Python checks on numbers and dates.
- **Evaluation Harness:**
  - CLI runner (`backend/eval.py`) reporting accuracy per label, citation correctness, retrieval hit rate, OCR stats, and latency (mean / p50 / p95) on labelled JSON/JSONL datasets including scanned pages and unanswerable questions.

---

## Tech Stack

- **Frontend (`/frontend`):** React `19.2.7`, Vite `8.1.4`, Tailwind CSS `4.3.2`, `react-router-dom` `7.18.1`, `react-markdown` `10.1.0`, `remark-gfm` `4.0.1`, `pdfjs-dist` `6.5.438`.
- **Backend (`/backend`):** Flask `3.1.2`, `flask-cors` `6.0.2`, `Flask-JWT-Extended` `4.7.4`, `Flask-Limiter` `4.1.1`, `bcrypt` `5.0.0`, `gunicorn` `27.0.1`.
- **Database & Vector Search:** MongoDB Atlas (`pymongo[srv]` `4.17.0`), GridFS, Atlas Vector Search (`$vectorSearch`).
- **PDF, OCR & AI:** `PyMuPDF` `1.27.2`, `pypdf` `6.10.2`, `pytesseract` `0.3.13`, `pillow` `12.1.1`, Tesseract OCR (`tesseract-ocr`), local ONNX `all-MiniLM-L6-v2` (`onnxruntime` `1.27.0`, `tokenizers` `0.22.2`, `numpy` `2.4.2`), `groq` `0.37.1` (`openai/gpt-oss-20b` & `openai/gpt-oss-120b`).

---

## MongoDB Atlas Vector Search Index

Create a Vector Search index named `vector_index` on database `ragchatbot`, collection `chunks`:

```json
{
  "fields": [
    { "type": "vector", "path": "embedding", "numDimensions": 384, "similarity": "cosine" },
    { "type": "filter", "path": "user_id" },
    { "type": "filter", "path": "chat_id" }
  ]
}
```

---

## Environment Variables (`backend/.env`)

Copy `backend/.env.example` to `backend/.env` (never commit `.env`):

```env
MONGO_URL=mongodb+srv://<username>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
JWT_SECRET_KEY=replace-with-a-random-32-plus-character-secret
GROQ_API_KEY=gsk_your_groq_api_key
ALLOWED_ORIGINS=http://localhost:5173,https://koshin.vercel.app
```

Optional overrides: `MONGO_DB_NAME`, `JWT_EXPIRES_DAYS` (default `30`), `ATLAS_VECTOR_INDEX_NAME` (default `vector_index`), `MAX_FILE_SIZE_MB` (default `10`), `MAX_TOTAL_UPLOAD_MB` (default `25`), `MAX_PDF_PAGES` (default `50`), `MAX_FILES_PER_CHAT` (default `20`), `OCR_MIN_NATIVE_CHARS` (default `40`), `OCR_DPI` (default `200`), `OCR_LOW_CONFIDENCE_THRESHOLD` (default `65`).

---

## Local Development

```bash
# Backend (requires Tesseract OCR installed for scanned PDFs)
cd backend
pip install -r requirements.txt
python app.py

# Frontend
cd frontend
npm install
VITE_API_URL=http://localhost:5000 npm run dev
```

### Tests & Evaluation

```bash
# Automated backend tests
python -m pytest -v backend/tests

# Frontend lint & build
cd frontend && npm run lint && npm run build

# Evaluation CLI (sample dataset includes native + scanned pages and unanswerable cases)
python backend/eval.py --dataset backend/eval_sample.json
python backend/eval.py --dataset backend/eval_sample.json --mock
```

---

## Deployment (Render Docker + Vercel)

- **Render (Backend):** Set Root Directory to `backend`, Runtime to **Docker** (uses `backend/Dockerfile`, which pre-installs `tesseract-ocr` and pre-bakes the ONNX `all-MiniLM-L6-v2` model at build time and binds `gunicorn` to `$PORT` with 1 worker), and set `MONGO_URL`, `JWT_SECRET_KEY`, `GROQ_API_KEY`, and `ALLOWED_ORIGINS=https://koshin.vercel.app`.
- **Vercel (Frontend):** Set Root Directory to `frontend`, Build Command `npm run build`, Output Directory `dist`, and `VITE_API_URL` to your Render service URL.
