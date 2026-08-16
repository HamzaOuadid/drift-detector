"""Pure reconcile() unit tests -- the exact API-contract function."""
from __future__ import annotations

from datetime import datetime, timezone

from drift_detector.reconcile import reconcile

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def by_type(events):
    out: dict[str, list] = {}
    for e in events:
        out.setdefault(e.drift_type, []).append(e)
    return out


def test_matching_hashes_produce_no_drift():
    source = {"docA::intro": "h1", "docA::body": "h2"}
    index = {"docA::intro": "h1", "docA::body": "h2"}
    assert reconcile(source, index, now=NOW) == []


def test_index_missing_a_source_section_is_missing():
    source = {"docA::intro": "h1"}
    index = {}
    events = reconcile(source, index, now=NOW)
    assert len(events) == 1
    assert events[0].drift_type == "missing"
    assert events[0].document_id == "docA"
    assert events[0].section_id == "intro"
    assert events[0].source_hash == "h1"
    assert events[0].index_hash is None


def test_changed_hash_is_stale():
    source = {"docA::intro": "h2"}
    index = {"docA::intro": "h1"}
    events = reconcile(source, index, now=NOW)
    assert len(events) == 1
    assert events[0].drift_type == "stale"
    assert events[0].source_hash == "h2"
    assert events[0].index_hash == "h1"


def test_index_only_section_is_orphaned():
    source = {}
    index = {"docA::intro": "h1"}
    events = reconcile(source, index, now=NOW)
    assert len(events) == 1
    assert events[0].drift_type == "orphaned"
    assert events[0].source_hash is None
    assert events[0].index_hash == "h1"


def test_mixed_drift_types_all_classified_independently():
    source = {
        "docA::intro": "h1",       # unchanged -> no drift
        "docA::body": "h2-new",    # changed -> stale
        "docB::intro": "h3",       # never indexed -> missing
    }
    index = {
        "docA::intro": "h1",
        "docA::body": "h2-old",
        "docC::intro": "h4",       # deleted from source -> orphaned
    }
    grouped = by_type(reconcile(source, index, now=NOW))
    assert {e.section_id for e in grouped["stale"]} == {"body"}
    assert {e.document_id for e in grouped["missing"]} == {"docB"}
    assert {e.document_id for e in grouped["orphaned"]} == {"docC"}
