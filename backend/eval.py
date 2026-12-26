"""Koshin RAG & Claim-Checking Evaluation Runner.

Usage:
  python backend/eval.py --dataset backend/eval_sample.json
  python backend/eval.py --dataset my_labels.jsonl --output eval_report.json
  python backend/eval.py --dataset backend/eval_sample.json --mock
"""

import argparse
from datetime import datetime, timezone
import io
import json
import math
import os
import re
import statistics
import sys
import time
import types
from bson import ObjectId
import fitz
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

import claims as claims_mod
from ocr import extract_pdf_pages_with_ocr
import utility as utility_mod


class EvalCollection:
    """In-memory Mongo-compatible collection supporting $vectorSearch for isolated evaluation."""

    def __init__(self):
        self.docs = []

    def _match(self, doc, query):
        for k, v in query.items():
            if k == "$and":
                if not all(self._match(doc, sub) for sub in v):
                    return False
                continue
            val = doc.get(k)
            if isinstance(v, dict):
                if "$eq" in v and val != v["$eq"]:
                    return False
            elif val != v:
                return False
        return True

    def find_one(self, query):
        for d in self.docs:
            if self._match(d, query):
                return dict(d)
        return None

    def find(self, query):
        return [dict(d) for d in self.docs if self._match(d, query)]

    def insert_one(self, doc):
        d = dict(doc)
        d.setdefault("_id", ObjectId())
        self.docs.append(d)
        return types.SimpleNamespace(inserted_id=d["_id"])

    def insert_many(self, docs):
        for doc in docs:
            self.insert_one(doc)

    def aggregate(self, pipeline):
        vs = pipeline[0]["$vectorSearch"]
        flt = vs.get("filter", {})
        qvec = np.asarray(vs["queryVector"], dtype=np.float32)
        limit = vs["limit"]

        matched = []
        for d in self.docs:
            if not self._match(d, flt):
                continue
            emb = np.asarray(d["embedding"], dtype=np.float32)
            denom = float(np.linalg.norm(qvec) * np.linalg.norm(emb))
            score = float(np.dot(qvec, emb) / denom) if denom > 1e-12 else 0.0
            row = dict(d)
            row["score"] = max(0.0, score)
            matched.append(row)

        matched.sort(key=lambda r: r["score"], reverse=True)
        return matched[:limit]


def build_pdf_from_spec(spec, base_dir):
    """Load an existing PDF from path or synthesize a native/scanned PDF from page specs."""
    if spec.get("path"):
        resolved = spec["path"] if os.path.isabs(spec["path"]) else os.path.join(base_dir, spec["path"])
        with open(resolved, "rb") as f:
            return f.read()

    pages_spec = spec.get("pages") or []
    pdf_doc = fitz.open()
    try:
        font = None
        for p in pages_spec:
            page_type = (p.get("type") or "native").lower()
            text = p.get("text") or ""
            if page_type == "scanned":
                img = Image.new("RGB", (1400, 500), color="white")
                draw = ImageDraw.Draw(img)
                if font is None:
                    try:
                        font = ImageFont.truetype("arial.ttf", 34)
                    except OSError:
                        font = ImageFont.load_default()
                y = 40
                for line in text.splitlines():
                    draw.text((40, y), line, fill="black", font=font)
                    y += 55
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                page = pdf_doc.new_page(width=700, height=250)
                page.insert_image(fitz.Rect(0, 0, 700, 250), stream=buf.getvalue())
            else:
                page = pdf_doc.new_page(width=612, height=792)
                page.insert_textbox(fitz.Rect(50, 50, 562, 742), text, fontsize=12)
        return pdf_doc.tobytes()
    finally:
        pdf_doc.close()


def load_dataset(dataset_path):
    with open(dataset_path, "r", encoding="utf-8") as f:
        raw = f.read().strip()

    if dataset_path.lower().endswith(".jsonl"):
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        return {"documents": [], "cases": rows}

    data = json.loads(raw)
    if isinstance(data, list):
        return {"documents": [], "cases": data}
    return {
        "documents": data.get("documents", []),
        "cases": data.get("cases", []),
    }


