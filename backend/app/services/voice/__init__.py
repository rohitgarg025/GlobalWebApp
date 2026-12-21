"""Voice Assistant module: a spoken update -> transcript -> table of tasks
(owner, deadline, status, progress, tradeoffs, blockers) -> Excel / CSV.

Speech is turned into text in the browser (Chrome / Edge speech recognition); the server only
receives text, so it needs no speech model.

    extract_rules.py  text -> tasks with built-in rules (default; no AI model or key)
    extract.py        the Claude alternative (VOICE_EXTRACTOR=claude) and the shared cleaning
    dates.py          spoken deadlines ("by Friday", "kal", "end of month") -> dates
    export.py         tasks -> xlsx / csv
"""
