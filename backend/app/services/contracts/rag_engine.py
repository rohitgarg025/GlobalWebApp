"""Private engine: send the file to our own RAG service (GPU server inside the company's AWS) and follow
its progress. Nothing leaves our servers. The service URL is CONTRACTS_RAG_URL; empty means the engine is off."""
from __future__ import annotations

import time
from pathlib import Path

import requests

from .config import settings
from .fields import LABELS

MODEL_NOTE = "Private AI (runs on our own server; nothing is sent to a cloud AI)"


def available() -> bool:
    if not settings.rag_url:
        return False
    try:
        return bool(requests.get(f"{settings.rag_url.rstrip('/')}/v1/health", timeout=4).json().get("healthy"))
    except Exception:
        return False


def extract(path, progress=lambda msg, frac: None, poll_s: float = 2.0) -> dict:
    base = settings.rag_url.rstrip("/")
    if not base:
        raise RuntimeError("The private AI is not set up on this server.")
    path = Path(path)
    t0 = time.time()
    with open(path, "rb") as fh:
        r = requests.post(f"{base}/v1/documents", files={"file": (path.name, fh)}, timeout=600)
    if r.status_code == 429:
        raise RuntimeError("The private AI is busy. Please try again in a minute.")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise RuntimeError(str(detail)[:300])
    doc_id = r.json()["doc_id"]
    while True:
        d = requests.get(f"{base}/v1/documents/{doc_id}", timeout=60).json()
        if d["status"] == "done":
            fields = d.get("fields") or []
            for f in fields:
                f.setdefault("label", LABELS.get(f.get("field_name"), f.get("field_name")))
            return {"engine": "rag", "model": MODEL_NOTE, "pages": d.get("pages"), "scanned": None,
                    "fields": fields, "timings": {**(d.get("timings") or {}), "total_s": round(time.time() - t0, 1)}}
        if d["status"] == "failed":
            raise RuntimeError(d.get("error") or "The private AI could not read this file.")
        if time.time() - t0 > settings.rag_timeout_s:
            raise RuntimeError("The private AI took too long on this file.")
        p = d.get("progress") or {}
        done, total = p.get("done"), p.get("total")
        progress("Private AI is reading the document" + (f" ({done}/{total} fields)" if total else ""),
                 0.1 + 0.8 * (done / total if total else 0))
        time.sleep(poll_s)
