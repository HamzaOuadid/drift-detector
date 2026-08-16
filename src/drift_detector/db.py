"""SQLite persistence for the reconciliation system.

Tables (columns beyond the spec's minimum are additive bookkeeping, kept
because the grace-period logic in :mod:`drift_detector.job` needs to know
*since when* a hash has been current, not just what it currently is):

- ``source_hashes``   (document_id, section_id, content_hash, last_seen_at,
                        first_seen_at)
- ``index_hashes``    (document_id, section_id, content_hash, indexed_at)
- ``drift_events``    (id, detected_at, document_id, section_id, drift_type,
                        source_hash, index_hash) -- append-only confirmed
                        findings, exactly the spec's ``drift_events`` table
                        plus the two hashes for evidence.
- ``drift_candidates`` (document_id, section_id, drift_type,
                        first_detected_at, confirmed) -- working state used
                        to implement the grace period; not part of the spec
                        data model, purely internal.
- ``job_runs``         (id, started_at, finished_at, candidate_count,
                        confirmed_count) -- run history, used for the
                        liveness/heartbeat check.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_hashes (
    document_id  TEXT NOT NULL,
    section_id   TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (document_id, section_id)
);

CREATE TABLE IF NOT EXISTS index_hashes (
    document_id  TEXT NOT NULL,
    section_id   TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    indexed_at   TEXT NOT NULL,
    PRIMARY KEY (document_id, section_id)
);

CREATE TABLE IF NOT EXISTS drift_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    detected_at  TEXT NOT NULL,
    document_id  TEXT NOT NULL,
    section_id   TEXT NOT NULL,
    drift_type   TEXT NOT NULL,
    source_hash  TEXT,
    index_hash   TEXT
);

CREATE TABLE IF NOT EXISTS drift_candidates (
    document_id       TEXT NOT NULL,
    section_id        TEXT NOT NULL,
    drift_type        TEXT NOT NULL,
    first_detected_at TEXT NOT NULL,
    confirmed         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (document_id, section_id)
);

CREATE TABLE IF NOT EXISTS job_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    finished_at      TEXT NOT NULL,
    candidate_count  INTEGER NOT NULL,
    confirmed_count  INTEGER NOT NULL
);
"""


