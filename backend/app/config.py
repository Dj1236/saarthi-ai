"""Application settings.

Every resource limit lives here so it is defined once, validated at startup and
overridable through ``SAARTHI_*`` environment variables (nested limits use ``__``,
e.g. ``SAARTHI_LIMITS__MAX_UPLOAD_BYTES``). Values and their rationale are
documented in docs/LIMITS.md.
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
# The only model approved for M4 (M4-PLAN §15 Q-2): already installed, nothing is downloaded.
OLLAMA_MODELS = ("qwen3:4b-instruct-2507-q4_K_M",)
# M5 dense retrieval (SECOND_HALF_PLAN G-2): pulled with approval on 2026-12-12, 639 MB.
EMBEDDING_MODELS = ("qwen3-embedding:0.6b",)
MIB = 1024 * 1024


def _cpus() -> int:
    return os.cpu_count() or 1


def _default_ocr_threads() -> int:
    return min(2, _cpus())


def _default_worker_concurrency() -> int:
    # 2 on the 10-core reference machine; never oversubscribes smaller machines (e.g. CI).
    return max(1, min(2, _cpus() // _default_ocr_threads()))


class Limits(BaseModel):
    """Resource limits sized for a 16 GB Apple Silicon development machine."""

    # Ingestion
    max_upload_bytes: int = Field(default=25 * MIB, gt=0)
    # Bounds transient upload disk use to about this many x 2 x max_upload_bytes (LIMITS.md).
    max_concurrent_uploads: int = Field(default=4, gt=0, le=64)
    max_pdf_pages: int = Field(default=300, gt=0)
    max_image_pixels: int = Field(default=40_000_000, gt=0)
    max_image_side_px: int = Field(default=10_000, gt=0)
    docx_max_zip_entries: int = Field(default=2_000, gt=0)
    docx_max_uncompressed_bytes: int = Field(default=200 * MIB, gt=0)
    docx_max_compression_ratio: int = Field(default=100, gt=0)

    # Processing
    max_ocr_pages_per_document: int = Field(default=100, gt=0)
    ocr_render_dpi: int = Field(default=300, ge=72, le=600)
    # One Tesseract call (one page); a page over it gets ocr_status=failed (AC-2.5.4).
    ocr_page_timeout_seconds: int = Field(default=60, gt=0)
    ocr_threads_per_job: int = Field(default_factory=_default_ocr_threads, gt=0)
    max_extracted_chars_per_document: int = Field(default=5_000_000, gt=0)

    # Orchestration
    worker_concurrency: int = Field(default_factory=_default_worker_concurrency, gt=0)
    max_queued_jobs: int = Field(default=100, gt=0)
    job_timeout_base_seconds: int = Field(default=120, gt=0)
    job_timeout_per_ocr_page_seconds: int = Field(default=15, gt=0)
    job_timeout_max_seconds: int = Field(default=1_800, gt=0)
    job_max_attempts: int = Field(default=2, ge=1, le=5)
    # Stored objects no DB row references, older than this, are removed at startup.
    orphan_grace_seconds: int = Field(default=3600, ge=60)
    child_memory_limit_bytes: int = Field(default=2 * 1024 * MIB, gt=0)

    # Extraction schemas
    max_schema_bytes: int = Field(default=64 * 1024, gt=0)
    max_schema_fields: int = Field(default=200, gt=0)
    max_schema_depth: int = Field(default=4, gt=0)
    max_pattern_length: int = Field(default=200, gt=0)

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        cpus = _cpus()
        if self.worker_concurrency * self.ocr_threads_per_job > cpus:
            raise ValueError(
                f"worker_concurrency x ocr_threads_per_job exceeds available CPUs ({cpus})"
            )
        if self.job_timeout_base_seconds > self.job_timeout_max_seconds:
            raise ValueError("job_timeout_base_seconds must not exceed job_timeout_max_seconds")
        return self

    def job_timeout_seconds(self, ocr_pages: int) -> int:
        """Wall-clock budget for one processing job, scaled by OCR work and capped."""
        budget = self.job_timeout_base_seconds + ocr_pages * self.job_timeout_per_ocr_page_seconds
        return min(budget, self.job_timeout_max_seconds)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SAARTHI_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = Field(default=8000, gt=0, lt=65536)
    data_dir: Path = REPO_ROOT / "var"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Host-header allowlist: blocks DNS-rebinding attacks on the unauthenticated local API.
    allowed_hosts: list[str] = ["127.0.0.1", "localhost"]
    log_level: str = "INFO"
    # Background processing worker. Tests that inspect queued runs turn it off.
    worker_enabled: bool = True

    tesseract_cmd: str = "tesseract"
    tessdata_prefix: Path | None = None
    ocr_languages: list[str] = ["eng", "hin", "guj"]

    limits: Limits = Limits()

    # Optional local LLM provider (M4-PLAN §5.4): off unless enabled here AND named per request.
    llm_provider: Literal["off", "ollama"] = "off"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = OLLAMA_MODELS[0]
    # M5 hybrid search: off unless enabled; lexical search never depends on it.
    embedding_provider: Literal["off", "ollama"] = "off"
    embedding_model: str = EMBEDDING_MODELS[0]
    hybrid_rrf_k: int = Field(default=60, gt=0)
    hybrid_lexical_weight: float = Field(default=1.0, ge=0)
    hybrid_dense_weight: float = Field(default=1.0, ge=0)

    @model_validator(mode="after")
    def _check_ollama(self) -> Self:
        """Loopback only, so document text can never leave the machine (SECURITY T23)."""
        parts = urlsplit(self.ollama_url)
        host = parts.hostname or ""
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if parts.scheme != "http" or not loopback or parts.path not in ("", "/"):
            raise ValueError("ollama_url must be http://127.0.0.1:<port>, [::1] or localhost")
        if self.ollama_model not in OLLAMA_MODELS:
            raise ValueError(f"ollama_model must be one of {OLLAMA_MODELS}")
        if self.embedding_model not in EMBEDDING_MODELS:
            raise ValueError(f"embedding_model must be one of {EMBEDDING_MODELS}")
        return self
