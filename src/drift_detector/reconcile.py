"""Pure hash-comparison reconciliation.

This is the exact function named in the spec's API contract:

    reconcile(source_hashes, index_hashes) -> list[DriftEvent]

It takes two plain dicts of ``"document_id::section_id" -> content_hash``
(as produced by :func:`drift_detector.hashing.compute_hashes`) and returns
every mismatch, classified by type. It has no I/O and no notion of "grace
period" -- it reports every raw mismatch it sees. The job layer
(:mod:`drift_detector.job`) is what decides whether a raw mismatch is old
enough to be worth alerting on.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from .models import DriftEvent


def _split_key(key: str) -> tuple[str, str]:
    document_id, _, section_id = key.partition("::")
    return document_id, section_id


def reconcile(
    source_hashes: dict[str, str],
    index_hashes: dict[str, str],
    *,
    now: Optional[datetime] = None,
) -> list[DriftEvent]:
    """Compare source section hashes against indexed section hashes.

    Classifies every mismatch as:

    - ``missing``  -- section exists in the source but was never indexed
    - ``stale``    -- section exists in both but the index hash is out of date
    - ``orphaned`` -- section exists in the index but no longer in the source
    """
    ts = (now or datetime.now(timezone.utc)).isoformat()
    events: list[DriftEvent] = []

    for key, s_hash in source_hashes.items():
        document_id, section_id = _split_key(key)
        if key not in index_hashes:
            events.append(DriftEvent(document_id, section_id, "missing", s_hash, None, ts))
        elif index_hashes[key] != s_hash:
            events.append(
                DriftEvent(document_id, section_id, "stale", s_hash, index_hashes[key], ts)
            )

    for key, i_hash in index_hashes.items():
        if key not in source_hashes:
            document_id, section_id = _split_key(key)
            events.append(DriftEvent(document_id, section_id, "orphaned", None, i_hash, ts))

    # Stable ordering makes output (and tests) deterministic.
    events.sort(key=lambda e: (e.document_id, e.section_id, e.drift_type))
    return events
