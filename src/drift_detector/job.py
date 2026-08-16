"""The reconciliation job: the thing a scheduler (cron / Task Scheduler /
Dagster) actually invokes on a cadence.

Grace period, and why it exists
--------------------------------
A raw hash mismatch by itself is not proof of a silent failure. A perfectly
healthy system has a brief window, on every legitimate edit, where the
source has changed and the index hasn't caught up *yet* -- the indexer just
hasn't run. Alerting on that window would train operators to ignore alerts.

So the job doesn't alert on a raw mismatch until it has survived for at
least ``grace_period_seconds``. It tracks each mismatching (document_id,
section_id) as a *candidate* in the ``drift_candidates`` table, remembering
the first moment it was observed. With a positive grace period this means
at least one extra reconciliation pass has to see the same mismatch before
anything fires; with ``grace_period_seconds=0`` (used in the demo CLI for
instant feedback) a mismatch confirms on the very first pass that sees it,
since its age is already >= 0. Once a candidate's age clears the threshold
it gets promoted to a confirmed :class:`~drift_detector.models.DriftEvent`,
written to ``drift_events``, and alerted on. If the mismatch resolves before
the grace period elapses (the indexer caught up), the candidate is deleted
and nothing is ever recorded or alerted -- that's what keeps the
false-positive rate on legitimate updates at zero.

This also gives a real, measurable "detection latency" for a genuine silent
failure: roughly ``grace_period_seconds`` plus however long it takes the
next scheduled run to notice the candidate has aged out.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Union

from . import alerting, db
from .hashing import compute_hashes
from .models import DriftEvent
from .reconcile import reconcile


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def scan_source(
    source_dir: Union[str, Path], conn: sqlite3.Connection, now: Optional[datetime] = None
) -> dict[str, str]:
    """Recompute source hashes and sync them into ``source_hashes``."""
    hashes = compute_hashes(source_dir)
    return db.replace_source_hashes(conn, hashes, now=now)


def _update_candidates(
    conn: sqlite3.Connection,
    raw_events: list[DriftEvent],
    now: datetime,
    grace_period_seconds: float,
) -> list[DriftEvent]:
    """Advance the candidate state machine one tick; return newly-confirmed events."""
    now_iso = now.isoformat()
    raw_by_key = {(e.document_id, e.section_id): e for e in raw_events}

    newly_confirmed: list[DriftEvent] = []

    for (document_id, section_id), event in raw_by_key.items():
        row = db.get_candidate(conn, document_id, section_id)
        if row is None or row["drift_type"] != event.drift_type:
            # New candidate, or the mismatch changed shape (e.g. 'missing'
            # became 'stale' because it got half-indexed) -- restart the clock.
            first_detected_at = now_iso
            already_confirmed = False
        else:
            first_detected_at = row["first_detected_at"]
            already_confirmed = bool(row["confirmed"])

        age = (now - _parse_iso(first_detected_at)).total_seconds()
        confirm_now = (not already_confirmed) and age >= grace_period_seconds

        db.upsert_candidate(
            conn,
            document_id,
            section_id,
            event.drift_type,
            first_detected_at,
            confirmed=already_confirmed or confirm_now,
        )

        if confirm_now:
            newly_confirmed.append(
                DriftEvent(
                    document_id,
                    section_id,
                    event.drift_type,
                    event.source_hash,
                    event.index_hash,
                    now_iso,
                )
            )

    # Anything no longer in raw_events has resolved (indexer caught up, or
    # the drift went away for whatever reason) -- self-heal silently.
    for row in db.all_candidates(conn):
        key = (row["document_id"], row["section_id"])
        if key not in raw_by_key:
            db.delete_candidate(conn, *key)

    conn.commit()
    return newly_confirmed


def run_reconciliation_job(
    source_dir: Union[str, Path],
    conn: sqlite3.Connection,
    *,
    grace_period_seconds: float = 0.0,
    now: Optional[datetime] = None,
    alert_fn: Optional[Callable[[list[DriftEvent]], None]] = None,
    webhook_url: Optional[str] = None,
    alert_log_path: Optional[Union[str, Path]] = None,
) -> dict:
    """Run one reconciliation pass.

    Matches the spec's API contract:
        run_reconciliation_job() -> {drift_events: list, checked_at: timestamp}

    Extra keys (``candidate_count``) are additive and safe to ignore.
    """
    started = now or datetime.now(timezone.utc)

    source_hashes = scan_source(source_dir, conn, now=started)
    index_hashes = db.get_index_hashes(conn)
    raw_events = reconcile(source_hashes, index_hashes, now=started)

    confirmed = _update_candidates(conn, raw_events, started, grace_period_seconds)

    if confirmed:
        db.record_drift_events(conn, confirmed)
        emit = alert_fn or (
            lambda events: alerting.send_alerts(
                events, webhook_url=webhook_url, log_path=alert_log_path
            )
        )
        emit(confirmed)

    finished = datetime.now(timezone.utc) if now is None else now
    db.record_job_run(
        conn,
        started_at=started.isoformat(),
        finished_at=finished.isoformat(),
        candidate_count=len(raw_events),
        confirmed_count=len(confirmed),
    )

    return {
        "drift_events": confirmed,
        "checked_at": started.isoformat(),
        "candidate_count": len(raw_events),
    }


def check_liveness(
    conn: sqlite3.Connection, max_staleness_seconds: float, now: Optional[datetime] = None
) -> dict:
    """Has the reconciliation job itself run recently?

    This is a partial mitigation for "the scheduler stops running and
    nobody notices" -- see the README's Risks section for why it's only
    partial (something external still has to call this and page on it).
    """
    now = now or datetime.now(timezone.utc)
    row = db.last_job_run(conn)
    if row is None:
        return {"alive": False, "reason": "no job runs recorded", "last_run_at": None}

    last_run = _parse_iso(row["finished_at"])
    age = (now - last_run).total_seconds()
    alive = age <= max_staleness_seconds
    return {
        "alive": alive,
        "reason": None if alive else f"last run {age:.0f}s ago exceeds {max_staleness_seconds:.0f}s budget",
        "last_run_at": row["finished_at"],
        "age_seconds": age,
    }
