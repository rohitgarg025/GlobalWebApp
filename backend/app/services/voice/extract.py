"""Transcript -> clean task table.

The built-in rules (extract_rules.py, default) or Claude (VOICE_EXTRACTOR=claude) fill a fixed
schema. Code then:
  * turns spoken deadlines into dates (dates.py) — models are unreliable at calendar maths
  * maps "I"/"me"/"main" to the speaker, and status words to a fixed set
  * checks each row's quote is really in the transcript, so an invented task is flagged
  * merges duplicate rows, and flags rows a person should check (needs_review)
"""
from __future__ import annotations

import logging
import re
from datetime import date
from difflib import SequenceMatcher
from typing import Optional

from pydantic import BaseModel, Field

from .config import settings
from .dates import parse_iso, resolve_deadline

log = logging.getLogger(__name__)

STATUSES = ("not started", "in progress", "blocked", "done", "unknown")
PRIORITIES = ("low", "medium", "high", "critical")


class VoiceAIError(Exception):
    """A message the user can act on."""


# ─── What Claude fills in ──────────────────────────────────────────────────────

class RawTask(BaseModel):
    task: str = Field(description="Short action-oriented description of the task, in English")
    assignee: Optional[str] = Field(None, description="Person responsible, as named. 'I'/'me'/'main' = the speaker. null if nobody was named.")
    deadline_said: Optional[str] = Field(None, description="The deadline exactly as spoken, e.g. 'by Friday', 'kal', '15th Dec'. null if none.")
    deadline_iso: Optional[str] = Field(None, description="Best YYYY-MM-DD for that deadline, using today's date")
    status: Optional[str] = Field(None, description="not started | in progress | blocked | done | unknown")
    progress_pct: Optional[int] = Field(None, description="0-100, only if a percentage or clear fraction was said")
    priority: Optional[str] = Field(None, description="low | medium | high | critical, only if stated or clearly implied ('urgent')")
    details: Optional[str] = Field(None, description="Requirements or specifics, in English, e.g. 'one sheet per report'")
    tradeoffs: Optional[str] = Field(None, description="Options weighed or what is given up, e.g. 'RMC is faster but costs more'")
    blockers: Optional[str] = Field(None, description="What is stopping progress, if said")
    dependencies: Optional[str] = Field(None, description="Other tasks, people or teams this waits on")
    source_quote: str = Field(description="The exact words from the transcript this row is based on, copied verbatim")


class RawExtraction(BaseModel):
    title: str = Field(description="A 3-6 word title for this update, e.g. 'Tower A site update'")
    tasks: list[RawTask] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list, description="Decisions that were agreed")
    open_questions: list[str] = Field(default_factory=list, description="Unresolved questions raised")


