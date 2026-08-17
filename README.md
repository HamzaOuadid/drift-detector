# drift-detector

Content-hash based reconciliation that catches a derived search index
silently drifting from its source documents — alerting before a
stakeholder notices instead of after.

A generalized version of a reconciliation endpoint pattern common in
production RAG/search systems: a source of record and a derived index
inevitably drift (a reindex job silently fails, a doc gets deleted but
never purged from the index, a partial update leaves a section stale).
This project hashes both sides at section granularity, compares them on a
schedule, and only alerts once a mismatch has genuinely persisted — not on
every timing blip of a normal update rolling out.

## Architecture

```
source/*.md  --split into sections-->  hashing.py --content_hash()-->  source_hashes (sqlite)
                                                                              |
index_hashes (sqlite) <--build_index()-- indexer.py <-- (a real deployment's
   ^  "the derived index"                                 search-index build step)
   |
   +-- reconcile.py: pure reconcile(source_hashes, index_hashes) -> list[DriftEvent]
   |
   +-- job.py: run_reconciliation_job() wraps reconcile() with a grace-period
   |           state machine (drift_candidates table) so a mismatch only
   |           becomes a confirmed, alerted DriftEvent once it has persisted
   |           past grace_period_seconds -- see "Why a grace period" below.
   |
   +-- alerting.py: log line (always) + JSON-lines evidence file + optional
                     webhook POST on every confirmed DriftEvent
```

- **Source**: a folder of markdown documents (`demo/source/*.md`), the
  system of record. `hashing.py` splits each document into `##`-delimited
  sections and content-hashes each one independently, so a one-paragraph
  edit only ever invalidates that one section.
- **Derived index**: simulated as a second SQLite table (`index_hashes`)
  that an "indexer" (`indexer.py`) populates from the source — standing in
  for a real search index / cache / replica build step. The whole point of
  the demo is that this indexing step does **not** run automatically after
  every source edit; skipping it is what "silent drift" means here.
- **Reconciliation job** (`job.py`): compares current source hashes against
  recorded index hashes, classifies every mismatch as `missing` / `stale`
  / `orphaned`, and only promotes a mismatch to a confirmed, alerted
  `DriftEvent` once it has survived a configurable grace period.
- **Alerting** (`alerting.py`): a `logging.WARNING` line always fires; a
  JSON-lines evidence file and/or an HTTP webhook fire if configured.