def _install_mock_groq():
    """Deterministic local mock Groq client for offline evaluation smoke testing."""

    class MockMsg:
        def __init__(self, c):
            self.content = c

    class MockChoice:
        def __init__(self, c):
            self.message = MockMsg(c)

    class MockResp:
        def __init__(self, c):
            self.choices = [MockChoice(c)]

    class MockCompletions:
        def create(self, **kw):
            msgs = kw["messages"]
            sys_msg = msgs[0]["content"]
            user_msg = msgs[-1]["content"]

            if "Rewrite the user's latest message" in sys_msg:
                return MockResp(user_msg.split("Latest question:")[-1].strip())
            if "Break this question" in sys_msg:
                return MockResp(user_msg.split("Question:")[-1].strip())
            if "Split the user's draft text" in sys_msg:
                return MockResp(json.dumps({"claims": [user_msg.strip()]}))

            chunk_matches = re.findall(r"\[chunk_id:\s*([^\s|\]]+)[^\]]*\]\n(.*?)(?=\n\[chunk_id:|\n</document_data>)", user_msg, flags=re.DOTALL)
            query_text = user_msg.split("Question:")[-1] if "Question:" in user_msg else user_msg.split("Claim to verify:")[-1]
            q_terms = {t for t in re.findall(r"[a-z0-9]+", query_text.lower()) if len(t) > 2}

            best_cid, best_line, best_overlap = None, "", 0
            for cid, ctext in chunk_matches:
                c_terms = set(re.findall(r"[a-z0-9]+", ctext.lower()))
                overlap = len(q_terms & c_terms)
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_cid = cid.strip()
                    best_line = next((ln.strip() for ln in ctext.splitlines() if ln.strip()), ctext.strip())

            is_claim = "Claim to verify:" in user_msg
            if best_overlap < 2 or not best_cid:
                if is_claim:
                    return MockResp(json.dumps({
                        "label": "Not found",
                        "explanation": "Insufficient overlap in retrieved excerpts.",
                        "evidence": [],
                    }))
                return MockResp(json.dumps({"answer_found": False, "statements": []}))

            if is_claim:
                return MockResp(json.dumps({
                    "label": "Supported",
                    "explanation": "Matched retrieved evidence.",
                    "evidence": [{"chunk_id": best_cid, "quote": best_line}],
                }))
            return MockResp(json.dumps({
                "answer_found": True,
                "statements": [{
                    "text": f"According to the document: {best_line}",
                    "citations": [{"chunk_id": best_cid, "quote": best_line}],
                }],
            }))

    class MockGroq:
        def __init__(self, **kw):
            self.chat = types.SimpleNamespace(completions=MockCompletions())

    utility_mod.Groq = MockGroq
    utility_mod._get_groq_client = lambda: MockGroq()
    claims_mod._get_groq_client = lambda: MockGroq()


def ingest_documents(database, user_id, chat_id, doc_specs, base_dir):
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1200,
        chunk_overlap=400,
        separators=["\n\n", "\n", ". ", " "],
    )
    emb_model = utility_mod.get_embedding_model()
    ocr_stats = {"total_pages": 0, "ocr_pages": 0, "ocr_confidences": []}
    now = datetime.now(timezone.utc)

    for spec in doc_specs:
        filename = spec.get("filename") or os.path.basename(spec.get("path") or "doc.pdf")
        raw_bytes = build_pdf_from_spec(spec, base_dir)
        extracted = extract_pdf_pages_with_ocr(raw_bytes)

        ocr_stats["total_pages"] += extracted["page_count"]
        ocr_stats["ocr_pages"] += len(extracted["ocr_pages"])
        if extracted["ocr_confidence"] is not None:
            ocr_stats["ocr_confidences"].append(extracted["ocr_confidence"])

        page_docs = [
            Document(
                page_content=p["text"],
                metadata={"source": filename, "page": p["page"]},
            )
            for p in extracted["pages"]
            if p["text"].strip()
        ]
        chunks = [c for c in splitter.split_documents(page_docs) if c.page_content.strip()]
        if not chunks:
            continue

        file_res = database.files.insert_one({
            "user_id": user_id,
            "chat_id": chat_id,
            "filename": filename,
            "page_count": extracted["page_count"],
            "ocr_pages": extracted["ocr_pages"],
            "ocr_confidence": extracted["ocr_confidence"],
            "created_at": now,
        })
        file_id = str(file_res.inserted_id)
        embeddings = emb_model.embed_documents([c.page_content for c in chunks])
        database.chunks.insert_many([
            {
                "user_id": user_id,
                "chat_id": chat_id,
                "file_id": file_id,
                "filename": filename,
                "page": c.metadata.get("page", 0),
                "chunk_index": idx,
                "text": c.page_content,
                "embedding": embeddings[idx],
                "created_at": now,
            }
            for idx, c in enumerate(chunks)
        ])

    return ocr_stats


