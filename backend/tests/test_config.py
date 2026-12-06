from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Limits, Settings


def test_defaults_are_safe() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.host == "127.0.0.1"
    assert s.limits.max_upload_bytes == 25 * 1024 * 1024
    assert s.limits.max_pdf_pages == 300


def test_env_overrides_nested_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAARTHI_LIMITS__MAX_PDF_PAGES", "10")
    assert Settings(_env_file=None).limits.max_pdf_pages == 10  # type: ignore[call-arg]


def test_rejects_oversubscribed_cpu() -> None:
    with pytest.raises(ValidationError, match="exceeds available CPUs"):
        Limits(worker_concurrency=1000, ocr_threads_per_job=1000)


@pytest.mark.parametrize(
    ("cpus", "threads", "workers"),
    [(1, 1, 1), (2, 2, 1), (4, 2, 2), (10, 2, 2), (64, 2, 2)],
)
def test_defaults_fit_any_cpu_count(
    monkeypatch: pytest.MonkeyPatch, cpus: int, threads: int, workers: int
) -> None:
    monkeypatch.setattr("app.config.os.cpu_count", lambda: cpus)
    limits = Limits()
    assert (limits.ocr_threads_per_job, limits.worker_concurrency) == (threads, workers)


def test_rejects_non_positive_limits() -> None:
    with pytest.raises(ValidationError):
        Limits(max_upload_bytes=0)


def test_rejects_base_timeout_above_max() -> None:
    with pytest.raises(ValidationError, match="job_timeout_base_seconds"):
        Limits(job_timeout_base_seconds=100, job_timeout_max_seconds=50)


@pytest.mark.parametrize(
    ("ocr_pages", "expected"),
    [(0, 120), (4, 180), (10_000, 1_800)],
)
def test_job_timeout_scales_and_caps(ocr_pages: int, expected: int) -> None:
    assert Limits().job_timeout_seconds(ocr_pages) == expected
