"""The one place the BBS module calls Claude.

Claude only *reads* drawings into structured JSON; it never calculates a length or weight.
Every call is cached by a hash of its full input (the same sheet is never paid for twice),
logged with tokens and cost per project, and stopped once the monthly budget is used up.

Settings (environment):
  ANTHROPIC_API_KEY             the API key (already used by Quantity Takeoff)
  BBS_LLM_MODEL                 default claude-opus-5-5
  BBS_LLM_MONTHLY_BUDGET_USD    default 100; 0 turns Claude reading off
Anthropic's commercial terms: API inputs and outputs are not used to train models.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import BbsLlmCall

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# USD per million tokens (input, output, cache read)
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-fable-5-2": (8.0, 40.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
}


class LlmError(Exception):
    """A user-facing reason Claude reading didn't happen."""


def model() -> str:
    return os.getenv("BBS_LLM_MODEL", "claude-opus-5-5")


def monthly_budget() -> float:
    try:
        return float(os.getenv("BBS_LLM_MONTHLY_BUDGET_USD", "100"))
    except ValueError:
        return 100.0


def cost(model_id: str, input_tokens: int, output_tokens: int, cache_read: int = 0) -> float:
    pi, po, pc = PRICES.get(model_id, PRICES["claude-opus-5-5"])
    return round((input_tokens * pi + output_tokens * po + cache_read * pc) / 1e6, 4)


def spent_this_month(db: Session) -> float:
    start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return float(db.query(func.coalesce(func.sum(BbsLlmCall.cost_usd), 0))
                 .filter(BbsLlmCall.created_at >= start).scalar() or 0)


def _key(parts: list) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p if isinstance(p, bytes) else json.dumps(p, sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()


def _send(system: str, content: list, schema: dict, max_tokens: int, model_id: str | None = None):
    """The API call itself (replaced in tests)."""
    import anthropic

    try:
        client = anthropic.Anthropic()
        with client.beta.messages.stream(
            model=model_id or model(),
            max_tokens=max_tokens,
            system=system,
            thinking={"type": "adaptive"},
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}},
            betas=[FALLBACK_BETA],
            fallbacks="default",
            messages=[{"role": "user", "content": content}],
        ) as stream:
            return stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise LlmError("The server's Claude API key is missing or invalid.") from e
    except anthropic.RateLimitError as e:
        raise LlmError("Claude is busy (rate limited); retry the drawing in a minute.") from e
    except anthropic.BadRequestError as e:
        raise LlmError(f"Claude rejected the request: {e.message}") from e
    except anthropic.APIStatusError as e:
        raise LlmError(f"Claude API error ({e.status_code}); retry shortly.") from e
    except anthropic.APIConnectionError as e:
        raise LlmError("Couldn't reach the Claude API from the server.") from e
    except TypeError as e:  # SDK 1.x: no credentials could be resolved
        if "authentication" in str(e).lower() or "api_key" in str(e).lower():
            raise LlmError("Claude isn't configured on the server (ANTHROPIC_API_KEY is not set).") from e
        raise


@dataclass
class Request:
    """A call prepared in the request's own thread (cache and budget checked); `send` may then run in
    any thread — it touches no database — and `record` logs it back in the request's thread."""
    key: str
    model: str
    purpose: str
    prompt_version: str
    system: str
    content: list
    schema: dict
    max_tokens: int
    project_id: int | None
    drawing_id: int | None
    cached: dict | None = None

    def send(self):
        if self.cached is not None:
            return None
        try:
            return _send(self.system, self.content, self.schema, self.max_tokens, self.model)
        except LlmError as e:
            return e


def fast_model() -> str:
    """The model that reads parts first in the "cluster" method; doubtful parts go to model()."""
    return os.getenv("BBS_LLM_MODEL_FAST", "claude-sonnet-5-5")