def _check_retrieval_hit(retrieved_chunks, case):
    exp_file = case.get("expected_file")
    exp_page = case.get("expected_page")
    exp_subs = case.get("expected_substrings") or []

    if not exp_file and exp_page is None and not exp_subs:
        return None

    for doc in retrieved_chunks:
        file_ok = (not exp_file) or (doc.get("filename") == exp_file)
        doc_page = (doc.get("page") + 1) if isinstance(doc.get("page"), int) else doc.get("page")
        page_ok = (exp_page is None) or (doc_page == exp_page)
        text_lower = (doc.get("text") or "").lower()
        subs_ok = all(sub.lower() in text_lower for sub in exp_subs)
        if file_ok and page_ok and subs_ok:
            return True
    return False


def _check_citation_correctness(citations, case, is_unanswerable):
    if is_unanswerable:
        # Unanswerable / Not-found cases should not produce verified false citations
        return len([c for c in citations if c.get("verified")]) == 0

    verified_cits = [c for c in citations if c.get("verified")]
    if not verified_cits:
        return False

    exp_file = case.get("expected_file")
    exp_page = case.get("expected_page")
    if not exp_file and exp_page is None:
        return True

    return any(
        ((not exp_file) or c.get("file") == exp_file)
        and ((exp_page is None) or c.get("page") == exp_page)
        for c in verified_cits
    )


def _percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 4)


