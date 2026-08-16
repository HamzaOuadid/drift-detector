"""Section-level content hashing for source documents.

Documents live as markdown files. Each document is split into sections along
``##`` headers (a document with no headers is treated as a single "body"
section). Hashing at the section level -- rather than the whole document --
means a one-paragraph edit only invalidates that one section instead of
forcing a full document reprocess.

Content is normalized before hashing (line-ending and trailing-whitespace
differences are collapsed) so that purely cosmetic re-saves of a file never
register as a content change. Any change to the visible text does.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Union

_HEADER_RE = re.compile(r"^##\s+(?P<title>.+?)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class Section:
    """A single hashable unit of content within a document."""

    document_id: str
    section_id: str
    title: str
    content: str

    @property
    def key(self) -> str:
        """Composite key used everywhere hashes are keyed/stored."""
        return f"{self.document_id}::{self.section_id}"


def normalize(content: str) -> str:
    """Collapse insignificant whitespace so re-saves don't look like edits.

    - Normalizes CRLF/CR line endings to LF
    - Strips trailing whitespace from every line
    - Strips leading/trailing blank lines
    """
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip("\n")


def content_hash(content: str) -> str:
    """SHA-256 hex digest of the normalized content."""
    return hashlib.sha256(normalize(content).encode("utf-8")).hexdigest()


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "section"


def split_into_sections(document_id: str, text: str) -> list[Section]:
    """Split one document's raw text into ``##``-delimited sections.

    Falls back to a single "body" section when the document has no level-2
    headers. Duplicate header titles get a numeric suffix so section ids
    stay unique within a document.
    """
    matches = list(_HEADER_RE.finditer(text))
    if not matches:
        body = text.strip()
        if not body:
            return []
        return [Section(document_id, "body", "body", text)]

    sections: list[Section] = []
    seen_slugs: dict[str, int] = {}
    for i, m in enumerate(matches):
        title = m.group("title").strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        slug = _slugify(title)
        count = seen_slugs.get(slug, 0)
        seen_slugs[slug] = count + 1
        section_id = slug if count == 0 else f"{slug}-{count + 1}"
        sections.append(Section(document_id, section_id, title, body))
    return sections


def load_source_sections(source_dir: Union[str, Path]) -> list[Section]:
    """Walk a source directory of ``*.md`` files and split each into sections."""
    sections: list[Section] = []
    for path in sorted(Path(source_dir).glob("*.md")):
        document_id = path.stem
        text = path.read_text(encoding="utf-8")
        sections.extend(split_into_sections(document_id, text))
    return sections


def compute_hashes(source: Union[str, Path, Iterable[Section]]) -> dict[str, str]:
    """API contract: ``compute_hashes(source) -> dict[section_id, hash]``.

    ``source`` may be a directory path containing ``*.md`` documents, or an
    already-loaded iterable of :class:`Section` (handy in tests). Returns a
    dict keyed by ``"document_id::section_id"`` -> sha256 hex digest.
    """
    if isinstance(source, (str, Path)):
        sections = load_source_sections(source)
    else:
        sections = list(source)
    return {s.key: content_hash(s.content) for s in sections}
