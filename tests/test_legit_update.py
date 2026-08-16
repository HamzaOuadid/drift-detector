"""User story: 'As an operator, legitimate updates reconcile without noise.'

Acceptance criterion: a real content update to the source triggers correct
re-indexing with zero false alerts.

These tests drive the full job (scan -> reconcile -> grace period ->
alert) against the synthetic demo corpus, using controlled timestamps
(rather than real sleeps) so they're both fast and deterministic.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from drift_detector.indexer import build_index
from drift_detector.job import run_reconciliation_job

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
GRACE = 30.0  # seconds


def test_fresh_workspace_has_zero_drift(workspace):
    source_dir, conn = workspace
    result = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)
    assert result["drift_events"] == []
    assert result["candidate_count"] == 0


def test_edit_then_immediate_reindex_produces_zero_confirmed_drift(workspace):
    """The indexer keeps up (as it should) -- never even a raw candidate."""
    source_dir, conn = workspace
    doc_path = source_dir / "password-reset.md"
    text = doc_path.read_text(encoding="utf-8")
    doc_path.write_text(text.replace("30 minutes", "60 minutes"), encoding="utf-8")

    build_index(source_dir, conn, now=T0)  # indexer keeps up immediately
    result = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=T0)

    assert result["drift_events"] == []
    assert result["candidate_count"] == 0


def test_edit_with_indexer_catching_up_within_grace_period_never_alerts(workspace):
    """Realistic timing: the indexer takes a few seconds to catch up.

    A reconciliation pass that runs *during* that window should never
    confirm/alert -- that's the "legitimate timing difference" edge case
    called out in the spec. Only if the indexer never catches up should
    anything fire (covered in test_silent_failure.py).
    """
    source_dir, conn = workspace
    doc_path = source_dir / "billing-faq.md"
    text = doc_path.read_text(encoding="utf-8")
    doc_path.write_text(text.replace("15% discount", "20% discount"), encoding="utf-8")

    t_edit = T0
    t_scan_before_reindex = T0 + timedelta(seconds=5)  # job runs before indexer catches up
    t_indexer_runs = T0 + timedelta(seconds=8)
    t_scan_after_reindex = T0 + timedelta(seconds=12)

    r1 = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=t_scan_before_reindex)
    assert r1["drift_events"] == []  # raw mismatch exists, but not old enough to confirm
    assert r1["candidate_count"] == 1

    build_index(source_dir, conn, now=t_indexer_runs)

    r2 = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=t_scan_after_reindex)
    assert r2["drift_events"] == []
    assert r2["candidate_count"] == 0  # candidate resolved, removed silently

    # And nothing was ever written to the confirmed drift_events log.
    from drift_detector import db

    assert db.all_drift_events(conn) == []


def test_false_positive_rate_across_many_legitimate_updates_is_zero(workspace):
    """Simulates a run of 10 legitimate edit-then-reindex cycles across
    different documents/sections and asserts not one of them ever produces
    a confirmed drift event -- the false-positive rate the spec's
    Definition of Done asks to be published."""
    source_dir, conn = workspace
    docs = ["password-reset", "billing-faq", "shipping-policy", "api-rate-limits", "refund-policy"]
    total_confirmed = 0
    cycles = 0

    t = T0
    for i in range(10):
        doc = docs[i % len(docs)]
        doc_path = source_dir / f"{doc}.md"
        text = doc_path.read_text(encoding="utf-8")
        doc_path.write_text(text + f"\n<!-- revision {i} -->\n", encoding="utf-8")

        build_index(source_dir, conn, now=t)  # legitimate: indexer keeps up
        result = run_reconciliation_job(source_dir, conn, grace_period_seconds=GRACE, now=t)
        total_confirmed += len(result["drift_events"])
        cycles += 1
        t += timedelta(minutes=5)

    false_positive_rate = total_confirmed / cycles
    assert false_positive_rate == 0.0
