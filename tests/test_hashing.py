"""M1: section-level hashing unit tests (spec section 8/10)."""
from __future__ import annotations

from drift_detector.hashing import (
    Section,
    compute_hashes,
    content_hash,
    split_into_sections,
)

DOC = """# Password Reset

## Requesting a reset link
Go to the sign-in page and click "Forgot password".

## Choosing a new password
Passwords must be at least 10 characters.
"""


def test_identical_content_hashes_identically():
    assert content_hash("hello world") == content_hash("hello world")


def test_changed_content_hashes_differently():
    assert content_hash("hello world") != content_hash("hello there")


def test_whitespace_only_differences_do_not_change_hash():
    a = "line one\nline two\n"
    b = "line one   \nline two\n\n\n"  # trailing spaces + trailing blank lines
    c = "line one\r\nline two\r\n"  # CRLF
    assert content_hash(a) == content_hash(b) == content_hash(c)


def test_split_into_sections_by_h2_headers():
    sections = split_into_sections("password-reset", DOC)
    ids = [s.section_id for s in sections]
    assert ids == ["requesting-a-reset-link", "choosing-a-new-password"]
    assert "Forgot password" in sections[0].content


def test_split_into_sections_no_headers_falls_back_to_body():
    sections = split_into_sections("plain", "just some text\nwith no headers\n")
    assert len(sections) == 1
    assert sections[0].section_id == "body"


def test_split_into_sections_empty_document_yields_no_sections():
    assert split_into_sections("empty", "   \n  \n") == []


def test_duplicate_headers_get_unique_section_ids():
    doc = "# T\n\n## Notes\nfirst\n\n## Notes\nsecond\n"
    sections = split_into_sections("dup", doc)
    ids = [s.section_id for s in sections]
    assert ids == ["notes", "notes-2"]


def test_compute_hashes_from_sections_is_keyed_by_document_and_section():
    sections = [
        Section("docA", "intro", "Intro", "hello"),
        Section("docA", "body", "Body", "world"),
    ]
    hashes = compute_hashes(sections)
    assert set(hashes.keys()) == {"docA::intro", "docA::body"}
    assert hashes["docA::intro"] == content_hash("hello")


def test_compute_hashes_from_directory(tmp_path):
    (tmp_path / "doc1.md").write_text(DOC, encoding="utf-8")
    hashes = compute_hashes(tmp_path)
    assert set(hashes.keys()) == {
        "doc1::requesting-a-reset-link",
        "doc1::choosing-a-new-password",
    }


def test_a_real_content_edit_changes_only_that_sections_hash(tmp_path):
    (tmp_path / "doc1.md").write_text(DOC, encoding="utf-8")
    before = compute_hashes(tmp_path)

    edited = DOC.replace("at least 10 characters", "at least 12 characters")
    (tmp_path / "doc1.md").write_text(edited, encoding="utf-8")
    after = compute_hashes(tmp_path)

    assert before["doc1::requesting-a-reset-link"] == after["doc1::requesting-a-reset-link"]
    assert before["doc1::choosing-a-new-password"] != after["doc1::choosing-a-new-password"]