def prepare(db: Session, *, purpose: str, prompt_version: str, system: str, text: str, image_png: bytes | None,
            schema: dict, project_id: int | None, drawing_id: int | None, max_tokens: int = 64000,
            model_id: str | None = None) -> Request:
    m = model_id or model()
    key = _key([m, prompt_version, system, schema, text, image_png or b""])
    req = Request(key, m, purpose, prompt_version, system, [], schema, max_tokens, project_id, drawing_id)
    hit = (db.query(BbsLlmCall).filter_by(cache_key=key, status="ok")
           .order_by(BbsLlmCall.id.desc()).first())
    if hit and hit.response_json is not None:
        req.cached = hit.response_json
        return req
    budget = monthly_budget()
    if budget <= 0:
        raise LlmError("Claude reading is turned off (BBS_LLM_MONTHLY_BUDGET_USD is 0).")
    if spent_this_month(db) >= budget:
        raise LlmError(f"This month's Claude budget (USD {budget:g}) is used up; raise BBS_LLM_MONTHLY_BUDGET_USD "
                       "or wait for next month.")
    if image_png:
        req.content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                        "data": base64.standard_b64encode(image_png).decode()}})
    req.content.append({"type": "text", "text": text})
    return req


def record(db: Session, req: Request, msg) -> dict:
    """Log the call (tokens, cost, or the cached answer reused) and return Claude's JSON."""
    row = BbsLlmCall(cache_key=req.key, project_id=req.project_id, drawing_id=req.drawing_id, purpose=req.purpose,
                     model=req.model, prompt_version=req.prompt_version)
    if req.cached is not None:
        row.status, row.response_json = "cached", req.cached
        db.add(row)
        db.commit()
        return req.cached
    if isinstance(msg, LlmError):
        row.status, row.error = "error", str(msg)
        db.add(row)
        db.commit()
        raise msg
    usage = getattr(msg, "usage", None)
    row.input_tokens = getattr(usage, "input_tokens", 0) or 0
    row.output_tokens = getattr(usage, "output_tokens", 0) or 0
    row.cache_read_tokens = getattr(usage, "cache_read_input_tokens", 0) or 0
    row.model = getattr(msg, "model", req.model) or req.model
    row.cost_usd = cost(row.model, row.input_tokens, row.output_tokens, row.cache_read_tokens)
    if msg.stop_reason == "refusal":
        row.status, row.error = "refused", "Claude declined to read this sheet."
    elif msg.stop_reason == "max_tokens":
        row.status, row.error = "error", "Claude's answer was cut off; the sheet is too large for one pass."
    else:
        text_out = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            row.response_json = json.loads(text_out)
        except json.JSONDecodeError:
            row.status, row.error = "error", "Claude returned an unreadable answer."
    db.add(row)
    db.commit()
    log.info("bbs llm %s: %s in / %s out tokens, USD %.4f", req.purpose, row.input_tokens, row.output_tokens,
             row.cost_usd)
    if row.status != "ok":
        raise LlmError(row.error)
    return row.response_json


def read_json(db: Session, **kw) -> dict:
    """Ask Claude for JSON matching `schema`, in this thread. Cached, logged and budget-checked."""
    req = prepare(db, **kw)
    return record(db, req, req.send())


def usage_summary(db: Session, project_id: int | None = None, drawing_id: int | None = None) -> dict:
    q = db.query(func.count(BbsLlmCall.id), func.coalesce(func.sum(BbsLlmCall.input_tokens), 0),
                 func.coalesce(func.sum(BbsLlmCall.output_tokens), 0), func.coalesce(func.sum(BbsLlmCall.cost_usd), 0))
    if project_id is not None:
        q = q.filter(BbsLlmCall.project_id == project_id)
    if drawing_id is not None:
        q = q.filter(BbsLlmCall.drawing_id == drawing_id)
    n, i, o, c = q.one()
    return {"calls": int(n), "input_tokens": int(i), "output_tokens": int(o), "cost_usd": round(float(c), 4)}