SYSTEM_PROMPT = """You turn a spoken work update into a precise task list for Global Buildestate, an Indian construction company. The person speaking is giving a status update or assigning work, often mixing Hindi and English. The text comes from browser speech recognition, so it has no punctuation in places, filler words ("hello", "um", "like") and misheard words.

How to read it
- Work out what each person actually has to deliver, as a project manager would, then write it down cleanly. Understand Hindi and Hinglish ("usko ... banana hai" = she has to make ...; "kal tak" = by tomorrow; "ho gaya" = done; "bhej dena" = send).
- Correct misheard words using the glossary and the team list given with the transcript ("empier module" = "MPR module"; a name close to a team member's name = that person). If you can't tell, keep the word as heard.
- One row per deliverable. Steps, inputs, outputs and format requirements of the same deliverable go into its details, not into extra rows. Separate deliverables (even for the same person) get separate rows.
- Ignore greetings, small talk and words that don't describe work.

Fields
- task: a clear English action, 4-14 words, starting with a verb, naming the specific thing (e.g. "Build an MPR module that consolidates all project reports"). Never copy the speech.
- details: every requirement or specific that was said about the task, in clear English, separated by "; " (e.g. "Input: each project's progress report; Output: one consolidated MPR workbook; One sheet per report"). null if nothing more was said.
- assignee: the person who must do the work, spelled as in the team list when it's a team member. Not the person asking. "I", "me", "main", "mera", "mujhe" = the speaker. "assign X", "X ko", "X will", "X, please" = X. null if nobody was named.
- deadline_said: the deadline words exactly as spoken ("10th of January", "kal tak", "by Friday"). null if none. deadline_iso: that date as YYYY-MM-DD, worked out from today's date.
- status: "done" if finished; "in progress" if started; "blocked" if stuck or waiting on something; "not started" if newly assigned or planned; else "unknown".
- progress_pct: only if a percentage or clear fraction was said ("half done" = 50).
- priority: "critical" for urgent/ASAP/jaldi, "high" if called important, "low" if "no rush"; else null.
- tradeoffs: options compared or compromises, in English ("RMC is faster but costs more; site batching is cheaper but adds two weeks"). Add the decision if one was made.
- blockers: what is stopping it, in English. dependencies: the people, teams or inputs it waits on.
- source_quote: the shortest exact span of the transcript (at most about 40 words) that the task comes from, copied character for character, including any misheard words. Do not fix or translate it.
- decisions: what was agreed, one clear English sentence each. open_questions: unresolved questions raised, as English questions.
- title: 3-6 words naming the update.

Never invent people, dates, numbers or tasks that weren't said. If something is unclear, leave it null rather than guess.

Example
Transcript: "haan so Rahul ko bolo ki tower B ka BBS revise karna hai GFC drawings aa gaye hain uske hisaab se aur parso tak bhej dena aur haan Priya ka billing wala kaam ho gaya"
Answer: title "Tower B BBS and billing"; tasks: (1) task "Revise the Tower B bar bending schedule to the new GFC drawings", details "Use the GFC drawings that have now arrived; Send the revised BBS when done", assignee "Rahul", deadline_said "parso tak", status "not started", source_quote "Rahul ko bolo ki tower B ka BBS revise karna hai GFC drawings aa gaye hain uske hisaab se aur parso tak bhej dena"; (2) task "Complete the billing work", assignee "Priya", status "done", source_quote "Priya ka billing wala kaam ho gaya"."""

STATUS_SYNONYMS = {
    "done": "done", "completed": "done", "complete": "done", "finished": "done", "closed": "done",
    "in progress": "in progress", "wip": "in progress", "ongoing": "in progress", "started": "in progress",
    "in review": "in progress", "doing": "in progress",
    "blocked": "blocked", "stuck": "blocked", "waiting": "blocked", "on hold": "blocked",
    "not started": "not started", "todo": "not started", "to do": "not started", "planned": "not started",
    "pending": "not started", "unknown": "unknown",
}
SELF_WORDS = {"i", "me", "my", "myself", "mine", "main", "mera", "mujhe", "speaker"}

SAMPLE_TRANSCRIPT = (
    "Quick update from my side. The tower A slab shuttering is done, finished it yesterday. "
    "Rahul is doing the BBS for the fourth floor beams, he's about sixty percent through and "
    "will finish it by Friday, but he's waiting on the revised GFC drawings from the consultant. "
    "Priya, you're taking the MPR for this month, target is end of month. For the podium we "
    "discussed two options: RMC from the current vendor is faster but costs more, site batching "
    "is cheaper but needs two more weeks. We decided to stay with RMC for now. The lift shaft "
    "hindrance, nobody has picked it up yet, it's urgent. Ankit, kal tak client ko mail bhej dena. "
    "Open question: do we start the fifth floor before the drawings come?"
)

