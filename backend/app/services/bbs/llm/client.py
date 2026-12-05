"""Thin wrapper around the Claude Messages API for structured extraction from drawing tiles.

- Structured outputs (`messages.parse` + Pydantic model) so every answer is valid JSON of
  the expected shape.
- The long domain system prompt is marked for prompt caching, so repeated tile calls in a
  job pay ~5% for it after the first call.
- Every call is logged to the job folder (prompt text, images, response) for audit.
- Mock mode replays saved responses: no API key needed for tests."""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from ..config import settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# USD per million tokens: (input, output). Cache reads/writes priced from input.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
CACHE_READ = {"claude-opus-5-5": 0.05, "claude-sonnet-5-5": 0.05, "claude-fable-5-2": 0.025}


class Usage:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = 0
        self.input = self.output = self.cache_read = self.cache_write = 0
        self.cost = 0.0
        self.failures = 0

    def add(self, model: str, u) -> None:
        pin, pout = PRICES.get(model, (4.0, 20.0))
        inp = getattr(u, "input_tokens", 0) or 0
        out = getattr(u, "output_tokens", 0) or 0
        cr = getattr(u, "cache_read_input_tokens", 0) or 0
        cw = getattr(u, "cache_creation_input_tokens", 0) or 0
        with self.lock:
            self.calls += 1
            self.input += inp
            self.output += out
            self.cache_read += cr
            self.cache_write += cw
            self.cost += (inp * pin + out * pout + cr * pin * CACHE_READ.get(model, 0.1) + cw * pin * 1.25) / 1e6

    def as_dict(self) -> dict:
        return {"calls": self.calls, "failures": self.failures, "input_tokens": self.input, "output_tokens": self.output,
                "cache_read_tokens": self.cache_read, "cache_write_tokens": self.cache_write, "est_cost_usd": round(self.cost, 2)}


def image_block(png: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode()}}


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


class ClaudeExtractor:
    def __init__(self, job_dir: Path | None = None, usage: Usage | None = None, mock: bool | None = None,
                 mock_dir: Path | None = None):
        self.job_dir = job_dir
        self.usage = usage or Usage()
        self.mock = settings.mock_llm if mock is None else mock
        self.mock_dir = Path(mock_dir or settings.mock_dir or ".")
        self._sem = threading.Semaphore(settings.max_concurrency)
        self._client = None
        if not self.mock:
            import anthropic
            self._client = anthropic.Anthropic(max_retries=4, timeout=settings.request_timeout_s)

    def _log(self, tag: str, blocks: list, result: str) -> None:
        if not self.job_dir:
            return
        d = self.job_dir / "llm" / tag
        d.mkdir(parents=True, exist_ok=True)
        k = 0
        for b in blocks:
            if b["type"] == "image":
                k += 1
                (d / f"image_{k}.png").write_bytes(base64.b64decode(b["source"]["data"]))
            else:
                with open(d / "prompt.txt", "a", encoding="utf-8") as f:
                    f.write(b["text"] + "\n\n")
        (d / "response.json").write_text(result, encoding="utf-8")

    def extract(self, schema: type[T], system: str, blocks: list[dict], tag: str, model: str | None = None,
                effort: str | None = None, max_tokens: int | None = None) -> T:
        model = model or settings.model
        if self.mock:
            path = self.mock_dir / f"{tag}.json"
            if path.exists():
                obj = schema.model_validate_json(path.read_text(encoding="utf-8"))
            else:
                log.warning("mock: no fixture %s, returning empty result", path)
                obj = _empty(schema)
            self._log(tag, blocks, obj.model_dump_json(indent=1))
            return obj
        with self._sem:
            t0 = time.time()
            try:
                resp = self._client.messages.parse(
                    model=model,
                    max_tokens=max_tokens or settings.max_tokens,
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=[{"role": "user", "content": blocks}],
                    output_format=schema,
                    output_config={"effort": effort or settings.effort},
                )
            except Exception as exc:
                with self.usage.lock:
                    self.usage.failures += 1
                log.error("Claude call %s failed: %s", tag, exc)
                raise
        self.usage.add(model, resp.usage)
        if resp.stop_reason == "max_tokens":
            log.warning("%s hit max_tokens; result may be cut", tag)
        obj = resp.parsed_output
        if obj is None:
            raise RuntimeError(f"{tag}: no structured output (stop_reason={resp.stop_reason})")
        log.info("%s done in %.0fs", tag, time.time() - t0)
        self._log(tag, blocks, obj.model_dump_json(indent=1))
        return obj


def _empty(schema: type[T]) -> T:
    """An instance with empty lists / nulls, for mock runs without fixtures."""
    data = {}
    for name, f in schema.model_fields.items():
        ann = str(f.annotation)
        if "list" in ann:
            data[name] = []
        elif "Optional" in ann or "None" in ann:
            data[name] = None
        elif "str" in ann:
            data[name] = ""
        elif "bool" in ann:
            data[name] = False
        elif "int" in ann or "float" in ann:
            data[name] = 0
        else:
            data[name] = None
    try:
        return schema.model_validate(data)
    except Exception:
        return schema.model_construct(**data)


def save_fixture(obj: BaseModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj.model_dump(), indent=1), encoding="utf-8")
