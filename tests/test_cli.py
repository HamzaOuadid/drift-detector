"""End-to-end smoke tests for the demo CLI: both demo paths, driven exactly
the way the README instructs a human to drive them."""
from __future__ import annotations

from typer.testing import CliRunner

from drift_detector.cli import app

runner = CliRunner()


def _run(*args):
    result = runner.invoke(app, [str(a) for a in args])
    assert result.exit_code == 0, result.output
    return result.output


def test_init_produces_a_clean_baseline(tmp_path):
    ws = tmp_path / "demo"
    out = _run("init", ws)
    assert "0 drift event(s)" in out
    assert (ws / "source").exists()
    assert (ws / "drift.db").exists()


def test_legit_update_path_stays_silent(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("legit-update", ws, "--doc", "password-reset")
    out = _run("run", ws, "--grace-period", "0")
    assert "confirmed=0" in out


def test_silent_failure_path_is_eventually_confirmed(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("silent-failure", ws, "--doc", "billing-faq")
    # grace period 0 -> confirmed on the very next pass
    out = _run("run", ws, "--grace-period", "0")
    assert "confirmed=1" in out
    assert "CONFIRMED [stale] billing-faq" in out

    status_out = _run("status", ws)
    assert "stale billing-faq" in status_out


def test_delete_doc_path_confirms_orphaned(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("delete-doc", ws, "--doc", "refund-policy")
    out = _run("run", ws, "--grace-period", "0")
    assert "confirmed=3" in out  # refund-policy has 3 sections
    assert "orphaned" in out


def test_add_doc_path_confirms_missing(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("add-doc", ws, "--name", "new-policy")
    out = _run("run", ws, "--grace-period", "0")
    assert "confirmed=1" in out
    assert "missing" in out


def test_reindex_resolves_confirmed_drift_going_forward(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("silent-failure", ws, "--doc", "billing-faq")
    _run("run", ws, "--grace-period", "0")
    _run("reindex", ws)
    out = _run("run", ws, "--grace-period", "0")
    assert "confirmed=0" in out


def test_liveness_reports_alive_after_a_run(tmp_path):
    ws = tmp_path / "demo"
    _run("init", ws)
    _run("run", ws, "--grace-period", "0")
    out = _run("liveness", ws, "--max-staleness", "3600")
    assert "ALIVE" in out
