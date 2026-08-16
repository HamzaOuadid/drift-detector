"""Command-line demo harness.

Everything here operates on a "workspace" directory with a fixed layout::

    <workspace>/
        source/       the source of record (markdown documents)
        drift.db      sqlite: source_hashes, index_hashes, drift_events, ...
        alerts.log    JSON-lines evidence trail of every fired alert

The commands are the two demo paths from the spec (``legit-update`` /
``silent-failure``) plus the edge-case triggers (``delete-doc`` /
``add-doc``) and the operational commands a real deployment would use
(``run``, ``watch``, ``status``, ``liveness``).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer

from . import db, demo_data
from .indexer import build_index
from .job import check_liveness, run_reconciliation_job

app = typer.Typer(add_completion=False, help="Reconciliation / silent-drift detector demo CLI.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def _paths(workspace: Path) -> tuple[Path, Path]:
    source_dir = workspace / "source"
    db_path = workspace / "drift.db"
    return source_dir, db_path


def _alert_log(workspace: Path) -> Path:
    return workspace / "alerts.log"


@app.command()
def init(workspace: Path = typer.Argument(Path("./demo"))):
    """Create a fresh demo workspace: synthetic source corpus + a fully synced index."""
    source_dir, db_path = _paths(workspace)
    if db_path.exists():
        db_path.unlink()
    doc_ids = demo_data.write_demo_source(source_dir)
    conn = db.connect(db_path)
    build_index(source_dir, conn)
    result = run_reconciliation_job(source_dir, conn, grace_period_seconds=0.0)
    typer.echo(f"Initialized workspace at {workspace}")
    typer.echo(f"  documents: {len(doc_ids)} ({', '.join(doc_ids)})")
    typer.echo(f"  baseline reconciliation: {len(result['drift_events'])} drift event(s) (expect 0)")


@app.command()
def run(
    workspace: Path = typer.Argument(Path("./demo")),
    grace_period: float = typer.Option(5.0, help="Seconds a mismatch must persist before it's confirmed/alerted."),
    webhook: Optional[str] = typer.Option(None, help="Webhook URL to POST confirmed drift events to."),
):
    """Run one reconciliation pass and print the result."""
    source_dir, db_path = _paths(workspace)
    conn = db.connect(db_path)
    result = run_reconciliation_job(
        source_dir,
        conn,
        grace_period_seconds=grace_period,
        webhook_url=webhook,
        alert_log_path=_alert_log(workspace),
    )
    typer.echo(f"checked_at={result['checked_at']} candidates={result['candidate_count']} "
               f"confirmed={len(result['drift_events'])}")
    for e in result["drift_events"]:
        typer.echo(f"  CONFIRMED [{e.drift_type}] {e.document_id}::{e.section_id}")


@app.command()
def watch(
    workspace: Path = typer.Argument(Path("./demo")),
    interval: float = typer.Option(10.0, help="Seconds between reconciliation passes."),
    grace_period: float = typer.Option(5.0),
    webhook: Optional[str] = typer.Option(None),
):
    """Simple built-in scheduler: run the job on a fixed interval until interrupted.

    A real deployment should prefer OS cron / Windows Task Scheduler / Dagster
    over this loop (see README) -- it's here so the whole demo can run from
    one process with no external scheduler dependency.
    """
    source_dir, db_path = _paths(workspace)
    conn = db.connect(db_path)
    typer.echo(f"Watching {source_dir} every {interval}s (Ctrl+C to stop)...")
    try:
        while True:
            result = run_reconciliation_job(
                source_dir,
                conn,
                grace_period_seconds=grace_period,
                webhook_url=webhook,
                alert_log_path=_alert_log(workspace),
            )
            typer.echo(
                f"[{result['checked_at']}] candidates={result['candidate_count']} "
                f"confirmed={len(result['drift_events'])}"
            )
            time.sleep(interval)
    except KeyboardInterrupt:
        typer.echo("stopped.")


@app.command()
def status(workspace: Path = typer.Argument(Path("./demo"))):
    """Show confirmed drift history and any open (not-yet-confirmed) candidates."""
    _, db_path = _paths(workspace)
    conn = db.connect(db_path)
    events = db.all_drift_events(conn)
    candidates = db.all_candidates(conn)

    typer.echo(f"confirmed drift_events ({len(events)}):")
    for e in events:
        typer.echo(f"  [{e['detected_at']}] {e['drift_type']} {e['document_id']}::{e['section_id']}")

    typer.echo(f"open candidates ({len(candidates)}):")
    for c in candidates:
        state = "confirmed" if c["confirmed"] else "pending grace period"
        typer.echo(
            f"  {c['document_id']}::{c['section_id']} type={c['drift_type']} "
            f"since={c['first_detected_at']} ({state})"
        )


@app.command("legit-update")
def legit_update(
    workspace: Path = typer.Argument(Path("./demo")),
    doc: str = typer.Option("password-reset", help="Document id (filename without .md) to edit."),
):
    """Demo path 1: edit a source document AND reindex it -- should reconcile silently."""
    source_dir, db_path = _paths(workspace)
    doc_path = source_dir / f"{doc}.md"
    text = doc_path.read_text(encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    text += f"\n## Update log\nContent reviewed and confirmed accurate as of {stamp}.\n"
    doc_path.write_text(text, encoding="utf-8")

    conn = db.connect(db_path)
    build_index(source_dir, conn)
    typer.echo(f"Edited {doc}.md and reindexed immediately (legitimate update, indexer kept up).")


@app.command("silent-failure")
def silent_failure(
    workspace: Path = typer.Argument(Path("./demo")),
    doc: str = typer.Option("billing-faq", help="Document id (filename without .md) to edit."),
):
    """Demo path 2: edit a source document but DO NOT reindex -- simulates the indexer silently failing."""
    source_dir, db_path = _paths(workspace)
    doc_path = source_dir / f"{doc}.md"
    text = doc_path.read_text(encoding="utf-8")
    text = text.replace(
        "Visa, Mastercard, and Amex", "Visa, Mastercard, Amex, and Discover"
    ) if doc == "billing-faq" else text + "\n## Silent change\nThis change was never indexed.\n"
    doc_path.write_text(text, encoding="utf-8")
    typer.echo(f"Edited {doc}.md and deliberately skipped reindexing (simulated silent failure).")
    typer.echo("Run `drift-detector run` (repeatedly, past the grace period) to observe detection.")


@app.command("delete-doc")
def delete_doc(
    workspace: Path = typer.Argument(Path("./demo")),
    doc: str = typer.Option("refund-policy"),
):
    """Edge case: delete a source document entirely without reindexing -- should surface as 'orphaned'."""
    source_dir, _ = _paths(workspace)
    doc_path = source_dir / f"{doc}.md"
    doc_path.unlink(missing_ok=True)
    typer.echo(f"Deleted {doc}.md from the source (index still has it -> expect 'orphaned').")


@app.command("add-doc")
def add_doc(
    workspace: Path = typer.Argument(Path("./demo")),
    name: str = typer.Option("data-export-policy"),
):
    """Edge case: add a brand-new source document without indexing -- should surface as 'missing'."""
    source_dir, _ = _paths(workspace)
    (source_dir / f"{name}.md").write_text(
        f"# {name.replace('-', ' ').title()}\n\n## Overview\nThis document was just added and has "
        "not been indexed yet.\n",
        encoding="utf-8",
    )
    typer.echo(f"Added {name}.md to the source, not indexed (expect 'missing').")


@app.command()
def reindex(workspace: Path = typer.Argument(Path("./demo"))):
    """Manually run the indexer to bring the index back in sync with the source."""
    source_dir, db_path = _paths(workspace)
    conn = db.connect(db_path)
    hashes = build_index(source_dir, conn)
    typer.echo(f"Reindexed. Index now has {len(hashes)} section(s).")


@app.command()
def liveness(
    workspace: Path = typer.Argument(Path("./demo")),
    max_staleness: float = typer.Option(3600.0, help="Seconds since the last job run before it's considered dead."),
):
    """Check whether the reconciliation job itself has run recently."""
    _, db_path = _paths(workspace)
    conn = db.connect(db_path)
    result = check_liveness(conn, max_staleness)
    status_str = "ALIVE" if result["alive"] else "STALE"
    typer.echo(f"{status_str}: last_run_at={result['last_run_at']} reason={result['reason']}")


if __name__ == "__main__":
    app()
