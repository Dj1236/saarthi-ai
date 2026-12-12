"""Worker threads: claim runs, run each in an isolated child, record the outcome.

Threads only wait on children and write short DB transactions; all document parsing
happens in the child (SPEC FR-JOB-2, FR-PAR-6, NFR-6).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import DocumentVersion, ExtractionRun, ProcessingRun, QaRun
from app.enums import ExtractionRunStatus, RunStatus, ValidationStatus
from app.orchestration import queue
from app.orchestration.runner import Outcome, run_child
from app.orchestration.states import (
    ACTIVE,
    EXTRACTION_ACTIVE,
    STAGES,
    check_extraction_transition,
    check_transition,
)
from app.pipeline import JobSpec
from app.services import extractions, hybrid, qa
from app.services.runs import persist_result
from app.storage.objects import _PREVIEW, ObjectStore

log = logging.getLogger("saarthi.worker")

DEFAULT_PIPELINE = "app.pipeline:process"
DEFAULT_EXTRACTOR = "app.extraction.run:extract"
CANCEL_CHECK_SECONDS = 0.5
_JOB_DIR = re.compile(r"job-[0-9a-f-]{36}")

_MESSAGES = {
    "processing_timeout": "Processing exceeded its time limit.",
    "worker_crashed": "The processing worker stopped unexpectedly.",
    "cancelled": "Cancelled.",
    "internal_error": "An internal error occurred while recording the result.",
    "ocr_unavailable": "OCR is unavailable and no text could be extracted.",
    "ocr_failed": "OCR failed and no text could be extracted.",
    "normalization_failed": "Text normalisation failed.",
    "language_detection_failed": "Language detection failed.",
    "entity_extraction_failed": "Entity extraction failed.",
    "extraction_failed": "Extraction failed.",
    "invalid_schema": "The stored schema could not be compiled.",
    "memory_limit_exceeded": "The job exceeded its memory limit.",
    "provider_unavailable": "The local LLM provider is not available.",
    "provider_output_invalid": "The local LLM returned output that is not valid JSON.",
}
# Stages the child reports; the run only ever moves forward through them.
_CHILD_STAGES = (
    RunStatus.OCR_PROCESSING,
    RunStatus.NORMALIZING,
    RunStatus.DETECTING_LANGUAGE,
    RunStatus.EXTRACTING_ENTITIES,
)

Persist = Callable[[Session, ProcessingRun, dict[str, Any]], tuple[RunStatus, str | None]]


def _before(current: RunStatus, stage: RunStatus) -> bool:
    return current in STAGES and STAGES.index(current) < STAGES.index(stage)


class Worker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: Settings,
        pipeline: str = DEFAULT_PIPELINE,
        persist: Persist = persist_result,
        poll_seconds: float = 0.5,
        extractor: str = DEFAULT_EXTRACTOR,
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._limits = settings.limits
        self._pipeline = pipeline
        self._persist = persist
        self._extractor = extractor
        self._poll = poll_seconds
        self._store = ObjectStore(settings.data_dir)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []
        self._embed_retry_at = 0.0

    # --- lifecycle --------------------------------------------------------------------

    def start(self) -> None:
        self._sweep_job_dirs()
        with self._sessions() as session:
            counts = queue.recover(session, self._limits.job_max_attempts)
            counts["qa_failed"] = qa.recover(session)
        log.info("worker_recovered", extra=counts)
        for i in range(self._limits.worker_concurrency):
            t = threading.Thread(target=self._loop, name=f"saarthi-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        self._wake.set()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()

    def wake(self) -> None:
        self._wake.set()

    def _sweep_job_dirs(self) -> None:
        """Scratch dirs of jobs killed with the process. Only our own ``job-<uuid>`` dirs."""
        for entry in self._store.tmp.iterdir():
            if _JOB_DIR.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)

    # --- loop -------------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self._sessions() as session:
                    run_id = queue.claim(session)
                    extraction_id = qa_id = None
                    if run_id is None:
                        attempts = self._limits.job_max_attempts
                        extraction_id = queue.claim_extraction(session, attempts)
                    if run_id is None and extraction_id is None:
                        qa_id = qa.claim(session)
            except Exception:
                log.exception("claim_failed")
                run_id = extraction_id = qa_id = None
            if qa_id is not None:
                self._answer(qa_id)
                continue
            if run_id is None and extraction_id is None:
                if self._embed_when_idle():
                    continue
                self._wake.wait(self._poll)
                self._wake.clear()
                continue
            try:
                if run_id is not None:
                    self._process(run_id)
                elif extraction_id is not None:
                    self._extract(extraction_id)
            except Exception:
                job = run_id or extraction_id
                log.exception("job_bookkeeping_failed", extra={"run_id": job})
                if run_id is not None:
                    self._fail_safely(run_id)
                elif extraction_id is not None:
                    self._fail_extraction_safely(extraction_id)

    def _answer(self, qa_id: str) -> None:
        """M6 Q&A runs in this thread: retrieval is SQL and the model is one bounded HTTP
        call, so no document is parsed here and no child process is needed."""
        try:
            qa.answer(self._sessions, self._settings, qa_id)
        except Exception:
            log.exception("qa_failed", extra={"run_id": qa_id})
            try:
                with self._sessions() as session:
                    session.execute(
                        update(QaRun)
                        .where(QaRun.id == qa_id, QaRun.status == "answering")
                        .values(
                            status="failed", error_code="internal_error", finished_at=queue.now()
                        )
                    )
                    session.commit()
            except Exception:
                log.exception("qa_fail_safely_failed", extra={"run_id": qa_id})

    def _embed_when_idle(self) -> bool:
        """M5 hybrid search: embed a batch of chunks while no job waits. Thread 0 only, so
        one embedding request runs at a time. True if it did work (check the queue again)."""
        if threading.current_thread().name != "saarthi-worker-0":
            return False
        if time.monotonic() < self._embed_retry_at:
            return False
        try:
            done = hybrid.embed_pending(self._sessions, self._settings)
        except Exception:
            log.exception("embed_pending_failed")
            done = 0
        if not done:  # nothing to do, provider off or unavailable: back off
            self._embed_retry_at = time.monotonic() + 30
        return done > 0

    def _fail_safely(self, run_id: str) -> None:
        """Best effort; if the DB is unusable the run stays active and restart recovers it."""
        try:
            with self._sessions() as session:
                run = session.get_one(ProcessingRun, run_id)
                if run.status in ACTIVE:
                    self._end(run, RunStatus.FAILED, "internal_error")
                    session.commit()
        except Exception:
            log.exception("job_fail_safely_failed", extra={"run_id": run_id})

    def _fail_extraction_safely(self, extraction_id: str) -> None:
        try:
            with self._sessions() as session:
                row = session.get_one(ExtractionRun, extraction_id)
                if row.status in EXTRACTION_ACTIVE:
                    self._end_extraction(row, ExtractionRunStatus.FAILED, "internal_error")
                    session.commit()
        except Exception:
            log.exception("job_fail_safely_failed", extra={"run_id": extraction_id})

    # --- extraction runs (M4-PLAN §5.3) -----------------------------------------------

    def _extract(self, extraction_id: str) -> None:
        with self._sessions() as session:
            spec = extractions.load_spec(
                session, session.get_one(ExtractionRun, extraction_id), self._settings
            )
        log.info("extraction_started", extra={"run_id": extraction_id})
        outcome = run_child(
            spec,
            self._extractor,
            timeout_for=lambda _pages: self._limits.job_timeout_base_seconds,
            should_cancel=lambda: False,  # extraction runs cannot be cancelled (§5.3)
            stopping=self._stop.is_set,
            on_progress=lambda _p: None,
        )
        self._finish_extraction(extraction_id, outcome)

    @staticmethod
    def _end_extraction(row: ExtractionRun, status: ExtractionRunStatus, code: str | None) -> None:
        check_extraction_transition(row.status, status)
        row.status = status
        if status is ExtractionRunStatus.FAILED:
            row.validation_status = ValidationStatus.FAILED
        row.error_code = code
        row.error_message = _MESSAGES.get(code or "", "Extraction failed.") if code else None
        row.finished_at = queue.now()

    def _finish_extraction(self, extraction_id: str, outcome: Outcome) -> None:
        extra: dict[str, Any] = {"run_id": extraction_id, "outcome": outcome.kind}
        with self._sessions() as session:
            row = session.get_one(ExtractionRun, extraction_id)
            if outcome.kind == "result":
                check_extraction_transition(row.status, ExtractionRunStatus.VALIDATING_OUTPUT)
                row.status = ExtractionRunStatus.VALIDATING_OUTPUT
                extractions.persist_extraction(session, row, outcome.data)
                self._end_extraction(row, ExtractionRunStatus.COMPLETED, None)
            elif outcome.kind == "error":
                extra["code"] = code = str(outcome.data.get("code", "extraction_failed"))
                self._end_extraction(row, ExtractionRunStatus.FAILED, code)
            elif outcome.kind == "shutdown":
                check_extraction_transition(row.status, ExtractionRunStatus.QUEUED)
                row.status = ExtractionRunStatus.QUEUED
                row.attempts = max(0, row.attempts - 1)
            else:  # timeout or crashed: retried once (FR-JOB-3)
                code = "processing_timeout" if outcome.kind == "timeout" else "worker_crashed"
                extra["code"] = code
                if row.attempts < self._limits.job_max_attempts:
                    check_extraction_transition(row.status, ExtractionRunStatus.QUEUED)
                    row.status = ExtractionRunStatus.QUEUED
                    row.error_code = code
                    extra["retry"] = True
                else:
                    self._end_extraction(row, ExtractionRunStatus.FAILED, code)
            session.commit()
        log.info("extraction_finished", extra=extra)
        if outcome.kind in ("timeout", "crashed"):
            self._wake.set()

    # --- processing runs --------------------------------------------------------------

    def _process(self, run_id: str) -> None:
        scratch = self._store.tmp / f"job-{run_id}"
        t0 = time.perf_counter()
        try:
            with self._sessions() as session:
                run = session.get_one(ProcessingRun, run_id)
                version = session.get_one(DocumentVersion, run.document_version_id)
                self._move(run, RunStatus.PARSING)
                session.commit()
                scratch.mkdir(mode=0o700)
                spec = JobSpec(
                    run_id=run_id,
                    file_path=self._store.path_for(version.storage_key),
                    extension=version.extension,
                    detected_mime=version.detected_mime,
                    scratch_dir=scratch,
                    limits=self._limits,
                    ocr_languages=tuple(self._settings.ocr_languages),
                    tesseract_cmd=self._settings.tesseract_cmd,
                    tessdata_prefix=self._settings.tessdata_prefix,
                )
            log.info("job_started", extra={"run_id": run_id})
            outcome = run_child(
                spec,
                self._pipeline,
                timeout_for=self._limits.job_timeout_seconds,
                should_cancel=self._cancel_checker(run_id),
                stopping=self._stop.is_set,
                on_progress=lambda p: self._progress(run_id, p),
            )
            if outcome.kind == "result":
                self._adopt_previews(run_id, scratch)
        finally:
            # Before _finish: a retry it requeues can be claimed at once by another worker
            # thread, which creates this same scratch path.
            shutil.rmtree(scratch, ignore_errors=True)
        try:
            self._finish(run_id, outcome, time.perf_counter() - t0)
        except BaseException:
            shutil.rmtree(self._store.derived_dir(run_id), ignore_errors=True)
            raise

    def _adopt_previews(self, run_id: str, scratch: Path) -> None:
        """Move child-rendered previews (D5) out of scratch. Only ``page-<n>.png`` regular
        files are taken; anything else the child left is discarded with the scratch dir."""
        source = scratch / "derived"
        if not source.is_dir() or source.is_symlink():
            return
        target = self._store.derived_dir(run_id)
        target.mkdir(mode=0o700, exist_ok=True)
        for entry in os.scandir(source):
            if _PREVIEW.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                os.replace(entry.path, target / entry.name)
                (target / entry.name).chmod(0o600)

    def _cancel_checker(self, run_id: str) -> Callable[[], bool]:
        last = 0.0

        def check() -> bool:
            nonlocal last
            if time.monotonic() - last < CANCEL_CHECK_SECONDS:
                return False
            last = time.monotonic()
            with self._sessions() as session:
                return bool(session.get_one(ProcessingRun, run_id).cancel_requested)

        return check

    def _progress(self, run_id: str, progress: dict[str, Any]) -> None:
        stage = next((s for s in _CHILD_STAGES if s == progress.get("stage")), None)
        if stage is None:
            return
        with self._sessions() as session:
            run = session.get_one(ProcessingRun, run_id)
            if _before(run.status, stage):
                self._move(run, stage)
                session.commit()

    @staticmethod
    def _move(run: ProcessingRun, target: RunStatus) -> None:
        check_transition(run.status, target)
        run.status = target

    def _end(self, run: ProcessingRun, status: RunStatus, code: str | None) -> None:
        self._move(run, status)
        run.error_code = code
        run.error_message = _MESSAGES.get(code or "", "Processing failed.") if code else None
        run.finished_at = queue.now()

    def _finish(self, run_id: str, outcome: Outcome, seconds: float) -> None:
        with self._sessions() as session:
            run = session.get_one(ProcessingRun, run_id)
            run.stage_timings_ms = {**run.stage_timings_ms, "child_ms": round(seconds * 1000, 1)}
            extra = {"run_id": run_id, "outcome": outcome.kind, "exitcode": outcome.exitcode}
            if outcome.kind == "result":
                if _before(run.status, RunStatus.NORMALIZING):  # pipeline sent no M3 stages
                    self._move(run, RunStatus.NORMALIZING)
                status, code = self._persist(session, run, outcome.data)
                self._end(run, status, code)
            elif outcome.kind == "error":
                code = str(outcome.data.get("code", "parser_error"))
                extra["code"] = code
                if "exception" in outcome.data:
                    extra["exception"] = outcome.data["exception"]
                self._end(run, RunStatus.FAILED, code)
            elif outcome.kind == "cancelled":
                self._end(run, RunStatus.CANCELLED, "cancelled")
            elif outcome.kind == "shutdown":
                if run.cancel_requested:
                    # Cancelled before shutdown: claim skips such runs, so never requeue one.
                    self._end(run, RunStatus.CANCELLED, "cancelled")
                else:
                    # Not the document's fault: give the attempt back and let the next start retry.
                    self._move(run, RunStatus.QUEUED)
                    run.attempts = max(0, run.attempts - 1)
            else:  # timeout or crashed: transient, retried while attempts remain
                code = "processing_timeout" if outcome.kind == "timeout" else "worker_crashed"
                extra["code"] = code
                if run.cancel_requested:
                    self._end(run, RunStatus.CANCELLED, "cancelled")
                elif run.attempts < run.max_attempts:
                    self._move(run, RunStatus.QUEUED)
                    run.error_code = code
                    extra["retry"] = True
                else:
                    self._end(run, RunStatus.FAILED, code)
            session.commit()
        log.info("job_finished", extra=extra)
        if outcome.kind in ("timeout", "crashed"):
            self._wake.set()
