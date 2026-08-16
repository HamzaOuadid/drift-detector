"""Edge cases called out in the spec (section 9) and by the task brief:
missing vs. changed vs. deleted records, and job-liveness."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from drift_detector import db
from drift_detector.job import check_liveness, run_reconciliation_job

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
GRACE = 30.0


def _confirm(source_dir, conn, at=T0):
    run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=at)
    return run_reconciliation_job(
        source_dir, conn, grace_period_seconds=GRACE, now=at + timedelta(seconds=GRACE + 1)
    )


def test_deleted_source_document_is_classified_orphaned_not_missed(workspace):
    """Spec 9: 'Source document deleted entirely -- must be classified as
    orphaned in the index, not just missed.'"""
    source_dir, conn = workspace
    (source_dir / "refund-policy.md").unlink()

    result = _confirm(source_dir, conn)
    types = {e.drift_type for e in result["drift_events"]}
    docs = {e.document_id for e in result["drift_events"]}
    assert types == {"orphaned"}
    assert docs == {"refund-policy"}
    # every section of the deleted doc is accounted for, none silently dropped
    section_ids = {e.section_id for e in result["drift_events"]}
    assert section_ids == {"eligibility-window", "processing-time", "partial-refunds"}


def test_new_unindexed_document_is_classified_missing(workspace):
    source_dir, conn = workspace
    (source_dir / "data-export-policy.md").write_text(
        "# Data Export Policy\n\n## Overview\nYou can export your data at any time.\n",
        encoding="utf-8",
    )

    result = _confirm(source_dir, conn)
    assert len(result["drift_events"]) == 1
    event = result["drift_events"][0]
    assert event.drift_type == "missing"
    assert event.document_id == "data-export-policy"
    assert event.index_hash is None
    assert event.source_hash is not None


def test_renamed_section_header_is_missing_plus_orphaned_not_silently_ignored(workspace):
    """Restructuring a document (renaming a ## header) changes the section's
    id, so the hasher correctly reports it as a new section (missing) plus
    an abandoned old one (orphaned) rather than silently treating a moved
    section as unchanged. This is a deliberate design tradeoff -- see
    README Risks/Open Questions -- documented here so the behavior is
    pinned down by a test rather than discovered by surprise."""
    source_dir, conn = workspace
    doc_path = source_dir / "account-security.md"
    text = doc_path.read_text(encoding="utf-8")
    doc_path.write_text(text.replace("## Session management", "## Session handling"), encoding="utf-8")

    result = _confirm(source_dir, conn)
    types = {e.drift_type for e in result["drift_events"]}
    assert types == {"missing", "orphaned"}
    section_ids = {e.section_id for e in result["drift_events"]}
    assert "session-handling" in section_ids  # new section id -> missing
    assert "session-management" in section_ids  # old section id -> orphaned


def test_liveness_check_reports_dead_when_no_runs_recorded(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    result = check_liveness(conn, max_staleness_seconds=300)
    assert result["alive"] is False
    assert result["last_run_at"] is None


def test_liveness_check_reports_alive_right_after_a_run(workspace):
    source_dir, conn = workspace
    run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)
    result = check_liveness(conn, max_staleness_seconds=300, now=T0 + timedelta(seconds=10))
    assert result["alive"] is True


def test_liveness_check_reports_stale_after_scheduler_outage(workspace):
    """Spec 9: 'Reconciliation job itself fails to run (e.g. scheduler
    outage) -- should have its own liveness check.' This test proves the
    liveness function correctly flags a gap; wiring an external monitor to
    call it on a cadence is documented as a deployment responsibility, not
    something this repo can guarantee for itself (see README)."""
    source_dir, conn = workspace
    run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)
    much_later = T0 + timedelta(hours=2)
    result = check_liveness(conn, max_staleness_seconds=300, now=much_later)
    assert result["alive"] is False
    assert "exceeds" in result["reason"]