- **Scheduler**: `drift-detector watch --interval N` is a minimal built-in
  loop. In production you'd wire this to OS cron / Windows Task Scheduler
  / Dagster instead — see [Risks / Open Questions](#risks--open-questions).

### Why a grace period?

A raw hash mismatch is not proof of a silent failure by itself. Every
healthy system has a brief window, on every legitimate edit, where the
source has changed and the indexer just hasn't run *yet*. Alerting
immediately on that window would train operators to ignore alerts —
exactly the trust-destroying outcome this project exists to prevent.

So a mismatch is tracked as a *candidate* (`drift_candidates` table,
keyed by first-seen timestamp) and only promoted to a confirmed,
alerted `DriftEvent` once its age clears `grace_period_seconds`. If the
indexer catches up before that, the candidate is silently deleted and
nothing is ever recorded — that's what keeps the false-positive rate on
legitimate updates at zero (measured below). If it doesn't catch up, the
candidate ages out and fires — with a directly measurable detection
latency (also measured below).

### Data model (SQLite, `demo/drift.db`)

Matches the spec's data model, plus small additive bookkeeping the
grace-period logic needs:

| table | columns |
|---|---|
| `source_hashes` | document_id, section_id, content_hash, last_seen_at, *first_seen_at* |
| `index_hashes` | document_id, section_id, content_hash, indexed_at |
| `drift_events` | id, detected_at, document_id, section_id, drift_type, *source_hash, index_hash* |
| `drift_candidates` *(internal)* | document_id, section_id, drift_type, first_detected_at, confirmed |
| `job_runs` *(internal)* | id, started_at, finished_at, candidate_count, confirmed_count |

*Italic* columns are additions beyond the spec's minimum schema, kept
because they're what let the job answer "how long has this been
mismatched" and "is the job itself still running" without extra tables
outside SQLite.

## Install

Requires Python 3.10+. SQLite (stdlib) instead of PostgreSQL — no Docker
or external database needed, per this environment's constraints; the spec
lists PostgreSQL under "Environment & Setup" but nothing in the data model
needs anything Postgres-specific.

```bash
git clone https://github.com/HamzaOuadid/drift-detector.git
cd drift-detector
pip install -e ".[dev]"
```

This installs the `drift-detector` CLI (Typer-based) on your PATH.

## Usage: the two demo paths

### Setup

```bash
$ drift-detector init demo
Initialized workspace at demo
  documents: 6 (password-reset, billing-faq, shipping-policy, api-rate-limits, refund-policy, account-security)
  baseline reconciliation: 0 drift event(s) (expect 0)
```

This writes six realistic multi-section support-doc articles to
`demo/source/*.md`, builds a fully-synced index, and runs one baseline
reconciliation pass (zero drift, as expected on a freshly synced pair).

### Demo path 1 — legitimate update reconciles silently

```bash
$ drift-detector legit-update demo --doc password-reset
Edited password-reset.md and reindexed immediately (legitimate update, indexer kept up).

$ drift-detector run demo --grace-period 5
checked_at=2026-08-16T18:25:02.650192+00:00 candidates=0 confirmed=0

$ drift-detector run demo --grace-period 5
checked_at=2026-08-16T18:25:04.177208+00:00 candidates=0 confirmed=0
```

Real content changed, the indexer ran, reconciliation stays quiet —
`candidates=0` the whole time because the hashes never actually diverged.
This is genuine output from a real run of this exact repo.

### Demo path 2 — silent failure is caught and alerted

```bash
$ drift-detector silent-failure demo --doc billing-faq
Edited billing-faq.md and deliberately skipped reindexing (simulated silent failure).
Run `drift-detector run` (repeatedly, past the grace period) to observe detection.

$ drift-detector run demo --grace-period 3
checked_at=2026-08-16T18:25:54.401349+00:00 candidates=1 confirmed=0
```

The mismatch is seen (`candidates=1`) but not yet old enough to confirm —
this is the grace period doing its job. Waiting past it:

```bash
$ sleep 4 && drift-detector run demo --grace-period 3
2026-08-16 20:27:26,745 WARNING DRIFT type=stale document=billing-faq section=payment-methods detected_at=2026-08-16T18:27:26.713010+00:00 source_hash=29c3c7aa78b6 index_hash=13069bcbe556
checked_at=2026-08-16T18:27:26.713010+00:00 candidates=1 confirmed=1
  CONFIRMED [stale] billing-faq::payment-methods

$ drift-detector status demo
confirmed drift_events (1):
  [2026-08-16T18:27:26.713010+00:00] stale billing-faq::payment-methods
open candidates (1):
  billing-faq::payment-methods type=stale since=2026-08-16T18:25:54.401349+00:00 (confirmed)

$ cat demo/alerts.log
{"document_id": "billing-faq", "section_id": "payment-methods", "drift_type": "stale", "source_hash": "29c3c7aa78b6844ce9a201d241a49ce05a01606e520cfd890353fbd461352c42", "index_hash": "13069bcbe55648cbac3270655fb945ae1c3ed127b72a6dad67526d230a2c2fa7", "detected_at": "2026-08-16T18:27:26.713010+00:00"}
```

**Measured detection latency on this run**: the source was edited at
`18:25:49.841545Z` and confirmed at `18:27:26.713010Z` — **96.9 seconds**,
almost all of which was wall-clock time spent typing the intervening
commands by hand for this README, not computation. The deterministic
`grace_period + time-to-next-scheduled-run` behavior is what the test
suite pins down exactly (`tests/test_silent_failure.py`): with a 30s
grace period and a job that runs every 31s, detection latency is exactly
31.0s, every time, and is asserted as such in the test.

### Edge cases: deletion and new-document drift

```bash
$ drift-detector delete-doc demo --doc refund-policy
Deleted refund-policy.md from the source (index still has it -> expect 'orphaned').

$ drift-detector add-doc demo --name data-export-policy
Added data-export-policy.md to the source, not indexed (expect 'missing').

$ drift-detector run demo --grace-period 0
2026-08-16 20:29:31,163 WARNING DRIFT type=missing document=data-export-policy section=overview detected_at=2026-08-16T18:29:31.105649+00:00 source_hash=1aa8f2949c78 index_hash=-
2026-08-16 20:29:31,165 WARNING DRIFT type=orphaned document=refund-policy section=eligibility-window detected_at=2026-08-16T18:29:31.105649+00:00 source_hash=- index_hash=77fec989e784
2026-08-16 20:29:31,167 WARNING DRIFT type=orphaned document=refund-policy section=partial-refunds detected_at=2026-08-16T18:29:31.105649+00:00 source_hash=- index_hash=2253532a01e5
2026-08-16 20:29:31,169 WARNING DRIFT type=orphaned document=refund-policy section=processing-time detected_at=2026-08-16T18:29:31.105649+00:00 source_hash=- index_hash=5acbfa4bb323
checked_at=2026-08-16T18:29:31.105649+00:00 candidates=5 confirmed=4
  CONFIRMED [missing] data-export-policy::overview
  CONFIRMED [orphaned] refund-policy::eligibility-window
  CONFIRMED [orphaned] refund-policy::partial-refunds
  CONFIRMED [orphaned] refund-policy::processing-time
```

A whole deleted document surfaces as `orphaned` for *every one* of its
sections (not silently dropped), and a brand-new unindexed document
surfaces as `missing` — exactly the classification the spec's edge cases
(section 9) call for. `--grace-period 0` is used here purely for instant
CLI feedback in this walkthrough; production deployments should use a
grace period long enough to cover normal indexer latency (see
`--grace-period` default of 5s, or larger in a real deployment).

### Recovering

```bash
$ drift-detector reindex demo
Reindexed. Index now has 17 section(s).

$ drift-detector run demo --grace-period 0
checked_at=2026-08-16T18:30:17.360696+00:00 candidates=0 confirmed=0

$ drift-detector liveness demo --max-staleness 3600
ALIVE: last_run_at=2026-08-16T18:30:17.388453+00:00 reason=None
```

`liveness` is the partial mitigation for "the reconciliation job itself
stops running" (spec section 9) — it reports whether a reconciliation
pass has happened recently. See [Risks](#risks--open-questions) for why
this is only a partial answer.

### Continuous operation

```bash
drift-detector watch demo --interval 300 --grace-period 600
```

Runs reconciliation every 5 minutes with a 10-minute grace period (tune
both to your real indexer's typical catch-up time). For a production
deployment, prefer OS cron / Windows Task Scheduler / Dagster over this
loop — `watch` exists so the whole demo can run from one process with no
external scheduler dependency.

## Testing

```bash
$ pytest tests/ -v
```

```
49 passed in 4.84s
```

Coverage by area:

- **Hashing** (`test_hashing.py`): identical content hashes identically,
  changed content hashes differently, whitespace/line-ending-only edits
  are normalized away, section splitting on `##` headers including
  duplicate-header disambiguation.
- **Reconciliation** (`test_reconcile.py`): the pure `reconcile()`
  function from the spec's API contract — every classification
  (missing/stale/orphaned/no-drift) tested directly on dicts.
- **Persistence** (`test_db.py`): SQLite schema creation, source-hash
  upsert/delete-on-removal, first-seen-at bookkeeping.
- **User story 1** (`test_legit_update.py`): a real content edit followed
  by prompt reindexing produces zero drift; a realistic indexer-catching-up
  timing gap (job runs mid-update) produces zero *confirmed* drift; a
  10-cycle simulation across 5 documents measures **false-positive rate =
  0/10 = 0%**.
- **User story 2** (`test_silent_failure.py`): a silent failure is not
  flagged before the grace period elapses, is confirmed and alerted after
  it does with an exactly-measured detection latency, is recorded once
  (not re-alerted every subsequent pass), and resolves cleanly once the
  indexer catches up.
- **Edge cases** (`test_edge_cases.py`): deleted source doc → `orphaned`
  for every section; new unindexed doc → `missing`; a renamed section
  header → `missing` + `orphaned` pair (a deliberate, tested design
  choice — see below); job liveness reporting alive/dead correctly.
- **Alerting** (`test_alerting.py`): JSON-lines log file, a real webhook
  POST verified against a local `HTTPServer`, and a dead webhook that
  fails without raising.
- **CLI** (`test_cli.py`): end-to-end smoke tests of every demo command
  via Typer's `CliRunner`.

## Proof metrics (Definition of Done)

- **False-positive rate on legitimate updates: 0%**, measured across a
  10-cycle simulation spanning 5 different documents and a realistic
  indexer-catch-up timing gap (`test_legit_update.py::test_false_positive_rate_across_many_legitimate_updates_is_zero`).
- **Detection latency for a simulated silent failure: deterministically
  `grace_period_seconds` + time until the next scheduled reconciliation
  pass**, asserted exactly in `test_silent_failure.py`
  (`test_silent_failure_is_detected_and_alerted_after_grace_period` — a
  30s grace period with a pass at `+31s` yields `latency == 31.0s`
  exactly), and demonstrated with real wall-clock timestamps in the demo
  walkthrough above (96.9s, dominated by manual typing time between
  commands, not computation).

## Edge cases & failure modes handled

- **Source document deleted entirely** → classified `orphaned` for every
  one of its sections, not silently dropped (spec section 9).
- **Legitimate timing differences** → the grace period absorbs the normal
  window between a source edit and the indexer catching up, so it's never
  mistaken for a failure (spec section 4 acceptance criterion).
- **Schema/structure changes** → renaming a `##` header changes that
  section's id, which the reconciler reports as a `missing` (new id) +
  `orphaned` (old id) pair rather than silently treating a moved section
  as unchanged, or crashing on the changed structure. This is a
  deliberate tradeoff, pinned down by
  `test_edge_cases.py::test_renamed_section_header_is_missing_plus_orphaned_not_silently_ignored`.
- **Missing vs. changed vs. deleted** are three distinct, independently
  tested classifications (`missing` / `stale` / `orphaned`), not
  collapsed into one generic "mismatch."
- **Reconciliation job's own reliability** → `check_liveness()` /
  `drift-detector liveness` reports whether a reconciliation pass has run
  recently. This is intentionally partial — see below.

## Risks / Open Questions

- **The reconciliation job's own reliability is a real, unclosed
  dependency.** `check_liveness()` can tell you the job hasn't run
  recently, but *something else* still has to call it on a cadence and
  page on the result (a cron-triggered healthcheck, an external monitor
  like healthchecks.io, etc.) — that wiring is outside this repo's scope.
  If the scheduler itself goes fully dark, nothing here notices on its
  own. This limitation is called out explicitly rather than
  overclaimed, per spec section 13.
- **PostgreSQL → SQLite.** The spec's Environment & Setup section lists
  PostgreSQL; this environment has no running Postgres/Docker daemon, and
  nothing in the data model needs multi-writer concurrency or
  Postgres-specific features, so SQLite was used instead (consistent with
  the other projects in this portfolio).
- **Dagster → a minimal built-in loop + documented cron/Task Scheduler
  wiring.** `drift-detector watch` is a plain `time.sleep` loop, not a
  Dagster pipeline. Wiring an actual Dagster schedule or OS-level cron job
  around `drift-detector run` would be straightforward but was cut as
  out-of-scope orchestration infra for a reconciliation-logic demo.
- **Section identity is header-derived, not content-addressed.**
  Renaming a header (not just editing its body) changes the section id,
  which is reported as `missing`+`orphaned` rather than "renamed." A
  content-similarity-based section-matching heuristic (to catch renames
  as renames) was considered and cut — it would add real complexity for
  a case the spec doesn't require, and the current behavior is at least
  correct and non-silent (nothing gets lost, see the edge-case test
  above).
- **Multi-source reconciliation is explicitly out of scope** (spec
  section 3), as is a general data-quality platform — this reconciles
  exactly one source/index pair, per the spec's non-goals.
- **The demo corpus is synthetic** (six generated help-center articles).
  It's realistic multi-section markdown with genuine prose, not
  lorem-ipsum, but it is not real production data.

## Portfolio copy

**Title**: Reconciliation & Drift Detection for a Document Index

**Role**: Author / sole engineer

**Description**: Content-hash based reconciliation job that detects when a
derived search index has silently drifted from its source documents,
alerting before a stakeholder notices instead of after. Demonstrated
against both a legitimate update and a simulated silent failure.

---

*Status: [x] published*
