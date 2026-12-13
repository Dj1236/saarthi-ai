# Reliability matrix (M7)

Each row is a failure the system must survive, what it does, and the automated test that checks it. "Local" means the test runs in `uv run pytest` and in `scripts/local_ci.sh`. Nothing here was observed in production: there is no production.

Status key: **PASS** = an automated test exercises the failure and passed in the last local CI run. **DOCUMENTED** = known behaviour without an automated test, with the reason.

## Processing jobs (M2–M4)

| Failure | Behaviour | Test | Status |
|---|---|---|---|
| Process killed mid-run | Startup requeues runs with attempts left, fails the rest (`worker_crashed`), honours cancel requests | `test_worker.py::test_restart_recovers_interrupted_run`, `test_recover_after_restart`, `test_cancel_requested_before_restart_ends_cancelled` | PASS |
| Clean shutdown mid-run | Child killed, run requeued without spending an attempt | `test_worker.py::test_shutdown_kills_child_and_requeues_without_spending_an_attempt` | PASS |
| Child crashes (segfault, `os._exit`) | Run `worker_crashed`; API keeps serving | `test_worker.py::test_crashing_child_is_worker_crashed_and_api_stays_up` | PASS |
| Child exceeds its deadline | Process group killed; one retry, then `processing_timeout` | `test_extraction.py::test_timeout_is_retried_once_then_fails`; `test_ocr.py::test_job_kill_also_kills_ocr_subprocess` | PASS |
| Parent dies, child left behind | Child notices and exits | `test_worker.py::test_orphaned_child_exits_when_its_parent_dies` | PASS |
| Child exceeds memory | `RLIMIT_AS` 2 GiB → `memory_limit_exceeded` | `test_worker.py` `RLIMIT_AS` test | Linux only: skipped on macOS (not enforced there); covered by Linux CI before billing stopped it |
| Cancel queued / running | Immediate / child killed | `test_cancel_queued_run_is_immediate`, `test_cancel_running_job_kills_child` | PASS |

## Uploads and storage

| Failure | Behaviour | Test | Status |
|---|---|---|---|
| Duplicate upload | Existing document returned (200), stored once | `test_duplicate_upload_returns_existing`, `test_concurrent_identical_uploads_store_once` | PASS |
| Concurrent uploads race | Write lock serialises; no 500, no orphan | `test_concurrent_upload_is_protected_by_the_write_lock`, `test_lost_dedupe_race_reports_duplicate`, `test_lost_version_number_race_is_409_without_orphan` | PASS |
| Oversized or endless body | Cut at the cap, partial file removed | `test_t3_chunked_body_stops_at_the_cap`, `test_file_over_limit_but_body_under_cap_rejected` | PASS |
| **Disk full while staging (M7)** | `507 storage_full`; partial file removed; no row; next upload works | `test_hardening.py::test_disk_full_during_upload_is_507_and_leaves_nothing` (patched write raises `ENOSPC`) | PASS |
| Database unusable (disk I/O error) | `/health` reports 503 with a safe message, no internals | `test_app_db.py::test_health_503_when_database_unusable` | PASS |
| Hard kill leaves orphan objects or temp files | Startup reconciliation removes only genuine orphans and app temp files | `test_restart_removes_orphans_left_by_a_hard_kill`, `test_restart_sweep_touches_only_app_temp_files` | PASS |
| Corrupt or hostile files | Fixed error codes (`malformed_pdf`, `archive_limits_exceeded`, …) | `test_ingestion_security.py`, parser tests | PASS |

## Index, search and deletion (M5)

| Failure | Behaviour | Test | Status |
|---|---|---|---|
| **Indexing fails mid-transaction (M7)** | Pages, blocks and chunks of that run roll back together; run `failed`; previous index still serves search | `test_retrieval.py::test_indexing_failure_rolls_back_the_whole_run` | PASS |
| Reprocess | Old chunks replaced in the same transaction | `test_reprocess_replaces_the_index_atomically` | PASS |
| Chunker version changes | Stale index excluded and reported; rebuilt at startup or on request | `test_stale_index_is_excluded_and_reported_then_rebuilt`, `test_documents_from_before_m5_are_indexed_at_startup` | PASS |
| Delete while a job runs | 409, nothing deleted | `test_delete_is_refused_while_a_job_runs` | PASS |
| Embedding model down | Hybrid falls back to lexical and says so (`dense=unavailable`); embedder backs off 30 s | `test_hybrid_falls_back_to_lexical_when_the_model_is_down` | PASS |

## Q&A (M6)

| Failure | Behaviour | Test | Status |
|---|---|---|---|
| Model down / timeout | `model_unavailable`, passages still returned | `test_qa.py::test_model_failures_never_invent_an_answer` | PASS |
| Malformed model output | One retry, then `failed` / `provider_output_invalid` | same; `test_malformed_once_is_retried` | PASS |
| Provider disabled | `model_unavailable` / `provider_disabled`, passages returned | `test_provider_off_returns_passages_only` | PASS |
| Document deleted while answering | `failed` / `document_deleted`, no passages kept | `test_a_document_deleted_while_answering_leaves_no_passages` | PASS |
| Process killed while answering | Startup fails the question (`worker_crashed`); not retried | `test_qa.py::test_restart_fails_an_interrupted_question` | PASS |

## Not automated

- **Power loss during a SQLite commit:** relies on SQLite WAL durability (`synchronous=NORMAL` may lose the last transactions, never corrupt). Not simulated.
- **A full disk while writing the database itself** (rather than staging an upload): SQLite returns `SQLITE_FULL`; the request fails through the generic handler (500 `internal_error`, no internals) and the transaction rolls back. Not tested with a real full volume (a loop-mounted volume is not portable).
- **`test_ocr.py::test_engine_timeout_kills_process`** failed once in a full local run (`FileNotFoundError`) and passed on rerun and in every local CI run. Not reproduced; recorded as a possible flake.
