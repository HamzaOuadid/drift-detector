"""The derived index: a stand-in for a real search index / cache / replica.

In production this would be an Elasticsearch/FAISS/whatever index build
step. For this project the "index" is just another SQLite table
(``index_hashes``) that stores what content the index *believes* it has for
each section. :func:`build_index` is the normal, successful indexing run: it
reads the current source and makes the index match it exactly, including
removing entries for sections that no longer exist in the source.

The whole point of the demo is that :func:`build_index` does NOT run
automatically on every source change -- that's the operator's job (wired
through the CLI / scheduler). Skipping it after a source edit is exactly
what "silent drift" means here.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional, Union

from . import db
from .hashing import load_source_sections


def build_index(
    source_dir: Union[str, Path], conn: sqlite3.Connection, now: Optional[datetime] = None
) -> dict[str, str]:
    """Rebuild the derived index so it exactly matches the current source.

    Returns the dict of hashes the index now holds.
    """
    sections = load_source_sections(source_dir)
    current = {s.key: s for s in sections}

    existing_keys = set(db.get_index_hashes(conn).keys())

    from .hashing import content_hash

    for key, section in current.items():
        document_id, _, section_id = key.partition("::")
        db.upsert_index_hash(conn, document_id, section_id, content_hash(section.content), now)

    for key in existing_keys - set(current.keys()):
        document_id, _, section_id = key.partition("::")
        db.delete_index_entry(conn, document_id, section_id)

    conn.commit()
    return db.get_index_hashes(conn)
