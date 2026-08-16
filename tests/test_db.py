from __future__ import annotations

from datetime import datetime, timezone

from drift_detector import db

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_connect_creates_tables(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    tables = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {"source_hashes", "index_hashes", "drift_events", "drift_candidates", "job_runs"} <= tables


def test_replace_source_hashes_roundtrip(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    db.replace_source_hashes(conn, {"docA::intro": "h1"}, now=NOW)
    assert db.get_source_hashes(conn) == {"docA::intro": "h1"}


def test_replace_source_hashes_deletes_removed_keys(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    db.replace_source_hashes(conn, {"docA::intro": "h1", "docA::body": "h2"}, now=NOW)
    db.replace_source_hashes(conn, {"docA::intro": "h1"}, now=NOW)  # body removed
    assert db.get_source_hashes(conn) == {"docA::intro": "h1"}


def test_replace_source_hashes_preserves_first_seen_when_unchanged(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    db.replace_source_hashes(conn, {"docA::intro": "h1"}, now=NOW)
    later = datetime(2026, 1, 2, tzinfo=timezone.utc)
    db.replace_source_hashes(conn, {"docA::intro": "h1"}, now=later)
    row = conn.execute("SELECT * FROM source_hashes").fetchone()
    assert row["first_seen_at"] == NOW.isoformat()
    assert row["last_seen_at"] == later.isoformat()


def test_replace_source_hashes_resets_first_seen_when_content_changes(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    db.replace_source_hashes(conn, {"docA::intro": "h1"}, now=NOW)
    later = datetime(2026, 1, 2, tzinfo=timezone.utc)
    db.replace_source_hashes(conn, {"docA::intro": "h2"}, now=later)
    row = conn.execute("SELECT * FROM source_hashes").fetchone()
    assert row["first_seen_at"] == later.isoformat()
    assert row["content_hash"] == "h2"


def test_index_hash_upsert_and_delete(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    db.upsert_index_hash(conn, "docA", "intro", "h1", now=NOW)
    assert db.get_index_hashes(conn) == {"docA::intro": "h1"}
    db.delete_index_entry(conn, "docA", "intro")
    assert db.get_index_hashes(conn) == {}


def test_drift_events_are_recorded_and_listed(tmp_path):
    from drift_detector.models import DriftEvent

    conn = db.connect(tmp_path / "x.db")
    event = DriftEvent("docA", "intro", "stale", "h2", "h1", NOW.isoformat())
    db.record_drift_events(conn, [event])
    rows = db.all_drift_events(conn)
    assert len(rows) == 1
    assert rows[0]["drift_type"] == "stale"


def test_job_run_liveness_bookkeeping(tmp_path):
    conn = db.connect(tmp_path / "x.db")
    assert db.last_job_run(conn) is None
    db.record_job_run(conn, NOW.isoformat(), NOW.isoformat(), candidate_count=0, confirmed_count=0)
    row = db.last_job_run(conn)
    assert row["candidate_count"] == 0