# What Claude typically returns for SAMPLE_TRANSCRIPT (used in tests).
SAMPLE_EXTRACTION = {
    "title": "Tower A site update",
    "tasks": [
        {"task": "Tower A slab shuttering", "assignee": "I", "status": "done",
         "source_quote": "The tower A slab shuttering is done, finished it yesterday."},
        {"task": "BBS for fourth floor beams", "assignee": "Rahul", "deadline_said": "by Friday",
         "status": "in progress", "progress_pct": 60, "blockers": "Waiting for revised GFC drawings",
         "dependencies": "Consultant", "source_quote": "Rahul is doing the BBS for the fourth floor beams, he's about sixty percent through"},
        {"task": "Monthly progress report", "assignee": "Priya", "deadline_said": "end of month",
         "status": "not started", "source_quote": "Priya, you're taking the MPR for this month, target is end of month."},
        {"task": "Podium concrete supply", "status": "in progress",
         "tradeoffs": "RMC from current vendor is faster but costs more; site batching is cheaper but adds two weeks",
         "source_quote": "RMC from the current vendor is faster but costs more, site batching is cheaper but needs two more weeks"},
        {"task": "Resolve lift shaft hindrance", "priority": "urgent",
         "source_quote": "The lift shaft hindrance nobody has picked up yet, it's urgent."},
        {"task": "Email the client", "assignee": "Ankit", "deadline_said": "kal tak",
         "source_quote": "Ankit, kal tak client ko mail bhej dena."},
    ],
    "decisions": ["Stay with RMC from the current vendor for the podium"],
    "open_questions": ["Start the fifth floor before the revised drawings arrive?"],
}


# ─── Claude call ───────────────────────────────────────────────────────────────

def claude_user_message(transcript: str, today: date, speaker: str, team: list[str]) -> str:
    people = f"Team members (spell names like this): {', '.join(team)}.\n" if team else ""
    return (f"Today is {today.isoformat()} ({today.strftime('%A')}). The speaker is {speaker}.\n"
            f"{people}Glossary: {settings.glossary}.\n\n"
            f"Transcript:\n\"\"\"\n{transcript}\n\"\"\"")


def _status_message(e) -> str:
    """Anthropic's own reason, in words a user can act on."""
    detail = ""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        detail = str((body.get("error") or {}).get("message") or "")
    detail = detail or str(getattr(e, "message", "") or "")
    log.warning("voice: Claude API error %s: %s", e.status_code, detail)
    if "credit balance" in detail.lower():
        return ("Claude couldn't be used: the API account has no credit left. Add credit under Plans & Billing "
                "at console.anthropic.com")
    if detail:
        return f"Claude API error ({e.status_code}): {detail.rstrip('.')}"
    return f"Claude API error ({e.status_code}). Try again shortly"


def call_claude(transcript: str, today: date, speaker: str, team: list[str] | None = None) -> RawExtraction:
    import anthropic

    try:
        client = anthropic.Anthropic(max_retries=3, timeout=settings.request_timeout_s)
    except anthropic.AnthropicError as e:
        raise VoiceAIError("Claude isn't configured on the server (ANTHROPIC_API_KEY is not set).") from e
    kwargs = {"output_config": {"effort": settings.effort}} if settings.effort else {}
    try:
        resp = client.messages.parse(
            model=settings.model,
            max_tokens=settings.max_tokens,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": claude_user_message(transcript, today, speaker, team or [])}],
            output_format=RawExtraction,
            **kwargs,
        )
    except anthropic.AuthenticationError as e:
        raise VoiceAIError("The server's Claude API key is missing or invalid.") from e
    except anthropic.RateLimitError as e:
        raise VoiceAIError("Claude is busy (rate limited). Try again in a minute.") from e
    except anthropic.APIConnectionError as e:
        raise VoiceAIError("Couldn't reach the Claude API from the server.") from e
    except anthropic.APIStatusError as e:
        raise VoiceAIError(_status_message(e)) from e
    except TypeError as e:  # SDK raises this when no credentials can be resolved
        if "authentication" in str(e).lower():
            raise VoiceAIError("Claude isn't configured on the server (ANTHROPIC_API_KEY is not set).") from e
        raise
    if resp.parsed_output is None:
        raise VoiceAIError(f"Claude gave no usable answer (stop_reason={resp.stop_reason}).")
    log.info("voice: Claude read %d task(s) (%s in / %s out tokens)", len(resp.parsed_output.tasks),
             getattr(resp.usage, "input_tokens", "?"), getattr(resp.usage, "output_tokens", "?"))
    return resp.parsed_output


