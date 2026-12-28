"""Markdown KB loader supporting naive fixed-window and heading-aware chunking."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ChunkStrategy = Literal["fixed_window", "heading_aware"]


@dataclass(frozen=True)
class KbDocument:
    doc_id: str
    title: str
    content: str
    source_path: str


@dataclass(frozen=True)
class KbChunk:
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    text: str
    chunk_hash: str


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_kb_documents(kb_dir: str | Path) -> list[KbDocument]:
    root = Path(kb_dir)
    if not root.exists():
        raise FileNotFoundError(f"KB directory does not exist: {root}")
    docs: list[KbDocument] = []
    for path in sorted(root.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        title_match = re.search(r"^#\s+(.+)$", raw, flags=re.MULTILINE)
        title = title_match.group(1).strip() if title_match else path.stem
        docs.append(
            KbDocument(
                doc_id=path.stem,
                title=title,
                content=raw,
                source_path=str(path),
            )
        )
    return docs


def chunk_documents(
    docs: list[KbDocument],
    strategy: ChunkStrategy = "heading_aware",
    max_chars: int = 700,
    overlap_chars: int = 80,
) -> list[KbChunk]:
    chunks: list[KbChunk] = []
    for doc in docs:
        if strategy == "fixed_window":
            chunks.extend(_chunk_fixed_window(doc, max_chars=260, overlap_chars=0))
        else:
            chunks.extend(
                _chunk_heading_aware(doc, max_chars=max_chars, overlap_chars=overlap_chars)
            )
    return chunks


def _chunk_fixed_window(doc: KbDocument, max_chars: int, overlap_chars: int) -> list[KbChunk]:
    """Naive baseline chunker that ignores Markdown headings and splits mid-thought."""
    stripped = re.sub(r"\s+", " ", doc.content).strip()
    step = max(1, max_chars - overlap_chars)
    out: list[KbChunk] = []
    idx = 0
    for start in range(0, len(stripped), step):
        piece = stripped[start : start + max_chars].strip()
        if not piece:
            continue
        section_path = f"window_{idx}"
        out.append(
            KbChunk(
                chunk_id=f"{doc.doc_id}:{idx}",
                doc_id=doc.doc_id,
                title=doc.title,
                section_path=section_path,
                text=piece,
                chunk_hash=sha256_hex(f"{doc.doc_id}|{section_path}|{piece}"),
            )
        )
        idx += 1
    return out


def _chunk_heading_aware(doc: KbDocument, max_chars: int, overlap_chars: int) -> list[KbChunk]:
    """Preserves H1 > H2 heading ancestry and splits cleanly on paragraph boundaries."""
    headings: dict[int, str] = {}
    sections: list[tuple[str, list[str]]] = []
    current_path = doc.title
    current_lines: list[str] = []

    def flush() -> None:
        text = "\n".join(current_lines).strip()
        if text:
            sections.append((current_path, [text]))
        current_lines.clear()

    in_code_fence = False
    for line in doc.content.splitlines():
        if line.strip().startswith("```"):
            in_code_fence = not in_code_fence
            current_lines.append(line)
            continue
        heading_match = None if in_code_fence else re.match(r"^(#{1,3})\s+(.+)$", line.strip())
        if heading_match:
            flush()
            level = len(heading_match.group(1))
            label = heading_match.group(2).strip()
            headings[level] = label
            for deeper in list(headings):
                if deeper > level:
                    del headings[deeper]
            current_path = " > ".join(headings[lvl] for lvl in sorted(headings))
        else:
            current_lines.append(line)
    flush()

    out: list[KbChunk] = []
    idx = 0
    for section_path, blocks in sections:
        body = "\n".join(blocks).strip()
        if not body:
            continue
        pieces = _split_with_overlap(body, max_chars=max_chars, overlap_chars=overlap_chars)
        for piece in pieces:
            enriched = f"{section_path}\n{piece}"
            out.append(
                KbChunk(
                    chunk_id=f"{doc.doc_id}:{idx}",
                    doc_id=doc.doc_id,
                    title=doc.title,
                    section_path=section_path,
                    text=enriched,
                    chunk_hash=sha256_hex(f"{doc.doc_id}|{section_path}|{enriched}"),
                )
            )
            idx += 1
    return out


def _split_with_overlap(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buffer = ""
    for para in paragraphs:
        candidate = f"{buffer}\n\n{para}".strip() if buffer else para
        if len(candidate) <= max_chars:
            buffer = candidate
            continue
        if buffer:
            chunks.append(buffer)
            tail = buffer[-overlap_chars:].strip() if overlap_chars > 0 else ""
            buffer = f"{tail}\n\n{para}".strip() if tail else para
        else:
            for start in range(0, len(para), max(1, max_chars - overlap_chars)):
                chunks.append(para[start : start + max_chars].strip())
            buffer = ""
    if buffer:
        chunks.append(buffer)
    return chunks
