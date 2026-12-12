"""Claude engine: read the contract with the Anthropic API and return the fields in the same format as the
private engine (value, exact_quote, source_page, status, quote_verified ...).

- PDF (digital or scanned) is sent as a PDF document. Large files go through the Files API and are deleted
  right after the run; more than `max_pages_per_request` pages are split and the answers merged.
- Word (.docx) is sent as text with page markers. Photos (.jpg/.png/.heic) are sent as images.
- Claude answers in structured output with a fixed JSON schema (one entry per field).
- Quotes are checked against the document's own text where it has text (Word, digital PDF). Scanned pages
  have no text layer, so those quotes are marked as not checked automatically.
"""
from __future__ import annotations

import base64
import io
import json
import time
from pathlib import Path

from .config import settings
from .fields import FIELDS
from .text import read_docx_pages, verify_quote_on_page

FILES_BETA = "files-api-2025-04-14"

SYSTEM = (
    "You extract fields from construction contracts, work orders and purchase orders. "
    "Answer ONLY from the attached document. For every field: value = the answer; exact_quote = the shortest "
    "passage that proves it, copied WORD FOR WORD from the document (same spelling and numbers, no paraphrase); "
    "source_page = the page number of the quote counted from the first page of the file (1 = first page), not a "
    "page number printed on the page. If the document does not state the field, status = 'Not found', value = "
    "'Not found', exact_quote = '' and source_page = 0. Copy numbers, percentages and amounts exactly as written. Never guess."
)


def _schema() -> dict:
    """JSON schema for Claude's answer (structured output): one entry per field. No null types: a missing
    quote is "" and a missing page is 0."""
    item = {"type": "object", "additionalProperties": False,
            "required": ["field_name", "value", "exact_quote", "source_page", "status", "confidence"],
            "properties": {
                "field_name": {"type": "string", "enum": [f["name"] for f in FIELDS]},
                "value": {"type": "string"},
                "exact_quote": {"type": "string"},
                "source_page": {"type": "integer"},
                "status": {"type": "string", "enum": ["Stated", "Inferred", "Not found"]},
                "confidence": {"type": "string", "enum": ["High", "Medium", "Low"]}}}
    return {"type": "object", "additionalProperties": False, "required": ["fields"],
            "properties": {"fields": {"type": "array", "items": item}}}


def _field_list() -> str:
    out = []
    for f in FIELDS:
        line = f"- {f['name']} ({f['label']}): {f['instruction']}"
        if f.get("allowed_values"):
            line += f" Allowed answers: {', '.join(f['allowed_values'])}."
        out.append(line)
    return "Extract these fields (one entry per field, all of them):\n" + "\n".join(out)


def _pdf_parts(doc) -> list[tuple[int, bytes]]:
    """(first page number, pdf bytes) for each part of at most max_pages_per_request pages."""
    import pymupdf
    n = settings.max_pages_per_request
    if len(doc) <= n:
        return [(1, doc.tobytes())]
    parts = []
    for start in range(0, len(doc), n):
        part = pymupdf.open()
        part.insert_pdf(doc, from_page=start, to_page=min(start + n, len(doc)) - 1)
        parts.append((start + 1, part.tobytes(garbage=3, deflate=True)))
    return parts


def _image(path: Path) -> tuple[bytes, str]:
    ext = path.suffix.lower()
    if ext in (".heic", ".heif"):        # iPhone photos
        from PIL import Image
        from pillow_heif import register_heif_opener
        register_heif_opener()
        buf = io.BytesIO()
        Image.open(path).convert("RGB").save(buf, "JPEG", quality=90)
        return buf.getvalue(), "image/jpeg"
    return path.read_bytes(), {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}[ext]


def _ask(client, content: list, uses_files: bool) -> tuple[list[dict], dict]:
    kwargs = dict(model=settings.model, max_tokens=settings.max_tokens, system=SYSTEM,
                  output_config={"format": {"type": "json_schema", "schema": _schema()}},
                  messages=[{"role": "user", "content": content + [{"type": "text", "text": _field_list()}]}])
    msg = (client.beta.messages.create(betas=[FILES_BETA], **kwargs) if uses_files
           else client.messages.create(**kwargs))
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude declined to read this document.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off. Try a shorter document or raise CONTRACTS_MAX_TOKENS.")
    text = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
    fields = json.loads(text).get("fields", []) if text.strip() else []
    for f in fields:                       # back to the shared format: no quote / page = None
        f["exact_quote"] = f.get("exact_quote") or None
        f["source_page"] = f.get("source_page") or None
    return fields, {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}


def _shrink_pdf(data: bytes) -> bytes:
    """Big PDFs are usually scans with heavy page images. Re-draw each page as a 150 DPI JPEG: still easy to
    read, a fraction of the size, so the file fits in one normal request (no separate upload)."""
    import pymupdf
    src = pymupdf.open(stream=data, filetype="pdf")
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=150)
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=70))
    small = out.tobytes(garbage=3, deflate=True)
    return small if len(small) < len(data) else data