# ─── Cleaning ──────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


def quote_score(quote: str, transcript: str) -> float:
    """1.0 if the quote is in the transcript word for word; else the best fuzzy match over windows."""
    q, t = _norm(quote), _norm(transcript)
    if not q:
        return 0.0
    if q in t:
        return 1.0
    words, qn = t.split(), len(q.split())
    best = 0.0
    for size in {max(1, qn - 2), qn, qn + 2}:
        for i in range(0, max(1, len(words) - size + 1)):
            best = max(best, SequenceMatcher(None, q, " ".join(words[i:i + size])).ratio())
            if best > 0.95:
                return best
    return best


def _said_at(quote: str, segments: list) -> Optional[str]:
    if not segments or not quote:
        return None
    q = _norm(quote)
    start = max(segments, key=lambda s: SequenceMatcher(None, q, _norm(s[2])).ratio())[0]
    m, s = divmod(int(start), 60)
    return f"{m:02d}:{s:02d}"


def _status(raw: Optional[str], pct: Optional[int], blockers: Optional[str]) -> str:
    s = STATUS_SYNONYMS.get((raw or "").strip().lower(), "unknown")
    if pct == 100:
        return "done"
    if s == "unknown" and blockers:
        return "blocked"
    if s == "unknown" and pct:
        return "in progress"
    return s


def _assignee(raw: Optional[str], speaker: str) -> str:
    if not raw or raw.strip().lower() in {"", "null", "none", "unknown", "unassigned", "nobody"}:
        return "Unassigned"
    r = raw.strip()
    if r.lower() in SELF_WORDS:
        return speaker
    return r if "@" in r else " ".join(w[:1].upper() + w[1:] for w in r.split())


def clean_task(raw: RawTask, transcript: str, segments: list, today: date, speaker: str) -> dict:
    review: list[str] = []
    deadline, approx = resolve_deadline(raw.deadline_said, today)
    if deadline is None and raw.deadline_said:
        deadline = parse_iso(raw.deadline_iso)
        approx = deadline is not None
    if raw.deadline_said and deadline is None:
        review.append(f"couldn't read deadline '{raw.deadline_said}'")
    elif approx:
        review.append("check deadline date")
    if deadline and deadline < today:
        review.append("deadline in the past")

    pct = None if raw.progress_pct is None else max(0, min(100, raw.progress_pct))
    status = _status(raw.status, pct, raw.blockers)
    if status == "done" and pct is None:
        pct = 100

    assignee = _assignee(raw.assignee, speaker)
    if assignee == "Unassigned":
        review.append("no owner")
    if deadline is None and not raw.deadline_said and status != "done":
        review.append("no deadline")
    if quote_score(raw.source_quote, transcript) < 0.75:
        review.append("not clearly in transcript, verify")

    prio = (raw.priority or "").strip().lower()
    prio = {"urgent": "critical", "asap": "critical"}.get(prio, prio)
    task = raw.task.strip().rstrip(".")
    return {
        "task": task[:1].upper() + task[1:],
        "assignee": assignee,
        "deadline": deadline.isoformat() if deadline else None,
        "deadline_said": raw.deadline_said,
        "status": status,
        "progress_pct": pct,
        "priority": prio if prio in PRIORITIES else None,
        "details": raw.details,
        "tradeoffs": raw.tradeoffs,
        "blockers": raw.blockers,
        "dependencies": raw.dependencies,
        "said_at": _said_at(raw.source_quote, segments),
        "needs_review": review,
        "source_quote": raw.source_quote.strip(),
    }


