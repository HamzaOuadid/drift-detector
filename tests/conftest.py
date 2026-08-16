from __future__ import annotations

from pathlib import Path

import pytest

from drift_detector import db, demo_data
from drift_detector.indexer import build_index


@pytest.fixture
def workspace(tmp_path: Path):
    """A demo workspace: synthetic source corpus + a fully synced index + db."""
    source_dir = tmp_path / "source"
    db_path = tmp_path / "drift.db"
    demo_data.write_demo_source(source_dir)
    conn = db.connect(db_path)
    build_index(source_dir, conn)
    return source_dir, conn
