"""Shared data types."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

DRIFT_TYPES = ("missing", "stale", "orphaned")


@dataclass(frozen=True)
class DriftEvent:
    """One confirmed drift finding.

    Mirrors the spec's ``drift_events`` table: (detected_at, document_id,
    section_id, drift_type), plus the two hash values that made the
    diagnosis so a human can see exactly what mismatched.
    """

    document_id: str
    section_id: str
    drift_type: str  # 'missing' | 'stale' | 'orphaned'
    source_hash: Optional[str]
    index_hash: Optional[str]
    detected_at: str  # ISO-8601 timestamp

    def as_dict(self) -> dict:
        return {
            "document_id": self.document_id,
            "section_id": self.section_id,
            "drift_type": self.drift_type,
            "source_hash": self.source_hash,
            "index_hash": self.index_hash,
            "detected_at": self.detected_at,
        }
