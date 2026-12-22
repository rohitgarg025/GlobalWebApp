"""Rule-based task extraction: no LLM, no API key, no extra memory.

Reads a spoken update sentence by sentence and fills the same RawExtraction that Claude
fills, so the cleaning in extract.py (dates, statuses, review flags) is shared.

It handles how people talk through work at a stand-up:
  "Rahul is doing the BBS for the fourth floor, he's sixty percent through and will finish
   it by Friday, but he's waiting on the revised drawings."
  "Priya, you're taking the MPR, target is end of month."
  "The lift shaft hindrance, nobody has picked it up yet, it's urgent."
  "Ankit, kal tak client ko mail bhej dena."
  "RMC is faster but costs more ... We decided to stay with RMC."

It is a best effort: rows it isn't sure of get "needs review" flags downstream, and
VOICE_EXTRACTOR=claude swaps in Claude for better titles once an API key is available.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .extract import RawExtraction, RawTask

# ─── Vocabulary ────────────────────────────────────────────────────────────────

FILLERS = r"\b(?:um+|uh+|erm|hmm+|okay so|ok so|so basically|basically|you know|i mean|like i said|actually)\b,?\s*"

SELF_START = re.compile(
    r"^(?:and\s+|also\s+|so\s+)?(?:i|i'm|im|i am|i've|ive|i have|i'll|ill|i will|i'd|my|myself|main|mera|meri|mujhe)\b",
    re.I)
PRONOUN_START = re.compile(
    r"^(?:and\s+|but\s+|also\s+|so\s+)?(?:he|she|they|it|that|this|wo|woh|uska|uski|unka|he's|she's|they're|it's|that's)\b",
    re.I)
NOBODY = re.compile(r"\b(?:nobody|no one|no-one|not assigned|unassigned|koi nahi)\b", re.I)

AUX = (r"(?:is|was|will|would|has|had|have|should|must|can|could|needs?|needed|to|are|'s|'ll|"
       r"is going to|will be|has to|have to|needs to|is supposed to)")
OWNER_VERBS = (r"(?:working on|doing|handling|taking|taking care of|looking into|looking at|on|owns|"
               r"will do|will take|will handle|will finish|will complete|will send|will prepare|"
               r"to do|to finish|to send|to prepare|to check|to review|to update|to fix)")

STOP_NAMES = {
    "i", "the", "we", "our", "us", "okay", "ok", "so", "and", "also", "but", "then", "now", "today",
    "tomorrow", "yesterday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "for", "on", "in", "at", "this", "that", "these", "those", "it", "he", "she",
    "they", "yes", "no", "next", "last", "one", "open", "quick", "update", "team", "everyone", "all",
    "please", "just", "kal", "aaj", "parso", "rcc", "bbs", "mpr", "boq", "gfc", "api", "ui", "tower",
    "block", "floor", "site", "client", "consultant", "vendor", "jira", "eod", "eow", "decision", "question",
    "there", "here", "what", "when", "who", "why", "how", "is", "are", "was", "will", "do", "does", "did",
    "hi", "hello", "good", "morning", "regarding", "about", "as", "if", "my", "your", "his", "her",
}

# words that start a sentence like a name but aren't people
GENERIC_SUBJECTS = {"someone", "somebody", "anyone", "everybody", "nobody", "work", "testing", "design", "payment",
                    "billing", "concrete", "shuttering", "plumbing", "wiring", "steel", "material", "drawing",
                    "drawings", "report", "invoice", "approval", "inspection", "meeting", "task", "ticket", "bug",
                    "build", "release", "deployment", "server", "database", "code", "app", "website", "project",
                    "work's", "progress", "status", "budget", "estimate", "quotation", "order", "delivery"}

MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
DAYS = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thurs|fri|sat|sun)"
NUMWORD = r"(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d+)"
DEADLINE = re.compile(
    r"(?:\b(?:by|before|till|until|due|on|latest by|target is|target date is|deadline is|deadline)\s+)?"
    r"(?:"
    r"day after tomorrow|tomorrow|today|tonight|eod|end of (?:the )?(?:day|week|month)|eow|eom|month end|"
    r"(?:this|next) (?:week|month)|kal(?:\s+tak)?|aaj(?:\s+tak)?|parso(?:\s+tak)?|"
    rf"(?:this |next )?{DAYS}\b|"
    rf"(?:in|within) {NUMWORD} (?:days?|weeks?|months?)|"
    rf"\d{{1,2}}(?:st|nd|rd|th)? (?:of )?{MONTHS}\b|{MONTHS} \d{{1,2}}(?:st|nd|rd|th)?\b|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{4}-\d{2}-\d{2}"
    r")(?:\s+tak)?",
    re.I)

NUMBER_WORDS = {
    "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100, "a hundred": 100, "one hundred": 100,
    "twenty five": 25, "seventy five": 75, "eighty five": 85, "ninety five": 95,
}
PROGRESS = re.compile(
    r"\b(\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")\s*(?:%|percent|per cent)",
    re.I)
HALF = re.compile(r"\b(?:half ?way|half done|half complete|50-50)\b", re.I)

DONE = re.compile(r"\b(?:is done|are done|was done|done|finished|completed|complete|merged|closed|wrapped up|"
                  r"delivered|submitted|sent|ho gaya|ho gayi|khatam|kar diya|bhej diya)\b", re.I)
NOT_DONE = re.compile(r"\b(?:not (?:yet )?(?:done|finished|completed|started)|will be done|to be done|"
                      r"before it'?s done|until it'?s done|almost done|nearly done|once done)\b", re.I)
BLOCKED = re.compile(r"\b(?:blocked|stuck|on hold|waiting (?:on|for)|pending from|held up|ruka hua)\b", re.I)
IN_PROGRESS = re.compile(r"\b(?:working on|in progress|started|ongoing|underway|through|halfway|"
                         r"chal raha|chal rahi|kar raha|kar rahi|is doing|are doing|currently)\b", re.I)
NOT_STARTED = re.compile(r"\b(?:not started|haven'?t started|hasn'?t started|yet to start|nobody has picked|"
                         r"no one has picked|not picked up|will start|plan to|planning to|going to|need to|"
                         r"needs to|has to|have to|is taking|are taking|you're taking|you are taking|"
                         r"will take|will do|to do|dena|de dena|de do|dedo|karna hai|karna|bhejna hai|bhejna|"
                         r"banana hai|bana dena|dekhna hai)\b", re.I)

CRITICAL = re.compile(r"\b(?:urgent|urgently|asap|critical|top priority|immediately|right away|jaldi)\b", re.I)
HIGH = re.compile(r"\b(?:high priority|important|priority one|p1)\b", re.I)
LOW = re.compile(r"\b(?:low priority|no rush|whenever|not urgent|later is fine)\b", re.I)

BLOCKER = re.compile(
    r"\b(?:blocked (?:on|by)|waiting (?:on|for)|stuck (?:on|with)|depends on|dependent on|pending from|held up by)\s+"
    r"(?:the\s+)?(.+?)(?=,|;|\.|$|\s+(?:but|and|so|which|so that|that might|which might)\b)",
    re.I)
FROM_PARTY = re.compile(r"\bfrom (?:the\s+)?([a-z][a-z ]{1,30}?)(?:\s+team)?(?=,|;|\.|$|\s+(?:but|and|so)\b)", re.I)

DECISION = re.compile(r"\b(?:we\s+)?(?:decided|agreed|finali[sz]ed|have decided|we'll go with|we will go with|"
                      r"let'?s go with|going with|decision is|tay hua|final hua)\b", re.I)
QUESTION = re.compile(r"(?:\?\s*$|^\s*(?:open question|question is|one question|doubt)\b|\b(?:whether|should we|do we|"
                      r"can we|are we going to|kya hum)\b)", re.I)
TRADEOFF = re.compile(r"\b(?:either|option|options|versus|vs\.?|trade-?off|on the other hand|alternatively|"
                      r"pros and cons|compared to)\b", re.I)
COMPARATIVE = re.compile(r"\b(?:faster|slower|cheaper|costlier|more expensive|costs? more|costs? less|better|worse|"
                         r"quicker|safer|riskier|risk|more time|less time|extra (?:time|cost|weeks?|days?)|"
                         r"\d+ more (?:days?|weeks?)|(?:two|three|one|a) more (?:days?|weeks?)|saves?|delay)\b",
                         re.I)
ACTION = re.compile(r"\b(?:need to|needs to|have to|has to|should|must|will|going to|plan to|finish|complete|prepare|"
                    r"send|review|submit|fix|update|create|make|check|call|email|mail|follow up|follow-up|share|"
                    r"raise|order|book|arrange|get|start|resolve|close|issue|approve|bana|bhej|karna|kar do|dena|"
                    r"karo|dekh)\b", re.I)

OWNER_PREFIX = re.compile(
    r"^(?:and\s+|also\s+|so\s+|then\s+)?"
    r"(?:i\b\s*(?:'m|am|'ve|have|'ll|will|'d|would)?\b|my\s+side,?|from my side,?|main\b|mujhe\b|mera\b|meri\b|"
    r"(?:he|she|they)\b(?:'s|'ll| is| will| has| are)?|you\b(?:'re| are| will|'ll)?)\s*",
    re.I)
LEAD_VERBS = re.compile(
    r"^(?:(?:is|are|was|will|has|have|had|should|must|can|needs?|need)\s+)?(?:be\s+|been\s+)?(?:going\s+to\s+|supposed\s+to\s+|to\s+)?"
    r"(?:currently\s+|still\s+|also\s+|please\s+)?"
    r"(?:working on|doing|handling|taking care of|taking|looking into|looking at|finishing|preparing|"
    r"do|handle|take|finish|own|owns|picked up|pick up|on)?\s*",
    re.I)
TRAILING_JUNK = re.compile(
    r"(?:,?\s*\b(?:right|okay|ok|na|haina|though|also|as well|too|for now|yaar)\b)+\s*[?.!]*$", re.I)


PREAMBLE = re.compile(r"^(?:(?:okay|ok|so|hi|hello|hey|good morning|alright)[\s,]+)*(?:a\s+)?(?:quick|small|short|my|daily)?\s*"
                      r"(?:update|status|status update|stand-?up update)(?:\s+(?:from my side|from me|for today))?[\s.,]*$", re.I)
ACRONYMS = {"api", "ui", "bbs", "mpr", "rcc", "gfc", "boq", "qa", "ui/ux", "pr", "erp", "dwg", "pdf", "dxf", "hr", "it", "rmc", "mep"}
PERCENT_DONE = re.compile(r"\b(?:\d{1,2}|" + "|".join(k for k, v in NUMBER_WORDS.items() if v < 100) +
                          r")\s*(?:%|percent|per cent)\s*(?:done|complete|completed|finished)\b", re.I)


# ─── Sentence splitting ────────────────────────────────────────────────────────

def split_sentences(text: str) -> list[str]:
    """Sentences, also cut at spoken joins ("and then", "next", "another thing") so one
    run-on stand-up becomes one clause per item. Browser speech has few full stops, so pauses
    are sent as ". " by the app."""
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+|\s*\n\s*", text)
    out: list[str] = []
    joins = re.compile(r"\s+(?:and then|then next|next up|next thing|another thing is|another thing|"
                       r"apart from that|other than that|moving on|coming to)\s+", re.I)
    for p in parts:
        for q in joins.split(p):
            q = q.strip(" ,;")
            if q:
                out.append(q)
    return out


def split_owner_clauses(sentence: str, names: set[str]) -> list[str]:
    """'Rahul is on the BBS and Priya will do the MPR' -> two clauses (a known name after 'and')."""
    if not names:
        return [sentence]
    pat = re.compile(r",?\s+(?:and|also|while)\s+(?=(?:" + "|".join(re.escape(n) for n in names) + r")\b)", re.I)
    return [p.strip() for p in pat.split(sentence) if p.strip()]


# ─── Field readers ─────────────────────────────────────────────────────────────

def _clean_filler(s: str) -> str:
    s = re.sub(FILLERS, "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" ,")


def _cap_name(n: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in n.split())


def find_owner(clause: str, names: set[str]) -> tuple[str | None, str]:
    """(owner, how) where owner is a name, 'I', 'Unassigned' or None; how is 'self' | 'name' | 'nobody' | ''."""
    c = clause.strip()
    if NOBODY.search(c):
        return "Unassigned", "nobody"
    if SELF_START.match(c):
        return "I", "self"
    # a known name first, even without a comma: "priya you're taking ...", "ankit kal tak ..."
    m = re.match(r"^(?:and\s+|also\s+|so\s+|then\s+)?([A-Za-z][a-z]+)\b", c)
    if m and m.group(1).lower() in names:
        return _cap_name(m.group(1)), "name"
    m = re.search(r"\b(?:assign(?:ed)?|give|hand(?:ed)?)\s+(?:it\s+|this\s+|that\s+)?(?:over\s+)?(?:to\s+)?([A-Za-z][a-z]+)", c, re.I)
    if m and (_is_name(m.group(1), names, strict=False)
              or m.group(1).lower() not in STOP_NAMES | GENERIC_SUBJECTS | {"you", "me", "him", "her", "them", "us"}):
        return _cap_name(m.group(1)), "name"
    # "Ankit, kal tak ..." / "Priya, you're taking ..."
    m = re.match(r"^(?:and\s+|also\s+|so\s+)?([A-Za-z][a-z]+)\s*,\s+", c)
    if m and _is_name(m.group(1), names, strict=False):
        return _cap_name(m.group(1)), "name"
    # "Rahul is doing ...", "Rahul will ...", "Rahul's on ...", "Rahul ko ..."
    m = re.match(r"^(?:and\s+|also\s+|so\s+|then\s+)?([A-Za-z][a-z]+)(?:'s|\s+(?:is|was|will|has|had|should|"
                 r"needs|need|must|can|to|are|ko|ne|takes|owns|handles|said))\b", c)
    if m and _is_name(m.group(1), names, strict=False):
        return _cap_name(m.group(1)), "name"
    # an unknown, lower-case name (dictation often has no capitals) before something only a person
    # does: "rahul is working on", "priya you're taking", "ankit kal tak", "suresh ko bolo"
    m = re.match(r"^(?:and\s+|also\s+|so\s+|then\s+)?([a-z]{3,})\s+(?:"
                 r"is (?:working on|doing|handling|taking|looking into|looking at|on|preparing|finishing)|"
                 r"will (?:do|handle|take|finish|send|prepare|check|review|complete|look into|share|call)|"
                 r"has to|needs to|should|you(?:'re| are| will|'ll)|ko|ne|kal|aaj|parso)\b", c, re.I)
    if m and m.group(1).lower() not in STOP_NAMES | GENERIC_SUBJECTS:
        return _cap_name(m.group(1)), "name"
    # a known person named anywhere in a short task-like clause: "the MPR is with Priya"
    m = re.search(r"\b(?:with|by|for|from)\s+([A-Za-z][a-z]+)\s*(?:$|[,.])", c)
    if m and m.group(1).lower() in names:
        return _cap_name(m.group(1)), "name"
    # "the login api is done i finished it", "shuttering is done, finished it yesterday"
    if re.search(r"\b(?:i|i've|ive|i'll|i'm)\b", c, re.I) or re.search(
            r",\s*(?:finished|did|completed|wrapped up|sent|submitted)\s+(?:it|that|this)\b", c, re.I):
        return "I", "self"
    return None, ""


def _is_name(word: str, names: set[str], strict: bool) -> bool:
    w = word.lower()
    if w in names:
        return True
    if strict or w in STOP_NAMES or len(w) < 3:
        return False
    return word[:1].isupper()  # speech-to-text capitalises names; plain words stay lower case


def find_deadline(clause: str) -> str | None:
    found = []
    for m in DEADLINE.finditer(clause):
        before = clause[max(0, m.start() - 5):m.start()].lower()
        if before.endswith("for ") or before.endswith("of "):  # "MPR for this month", "start of next week"
            continue
        found.append(m.group(0).strip())
    if not found:
        return None
    explicit = [f for f in found if re.match(r"(?:by|before|till|until|due|latest|target|deadline)\b", f, re.I)
                or re.search(r"\btak$", f, re.I)]
    return (explicit or found)[0]


def find_progress(clause: str) -> int | None:
    m = PROGRESS.search(clause)
    if m:
        v = m.group(1).lower()
        n = int(v) if v.isdigit() else NUMBER_WORDS.get(v)
        if n is not None and 0 <= n <= 100:
            return n
    if HALF.search(clause):
        return 50
    return None


def find_status(clause: str) -> str | None:
    if BLOCKED.search(clause):
        return "blocked"
    if PERCENT_DONE.search(clause):
        return "in progress"
    if DONE.search(clause) and not NOT_DONE.search(clause) and not re.search(r"\b(?:will|going to|to be|by)\b[^.]*\bdone\b", clause, re.I):
        return "done"
    if IN_PROGRESS.search(clause) or PROGRESS.search(clause):
        return "in progress"
    if NOT_STARTED.search(clause):
        return "not started"
    return None


def find_priority(clause: str) -> str | None:
    if CRITICAL.search(clause):
        return "critical"
    if HIGH.search(clause):
        return "high"
    if LOW.search(clause):
        return "low"
    return None


def find_blocker(clause: str) -> tuple[str | None, str | None]:
    m = BLOCKER.search(clause)
    if not m:
        return None, None
    what = m.group(1).strip(" ,.")
    verb = m.group(0).split()[0].lower()
    label = {"blocked": "Blocked on", "waiting": "Waiting for", "stuck": "Stuck on", "depends": "Depends on",
             "dependent": "Depends on", "pending": "Pending from", "held": "Held up by"}.get(verb, "Waiting for")
    party = FROM_PARTY.search(what)
    dep = _cap_name(party.group(1).strip()) if party else None
    return f"{label} {what}", dep


def task_title(clause: str, owner_how: str, owner: str | None, deadline: str | None = None) -> str:
    """'Rahul is doing the BBS for the fourth floor beams, he's ...' -> 'BBS for the fourth floor beams'."""
    t = clause
    # "hello can you assign Diya that she has to create ..." -> "create ..."
    if owner:
        t = re.sub(rf"^.*?\b(?:assign(?:ed)?|tell|ask|bolo)\s+(?:it\s+to\s+)?{re.escape(owner)}\s+"
                   r"(?:(?:that|to|ki|ko|ke)\s+)?(?:(?:she|he|they|usko|unko)\s+)?"
                   r"(?:(?:has|have|needs?|is|are)\s+to\s+|should\s+|will\s+|must\s+)?", "", t, count=1, flags=re.I)
        # "Rahul ko bolo ki usko BBS revise karna hai" -> "BBS revise karna hai"
        t = re.sub(rf"^.*?\b{re.escape(owner)}\s+(?:ko|se)\s+(?:bolo|bol do|bolna|kaho|batao|bata do)\s+"
                   r"(?:ki\s+)?(?:(?:usko|unko|use|usse)\s+)?", "", t, count=1, flags=re.I)
    if owner_how == "name" and owner:
        t = re.sub(rf"^(?:and\s+|also\s+|so\s+|then\s+)?{re.escape(owner)}\s*(?:'s|,)?\s*(?:\b(?:ko|ne)\b\s*)?",
                   "", t, flags=re.I)
    t = re.split(r",|;|\s+but\s+|\s+(?:he|she|they)(?:'s|'ll| is| will| has| should)\b|\s+(?:target|deadline) is\b",
                 t, maxsplit=1, flags=re.I)[0]
    t = OWNER_PREFIX.sub("", t)
    t = LEAD_VERBS.sub("", t)
    if deadline:  # only the phrase used as the deadline: "MPR for this month" keeps its month
        t = re.sub(re.escape(deadline), "", t, count=1, flags=re.I)
    t = PROGRESS.sub("", t)
    t = re.sub(r"\b(?:target is|deadline is|due)\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:is|are|was|has been|have been)\s+(?:done|finished|completed|complete|merged|closed)\b.*$", "", t, flags=re.I)
    t = re.sub(r"\b(?:nobody|no one)\s+(?:has\s+)?(?:picked|taken)\s+(?:(?:it|that|this)\s+)?up(?:\s+yet)?\b", "", t, flags=re.I)
    t = BLOCKER.sub("", t)
    t = re.sub(r"\b(?:abhi bhi\s+|still\s+)?(?:ruka hua hai|is blocked|are blocked|blocked|is stuck|stuck|on hold)\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:\d{1,3}|half)\s*(?:%|percent|per cent)?\s*(?:done|complete|through)\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:it'?s|its|is) (?:urgent|important|critical)\b.*$", "", t, flags=re.I)
    t = re.sub(r"\b(?:about|around|almost|nearly)\s*(?:through|done)?\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*\b(?:khatam kar diya|kar diya|ho gaya|ho gayi|bhej diya|khatam)\b.*$", "", t, flags=re.I)
    t = TRAILING_JUNK.sub("", t)
    t = re.sub(r"^(?:the|a|an|to|that|this)\s+", "", t.strip(" ,.-"), flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.-?")
    t = " ".join(w.upper() if w.lower() in ACRONYMS else w for w in t.split())
    return t[:1].upper() + t[1:] if t else ""


def _is_tradeoff(clause: str) -> bool:
    return bool(TRADEOFF.search(clause)) or (
        bool(re.search(r"\bbut\b|\bwhereas\b|\bwhile\b", clause, re.I)) and len(COMPARATIVE.findall(clause)) >= 2)


def _tradeoff_text(clause: str) -> str:
    t = re.sub(r"^(?:(?:for|regarding|about|on)\s+(?:the\s+)?[\w\s]+?,?\s+(?=we\b))?", "", clause, flags=re.I)
    t = re.sub(r"^(?:so\s+)?(?:we\s+)?(?:discussed|talked about|looked at|have|had|there are)\s+(?:two |three |the |some )?"
               r"(?:options?|choices?|ways?)\s*(?:here)?:?\s*", "", t, flags=re.I)
    t = re.sub(r"^(?:either\s+)", "", t, flags=re.I)
    return t.strip(" ,.:")[:1].upper() + t.strip(" ,.:")[1:]


def _topic(clause: str) -> str | None:
    """'For the podium we discussed two options ...' -> 'podium'."""
    m = re.match(r"^(?:for|regarding|about|on)\s+(?:the\s+)?([\w\s]{3,40}?),?\s+(?:we|there)\b", clause, re.I)
    return m.group(1).strip() if m else None


# ─── Assembly ──────────────────────────────────────────────────────────────────

@dataclass
class _Draft:
    task: str
    quote: str
    assignee: str | None = None
    deadline_said: str | None = None
    status: str | None = None
    progress: int | None = None
    priority: str | None = None
    tradeoffs: list[str] = field(default_factory=list)
    blockers: str | None = None
    dependencies: str | None = None

    def enrich(self, clause: str) -> None:
        self.quote = f"{self.quote} {clause}".strip()
        self.deadline_said = self.deadline_said or find_deadline(clause)
        self.progress = self.progress if self.progress is not None else find_progress(clause)
        self.priority = self.priority or find_priority(clause)
        b, d = find_blocker(clause)
        self.blockers = self.blockers or b
        self.dependencies = self.dependencies or d
        s = find_status(clause)
        if s and (self.status in (None, "not started") or s in ("blocked", "done")):
            self.status = s

    def raw(self) -> RawTask:
        return RawTask(task=self.task, assignee=self.assignee, deadline_said=self.deadline_said,
                       status=self.status, progress_pct=self.progress, priority=self.priority,
                       tradeoffs="; ".join(self.tradeoffs) or None, blockers=self.blockers,
                       dependencies=self.dependencies, source_quote=self.quote)


def extract_rules(transcript: str, known_names: set[str] | None = None) -> RawExtraction:
    names = {n.lower() for n in (known_names or set()) if len(n) >= 3}
    drafts: list[_Draft] = []
    decisions: list[str] = []
    questions: list[str] = []
    pending_tradeoffs: list[tuple[str | None, str]] = []  # (topic, text) seen before their task
    last_options: _Draft | None = None

    clauses: list[str] = []
    for s in split_sentences(transcript):
        clauses += split_owner_clauses(s, names)

    for raw_clause in clauses:
        clause = _clean_filler(raw_clause)
        if len(clause) < 4 or PREAMBLE.match(clause):
            continue
        low = clause.lower()

        if QUESTION.search(clause):
            q = re.sub(r"^(?:one |the )?(?:open )?question(?: is)?:?\s*", "", clause, flags=re.I).strip(" ,")
            questions.append(q[:1].upper() + q[1:].rstrip(".") + ("" if q.endswith("?") else "?"))
            continue
        if DECISION.search(clause):
            d = re.sub(r"^(?:so\s+|and\s+)?", "", clause, flags=re.I).strip(" ,.")
            decisions.append(d[:1].upper() + d[1:])
            if last_options is not None:  # the decision settles the options just discussed
                decided = re.sub(r'^(?:we\s+)?(?:have\s+)?(?:decided|agreed)\s+(?:to\s+)?', '', d, flags=re.I)
                last_options.tradeoffs.append(f"Decided: {decided}")  # no backslash inside the f-string: Python 3.11
                last_options = None
            continue
        if _is_tradeoff(clause):
            text = _tradeoff_text(clause)
            topic = _topic(clause)
            target = None
            if topic:
                target = next((d for d in reversed(drafts) if topic.lower() in d.task.lower()), None)
            if target is None and drafts and not topic:
                target = drafts[-1]  # options right after a task are about that task
            if target is not None:
                target.tradeoffs.append(text)
                target.quote = f"{target.quote} {raw_clause}".strip()
                last_options = target
            else:
                pending_tradeoffs.append((topic, text))
                if topic:  # the options are the task: "Podium: decide ..."
                    d = _Draft(task=f"Decide on {topic}", quote=raw_clause, status="in progress")
                    d.tradeoffs.append(text)
                    drafts.append(d)
                    pending_tradeoffs.pop()
                    last_options = d
            continue

        owner, how = find_owner(clause, names)

        # "he's sixty percent through and will finish it by Friday" -> the task just mentioned
        if drafts and how in ("", "self") and PRONOUN_START.match(clause) and not ACTION.search(re.sub(
                r"\b(?:will|has to|needs to|should)\s+(?:finish|complete|wrap)\b", "", low)):
            drafts[-1].enrich(raw_clause)
            continue
        if drafts and how == "" and PRONOUN_START.match(clause):
            drafts[-1].enrich(raw_clause)
            continue

        status = find_status(clause)
        deadline = find_deadline(clause)
        has_task_signal = bool(owner) or status is not None or deadline is not None or bool(ACTION.search(clause))
        if not has_task_signal:
            continue

        title = task_title(clause, how, owner, deadline)
        if len(title) < 3 or title.lower() in {"it", "that", "this", "done", "finished"}:
            if drafts:
                drafts[-1].enrich(raw_clause)
            continue

        d = _Draft(task=title, quote=raw_clause,
                   assignee=None if owner in (None, "Unassigned") else owner)
        d.quote = raw_clause
        d.deadline_said = deadline
        d.status = status
        d.progress = find_progress(clause)
        d.priority = find_priority(clause)
        d.blockers, d.dependencies = find_blocker(clause)
        if d.status == "done" and d.deadline_said and not re.search(r"\b(?:by|before|till|until|due|tak)\b", d.deadline_said, re.I):
            d.deadline_said = None  # "finished it today" is when, not a deadline
        if owner == "Unassigned" and d.status is None:
            d.status = "not started"
        # an earlier "options" sentence about this topic
        for topic, text in list(pending_tradeoffs):
            if topic and topic.lower() in title.lower():
                d.tradeoffs.append(text)
                pending_tradeoffs.remove((topic, text))
        drafts.append(d)

    # options that never matched a task still belong in the table
    for topic, text in pending_tradeoffs:
        d = _Draft(task=f"Decide: {topic}" if topic else "Choose between options", quote=text, status="in progress")
        d.tradeoffs.append(text)
        drafts.append(d)

    tasks = [d.raw() for d in drafts]
    if not tasks:
        title = "Voice update"
    elif len(tasks) == 1:
        title = tasks[0].task
    else:
        title = f"{tasks[0].task} + {len(tasks) - 1} more"
    return RawExtraction(title=title[:60], tasks=tasks, decisions=decisions, open_questions=questions)