def run_evaluation(dataset_path, use_mock=False, top_k=8):
    if use_mock:
        _install_mock_groq()

    dataset = load_dataset(dataset_path)
    base_dir = os.path.dirname(os.path.abspath(dataset_path))

    database = types.SimpleNamespace(
        files=EvalCollection(),
        chunks=EvalCollection(),
        pages=EvalCollection(),
    )
    user_id = "eval-user"
    chat_id = "eval-chat"

    ocr_stats = ingest_documents(database, user_id, chat_id, dataset["documents"], base_dir)

    per_label = {}
    latencies = []
    retrieval_checks = []
    citation_checks = []
    case_results = []

    for idx, case in enumerate(dataset["cases"]):
        case_id = case.get("id") or f"case-{idx + 1}"
        task = (case.get("task") or ("claim" if "claim" in case else "qa")).lower()
        text_input = case.get("claim") if task == "claim" else case.get("query", "")
        expected_label = case.get("expected_label")
        if expected_label is None and task == "qa":
            expected_label = "Not found in your documents" if case.get("expected_unanswerable") else "answerable"

        retrieved_chunks, _ = utility_mod.retrieve_for_query(
            database, user_id, chat_id, text_input, chat_history=None, k=top_k
        )
        retrieval_hit = _check_retrieval_hit(retrieved_chunks, case)
        if retrieval_hit is not None:
            retrieval_checks.append(retrieval_hit)

        t0 = time.perf_counter()
        if task == "claim":
            res = claims_mod._verify_single_claim(database, user_id, chat_id, text_input)
            predicted_label = res["label"]
            citations = res.get("evidence", [])
            is_unanswerable = expected_label == "Not found"
        else:
            res = utility_mod.askQuery(database, user_id, chat_id, text_input, [])
            predicted_label = "answerable" if res.get("answer_found") else "Not found in your documents"
            citations = res.get("sources", [])
            is_unanswerable = bool(case.get("expected_unanswerable") or expected_label == "Not found in your documents")
        elapsed = round(time.perf_counter() - t0, 4)
        latencies.append(elapsed)

        label_correct = (predicted_label == expected_label)
        bucket = per_label.setdefault(expected_label, {"total": 0, "correct": 0})
        bucket["total"] += 1
        if label_correct:
            bucket["correct"] += 1

        cit_ok = _check_citation_correctness(citations, case, is_unanswerable)
        citation_checks.append(cit_ok)

        case_results.append({
            "id": case_id,
            "task": task,
            "expected_label": expected_label,
            "predicted_label": predicted_label,
            "label_correct": label_correct,
            "retrieval_hit": retrieval_hit,
            "citation_correct": cit_ok,
            "latency_s": elapsed,
        })

    total_cases = len(case_results)
    total_correct = sum(1 for r in case_results if r["label_correct"])
    accuracy_per_label = {
        lbl: {
            "total": stats["total"],
            "correct": stats["correct"],
            "accuracy": round(stats["correct"] / stats["total"], 4) if stats["total"] else 0.0,
        }
        for lbl, stats in per_label.items()
    }

    report = {
        "total_cases": total_cases,
        "overall_accuracy": round(total_correct / total_cases, 4) if total_cases else 0.0,
        "accuracy_per_label": accuracy_per_label,
        "citation_correctness": round(sum(1 for c in citation_checks if c) / len(citation_checks), 4) if citation_checks else 0.0,
        "retrieval_hit_rate": round(sum(1 for h in retrieval_checks if h) / len(retrieval_checks), 4) if retrieval_checks else 0.0,
        "response_time_s": {
            "mean": round(statistics.mean(latencies), 4) if latencies else 0.0,
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "min": round(min(latencies), 4) if latencies else 0.0,
            "max": round(max(latencies), 4) if latencies else 0.0,
        },
        "ocr_stats": {
            "total_pages": ocr_stats["total_pages"],
            "ocr_pages": ocr_stats["ocr_pages"],
            "avg_ocr_confidence": round(statistics.mean(ocr_stats["ocr_confidences"]), 2) if ocr_stats["ocr_confidences"] else None,
        },
        "cases": case_results,
    }
    return report


def main():
    parser = argparse.ArgumentParser(description="Evaluate Koshin RAG & Claim Checking")
    parser.add_argument("--dataset", required=True, help="Path to labelled JSON or JSONL test file")
    parser.add_argument("--output", help="Optional path to write JSON evaluation report")
    parser.add_argument("--mock", action="store_true", help="Use deterministic local mock LLM instead of live Groq API")
    parser.add_argument("--top-k", type=int, default=8, help="Retrieval top-k per subquery")
    args = parser.parse_args()

    report = run_evaluation(args.dataset, use_mock=args.mock, top_k=args.top_k)

    print("\n=== Koshin Evaluation Summary ===")
    print(f"Total cases          : {report['total_cases']}")
    print(f"Overall accuracy     : {report['overall_accuracy'] * 100:.1f}%")
    print(f"Retrieval hit rate   : {report['retrieval_hit_rate'] * 100:.1f}%")
    print(f"Citation correctness : {report['citation_correctness'] * 100:.1f}%")
    rt = report["response_time_s"]
    print(f"Response time (s)    : mean={rt['mean']}s  p50={rt['p50']}s  p95={rt['p95']}s")
    print(f"OCR pages processed  : {report['ocr_stats']['ocr_pages']}/{report['ocr_stats']['total_pages']}")
    print("\nAccuracy per label:")
    for lbl, st in report["accuracy_per_label"].items():
        print(f"  - {lbl}: {st['correct']}/{st['total']} ({st['accuracy'] * 100:.1f}%)")

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"\nSaved JSON report to {args.output}")


if __name__ == "__main__":
    main()
