# Koshin (更)

**Koshin** (*by Zeroprof*) is a full-stack Retrieval-Augmented Generation (RAG) document chatbot. Users can create accounts, organize multiple conversations, upload one or more PDF documents per chat, and ask natural-language questions grounded strictly in their uploaded documents—complete with page-level source citations, relevance match scores, and GitHub-Flavored Markdown rendering.

- **Live App:** [koshin.vercel.app](https://koshin.vercel.app)
- **Backend API:** Deployed on Render (`gunicorn` + Flask)

---

## Features

- **Document-Grounded RAG Chat:** Answers are generated strictly from retrieved excerpts of user-uploaded PDFs, reducing hallucinations and referencing filenames and page numbers.
- **Multi-PDF Support & Replacement:** Upload single or multiple PDFs per chat and replace attached documents cleanly at any time.
- **Zero-Cost Local ONNX Embeddings:** Uses ChromaDB's built-in `all-MiniLM-L6-v2` ONNX Runtime model (384-dimensional vectors) with batched embedding generation—no PyTorch bloat and no paid external embedding API required.
- **Persistent Knowledge Base Across Ephemeral Restarts:** Stores extracted text chunks, metadata, and packed float32 embeddings in MongoDB (`chunks` collection), automatically rebuilding the local ChromaDB vectorstore on demand after Render restarts or redeploys.
- **Smart Query Decomposition & Relevance Scoring:** Multi-part questions are broken into focused search queries via `openai/gpt-oss-20b`, ranked using similarity distance conversion, and deduplicated into per-page source citations (`file`, `page`, match `%`).
- **Rich Markdown & Table Rendering:** Full GitHub-Flavored Markdown (tables, code blocks, blockquotes, lists, links) via `react-markdown` + `remark-gfm`, with copy-to-clipboard support, starter prompts, and mobile-responsive keyboard-aware layout.
- **JWT + Bcrypt Authentication:** Secure user registration/login with hashed passwords and cross-origin Bearer token + cookie support.

---

## Tech Stack

### Frontend (`/frontend`)
- **Framework:** React 19 + Vite 8
- **Styling:** Tailwind CSS v4 + `@tailwindcss/typography` + custom CSS
- **Routing:** `react-router-dom` v7 (`ProtectedRoute` guard + Vercel SPA fallback)
- **Markdown Rendering:** `react-markdown` v10 + `remark-gfm`

### Backend (`/backend`)
- **Web Framework:** Python + Flask 3 + Flask-CORS + Gunicorn
- **Authentication:** `Flask-JWT-Extended` (Bearer header & cookie support) + `bcrypt`
- **Database:** MongoDB (`pymongo[srv]`, database: `ragchatbot`)
- **RAG & Document Processing:**
  - `pypdf` + `langchain-community` (`PyPDFLoader`)
  - `langchain-text-splitters` (`RecursiveCharacterTextSplitter`)
  - `chromadb` + `langchain-chroma` (local vector similarity search + ONNX `DefaultEmbeddingFunction`)
  - `groq` SDK (`openai/gpt-oss-20b` for query decomposition, `openai/gpt-oss-120b` for answer generation)

### Hosting & Integrations
- **Frontend Hosting:** Vercel (SPA rewrites configured in `frontend/vercel.json`)
- **Backend Hosting:** Render (`backend/Procfile` running `gunicorn app:app`)
- **Database Hosting:** MongoDB / MongoDB Atlas (`MONGO_URL`)
- **LLM Inference:** GroqCloud API (`GROQ_API_KEY`)

---

## Architecture & Data Flow

### High-Level System Architecture

```text
+-----------------------+       HTTPS (JWT Bearer)       +---------------------------+
|   React + Vite SPA    | <----------------------------> |     Flask API (Render)    |
|   (Vercel Frontend)   |                                |  auth / chats / upload /  |
+-----------------------+                                |          query            |
                                                         +-------------+-------------+
                                                                       |
                              +----------------------------------------+----------------------------------------+
                              |                                        |                                        |
                              v                                        v                                        v
               +-----------------------------+          +-----------------------------+          +-----------------------------+
               |     MongoDB (ragchatbot)    |          |   Local ChromaDB Vector     |          |        GroqCloud API        |
               | - users                     |          |   Store (ONNX MiniLM-L6)    |          | - openai/gpt-oss-20b        |
               | - chats                     | <------> |   ./vectorstores/<chat_id>  |          | - openai/gpt-oss-120b       |
               | - messages (with sources)   |  auto-   +-----------------------------+          +-----------------------------+
               | - chunks (packed float32)   | restore
               +-----------------------------+
```

### 1. Authentication Flow
1. **Signup (`POST /register`):** Validates email/password, checks case-insensitive uniqueness, hashes password with `bcrypt`, and inserts the user into `db.users`.
2. **Login (`POST /login`):** Verifies credentials via `bcrypt.checkpw`, mints a 1-day JWT (`create_access_token`), sets an HTTP cookie, and returns `{ token }` in JSON.
3. **Authenticated Requests (`authFetch`):** The frontend stores `access_token` in `localStorage` and attaches `Authorization: Bearer <token>` on every request via `frontend/src/authFetch.js` for seamless cross-origin communication between Vercel and Render. `ProtectedRoute` verifies active tokens via `GET /me`.

### 2. PDF Ingestion & Persistence Flow (`POST /chats/<chat_id>/upload`)
1. Validates the chat ownership, ensures files are non-empty `.pdf` files, and saves them temporarily using `werkzeug.utils.secure_filename`.
2. Extracts text page-by-page with `PyPDFLoader` and splits it into overlapping chunks (`chunk_size=1200`, `chunk_overlap=400`) via `RecursiveCharacterTextSplitter`.
3. Computes 384-dim embeddings in batches of 32 using `ChromaONNXEmbeddings` (`chromadb.utils.embedding_functions.DefaultEmbeddingFunction`, running `all-MiniLM-L6-v2` on ONNX Runtime).
4. **Dual Persistence:**
   - Saves text chunks, sanitized metadata, and packed binary float32 embeddings into MongoDB `db.chunks` (replacing any previous chunks for that `chat_id`).
   - Populates/resets the local ChromaDB collection (`chat_<chat_id>`) using those precomputed embeddings.
5. Updates `db.chats` with the uploaded `files` list and cleans up the temporary upload directory.

### 3. Query, Auto-Restore, & RAG Flow (`POST /chats/<chat_id>/query`)
1. **Vectorstore Lookup / Auto-Restore:** `get_or_restore_vectorstore` checks `./vectorstores/<chat_id>`. If the container restarted or redeployed (wiping Render's ephemeral disk), it automatically fetches the chat's `db.chunks` from MongoDB, unpacks the float32 embeddings, and rebuilds the ChromaDB collection in milliseconds without requiring re-upload.
2. **Query Decomposition:** Queries longer than 5 words are split into up to 3 focused search queries using `openai/gpt-oss-20b` (`reasoning_effort="low"`). Short queries bypass this step to minimize latency.
3. **Similarity Retrieval & Scoring:** Searches ChromaDB with `similarity_search_with_score` (expanding coverage automatically for smaller documents), deduplicates chunks, converts distances to normalized match scores (`1 / (1 + distance)`), and extracts top per-page source citations (`file`, `page`, `score`).
4. **Grounded Generation:** Fetches the last 12 conversation messages from `db.messages` and calls `openai/gpt-oss-120b` with a strict RAG system prompt instructing pure GitHub-Flavored Markdown output grounded only in `<document_context>`.
5. **Response & Storage:** Sanitizes stray HTML `<br>` tags or leading `---` dividers, stores both the user prompt and assistant response (including `sources`) in `db.messages`, and returns `{ answer, sources }` to the UI.

---

## Project Structure

```text
koshin/
├── backend/
│   ├── app.py              # Flask entry point, CORS, JWT config, /health & / routes
│   ├── auth.py             # /register, /login, /logout, /me endpoints
│   ├── chats.py            # Chat CRUD (/chats, /chats/<id>, messages, rename, delete)
│   ├── upload.py           # PDF parsing, chunking, embedding, and dual storage
│   ├── query.py            # RAG query endpoint and message persistence
│   ├── utility.py          # ONNX embeddings, MongoDB restore, query decomposition, Groq RAG
│   ├── db.py               # PyMongo client & ragchatbot database initialization
│   ├── requirements.txt    # Python dependencies
│   └── Procfile            # Render Gunicorn startup command
├── frontend/
│   ├── public/             # Static assets (favicon.svg, icons.svg)
│   ├── src/
│   │   ├── pages/
│   │   │   ├── chat/       # Chat UI, GFM Markdown rendering, PDF upload, citations
│   │   │   ├── home/       # Dashboard for recent conversations & creating/deleting chats
│   │   │   ├── login/      # Sign-in page
│   │   │   ├── signup/     # Registration page
│   │   │   └── protectedroutes/ # Auth route guard
│   │   ├── App.jsx         # Route definitions
│   │   ├── authFetch.js    # Fetch wrapper injecting JWT Bearer token
│   │   ├── config.js       # Central API_BASE configuration (VITE_API_URL)
│   │   ├── index.css       # Tailwind v4 + typography plugin + viewport styles
│   │   └── main.jsx        # React DOM entry point
│   ├── package.json
│   ├── vite.config.js
│   └── vercel.json         # SPA rewrite rule for client-side routing
└── README.md
```

---

## API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :---: | :--- |
| `GET`, `HEAD` | `/`, `/health` | No | Service health check (`{"status": "ok"}`) |
| `POST` | `/register` | No | Create a new user account (`name`, `email`, `password`) |
| `POST` | `/login` | No | Authenticate user and return JWT token + cookie |
| `POST` | `/logout` | No | Clear JWT auth cookies |
| `GET` | `/me` | Yes | Verify current JWT session and return `user_id` |
| `POST` | `/chats` | Yes | Create a new chat session |
| `GET` | `/chats` | Yes | List user's chats ordered by newest first |
| `GET` | `/chats/<chat_id>` | Yes | Get chat metadata, `has_documents` status, and filenames |
| `PATCH` | `/chats/<chat_id>` | Yes | Rename a chat title |
| `DELETE` | `/chats/<chat_id>` | Yes | Delete chat, messages, MongoDB chunks, and local vectorstore |
| `GET` | `/chats/<chat_id>/messages` | Yes | Fetch ordered chat messages with persisted `sources` |
| `POST` | `/chats/<chat_id>/upload` | Yes | Upload/replace PDFs, extract & embed chunks into MongoDB + Chroma |
| `POST` | `/chats/<chat_id>/query` | Yes | Run RAG retrieval & Groq completion and save Q&A + citations |

---

## Local Setup & Environment Variables

### Prerequisites
- Python 3.10+ (tested on Python 3.13)
- Node.js 18+ & npm
- MongoDB connection URI (`MONGO_URL`)
- Groq API key ([console.groq.com](https://console.groq.com))

### 1. Backend Setup

Create a `backend/.env` file:

```env
MONGO_URL=mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
JWT_SECRET_KEY=your-long-random-secret-key-at-least-32-chars
GROQ_API_KEY=gsk_your_groq_api_key

# Optional overrides
JWT_COOKIE_SECURE=false
FLASK_DEBUG=true
PORT=5000
GROQ_DECOMPOSE_MODEL=openai/gpt-oss-20b
GROQ_CHAT_MODEL=openai/gpt-oss-120b
```

Install dependencies and start the Flask server:

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate | macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

### 2. Frontend Setup

Create an optional `frontend/.env` file (defaults to the production Render URL if omitted):

```env
VITE_API_URL=http://localhost:5000
```

Install packages and start the Vite dev server:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

### Frontend Lint & Production Build

```bash
cd frontend
npm run lint
npm run build
```

---

## Deployment Notes

- **Frontend (Vercel):** Set root directory to `frontend`, build command `npm run build`, output directory `dist`, and environment variable `VITE_API_URL` pointing to your backend URL. `frontend/vercel.json` handles SPA client-side routing.
- **Backend (Render):** Set root directory to `backend`, build command `pip install -r requirements.txt`, start command `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 120` (matching `backend/Procfile`), and configure `MONGO_URL`, `JWT_SECRET_KEY`, and `GROQ_API_KEY` in Render environment variables.
