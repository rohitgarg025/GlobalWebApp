"""Reading documents and checking quotes: the text of a Word file page by page, and whether a quote
given by an engine really appears in the document (punctuation ignored, numbers must match)."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path


def _norm_words(s: str) -> list[str]:
    """lowercase words only: punctuation, curly quotes, dashes, bullets and dot-leaders are ignored."""
    return re.sub(r"[^\w%]+", " ", str(s).lower()).split()


def _segment_in_text(seg_words: list[str], p_words: list[str], p_joined: str) -> bool:
    seg = " ".join(seg_words)
    if seg in p_joined:
        return True
    n = len(seg_words)
    if n < 3 or len(p_words) < n:
        return False
    seg_nums = {w for w in seg_words if any(ch.isdigit() for ch in w)}
    # candidate window starts: places where one of the first 3 quote words occurs
    starts = {max(0, i - k) for i, w in enumerate(p_words) for k, sw in enumerate(seg_words[:3]) if w == sw}
    for i in sorted(starts):
        win = p_words[i : i + n]
        if len(win) < n:
            continue
        if seg_nums and not seg_nums <= set(win):
            continue  # every number in the quote (5%, 21, 1051 ...) must be present in the matched text
        if SequenceMatcher(None, seg, " ".join(win)).ratio() >= 0.85:
            return True
    return False


def verify_quote_on_page(quote: str | None, page_text: str) -> bool:
    """True if the quote really appears in page_text. Ignores punctuation/quote styles; a quote written with
    '...' / ellipsis is checked piece by piece (every piece of 3+ words must be found); numbers must match."""
    if not quote or len(str(quote).strip()) < 6:
        return False
    p_words = _norm_words(page_text)
    p_joined = " ".join(p_words)
    segs = re.split(r"\.{2,}|\u2026", str(quote))
    seg_words = [w for w in (_norm_words(s) for s in segs) if len(w) >= 3]
    if not seg_words:
        w = _norm_words(quote)
        return bool(w) and " ".join(w) in p_joined
    return all(_segment_in_text(w, p_words, p_joined) for w in seg_words)


def read_docx_pages(path: Path) -> list[str]:
    """Read a .docx IN DOCUMENT ORDER (paragraphs AND tables). Pages come from Word's own page breaks;
    if the file has none (e.g. generated docs), fall back to ~3000-char virtual pages."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    pages: list[list[str]] = [[]]

    def new_page():
        if pages[-1]:
            pages.append([])

    for el in doc.element.body.iterchildren():
        if el.tag.endswith("}p"):
            if el.xpath(".//w:lastRenderedPageBreak"):
                new_page()
            txt = Paragraph(el, doc).text.strip()
            if txt:
                pages[-1].append(txt)
            if el.xpath('.//w:br[@w:type="page"]'):
                new_page()
        elif el.tag.endswith("}tbl"):
            for row in Table(el, doc).rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                line = " | ".join(dict.fromkeys([c for c in cells if c]))  # dedupe merged cells
                if line:
                    pages[-1].append(line)

    texts = ["\n".join(p) for p in pages if p]
    if len(texts) <= 1 and texts and len(texts[0]) > 4000:  # no page breaks stored -> virtual pages
        lines, texts, buf = texts[0].split("\n"), [], ""
        for ln in lines:
            if len(buf) + len(ln) > 3000 and buf:
                texts.append(buf)
                buf = ""
            buf += ("\n" if buf else "") + ln
        if buf:
            texts.append(buf)
    return texts
