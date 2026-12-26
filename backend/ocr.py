import gc
import os
import shutil
import fitz
from PIL import Image
import pytesseract


def _configure_tesseract():
    cmd = os.getenv("TESSERACT_CMD")
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
        return
    if shutil.which("tesseract"):
        return
    win_default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if os.path.exists(win_default):
        pytesseract.pytesseract.tesseract_cmd = win_default


def _get_ocr_settings():
    return {
        "min_native_chars": int(os.getenv("OCR_MIN_NATIVE_CHARS", "40")),
        "dpi": int(os.getenv("OCR_DPI", "200")),
        "low_conf_threshold": float(os.getenv("OCR_LOW_CONFIDENCE_THRESHOLD", "65")),
        "lang": os.getenv("OCR_LANG", "eng"),
    }


def _ocr_pixmap(pix, settings):
    _configure_tesseract()
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    try:
        data = pytesseract.image_to_data(
            img,
            lang=settings["lang"],
            output_type=pytesseract.Output.DICT,
        )
    finally:
        img.close()
        del img

    img_w = float(pix.width) or 1.0
    img_h = float(pix.height) or 1.0
    words = []
    confs = []
    lines_map = {}

    n = len(data.get("text", []))
    for i in range(n):
        raw_word = (data["text"][i] or "").strip()
        if not raw_word:
            continue

        try:
            conf_val = float(data["conf"][i])
        except (TypeError, ValueError):
            conf_val = -1.0

        left = float(data["left"][i])
        top = float(data["top"][i])
        width = float(data["width"][i])
        height = float(data["height"][i])

        word_entry = {
            "text": raw_word,
            "x0": round(max(0.0, left / img_w), 4),
            "y0": round(max(0.0, top / img_h), 4),
            "x1": round(min(1.0, (left + width) / img_w), 4),
            "y1": round(min(1.0, (top + height) / img_h), 4),
        }
        if conf_val >= 0:
            word_entry["conf"] = round(conf_val, 2)
            confs.append(conf_val)
        words.append(word_entry)

        line_key = (
            data.get("block_num", [0])[i],
            data.get("par_num", [0])[i],
            data.get("line_num", [0])[i],
        )
        lines_map.setdefault(line_key, []).append(raw_word)

    reconstructed_lines = [" ".join(line_words) for line_words in lines_map.values() if line_words]
    text = "\n".join(reconstructed_lines).strip()

    mean_conf = round(sum(confs) / len(confs), 2) if confs else 0.0
    low_conf = (not text) or (mean_conf < settings["low_conf_threshold"])
    return text, words, mean_conf, low_conf


def extract_pdf_pages_with_ocr(raw_bytes):
    """Extract text and normalized word positions per page, running Tesseract OCR when needed."""
    settings = _get_ocr_settings()
    pdf_doc = fitz.open(stream=raw_bytes, filetype="pdf")
    pages = []
    ocr_pages = []
    ocr_confs = []
    low_confidence_pages = []

    try:
        zoom = settings["dpi"] / 72.0
        matrix = fitz.Matrix(zoom, zoom)

        for page_idx in range(len(pdf_doc)):
            page = pdf_doc[page_idx]
            rect = page.rect
            page_w = float(rect.width) or 1.0
            page_h = float(rect.height) or 1.0

            native_text = (page.get_text("text") or "").strip()
            if len(native_text) >= settings["min_native_chars"]:
                raw_words = page.get_text("words") or []
                words = [
                    {
                        "text": str(w[4]),
                        "x0": round(max(0.0, float(w[0]) / page_w), 4),
                        "y0": round(max(0.0, float(w[1]) / page_h), 4),
                        "x1": round(min(1.0, float(w[2]) / page_w), 4),
                        "y1": round(min(1.0, float(w[3]) / page_h), 4),
                    }
                    for w in raw_words
                    if len(w) >= 5 and str(w[4]).strip()
                ]
                pages.append(
                    {
                        "page": page_idx,
                        "text": native_text,
                        "words": words,
                        "ocr_used": False,
                        "ocr_confidence": None,
                        "low_confidence": False,
                    }
                )
            else:
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                try:
                    ocr_text, words, mean_conf, low_conf = _ocr_pixmap(pix, settings)
                finally:
                    del pix
                    gc.collect()
                # Keep whichever text is richer if native had a few chars and OCR returned empty
                final_text = ocr_text if len(ocr_text) >= len(native_text) else native_text
                page_num_1 = page_idx + 1
                ocr_pages.append(page_num_1)
                ocr_confs.append(mean_conf)
                if low_conf:
                    low_confidence_pages.append(page_num_1)
                pages.append(
                    {
                        "page": page_idx,
                        "text": final_text,
                        "words": words,
                        "ocr_used": True,
                        "ocr_confidence": mean_conf,
                        "low_confidence": low_conf,
                    }
                )
    finally:
        pdf_doc.close()

    avg_ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 2) if ocr_confs else None
    low_confidence = len(low_confidence_pages) > 0
    warning = None
    if low_confidence:
        pages_str = ", ".join(str(p) for p in low_confidence_pages)
        warning = (
            f"Low OCR confidence on page(s) {pages_str} "
            f"(avg {avg_ocr_conf}%). Scanned text may contain recognition errors."
        )

    return {
        "pages": pages,
        "page_count": len(pages),
        "ocr_pages": ocr_pages,
        "ocr_confidence": avg_ocr_conf,
        "low_confidence": low_confidence,
        "low_confidence_pages": low_confidence_pages,
        "ocr_warning": warning,
    }
