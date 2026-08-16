"""User story: 'As an operator, a silent failure gets caught instead of
discovered by a stakeholder.'

Acceptance criterion: a simulated silent failure (index not updated after a
source change) is detected and alerted within a measured time.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from drift_detector import db
from drift_detector.job import run_reconciliation_job

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
GRACE = 30.0  # seconds


def _edit_without_reindexing(source_dir, doc="billing-faq"):
    doc_path = source_dir / f"{doc}.md"
    text = doc_path.read_text(encoding="utf-8")
    doc_path.write_text(text.replace("Visa, Mastercard, and Amex", "Visa, Mastercard, Amex, and Discover"), encoding="utf-8")


def test_silent_failure_is_not_flagged_before_grace_period_elapses(workspace):
    source_dir, conn = workspace
    _edit_without_reindexing(source_dir)

    result = run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=T0 + timedelta(seconds=5)
    )
    assert result["drift_events"] == []
    assert result["candidate_count"] == 1  # seen, but not old enough to confirm


def test_silent_failure_is_detected_and_alerted_after_grace_period(workspace):
    source_dir, conn = workspace
    alerts = []

    change_time = T0
    _edit_without_reindexing(source_dir)

    run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=change_time,
        alert_fn=alerts.extend,
    )
    assert alerts == []  # first sighting, too fresh to confirm

    detection_time = change_time + timedelta(seconds=GRACE + 1)
    result = run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=detection_time,
        alert_fn=alerts.extend,
    )

    assert len(result["drift_events"]) == 1
    event = result["drift_events"][0]
    assert event.drift_type == "stale"
    assert event.document_id == "billing-faq"
    assert alerts == [event]  # alert fn was actually invoked with the event

    # Detection latency: time from the actual source change to confirmation.
    detected_at = datetime.fromisoformat(event.detected_at)
    latency_seconds = (detected_at - change_time).total_seconds()
    assert latency_seconds == GRACE + 1

    # It's also durably recorded, not just alerted in-memory.
    rows = db.all_drift_events(conn)
    assert len(rows) == 1
    assert rows[0]["drift_type"] == "stale"


def test_confirmed_drift_is_not_re_alerted_every_subsequent_run(workspace):
    """Once confirmed, a still-unresolved drift shouldn't spam a fresh alert
    every single reconciliation pass -- it was already reported."""
    source_dir, conn = workspace
    _edit_without_reindexing(source_dir)

    run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)
    run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=T0 + timedelta(seconds=GRACE + 1)
    )
    result = run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=T0 + timedelta(seconds=GRACE + 60)
    )

    assert result["drift_events"] == []  # already confirmed, no duplicate alert
    assert len(db.all_drift_events(conn)) == 1  # still just the one historical record


def test_silent_failure_resolves_once_indexer_finally_catches_up(workspace):
    from drift_detector.indexer import build_index

    source_dir, conn = workspace
    _edit_without_reindexing(source_dir)

    run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)
    confirm_time = T0 + timedelta(seconds=GRACE + 1)
    result = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=confirm_time)
    assert len(result["drift_events"]) == 1

    # Ops fixes it.
    build_index(source_dir, conn, now=confirm_time + timedelta(seconds=1))
    result2 = run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=confirm_time + timedelta(seconds=2)
    )
    assert result2["drift_events"] == []
    assert result2["candidate_count"] == 0
    # historical record of the earlier confirmed drift is preserved
    assert len(db.all_drift_events(conn)) == 1
