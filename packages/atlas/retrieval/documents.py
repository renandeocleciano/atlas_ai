"""Document loading and chunking.

Chunking is structure-aware: Markdown is split on headings first (sections are the unit humans cite),
then long sections are split on paragraph boundaries with one paragraph of overlap. Each chunk keeps
its section title, which is indexed with higher weight in full-text search.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from atlas.shared.ids import stable_hash

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt", ".json", ".pdf"}


@dataclass(frozen=True)
class Section:
    title: str | None
    text: str
    page: int | None = None


@dataclass(frozen=True)
class LoadedDocument:
    doc_key: str  # Stable identity across versions: path relative to the corpus root.
    title: str
    doc_type: str
    service: str | None
    declared_version: int | None
    source_path: str
    checksum: str
    sections: list[Section]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Chunk:
    index: int
    section: str | None
    page: int | None
    content: str
    checksum: str

    @property
    def token_estimate(self) -> int:
        # ~4 characters per token for English prose; only used for budgeting, never billing.
        return max(1, len(self.content) // 4)


_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    return meta, text[match.end() :]


def _markdown_sections(body: str) -> list[Section]:
    sections: list[Section] = []
    positions = [(m.start(), m.group(2).strip()) for m in _HEADING.finditer(body)]
    if not positions or positions[0][0] > 0:
        head = body[: positions[0][0]] if positions else body
        if head.strip():
            sections.append(Section(None, head.strip()))
    for i, (start, title) in enumerate(positions):
        end = positions[i + 1][0] if i + 1 < len(positions) else len(body)
        text = body[start:end].split("\n", 1)[1] if "\n" in body[start:end] else ""
        if text.strip():
            sections.append(Section(title, text.strip()))
    return sections


def load_document(path: Path, root: Path) -> LoadedDocument:
    suffix = path.suffix.lower()
    rel = path.relative_to(root).as_posix()
    raw_bytes = path.read_bytes()
    checksum = stable_hash(raw_bytes.decode("utf-8", errors="replace"), length=64)
    meta: dict[str, Any] = {}

    if suffix in {".md", ".markdown"}:
        meta, body = _parse_frontmatter(raw_bytes.decode("utf-8"))
        sections = _markdown_sections(body)
    elif suffix == ".txt":
        sections = [Section(None, raw_bytes.decode("utf-8").strip())]
    elif suffix == ".json":
        data = json.loads(raw_bytes)
        meta = {
            k: data[k] for k in ("title", "doc_type", "service", "version", "owner") if k in data
        }
        fields = {k: v for k, v in data.items() if k not in meta}
        sections = [
            Section(str(key), json.dumps(value, indent=2) if not isinstance(value, str) else value)
            for key, value in fields.items()
        ]
    elif suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        sections = [
            Section(f"page {i + 1}", (page.extract_text() or "").strip(), page=i + 1)
            for i, page in enumerate(reader.pages)
        ]
        sections = [s for s in sections if s.text]
        info = reader.metadata
        if info and info.title:
            meta["title"] = info.title
    else:
        raise ValueError(f"unsupported document type: {path}")

    version = meta.get("version")
    return LoadedDocument(
        doc_key=rel,
        title=str(meta.get("title") or path.stem.replace("-", " ").title()),
        doc_type=str(meta.get("doc_type") or _infer_type(rel)),
        service=(str(meta["service"]) if meta.get("service") else None),
        declared_version=int(version) if version is not None else None,
        source_path=rel,
        checksum=checksum,
        sections=sections,
        metadata={k: v for k, v in meta.items() if k not in {"title", "doc_type", "service"}},
    )


def _infer_type(rel: str) -> str:
    for prefix, doc_type in (
        ("runbooks/", "runbook"),
        ("postmortems/", "postmortem"),
        ("api_contracts/", "api_contract"),
        ("architecture/", "architecture"),
        ("policies/", "policy"),
    ):
        if rel.startswith(prefix):
            return doc_type
    return "document"


def chunk_document(doc: LoadedDocument, *, max_chars: int = 1200) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in doc.sections:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", section.text) if p.strip()]
        current: list[str] = []
        for paragraph in paragraphs:
            if current and sum(len(p) for p in current) + len(paragraph) > max_chars:
                chunks.append(_chunk(len(chunks), section, current))
                current = current[-1:]  # One paragraph of overlap keeps context across cuts.
            current.append(paragraph)
        if current:
            chunks.append(_chunk(len(chunks), section, current))
    return chunks


def _chunk(index: int, section: Section, paragraphs: list[str]) -> Chunk:
    content = "\n\n".join(paragraphs)
    return Chunk(index, section.title, section.page, content, stable_hash(content, length=64))


def discover(root: Path) -> list[Path]:
    return sorted(
        p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )
