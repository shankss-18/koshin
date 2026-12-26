# Koshin (更)

**Koshin** (*by Zeroprof*) is a multi-user Retrieval-Augmented Generation (RAG) document Q&A and factual claim-checking system with **verifiable, page-highlighted PDF citations**.

Every factual statement generated during Q&A or claim verification must cite a retrieved chunk ID and an exact verbatim substring verified in Python code before it is trusted—and clicking any citation opens the original PDF from MongoDB GridFS at the exact page with matching word bounding boxes highlighted in-app.

- **Live Web App:** [https://koshin.vercel.app](https://koshin.vercel.app)

---

## Table of Contents

1. [Core Capabilities](#core-capabilities)
2. [System Architecture](#system-architecture)
3. [End-to-End Data Flows](#end-to-end-data-flows)
4. [Security & Multi-User Isolation](#security--multi-user-isolation)
5. [Database Schema & Indexes](#database-schema--indexes)
6. [REST API Reference](#rest-api-reference)
7. [Tech Stack](#tech-stack)
8. [Repository Structure](#repository-structure)
9. [Environment Variables](#environment-variables)
10. [Local Development](#local-development)
11. [Testing & Evaluation (`eval.py`)](#testing--evaluation-evalpy)
12. [Production Deployment (Render Docker + Vercel + MongoDB Atlas)](#production-deployment-render-docker--vercel--mongodb-atlas)

---

## Core Capabilities

- **Multi-User Workspace & Strict Isolation:** Every user owns isolated chats, uploaded PDFs, page OCR records, vector chunks, Q&A message histories, upload jobs, and claim-check audits scoped by `(user_id, chat_id)`.
- **Additive Multi-PDF Ingestion + Automatic Chat Titling:** Users can attach multiple PDFs to a chat incrementally (without wiping previous files) or remove individual documents cleanly. Uploading into an untitled chat (`"New Chat"`) automatically generates a concise 3–6 word title summarizing the uploaded documents.
- **Native + Scanned PDF Pipeline (GridFS + Tesseract OCR):** Original PDF binaries are stored in MongoDB GridFS. Each page is parsed natively via `PyMuPDF` (`fitz`); scanned pages below `OCR_MIN_NATIVE_CHARS` (default `40`) automatically run **Tesseract OCR** (`pytesseract`) one page at a time, storing normalized `[x0, y0, x1, y1]` word bounding boxes and surfacing per-page low-confidence warnings (`avg < 65%`).
- **Hybrid Search, Reranking & Follow-Up Rewriting:** Combines history-aware follow-up rewriting, query decomposition, MongoDB Atlas `$vectorSearch` (`384`-dim ONNX `all-MiniLM-L6-v2` embeddings), and BM25 lexical search fused with Reciprocal Rank Fusion (RRF), then reranks candidates using semantic cosine similarity, unigram recall, bigram recall, exact phrase bonus, and RRF rank.
- **Code-Verified Citations & Clickable PDF Highlighting:** LLMs output structured JSON (`answer_found`, `statements`, `chunk_id`, verbatim `quote`). Python normalizes Unicode punctuation/hyphens/ligatures, PDF line-break wraps, and leading/trailing ellipses (`verify_quote_in_chunk` & `resolve_chunk_for_quote`), refuses unsupported questions (`"Not found in your documents — insufficient information or no proper evidence."`), and strips unverified fragments when verified backing exists.
- **Draft Claim Verification (`Check Claims` mode):** Splits a pasted draft (up to 15,000 chars / 25 claims) into single atomic claims, evaluates each as `Supported`, `Contradicted`, or `Not found` with verified quotes, and deterministically compares extracted dates and numbers (including currencies `$€£₹`, percentages, and `k`/`m`/`b` scale suffixes) in Python (`check_numbers_and_dates`).
- **512 MB RAM Container Footprint:** Built cleanly for Render's 512 MB free/starter Docker instance (`1` Gunicorn worker, lazy-singleton ONNX Runtime session loaded under a thread lock with `intra_op_num_threads=1`, pre-baked ONNX weights at image build time, and per-page pixmap/PDF-byte release).

---

## System Architecture

```mermaid
flowchart LR
    U["React 19 + Vite SPA (Vercel)<br/>pdfjs-dist Viewer | Bearer Auth"] -->|HTTPS + Exact Origin CORS| API["Flask 3.1.2 API (Render Docker / Gunicorn)<br/>JWT + Flask-Limiter"]

    subgraph Ingestion ["Async PDF Upload Pipeline (ThreadPoolExecutor)"]
        API -->|POST /upload -> 202 queued| Q["Background Worker"]
        Q -->|Per-page native or Tesseract OCR| OCR["ocr.py (PyMuPDF + pytesseract)"]
        Q -->|Original PDF Binary| GFS["MongoDB GridFS"]
        Q -->|RecursiveCharacterTextSplitter 1200/400 + ONNX MiniLM-L6-v2| EMB["384-d Embeddings"]
    end

    subgraph RAG ["Verifiable Q&A & Claim Checking"]
        API -->|POST /query or /check-claims| RET["Hybrid Retrieval (utility.py)<br/>Rewrite + Decompose + Vector + BM25 + RRF + Rerank"]
        RET -->|$vectorSearch filtered by user_id & chat_id| MDB[("MongoDB Atlas<br/>ragchatbot DB")]
        RET --> LLM["Groq API<br/>openai/gpt-oss-20b (rewrite/split)<br/>openai/gpt-oss-120b (JSON verify)"]
        LLM --> VER["Deterministic Verifiers<br/>verify_quote_in_chunk()<br/>check_numbers_and_dates()"]
    end

    Q -->|Pages, Words, Chunks| MDB
    VER -->|Verified Statements & Audit| MDB
```

---

## End-to-End Data Flows

### 1. PDF Upload, OCR & Embedding Pipeline (`upload.py` & `ocr.py`)

1. `POST /chats/<chat_id>/upload` validates ownership, file extensions (`.pdf`), non-empty payloads, per-file cap (`MAX_FILE_SIZE_MB=10`), total batch cap (`MAX_TOTAL_UPLOAD_MB=25`), per-chat file cap (`MAX_FILES_PER_CHAT=20`), and PDF readability/page cap (`MAX_PDF_PAGES=50`).
2. Inserts an `upload_jobs` record (`status: "queued"`), submits `_process_upload_job` to `UPLOAD_EXECUTOR` (`max_workers=1` by default), and returns HTTP `202` with `job_id`.
3. The frontend polls `GET /chats/<chat_id>/upload/<job_id>` while status transitions through `queued` → `processing` → `ready` (or `failed`).
4. For each PDF:
   - `extract_pdf_pages_with_ocr` opens the bytes with `PyMuPDF` (`fitz`).
   - If `len(native_text) >= OCR_MIN_NATIVE_CHARS` (`40`), word bounding boxes are normalized to `[0.0, 1.0]` directly from `page.get_text("words")`.
   - Otherwise, a single page pixmap is rendered at `OCR_DPI` (`200` DPI), processed via `pytesseract.image_to_data` (`OCR_LANG="eng"`), reconstructed line-by-line, and scored for mean word confidence (`low_confidence` flagged if `< 65%` or empty); pixmap memory is freed immediately with `gc.collect()`.
   - Non-empty page texts are split with `RecursiveCharacterTextSplitter` (`chunk_size=1200`, `chunk_overlap=400`, separators `["\n\n", "\n", ". ", " "]`).
   - Original PDF bytes are saved to MongoDB **GridFS**, and raw bytes are immediately released from memory.
   - All chunk texts are embedded once in batches of `16` using local ONNX `all-MiniLM-L6-v2` (`384` dimensions, L2-normalized mean pooling) and inserted into `db.files`, `db.pages`, and `db.chunks`.
   - If the chat title is still `"New Chat"`, `generate_chat_title_from_docs` calls `GROQ_DECOMPOSE_MODEL` (`openai/gpt-oss-20b`) on sample chunk excerpts to auto-name the chat.
   - On any exception, GridFS objects and partial `files`/`pages`/`chunks` records are rolled back cleanly.

### 2. Hybrid Retrieval & Verifiable Q&A (`query.py` & `utility.py`)

```mermaid
sequenceDiagram
    participant C as React Client
    participant F as Flask /query
    participant U as utility.py
    participant M as MongoDB Atlas
    participant G as Groq LLM

    C->>F: POST /chats/:id/query {query}
    F->>M: Fetch last 12 messages (created_at, seq)
    F->>U: askQuery(db, user_id, chat_id, query, history)
    U->>G: rewrite_query_with_history() [gpt-oss-20b]
    U->>G: decompose_query() [<= 3 sub-queries]
    par Vector Search & BM25 per Sub-Query
        U->>M: chunks.aggregate($vectorSearch pre-filtered by user_id & chat_id)
        U->>U: keyword_search_chunks() [BM25 k1=1.5, b=0.75 + phrase bonus]
    end
    U->>U: RRF Fusion (rrf_k=60, top 16) -> rerank_chunks() -> top 8
    U->>G: Structured JSON Q&A [gpt-oss-120b, <document_data> delimited chunks]
    U->>U: verify_quote_in_chunk() + resolve_chunk_for_quote()
    alt Zero verified statements
        U-->>F: answer_found=False ("Not found in your documents — insufficient information or no proper evidence.")
    else Has verified statements
        U-->>F: Verified medium-length statements + [1],[2] sources
    end
    F->>M: Atomic $inc message_seq (+2), insert user + assistant msgs
    F-->>C: 200 JSON {answer, answer_found, statements, sources}
```

- **Reranking Score (`rerank_chunks`):**
  $$\text{score} = 0.45 \cdot \text{cosine} + 0.25 \cdot \text{unigram\_recall} + 0.15 \cdot \text{bigram\_recall} + 0.15 \cdot \text{RRF}_{\text{norm}} + 0.15 \cdot \mathbb{I}[\text{exact\_phrase}]$$
- **Strict Quote Verification (`verify_quote_in_chunk` & `resolve_chunk_for_quote`):**
  - Normalizes Unicode curly quotes, non-breaking/en/em/minus dashes (`\u2010`–`\u2015`, `\u2212`, `\u00ad`), typographic ligatures (`ﬀ`, `ﬁ`, `ﬂ`, `ﬃ`, `ﬄ`), and PDF line-break hyphenations (matching both `deep-\nspace` → `deep-space` and `inter-\nnational` → `international`), as well as leading/trailing `...` / `…`.
  - If a quote matches verbatim inside another retrieved chunk from the **exact same `file_id` and `page`**, `resolve_chunk_for_quote` corrects overlapping-chunk `chunk_id` attribution mistakes without inventing citations.
  - Unknown `chunk_id` values or ungrounded quotes fail verification (`verified: false`, `status: "unverified"`). When at least one statement is verified, stray unverified fragments are removed; if zero statements verify, the entire response refuses with `answer_found: false`.

### 3. Draft Claim Checking (`claims.py`)

1. `POST /chats/<chat_id>/check-claims` validates `draft` (`<= MAX_CLAIM_DRAFT_CHARS`, default `15000`).
2. `split_draft_into_claims` uses `GROQ_DECOMPOSE_MODEL` (`openai/gpt-oss-20b`, capped at `MAX_CLAIMS_PER_CHECK=25`, with deterministic regex sentence-split fallback) to resolve pronouns and isolate atomic factual claims.
3. For each claim, `_verify_single_claim`:
   - Retrieves top `6` chunks via `retrieve_for_query`.
   - Prompts `GROQ_CHAT_MODEL` (`openai/gpt-oss-120b`, `temperature=0.0`, `reasoning_effort="low"`) for `label` (`Supported` | `Contradicted` | `Not found`), concise explanation, and verbatim evidence quotes.
   - Verifies each quote via `resolve_chunk_for_quote`; any `Supported` or `Contradicted` verdict lacking at least one verified quote is downgraded to **`Not found`**.
   - Runs **`check_numbers_and_dates`** deterministically in Python (`extract_dates` supports `YYYY-MM-DD`, `Month DD, YYYY`, `DD Month YYYY`, `DD/MM/YYYY`, `Month YYYY`, standalone years; `extract_numbers` parses integers, decimals, commas, currencies `$€£₹`, percentages `%`/`percent`, and scale suffixes `k`/`m`/`b`):
     - Numeric/date mismatch + `Supported` → overridden to **`Contradicted`** with mismatch explanation.
     - Claim numbers/dates missing from evidence + `Supported` → downgraded to **`Not found`**.
4. Persists the report in `db.claim_checks` with `summary` counts (`total`, `Supported`, `Contradicted`, `Not found`).

### 4. In-App PDF Citation Viewer (`PdfCitationModal.jsx`)

Clicking any inline `[n]` marker or `Verified`/`Unverified` source pill opens a compact React portal modal backed by **`pdfjs-dist`**:
- Fetches the PDF binary once from `GET /chats/<chat_id>/files/<file_id>/pdf` and page OCR/native word boxes from `GET /chats/<chat_id>/files/<file_id>/pages/<page_num>`.
- Renders the PDF page to `<canvas>` and overlays amber highlight rectangles matching the cited quote (`findQuoteBoxes` tries exact contiguous token spans first, falling back to a `>= 60%` token-hit window).
- Supports `Prev` / `Next` page navigation while cleanly destroying active `pdf.js` render tasks and document handles (`loadingTask.destroy()` / `doc.destroy()`) on close.

---

## Security & Multi-User Isolation

| Control | Implementation Details |
| :--- | :--- |
| **CORS Origin Allowlist** | `parse_allowed_origins` (`app.py`) rejects any `*` wildcard origin or non-`http(s)://` scheme at startup and compiles exact `^...$` regex matches (`supports_credentials=False`). |
| **CSRF-Free Auth** | JWTs are accepted **strictly via HTTP `Authorization: Bearer <token>` headers** (`JWT_TOKEN_LOCATION = ["headers"]`), never cookies. |
| **Token Revocation & Expiry** | `POST /logout` inserts the token `jti` into `db.revoked_tokens` with a MongoDB TTL index (`expireAfterSeconds=0`); `JWT_EXPIRES_DAYS` defaults to `30`. |
| **Password Policy** | `validate_password` enforces `8..72` UTF-8 bytes, at least one uppercase letter, lowercase letter, and digit, hashed with `bcrypt`. |
| **Ownership Enforcement** | Every `/chats/...` query, file download, page lookup, delete, upload, query, and claim check verifies both `_id` (validated `ObjectId`) and `user_id == get_jwt_identity()`. |
| **Rate Limiting** | `Flask-Limiter` (in-memory default `120 per minute`; `RATE_LIMIT_REGISTER="10 per minute"`, `RATE_LIMIT_LOGIN="10 per minute"`, `RATE_LIMIT_UPLOAD="20 per hour"`, `RATE_LIMIT_QUERY="30 per minute"`, `RATE_LIMIT_CLAIMS="15 per minute"`). |
| **Upload Guardrails** | `app.config["MAX_CONTENT_LENGTH"]` caps HTTP body at `25 MB` (`MAX_TOTAL_UPLOAD_MB`), per-file `10 MB`, `50` pages/PDF, `20` files/chat, PDF magic/parse validation via `fitz`. |
| **Prompt-Injection Defense** | Retrieved chunk text is wrapped in `<document_data> ... </document_data>` (escaping `</document_data>` tags), and system prompts explicitly instruct models to treat document content strictly as untrusted passive data. |
| **Safe Errors** | Global Flask error handlers (`400`, `404`, `405`, `413`, `429`, `500`) return sanitized JSON errors without leaking stack traces or secrets. |

---

## Database Schema & Indexes

Database name: `MONGO_DB_NAME` (default `ragchatbot`). Startup `db.ensure_indexes(db)` idempotently creates indexes unless `SKIP_INDEX_INIT=true`:

| Collection | Purpose | Key Indexes |
| :--- | :--- | :--- |
| `users` | Account credentials & profile (`email`, `password` bcrypt hash, `name`) | `uniq_users_email` (`email` ASC, `unique=True`) |
| `chats` | User chats (`user_id`, `title`, `message_seq`, `created_at`) | `idx_chats_user_created` (`user_id` ASC, `created_at` DESC) |
| `files` | Uploaded PDF metadata, `gridfs_id`, OCR stats & warnings | `idx_files_user_chat_created` (`user_id`, `chat_id`, `created_at` ASC) |
| `pages` | Per-page text, OCR confidence, normalized `words` bounding boxes | `idx_pages_user_chat_file_page` (`user_id`, `chat_id`, `file_id`, `page` ASC) |
| `chunks` | Text chunks + `384`-dim `embedding` vectors + page metadata | `idx_chunks_user_chat_file`, `idx_chunks_text` (`TEXT`), + Atlas `vector_index` |
| `messages` | User & assistant turns with `statements`, `sources`, deterministic `seq` | `idx_messages_user_chat_order` (`user_id`, `chat_id`, `created_at` ASC, `seq` ASC) |
| `upload_jobs` | Background job state (`queued`, `processing`, `ready`, `failed`) | `idx_jobs_user_chat_created` (`user_id`, `chat_id`, `created_at` DESC) |
| `claim_checks` | Saved draft claim verification runs (`draft`, `claims`, `summary`) | `idx_claim_checks_user_chat_created` (`user_id`, `chat_id`, `created_at` DESC) |
| `revoked_tokens` | Logged-out JWT `jti` blocklist with auto-expiry | `uniq_revoked_jti` (`unique=True`), `ttl_revoked_tokens` (`expires_at`, TTL `0`) |
| `fs.files` / `fs.chunks` | MongoDB GridFS binary storage for uploaded PDFs | Managed by `gridfs.GridFS(db)` |

### MongoDB Atlas Vector Search Index Definition

Create an Atlas Vector Search index named **`vector_index`** on database **`ragchatbot`**, collection **`chunks`**:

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

## REST API Reference

All protected routes require `Authorization: Bearer <jwt_token>`.

| Method & Path | Auth | Rate Limit Default | Description |
| :--- | :---: | :--- | :--- |
| `GET /`, `GET /health` | No | Exempt | Health check returning `{"status": "ok"}` |
| `POST /register` | No | `10 per minute` | Register user (validates email & password complexity) |
| `POST /login` | No | `10 per minute` | Authenticate credentials and issue Bearer JWT |
| `POST /logout` | Optional | `120 per minute` | Revoke JWT `jti` in `revoked_tokens` |
| `GET /me` | Yes | `120 per minute` | Return authenticated user profile (`user_id`, `email`, `name`) |
| `GET /chats` | Yes | `120 per minute` | List user's chats ordered newest first |
| `POST /chats` | Yes | `120 per minute` | Create a new chat (`title` defaults to `"New Chat"`) |
| `GET /chats/<chat_id>` | Yes | `120 per minute` | Chat metadata, attached `files`, and `active_jobs` (`queued`/`processing`) |
| `PATCH /chats/<chat_id>` | Yes | `120 per minute` | Rename chat title |
| `DELETE /chats/<chat_id>` | Yes | `120 per minute` | Cascade delete chat, GridFS PDFs, files, pages, chunks, messages, jobs, claim checks |
| `GET /chats/<chat_id>/messages` | Yes | `120 per minute` | Fetch chat history sorted deterministically by `(created_at ASC, seq ASC)` |
| `POST /chats/<chat_id>/upload` | Yes | `20 per hour` | Queue one or more PDFs (`multipart/form-data` field `files`); returns `202` + `job_id` |
| `GET /chats/<chat_id>/upload/<job_id>` | Yes | `120 per minute` | Poll upload job progress (`queued` / `processing` / `ready` / `failed`), warnings & generated title |
| `GET /chats/<chat_id>/files` | Yes | `120 per minute` | List PDFs attached to the chat with OCR metadata |
| `GET /chats/<chat_id>/files/<file_id>/pdf` | Yes | `120 per minute` | Stream original PDF bytes (`application/pdf`, `inline`) from GridFS |
| `GET /chats/<chat_id>/files/<file_id>/pages/<page_num>` | Yes | `120 per minute` | Get extracted text, OCR stats, and normalized word bounding boxes for 1-based `page_num` |
| `DELETE /chats/<chat_id>/files/<file_id>` | Yes | `120 per minute` | Delete one PDF, its GridFS binary, `pages`, and `chunks` without affecting sibling docs |
| `POST /chats/<chat_id>/query` | Yes | `30 per minute` | Hybrid RAG query returning `{answer, answer_found, statements, sources}` |
| `POST /chats/<chat_id>/check-claims` | Yes | `15 per minute` | Split draft & verify atomic claims with numbers/dates code checks |
| `GET /chats/<chat_id>/claim-checks` | Yes | `120 per minute` | Retrieve up to 20 most recent claim verification runs for the chat |

---

## Tech Stack

### Backend (`/backend`)
- **Web & Auth:** `Flask==3.1.2`, `flask-cors==6.0.2`, `Flask-JWT-Extended==4.7.4`, `Flask-Limiter==4.1.1`, `bcrypt==5.0.0`, `Werkzeug==3.1.5`, `gunicorn==27.0.1`, `python-dotenv==1.2.1`
- **Database & Vector Store:** `pymongo[srv]==4.17.0` (MongoDB Atlas + GridFS + `$vectorSearch`)
- **PDF & OCR:** `PyMuPDF==1.27.2`, `pypdf==6.10.2`, `pytesseract==0.3.13`, `pillow==12.1.1`, system `tesseract-ocr` + `tesseract-ocr-eng`
- **Chunking, Embeddings & LLM:** `langchain-text-splitters==1.1.2`, `langchain-core==1.4.9`, `langchain-community==0.4.2`, `onnxruntime==1.27.0`, `tokenizers==0.22.2`, `numpy==2.4.2` (`all-MiniLM-L6-v2` ONNX), `groq==0.37.1` (`openai/gpt-oss-120b` & `openai/gpt-oss-20b`)
- **Tests:** `pytest==9.2.0`

### Frontend (`/frontend`)
- **UI & Routing:** `react==19.2.7`, `react-dom==19.2.7`, `react-router-dom==7.18.1`, `tailwindcss==4.3.2`, `@tailwindcss/vite==4.3.2`, `@tailwindcss/typography==0.5.20`
- **Build Tooling & HTTP:** `vite==8.1.4`, `axios==1.18.1`, `js-cookie==3.0.8` (legacy dep; auth uses `localStorage` Bearer token via `authFetch.js`), `eslint==10.7.0`
- **Markdown & PDF Rendering:** `react-markdown==10.1.0`, `remark-gfm==4.0.1`, `pdfjs-dist==6.5.438`

---

## Repository Structure

```text
koshinV2/
├── backend/
│   ├── app.py                 # Flask factory, exact CORS, Bearer JWT blocklist, error handlers
│   ├── auth.py                # /register, /login, /logout, /me + bcrypt + password rules
│   ├── chats.py               # Chat CRUD, file list/delete, GridFS PDF streaming, page word-boxes
│   ├── upload.py              # Async ThreadPoolExecutor upload worker, chunking, auto chat title
│   ├── ocr.py                 # Per-page PyMuPDF native extraction + Tesseract OCR + word coords
│   ├── query.py               # /query route, history loading, atomic message_seq ordering
│   ├── utility.py             # ONNX MiniLM embeddings, rewrite/decompose, Atlas Vector + BM25 + RRF,
│   │                          # reranking, JSON Q&A, quote & overlapping-chunk verification
│   ├── claims.py              # Claim splitting, verification, deterministic number/date checks
│   ├── db.py                  # MongoDB client, GridFS helper, startup index creation
│   ├── extensions.py          # Shared JWTManager and Flask-Limiter instances
│   ├── eval.py                # Evaluation harness CLI (accuracy/label, hit rate, citations, latency)
│   ├── eval_sample.json       # Sample eval dataset (native PDF, scanned OCR page, unanswerable cases)
│   ├── tests/
│   │   ├── test_phase1.py     # Security, CORS, Bearer/logout, isolation, upload limits, message seq
│   │   ├── test_phase2.py     # GridFS streaming/cleanup, scanned OCR boxes, warnings, Dockerfile
│   │   ├── test_phase3.py     # Hybrid search, reranking, follow-up rewrite, unverified/not-found guards
│   │   ├── test_phase4.py     # Deterministic date/number checker & claim-checking endpoint isolation
│   │   └── test_phase5.py     # Evaluation runner tests on JSON/JSONL + scanned/unanswerable cases
│   ├── Dockerfile             # python:3.13-slim + tesseract-ocr + pre-baked ONNX MiniLM + 1 gunicorn worker
│   ├── Procfile               # Gunicorn entrypoint ($PORT, 1 worker, 2 threads)
│   ├── requirements.txt       # Pinned Python dependencies
│   ├── .dockerignore          # Excludes .env, tests, vectorstores, __pycache__
│   └── .env.example           # Required production environment variables template
├── frontend/
│   ├── src/
│   │   ├── App.jsx            # Client router (/login, /signup, /, /chat/:chatId)
│   │   ├── authFetch.js       # Bearer token fetch wrapper (localStorage access_token)
│   │   ├── config.js          # VITE_API_URL configuration
│   │   ├── components/
│   │   │   └── PdfCitationModal.jsx  # pdfjs-dist modal + word-box quote highlighting
│   │   └── pages/             # Home, Login, Signup, ProtectedRoute, Chat (Ask Q&A + Check Claims)
│   ├── package.json
│   └── vercel.json            # SPA catch-all rewrite to /index.html
└── README.md
```

---

## Environment Variables

Copy `backend/.env.example` to `backend/.env` (never commit `.env`):

### Required Variables

| Variable | Description |
| :--- | :--- |
| `MONGO_URL` | MongoDB Atlas SRV connection string |
| `JWT_SECRET_KEY` | Random cryptographic secret (`>= 32` characters) for signing HS256 JWTs |
| `GROQ_API_KEY` | Groq API key (`gsk_...`) |
| `ALLOWED_ORIGINS` | Comma-separated exact frontend origins (e.g., `http://localhost:5173,https://koshin.vercel.app`) — wildcards fail startup |

### Optional Tunables & Defaults

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `MONGO_DB_NAME` | `ragchatbot` | Target MongoDB database name |
| `ATLAS_VECTOR_INDEX_NAME` | `vector_index` | Atlas Vector Search index name on `chunks` |
| `ALLOW_LOCAL_VECTOR_FALLBACK` | `false` | If `true`, falls back to in-Python cosine similarity when `$vectorSearch` is unavailable (for local tests) |
| `JWT_EXPIRES_DAYS` | `30` | Bearer token lifetime in days |
| `GROQ_CHAT_MODEL` | `openai/gpt-oss-120b` | Primary model for structured Q&A and claim verification |
| `GROQ_DECOMPOSE_MODEL` | `openai/gpt-oss-20b` | Model for query rewriting, decomposition, draft splitting, and chat titles |
| `MAX_FILE_SIZE_MB` | `10` | Maximum single PDF upload size |
| `MAX_TOTAL_UPLOAD_MB` | `25` | Maximum request payload / batch upload size (`MAX_CONTENT_LENGTH`) |
| `MAX_PDF_PAGES` | `50` | Maximum pages permitted per uploaded PDF |
| `MAX_FILES_PER_CHAT` | `20` | Maximum PDF files allowed in a single chat |
| `UPLOAD_WORKERS` | `1` | `ThreadPoolExecutor` concurrency for background ingestion |
| `MAX_CLAIM_DRAFT_CHARS` | `15000` | Maximum character length of pasted draft in Claim Check |
| `MAX_CLAIMS_PER_CHECK` | `25` | Maximum atomic claims processed per submission |
| `OCR_MIN_NATIVE_CHARS` | `40` | Native character threshold below which Tesseract OCR triggers for a page |
| `OCR_DPI` | `200` | Render DPI for scanned page pixmaps passed to Tesseract |
| `OCR_LOW_CONFIDENCE_THRESHOLD` | `65` | Mean OCR word confidence threshold below which a warning is surfaced |
| `OCR_LANG` | `eng` | Tesseract language pack |
| `TESSERACT_CMD` | Auto-detected | Optional explicit path to `tesseract` binary |
| `ONNX_MODEL_DIR` | `/app/models/...` in Docker | Directory containing pre-downloaded `model.onnx` and `tokenizer.json` |
| `SKIP_INDEX_INIT` | `false` | Set `true` in isolated unit tests to skip startup DB index creation |

### Frontend Environment Variable

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `VITE_API_URL` | `https://koshin-uqus.onrender.com` | Base URL of the Flask backend API |

---

## Local Development

### Prerequisites
- Python `3.11+` (tested on `3.13.6`) & Node.js `20+`
- MongoDB Atlas cluster with the `vector_index` created (see [Atlas Index](#mongodb-atlas-vector-search-index))
- **Tesseract OCR** installed natively if testing scanned PDFs locally (Windows default path auto-detected at `C:\Program Files\Tesseract-OCR\tesseract.exe`, or Linux `apt install tesseract-ocr tesseract-ocr-eng`)

### Run Backend & Frontend Locally

```bash
# 1. Start the Flask backend (from backend/)
cd backend
pip install -r requirements.txt
# Ensure backend/.env includes ALLOWED_ORIGINS=http://localhost:5173
python app.py
```

```bash
# 2. Start the Vite dev server (from frontend/)
cd frontend
npm install
# Point frontend to local backend:
VITE_API_URL=http://localhost:5000 npm run dev
```

*(On Windows PowerShell: `$env:VITE_API_URL="http://localhost:5000"; npm run dev`)*

---

## Testing & Evaluation (`eval.py`)

### Automated Test Suites

```bash
# Run all 5 backend verification suites (security, OCR, RAG, claims, eval)
python -m pytest -v backend/tests

# Lint & build the React frontend
cd frontend
npm run lint
npm run build
```

### Benchmark Evaluation Harness (`backend/eval.py`)

`eval.py` ingests each case's inline synthetic or file-backed PDFs (including **scanned image-only pages** tested with live Tesseract OCR), executes the retrieval + Q&A / Claim-Checking pipeline, and computes:
- **Overall & per-label accuracy** (`answerable`, `Not found in your documents`, `Supported`, `Contradicted`, `Not found`)
- **Retrieval hit rate** (expected source file / page / substring present in retrieved chunks)
- **Citation correctness** (expected file/page verified for factual cases; zero ungrounded verified citations on unanswerable cases)
- **Latency stats** (`mean`, `p50`, `p95`, `min`, `max`) and **OCR page counts / confidence**

```bash
# Offline deterministic evaluation (mock LLM; exercises real PyMuPDF, Tesseract OCR & ONNX retrieval)
python backend/eval.py --dataset backend/eval_sample.json --mock

# Live evaluation against Groq API + export JSON report
python backend/eval.py --dataset backend/eval_sample.json --output eval_report.json
```

---

## Production Deployment (Render Docker + Vercel + MongoDB Atlas)

1. **MongoDB Atlas (Free Tier `M0`):**
   - Create cluster, database user, and Network Access allowlist (`0.0.0.0/0` for Render dynamic outbound IPs).
   - Create the `vector_index` Search Index on `ragchatbot.chunks` (JSON definition above).
2. **Render Web Service (Docker Runtime, 512 MB RAM Tier):**
   - **Root Directory:** `backend`
   - **Runtime:** **Docker** (`backend/Dockerfile` installs `tesseract-ocr`, pre-downloads `all-MiniLM-L6-v2` ONNX weights into `/app/models/all-MiniLM-L6-v2/onnx` at build time, runs as non-root `appuser`, and binds `gunicorn app:app --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 2 --timeout 120`).
   - **Environment Variables:** `MONGO_URL`, `JWT_SECRET_KEY`, `GROQ_API_KEY`, `ALLOWED_ORIGINS=https://koshin.vercel.app`.
   - *(Tip: Use a ping monitor on `GET /health` every 10–14 minutes if running on Render's free tier to avoid cold-start sleep.)*
3. **Vercel Frontend:**
   - **Root Directory:** `frontend`
   - **Framework Preset:** Vite (`npm run build` → `dist`, SPA rewrites via `frontend/vercel.json`)
   - **Environment Variable:** `VITE_API_URL=https://<your-render-service>.onrender.com`