def _pdf_block(client, data: bytes, uploaded: list) -> tuple[dict, bool]:
    limit = settings.inline_limit_mb * 1_000_000
    if len(data) > limit:
        data = _shrink_pdf(data)
    if len(data) <= limit:
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                               "data": base64.standard_b64encode(data).decode()}}, False
    f = client.beta.files.upload(file=("document.pdf", data, "application/pdf"), betas=[FILES_BETA])
    uploaded.append(f.id)
    return {"type": "document", "source": {"type": "file", "file_id": f.id}}, True


def _merge(results: list[list[dict]]) -> dict[str, dict]:
    """Parts of a long PDF: keep the first part that found the field (parts are in page order)."""
    out: dict[str, dict] = {}
    for part in results:
        for r in part:
            name = r.get("field_name")
            if name and (name not in out or (out[name].get("status") == "Not found" and r.get("status") != "Not found")):
                out[name] = r
    return out


def make_client():
    import anthropic
    return anthropic.Anthropic(timeout=settings.request_timeout_s, max_retries=3)


def extract(path, client=None, progress=lambda msg, frac: None) -> dict:
    """Returns {"engine", "model", "pages", "scanned", "fields": [...], "timings"}."""
    path = Path(path)
    t0 = time.time()
    client = client or make_client()
    ext = path.suffix.lower()
    page_texts: list[str] = []
    scanned = False
    uploaded: list[str] = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    answers = []
    try:
        if ext == ".pdf":
            import pymupdf
            doc = pymupdf.open(path)
            if doc.needs_pass:
                raise ValueError("This PDF is password-protected. Please upload an unlocked copy.")
            page_texts = [p.get_text() for p in doc]
            scanned = sum(len(t.strip()) for t in page_texts) < 100 * max(1, len(page_texts))
            parts = _pdf_parts(doc)
            for k, (first, data) in enumerate(parts):
                progress(f"Claude is reading pages {first}-{min(first + settings.max_pages_per_request - 1, len(doc))}",
                         0.1 + 0.8 * k / len(parts))
                block, uses_files = _pdf_block(client, data, uploaded)
                note = [] if first == 1 else [{"type": "text", "text": (
                    f"This file starts at page {first} of the full document; give source_page as page numbers "
                    f"of the FULL document (add {first - 1}).")}]
                fields, u = _ask(client, [block] + note, uses_files)
                answers.append(fields)
                for key in usage:
                    usage[key] += u[key]
            n_pages = len(page_texts)
        elif ext == ".docx":
            page_texts = read_docx_pages(path)
            text = "\n\n".join(f"=== Page {i} ===\n{t}" for i, t in enumerate(page_texts, 1))
            progress("Claude is reading the document", 0.2)
            fields, usage = _ask(client, [{"type": "text", "text": f"Document '{path.name}':\n\n{text}"}], False)
            answers.append(fields)
            n_pages = len(page_texts)
        elif ext in (".jpg", ".jpeg", ".png", ".heic", ".heif"):
            data, media = _image(path)
            scanned, n_pages = True, 1
            progress("Claude is reading the photo", 0.2)
            fields, usage = _ask(client, [{"type": "image", "source": {
                "type": "base64", "media_type": media, "data": base64.standard_b64encode(data).decode()}}], False)
            answers.append(fields)
        else:
            raise ValueError(f"Unsupported file type '{ext}'. Use PDF, Word (.docx) or a photo (JPG, PNG, HEIC).")
    finally:
        for fid in uploaded:      # do not leave the contract stored at Anthropic after the run
            try:
                client.beta.files.delete(fid, betas=[FILES_BETA])
            except Exception:
                pass

    got = _merge(answers)
    results = []
    for f in FIELDS:
        r = got.get(f["name"]) or {"value": "Not found", "status": "Not found", "exact_quote": None,
                                   "source_page": None, "confidence": "Low"}
        found = r.get("status") != "Not found" and str(r.get("value", "")).strip().lower() not in ("", "not found")
        quote, page = r.get("exact_quote"), r.get("source_page")
        reasons, verified = [], False
        if found:
            if scanned or not page_texts:
                reasons.append("Scanned page: quote not checked automatically")
            else:
                order = ([page - 1] if isinstance(page, int) and 0 < page <= len(page_texts) else []) \
                    + list(range(len(page_texts)))
                hit = next((i for i in order if verify_quote_on_page(quote, page_texts[i])), None)
                verified = hit is not None
                if verified:
                    page = hit + 1
                else:
                    reasons.append("Quote not found word for word in the document")
            if r.get("confidence") == "Low":
                reasons.append("Low model confidence")
        results.append({
            "field_name": f["name"], "label": f["label"],
            "value": r.get("value") if found else "Not found",
            "status": (r.get("status") or "Stated") if found else "Not found",
            "source_page": page if found else None, "exact_quote": quote if found else None,
            "confidence": r.get("confidence", "Medium"), "quote_verified": verified,
            "needs_review": bool(found and (not verified or r.get("confidence") == "Low")),
            "review_reasons": reasons})
    return {"engine": "claude", "model": settings.model, "pages": n_pages, "scanned": scanned,
            "fields": results, "timings": {"total_s": round(time.time() - t0, 1), **usage}}