def connect(db_path: Union[str, Path]) -> sqlite3.Connection:
    """Open (and if needed, initialize) the reconciliation database."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def _now_iso(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


# ---------------------------------------------------------------- source ---

def get_source_hashes(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT document_id, section_id, content_hash FROM source_hashes")
    return {f"{r['document_id']}::{r['section_id']}": r["content_hash"] for r in rows}


def replace_source_hashes(
    conn: sqlite3.Connection, hashes: dict[str, str], now: Optional[datetime] = None
) -> dict[str, str]:
    """Sync the ``source_hashes`` table to exactly match ``hashes``.

    New/changed keys get an upsert (``first_seen_at`` is only reset when the
    hash actually changes -- that's what lets the job measure "how long has
    this version been the current one"). Keys no longer present are
    deleted, which is what turns a deleted source document into an
    'orphaned' index entry on the next reconcile instead of silently
    disappearing.
    """
    ts = _now_iso(now)
    existing = {
        (r["document_id"], r["section_id"]): r["content_hash"]
        for r in conn.execute("SELECT document_id, section_id, content_hash FROM source_hashes")
    }

    for key, h in hashes.items():
        document_id, _, section_id = key.partition("::")
        prev_hash = existing.get((document_id, section_id))
        if prev_hash is None:
            conn.execute(
                "INSERT INTO source_hashes (document_id, section_id, content_hash, "
                "last_seen_at, first_seen_at) VALUES (?, ?, ?, ?, ?)",
                (document_id, section_id, h, ts, ts),
            )
        elif prev_hash != h:
            conn.execute(
                "UPDATE source_hashes SET content_hash=?, last_seen_at=?, first_seen_at=? "
                "WHERE document_id=? AND section_id=?",
                (h, ts, ts, document_id, section_id),
            )
        else:
            conn.execute(
                "UPDATE source_hashes SET last_seen_at=? WHERE document_id=? AND section_id=?",
                (ts, document_id, section_id),
            )

    current_keys = set(hashes.keys())
    for (document_id, section_id) in existing:
        if f"{document_id}::{section_id}" not in current_keys:
            conn.execute(
                "DELETE FROM source_hashes WHERE document_id=? AND section_id=?",
                (document_id, section_id),
            )

    conn.commit()
    return hashes


# ----------------------------------------------------------------- index ---

def get_index_hashes(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT document_id, section_id, content_hash FROM index_hashes")
    return {f"{r['document_id']}::{r['section_id']}": r["content_hash"] for r in rows}


def upsert_index_hash(
    conn: sqlite3.Connection, document_id: str, section_id: str, content_hash: str, now=None
) -> None:
    ts = _now_iso(now)
    conn.execute(
        "INSERT INTO index_hashes (document_id, section_id, content_hash, indexed_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(document_id, section_id) DO UPDATE SET "
        "content_hash=excluded.content_hash, indexed_at=excluded.indexed_at",
        (document_id, section_id, content_hash, ts),
    )


def delete_index_entry(conn: sqlite3.Connection, document_id: str, section_id: str) -> None:
    conn.execute(
        "DELETE FROM index_hashes WHERE document_id=? AND section_id=?",
        (document_id, section_id),
    )


# ------------------------------------------------------------- candidates ---

def get_candidate(conn: sqlite3.Connection, document_id: str, section_id: str):
    return conn.execute(
        "SELECT * FROM drift_candidates WHERE document_id=? AND section_id=?",
        (document_id, section_id),
    ).fetchone()


def upsert_candidate(
    conn: sqlite3.Connection,
    document_id: str,
    section_id: str,
    drift_type: str,
    first_detected_at: str,
    confirmed: bool,
) -> None:
    conn.execute(
        "INSERT INTO drift_candidates (document_id, section_id, drift_type, "
        "first_detected_at, confirmed) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(document_id, section_id) DO UPDATE SET "
        "drift_type=excluded.drift_type, first_detected_at=excluded.first_detected_at, "
        "confirmed=excluded.confirmed",
        (document_id, section_id, drift_type, first_detected_at, int(confirmed)),
    )


def delete_candidate(conn: sqlite3.Connection, document_id: str, section_id: str) -> None:
    conn.execute(
        "DELETE FROM drift_candidates WHERE document_id=? AND section_id=?",
        (document_id, section_id),
    )


def all_candidates(conn: sqlite3.Connection):
    return conn.execute("SELECT * FROM drift_candidates").fetchall()


# --------------------------------------------------------------- events ----

def record_drift_events(conn: sqlite3.Connection, events) -> None:
    for e in events:
        conn.execute(
            "INSERT INTO drift_events (detected_at, document_id, section_id, drift_type, "
            "source_hash, index_hash) VALUES (?, ?, ?, ?, ?, ?)",
            (e.detected_at, e.document_id, e.section_id, e.drift_type, e.source_hash, e.index_hash),
        )
    conn.commit()


def all_drift_events(conn: sqlite3.Connection):
    return conn.execute("SELECT * FROM drift_events ORDER BY id").fetchall()


# ------------------------------------------------------------- job_runs ----

def record_job_run(
    conn: sqlite3.Connection,
    started_at: str,
    finished_at: str,
    candidate_count: int,
    confirmed_count: int,
) -> None:
    conn.execute(
        "INSERT INTO job_runs (started_at, finished_at, candidate_count, confirmed_count) "
        "VALUES (?, ?, ?, ?)",
        (started_at, finished_at, candidate_count, confirmed_count),
    )
    conn.commit()


def last_job_run(conn: sqlite3.Connection):
    return conn.execute("SELECT * FROM job_runs ORDER BY id DESC LIMIT 1").fetchone()