def merge_tasks(rows: list[dict], threshold: float = 0.8) -> list[dict]:
    """The same task mentioned twice -> one row; a later mention wins on status."""
    merged: list[dict] = []
    for r in rows:
        twin = next((m for m in merged if SequenceMatcher(None, _norm(m["task"]), _norm(r["task"])).ratio() >= threshold), None)
        if twin is None:
            merged.append(r)
            continue
        for k in ("deadline", "deadline_said", "progress_pct", "priority", "details", "tradeoffs", "blockers",
                  "dependencies", "said_at"):
            if twin[k] is None and r[k] is not None:
                twin[k] = r[k]
        if twin["assignee"] == "Unassigned":
            twin["assignee"] = r["assignee"]
        if r["status"] != "unknown":
            twin["status"] = r["status"]
        flags = list(dict.fromkeys(twin["needs_review"] + r["needs_review"]))
        if twin["assignee"] != "Unassigned":
            flags = [f for f in flags if f != "no owner"]
        if twin["deadline"] is not None:
            flags = [f for f in flags if f != "no deadline"]
        twin["needs_review"] = flags
    return merged


BROWSER_ENGINES = {"chrome-ai", "webllm"}


def parse_client_extraction(data: object) -> RawExtraction | None:
    """The answer of the on-device model in the user's browser (web/voice_ai.js): every field a
    string, "" for not said. Returns None if it's unusable, so the server reads the tasks itself."""
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        return None

    def s(v) -> str | None:
        v = "" if v is None else str(v).strip()
        return v or None

    tasks = []
    for t in data["tasks"][:50]:
        if not isinstance(t, dict) or not s(t.get("task")):
            continue
        pct = s(t.get("progress_pct"))
        digits = re.sub(r"[^0-9]", "", pct or "")
        tasks.append(RawTask(
            task=s(t.get("task"))[:200],
            assignee=s(t.get("assignee")),
            deadline_said=s(t.get("deadline_said")),
            status=s(t.get("status")),
            progress_pct=int(digits) if digits and len(digits) <= 3 else None,
            priority=s(t.get("priority")),
            details=s(t.get("details")),
            tradeoffs=s(t.get("tradeoffs")),
            blockers=s(t.get("blockers")),
            dependencies=s(t.get("dependencies")),
            source_quote=s(t.get("source_quote")) or "",
        ))
    texts = lambda k: [str(x).strip() for x in (data.get(k) or []) if isinstance(x, str) and str(x).strip()][:30]
    return RawExtraction(title=s(data.get("title")) or (tasks[0].task if tasks else "Voice update"),
                         tasks=tasks, decisions=texts("decisions"), open_questions=texts("open_questions"))


def read_tasks(transcript: str, today: date, speaker: str, known_names: set[str]) -> RawExtraction:
    """The server's own reading, without Claude: built-in rules."""
    from .extract_rules import extract_rules
    return extract_rules(transcript, known_names)


def extract(transcript: str, segments: list, today: date, speaker: str,
            known_names: set[str] | None = None, client: dict | None = None,
            team: list[str] | None = None) -> dict:
    """The stored result of one turn: {title, tasks, decisions, open_questions, extractor, notice}.

    Who reads the tasks, most exact first:
      1. Claude, when VOICE_EXTRACTOR=claude;
      2. the on-device model in the user's browser ([client]), when it ran;
      3. the built-in rules.
    If Claude fails (no key, rate limit, outage), the next one is used and `notice` says so,
    rather than the update failing. The server does the dates, owners and checks either way."""
    raw, reader, notice = None, "", None
    if settings.extractor == "claude":
        try:
            raw, reader = call_claude(transcript, today, speaker, team), "claude"
        except VoiceAIError as e:
            log.warning("voice: Claude unavailable, falling back: %s", e)
            notice = "The AI reader isn't available right now, so a simpler reader was used. Check the tasks before saving."
    if raw is None and client:
        raw = parse_client_extraction(client)
        if raw is not None:
            reader = client.get("engine") if client.get("engine") in BROWSER_ENGINES else "browser"
    if raw is None:
        raw, reader = read_tasks(transcript, today, speaker, known_names or set()), "rules"
    tasks = merge_tasks([clean_task(t, transcript, segments, today, speaker) for t in raw.tasks])
    return {
        "title": raw.title.strip()[:80] or "Voice update",
        "tasks": tasks,
        "decisions": [d for d in raw.decisions if d.strip()],
        "open_questions": [q for q in raw.open_questions if q.strip()],
        "extractor": reader,
        "notice": notice,
    }
