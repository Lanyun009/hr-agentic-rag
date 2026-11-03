"""Parsers for the two corpus formats (Markdown with YAML front matter, and HTML).

Both parsers produce the same intermediate representation — a ParsedDocument made of
ordered Sections, each tagged with its full heading path (e.g. ("Paid Time Off (PTO)
Policy", "3. Accrual Cap and Carryover")). Chunking (rag/chunking.py) then works on that
shared representation regardless of source format, which is the "heading-aware" part of
the chunking strategy and is what makes a chunk's `section` metadata meaningful for
citations.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from bs4 import BeautifulSoup

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
FRONT_MATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


@dataclass
class Section:
    """One heading-delimited block of body text within a document."""

    heading_path: tuple[str, ...]
    text: str
    order: int


@dataclass
class ParsedDocument:
    doc_id: str
    title: str
    source_path: str
    format: str  # "markdown" | "html"
    version: str | None = None
    effective_date: str | None = None
    owner: str | None = None
    sections: list[Section] = field(default_factory=list)


def parse_markdown(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8")

    meta: dict = {}
    match = FRONT_MATTER_RE.match(raw)
    body = raw
    if match:
        meta = yaml.safe_load(match.group(1)) or {}
        body = match.group(2)

    doc_id = str(meta.get("doc_id") or path.stem)
    title = str(meta.get("title") or path.stem)

    sections: list[Section] = []
    heading_stack: list[str] = []
    buffer_lines: list[str] = []
    order = 0

    def flush() -> None:
        nonlocal order
        text = "\n\n".join(buffer_lines).strip()
        buffer_lines.clear()
        if text:
            sections.append(Section(heading_path=tuple(heading_stack), text=text, order=order))
            order += 1

    # Body is processed in blank-line-separated blocks so multi-line list/table blocks stay
    # intact as a single unit (see module docstring and chunking.py's paragraph-level packing).
    blocks = re.split(r"\n\s*\n", body)
    for block in blocks:
        block = block.strip("\n")
        if not block.strip():
            continue
        heading_match = HEADING_RE.match(block.strip())
        if heading_match:
            flush()
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            # Truncate the stack to the heading's level, then append — this is what keeps
            # "section" metadata a correct path like ("Title", "3. Foo", "3.2 Bar").
            heading_stack = heading_stack[: level - 1]
            heading_stack.append(heading_text)
            if level == 1 and not meta.get("title"):
                title = heading_text
        else:
            buffer_lines.append(block.strip())
    flush()

    return ParsedDocument(
        doc_id=doc_id,
        title=title,
        source_path=str(path),
        format="markdown",
        version=str(meta.get("version")) if meta.get("version") is not None else None,
        effective_date=str(meta.get("effective_date")) if meta.get("effective_date") else None,
        owner=meta.get("owner"),
        sections=sections,
    )


_HEADING_TAGS = {f"h{i}" for i in range(1, 7)}
_BLOCK_TEXT_TAGS = {"p", "li", "td", "th"}


def parse_html(path: Path) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8")
    soup = BeautifulSoup(raw, "html.parser")

    def meta_content(name: str) -> str | None:
        tag = soup.find("meta", attrs={"name": name})
        return tag.get("content") if tag else None

    doc_id = meta_content("doc_id") or path.stem
    version = meta_content("version")
    effective_date = meta_content("effective_date")
    owner = meta_content("owner")

    title_tag = soup.find("title")
    h1_tag = soup.find("h1")
    title = (h1_tag.get_text(strip=True) if h1_tag else None) or (
        title_tag.get_text(strip=True) if title_tag else path.stem
    )

    body = soup.find("body") or soup

    sections: list[Section] = []
    heading_stack: list[str] = []
    buffer_blocks: list[str] = []
    order = 0

    def flush() -> None:
        nonlocal order
        text = "\n\n".join(b for b in buffer_blocks if b)
        buffer_blocks.clear()
        if text.strip():
            sections.append(Section(heading_path=tuple(heading_stack), text=text.strip(), order=order))
            order += 1

    # A <ul>/<ol> or <table> contributes one combined block (its items joined with newlines)
    # so a list/table is never split mid-structure between two chunk-packing segments later.
    seen: set[int] = set()
    for el in body.descendants:
        if getattr(el, "name", None) is None:
            continue
        if id(el) in seen:
            continue

        if el.name in _HEADING_TAGS:
            flush()
            level = int(el.name[1])
            heading_text = el.get_text(strip=True)
            heading_stack = heading_stack[: level - 1]
            heading_stack.append(heading_text)
            seen.add(id(el))
            continue

        if el.name in ("ul", "ol"):
            items = [li.get_text(" ", strip=True) for li in el.find_all("li", recursive=False)]
            for li in el.find_all("li"):
                seen.add(id(li))
            seen.add(id(el))
            block = "\n".join(f"- {i}" for i in items if i)
            if block:
                buffer_blocks.append(block)
            continue

        if el.name == "table":
            rows = []
            for tr in el.find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
                seen.add(id(tr))
                for c in tr.find_all(["td", "th"]):
                    seen.add(id(c))
                if cells:
                    rows.append(" | ".join(cells))
            seen.add(id(el))
            if rows:
                buffer_blocks.append("\n".join(rows))
            continue

        if el.name in _BLOCK_TEXT_TAGS:
            # Skip <li>/<td>/<th> here; they're already consumed by the ul/ol/table branch
            # above via the `seen` guard, so only bare <p> tags reach this point normally.
            if id(el) in seen:
                continue
            txt = el.get_text(" ", strip=True)
            if txt:
                buffer_blocks.append(txt)

    flush()

    return ParsedDocument(
        doc_id=doc_id,
        title=title,
        source_path=str(path),
        format="html",
        version=version,
        effective_date=effective_date,
        owner=owner,
        sections=sections,
    )


def parse_document(path: Path) -> ParsedDocument:
    suffix = path.suffix.lower()
    if suffix == ".md":
        return parse_markdown(path)
    if suffix in (".html", ".htm"):
        return parse_html(path)
    raise ValueError(f"Unsupported corpus file type: {path}")
